"""Agentlar ofisi bilan ulanish: holat va suhbat uchun kichik HTTP API.

Faqat OFFICE_TOKEN berilganda yoqiladi va faqat o‘qiydi: jadvalga ham, arizalarga ham yozmaydi.
Javoblarda mijozning ismi, pasporti, telefoni va Telegram ID raqami bo‘lmaydi.

Telegram botisiz, faqat ofis uchun ishga tushirish (haqiqiy jadvalni o‘qiydi):  python -m bot.office
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import time
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from aiohttp import web

from . import reports
from .formats import TASHKENT, format_date, parse_cell_money, plain_apostrophes
from .sheets import SchemaError, SheetsError, SheetsRepository
from .storage import CANCELLED, DONE, Store

log = logging.getLogger(__name__)

MIN_TOKEN = 24
MAX_TEXT = 500
FLIGHTS_SECONDS = 60.0
HISTORY_DAYS = 7

HELP = (
    "Men tayyor so‘rovlarga javob beraman (sun’iy intellektli erkin suhbatdosh emasman):\n"
    "• holat — arizalar hozir qaysi bosqichda\n"
    "• reyslar — ochiq reyslar va yozilgan mijozlar soni\n"
    "• hisobot — jadval bo‘yicha statistika\n"
    "• komissiya — komissiyalar hisoboti\n"
    "• arizalar — tugallanmagan arizalar\n"
    "• tekshir — jadval tuzilishini tekshirish\n"
    "Narx kiritish, rad etish va boshqa amallar Telegram botda qoladi."
)

STEPS = {
    "flight": "reys tanlanyapti", "passport_photo": "pasport rasmi kutilyapti",
    "passport_review": "pasport tekshirilyapti", "overpay": "to‘lov aniqlanyapti",
    "source_type": "manba tanlanyapti", "source_name": "manba tanlanyapti",
    "departure": "chiqish shahri tanlanyapti", "waiting_admin": "administrator kutilyapti",
    "confirm": "mijoz tasdig‘i kutilyapti", "writing": "jadvalga yozilyapti",
    "failed": "⚠️ jadvalga yozilmadi", "duplicate_review": "⚠️ takroriy ariza, ko‘rib chiqilsin",
    "edit_menu": "mijoz tahrirlayapti", DONE: "yozildi", CANCELLED: "bekor qilindi",
}


@dataclass(frozen=True)
class OfficeSettings:
    token: str
    host: str
    port: int


def office_settings(env: Mapping[str, str]) -> OfficeSettings | None:
    """OFFICE_TOKEN bo‘lmasa None. Serverda (Railway/Render) tashqi manzilda, aks holda faqat shu kompyuterda."""
    token = env.get("OFFICE_TOKEN", "").strip()
    if not token:
        return None
    if len(token) < MIN_TOKEN:
        raise ValueError(f"OFFICE_TOKEN kamida {MIN_TOKEN} belgi bo‘lsin.")
    hosted = any(env.get(name) for name in ("RAILWAY_ENVIRONMENT_ID", "RAILWAY_ENVIRONMENT", "RENDER"))
    cloud_port = env.get("PORT") if hosted else None
    # Serverda PORT berilmagan bo‘lsa ham tashqi manzilda tinglanadi: aks holda domen unga yetib bormaydi.
    host = env.get("OFFICE_HOST", "").strip() or ("0.0.0.0" if hosted else "127.0.0.1")
    return OfficeSettings(token, host, int(env.get("OFFICE_PORT") or cloud_port or 8771))


class Office:
    def __init__(self, repo: SheetsRepository, store: Store, today: Callable, *, polling: bool = True,
                 clock: Callable[[], float] = time.monotonic):
        self.repo, self.store, self.today, self.polling, self.clock = repo, store, today, polling, clock
        self.started = time.time()
        self._flights: list[dict[str, Any]] | None = None
        self._stats: dict[str, Any] | None = None
        self._flights_error: str | None = None
        self._flights_at: float | None = None
        self._refresh: asyncio.Task | None = None

    # --- jadval ------------------------------------------------------------------

    def _load_flights(self) -> list[dict[str, Any]]:
        flights = self.repo.open_flights(self.today())
        counts = {tab.info.id: len(tab.customers()) for tab in self.repo.workbook().tabs}
        return [
            {"date": format_date(f.date), "route": f.route, "airline": f.airline,
             "count": counts.get(f.id, 0), "full": f.full}
            for f in flights
        ]

    def _load_stats(self) -> dict[str, Any] | None:
        """Faqat yig‘indilar: mijozlar soni, summalar, manba turlari. Sarlavhasi buzilgan jadvalda None."""
        try:
            table = self.repo.customers()
        except SchemaError:
            return None
        rows = [row for _, row in table.rows
                if any(str(row.get(key) or "").strip() for key in ("first_name", "last_name", "passport_no"))]

        def total(key: str, positive: bool = False) -> float:
            values = (parse_cell_money(row.get(key)) for row in rows)
            return float(sum(v for v in values if v is not None and (v > 0 or not positive)))

        kinds = Counter(str(row.get("source_type") or "").strip() or "Ko‘rsatilmagan" for row in rows)
        return {
            "clients": len(rows), "paid": total("paid"), "debt": total("remaining", positive=True),
            "currency": self.repo.settings().currency,
            "sources": [{"name": name, "count": n} for name, n in kinds.most_common(6)],
        }

    async def refresh_flights(self) -> None:
        try:
            self._flights = await asyncio.to_thread(self._load_flights)
            self._stats = await asyncio.to_thread(self._load_stats)
            self._flights_error = None
        except SheetsError as error:
            self._flights_error = str(error)
        except Exception as error:  # ofis tufayli botda tutilmagan xato qolmasin
            log.error("Ofis: reyslarni o‘qib bo‘lmadi: %s", type(error).__name__)
            self._flights_error = "Jadvalni o‘qib bo‘lmadi."
        self._flights_at = self.clock()

    def _schedule_flights(self) -> None:
        stale = self._flights_at is None or self.clock() - self._flights_at >= FLIGHTS_SECONDS
        if stale and (self._refresh is None or self._refresh.done()):
            self._refresh = asyncio.create_task(self.refresh_flights())

    # --- holat -------------------------------------------------------------------

    def status(self) -> dict[str, Any]:
        self._schedule_flights()
        midnight = datetime.now(TASHKENT).replace(hour=0, minute=0, second=0, microsecond=0)
        days = [midnight - timedelta(days=i) for i in range(HISTORY_DAYS - 1, -1, -1)]
        counts, recent, closed = self.store.activity(days[0].timestamp())
        history = []
        for day in days:
            start, end = day.timestamp(), (day + timedelta(days=1)).timestamp()
            history.append({
                "day": day.strftime("%Y-%m-%d"),
                "done": sum(1 for step, at in closed if step == DONE and start <= at < end),
                "cancelled": sum(1 for step, at in closed if step == CANCELLED and start <= at < end),
            })
        return {
            "agent": "ace", "protocol": 1, "polling": self.polling, "db": "ok",
            "uptime": int(time.time() - self.started),
            "counts": counts, "done_today": history[-1]["done"], "history": history,
            "events": [{"id": i, "step": step, "at": at} for i, step, at in recent],
            "flights": self._flights, "stats": self._stats, "flights_error": self._flights_error,
        }

    # --- suhbat ------------------------------------------------------------------

    async def chat(self, text: str) -> str:
        low = plain_apostrophes(text).casefold().strip().lstrip("/")
        try:
            if re.search(r"\b(yordam|help|nima qila|buyruq)", low):
                return HELP
            if re.search(r"komissi", low):
                table, flights = await self._table()
                return reports.commissions_text(table, flights)
            if re.search(r"\b(hisobot|statistik|report)", low):
                table, flights = await self._table()
                settings = await asyncio.to_thread(self.repo.settings)
                return reports.statistics_text(table, flights, settings.currency)
            if re.search(r"\b(tekshir|muammo)", low):
                return await asyncio.to_thread(self._check)
            if re.search(r"\b(ariza)", low):
                return self._applications()
            if re.search(r"\b(reys|parvoz)", low):
                return await self._flights_text()
            if re.search(r"\b(holat|status|ahvol|qalay|qanday|salom|assalom|nima gap)", low):
                return self._summary()
        except SheetsError as error:
            return f"⚠️ Jadvalni o‘qib bo‘lmadi: {error}"
        return "Bu so‘rovni tushunmadim.\n\n" + HELP

    async def _table(self):
        table = await asyncio.to_thread(self.repo.customers)
        flights = await asyncio.to_thread(self.repo.flights)
        return table, flights

    def _summary(self) -> str:
        status = self.status()
        counts = status["counts"]
        open_steps = {s: n for s, n in counts.items() if s not in (DONE, CANCELLED)}
        lines = [
            "Assalomu alaykum! " + ("Telegram bot ishlab turibdi." if self.polling
                                    else "Hozir faqat ofis rejimi: Telegram bot shu jarayonda ishlamayapti."),
            f"✅ Bugun jadvalga yozildi: {status['done_today']} ta",
            f"📝 Tugallanmagan arizalar: {sum(open_steps.values())} ta",
        ]
        lines += [f"   • {STEPS.get(step, step)}: {n} ta" for step, n in sorted(open_steps.items())]
        return "\n".join(lines)

    def _applications(self) -> str:
        apps = self.store.open_applications()
        if not apps:
            return "Tugallanmagan ariza yo‘q."
        lines = [f"📝 Tugallanmagan arizalar: {len(apps)} ta"]
        for app in apps[-20:]:
            flight = f" · {app.flight_route}" if app.flight_route else ""
            lines.append(f"#{app.id} — {STEPS.get(app.step, 'to‘ldirilyapti')}{flight}")
        return "\n".join(lines)

    async def _flights_text(self) -> str:
        await self.refresh_flights()
        if self._flights_error:
            return f"⚠️ Jadvalni o‘qib bo‘lmadi: {self._flights_error}"
        if not self._flights:
            return "Hozir ochiq reys yo‘q."
        lines = [f"✈️ Ochiq reyslar: {len(self._flights)} ta"]
        for f in self._flights:
            full = " · joy qolmagan" if f["full"] else ""
            airline = f" · {f['airline']}" if f["airline"] else ""
            lines.append(f"• {f['date']} {f['route']}{airline} — {f['count']} ta mijoz{full}")
        return "\n".join(lines)

    def _check(self) -> str:
        problems = self.repo.check_structure()
        if problems:
            return "⚠️ Jadvalda muammolar:\n• " + "\n• ".join(problems)
        notes = self.repo.notes(self.today())
        return "✅ Jadval tuzilishi joyida." + ("\n\nEslatmalar:\n• " + "\n• ".join(notes) if notes else "")


def build_app(office: Office, token: str) -> web.Application:
    expected = f"Bearer {token}".encode()

    @web.middleware
    async def authorize(request: web.Request, handler):
        given = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return web.json_response({"error": "unauthorized"}, status=401)
        return await handler(request)

    async def status(_: web.Request) -> web.Response:
        return web.json_response(office.status())

    async def chat(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            text = str(body["text"]).strip()
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "bad_request"}, status=400)
        if not text or len(text) > MAX_TEXT:
            return web.json_response({"error": "bad_request"}, status=400)
        try:
            reply = await office.chat(text)
        except Exception as error:
            log.error("Ofis suhbati xatosi: %s", type(error).__name__)
            reply = "⚠️ Javob tayyorlashda xatolik yuz berdi."
        return web.json_response({"reply": reply})

    app = web.Application(middlewares=[authorize], client_max_size=16 * 1024)
    app.router.add_get("/office/v1/status", status)
    app.router.add_post("/office/v1/chat", chat)
    return app


async def start_office(office: Office, settings: OfficeSettings) -> web.AppRunner:
    runner = web.AppRunner(build_app(office, settings.token), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, settings.host, settings.port).start()
    log.info("Ofis ulanishi yoqildi (%s:%s).", settings.host, settings.port)
    return runner


async def _standalone() -> None:
    from .config import load_config
    from .formats import today_tashkent
    from .gsheets import GSpreadBackend
    from .logsafe import setup_logging

    setup_logging()
    config = load_config(need_bot=False)
    settings = office_settings(os.environ)
    if settings is None:
        raise ValueError("OFFICE_TOKEN yo‘q. «Agent Office» papkasida: python ulash.py")
    store = Store(config.database_path)
    repo = SheetsRepository(GSpreadBackend(config.spreadsheet_id, config.credentials), config.sheet_names)
    runner = await start_office(Office(repo, store, today_tashkent, polling=False), settings)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
        store.close()


if __name__ == "__main__":
    import sys

    from .config import ConfigError

    try:
        asyncio.run(_standalone())
    except (ConfigError, ValueError, OSError) as error:
        sys.exit(f"Ofis ishga tushmadi: {error}")
    except KeyboardInterrupt:
        pass
