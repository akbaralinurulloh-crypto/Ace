"""Administrator amallari: yetishmayotgan qiymatlar, rad etish, qayta yozish."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from . import views
from .context import Context, User
from .flow import (
    DUPLICATE, FAILED, SUBMITTED, WAITING, WRITING, RegistrationFlow, admin_needs,
)
from .formats import InputError, format_date, format_number, parse_cell_money, parse_money
from .sheets import SheetsError
from .storage import CANCELLED, Application
from .ui import MAIN_MENU, Button, Inline

CLOSED_TEXT = "Bu ariza allaqachon yakunlangan."


class AdminFlow:
    def __init__(self, ctx: Context, flow: RegistrationFlow):
        self.ctx = ctx
        self.flow = flow

    async def _say(self, admin: User, text: str, keyboard=None) -> None:
        await self.ctx.send(admin.chat_id, text, keyboard)

    async def callback(self, admin: User, app_id: int, action: str, arg: str) -> str | None:
        found = self.ctx.store.get(app_id)
        if found is None or found.closed:
            return CLOSED_TEXT
        async with self.ctx.locks[found.user_id]:
            app = self.ctx.store.get(app_id)
            if app.closed:
                return CLOSED_TEXT
            return await self._handle(admin, app, action, arg)

    async def _handle(self, admin: User, app: Application, action: str, arg: str) -> str | None:
        if action == "view":
            await self.show(admin, app)
        elif action == "price":
            await self._ask_amount(admin, app, "price")
        elif action == "comm":
            await self._ask_commission(admin, app)
        elif action == "comm_pick":
            amount = parse_cell_money(arg)
            if amount is None or amount not in await self._commission_options(app):
                return "Bu tugma eskirgan."
            await self._apply(admin, app, "commission", self._set_commission(amount))
        elif action == "comm_skip":
            def skip(target: Application) -> None:
                target.commission_text = None
                target.commission_decided = True

            await self._apply(admin, app, "commission", skip)
        elif action == "stype":
            await self._pick(admin, app, "source_type")
        elif action == "sname":
            await self._pick(admin, app, "source_name")
        elif action in ("stype_pick", "sname_pick"):
            if not arg.isdigit() or int(arg) >= len(app.admin_options):
                return "Bu tugma eskirgan."
            value = app.admin_options[int(arg)]
            name = "source_type" if action == "stype_pick" else "source_name"
            await self._apply(admin, app, name, lambda target: setattr(target, name, value))
        elif action in ("stype_new", "sname_new"):
            name = "source_type" if action == "stype_new" else "source_name"
            self.ctx.store.set_admin_input(admin.id, app.id, name)
            what = "manba turini" if name == "source_type" else "agent yoki target nomini"
            await self._say(admin, f"✍️ Ariza #{app.id}: yangi {what} yozing. Bekor qilish: /bekor")
        elif action == "reject":
            if app.step == WRITING:
                return "Ariza hozir yozilmoqda."
            await self._say(admin, f"Ariza #{app.id} rad etilsinmi?", Inline([[
                Button("Ha, rad etish", views.acb(app, "reject_yes")),
                Button("Yo‘q", views.acb(app, "view")),
            ]]))
        elif action == "reject_yes":
            await self._reject(admin, app)
        elif action in ("retry", "force"):
            expected = FAILED if action == "retry" else DUPLICATE
            if app.step != expected or (action == "force" and app.duplicate_flight_id):
                return "Ariza holati o‘zgargan."
            if action == "force":
                app.allow_duplicate = True
            written = await self.flow.submit(app)
            await self._say(admin, f"Ariza #{app.id}: " + (
                "✅ jadvalga yozildi." if written else "yozilmadi, tafsilot yuqorida."
            ))
        elif action == "move":
            if app.step != DUPLICATE or not app.duplicate_flight_id:
                return "Ariza holati o‘zgargan."
            app.move_from_flight_id = app.duplicate_flight_id
            written = await self.flow.submit(app)
            await self._say(admin, f"Ariza #{app.id}: " + (
                "✅ oldingi sanadan olib yangi sanaga o‘tkazildi." if written
                else "o‘tkazilmadi, tafsilot yuqorida."
            ))
        elif action == "keep_old":
            if app.step != DUPLICATE or not app.duplicate_flight_id:
                return "Ariza holati o‘zgargan."
            old_date = (
                format_date(date.fromisoformat(app.duplicate_flight_day))
                if app.duplicate_flight_day else (app.duplicate_flight_route or "oldingi sana")
            )
            self.ctx.store.finish(app, CANCELLED)
            await self._say(
                admin,
                f"🔒 Ariza #{app.id}: mijoz o‘z sanasida ({old_date}) qoldirildi, yangi sanaga kiritilmadi.",
            )
            await self.ctx.send(
                app.chat_id,
                f"ℹ️ Mijoz o‘z sanasida ({old_date}) qoldirildi va yangi sanaga kiritilmadi.",
                MAIN_MENU,
            )
        elif action == "push":
            if app.step != WAITING or admin_needs(app, await self.ctx.settings()):
                return "Ariza holati o‘zgargan."
            await self.flow.advance(app)
            await self._say(admin, f"✅ Ariza #{app.id} mijozga yuborildi.")
        else:
            return "Bu tugma eskirgan."
        return None

    async def _check_need(self, admin: User, app: Application, need: str) -> bool:
        if app.step != WAITING:
            await self._say(
                admin,
                f"Ariza #{app.id} hozir qaror kutmayapti (masalan, mijoz uni tahrirlayapti). "
                "Kerak bo‘lsa, yangi xabar keladi.",
            )
            return False
        if need not in admin_needs(app, await self.ctx.settings()):
            await self._say(admin, f"Ariza #{app.id}: bu qiymat allaqachon belgilangan.")
            return False
        return True

    async def _ask_amount(self, admin: User, app: Application, need: str) -> None:
        if not await self._check_need(admin, app, need):
            return
        self.ctx.store.set_admin_input(admin.id, app.id, need)
        if need == "price":
            currency = (await self.ctx.settings()).currency
            text = f"💵 Ariza #{app.id}: to‘lashi kerak summani {currency} valyutasida yozing. Masalan: 1200"
        else:
            text = f"💰 Ariza #{app.id}: komissiyani dollarda yozing. Masalan: 50"
        await self._say(admin, text + "\nBekor qilish: /bekor")

    async def _commission_options(self, app: Application) -> tuple[Decimal, ...]:
        return (await self.ctx.run(self.ctx.repo.options, app.flight_id)).commissions

    async def _ask_commission(self, admin: User, app: Application) -> None:
        if not await self._check_need(admin, app, "commission"):
            return
        options = await self._commission_options(app)
        if not options:
            await self._ask_amount(admin, app, "commission")
            return
        # Jadvaldagi ochiladigan ro‘yxatdan tashqari qiymat yozilmaydi.
        buttons = [Button(f"{format_number(v)} $", views.acb(app, "comm_pick", v)) for v in options]
        rows = [buttons[i:i + 5] for i in range(0, len(buttons), 5)]
        rows.append([Button("⏭ Bo‘sh qoldirish", views.acb(app, "comm_skip"))])
        await self._say(admin, f"💰 Ariza #{app.id}: komissiyani tanlang:", Inline(rows))

    @staticmethod
    def _set_commission(amount: Decimal) -> Callable[[Application], None]:
        def change(app: Application) -> None:
            app.commission_text = str(amount)
            app.commission_decided = True

        return change

    async def _pick(self, admin: User, app: Application, need: str) -> None:
        if not await self._check_need(admin, app, need):
            return
        sources = await self.ctx.run(self.ctx.repo.sources, fresh=True)
        if need == "source_type":
            options = list(sources) or list(
                (await self.ctx.run(self.ctx.repo.options, app.flight_id)).source_types
            )
            pick, new = "stype_pick", "stype_new"
        else:
            options, pick, new = sources.get(app.source_type, []), "sname_pick", "sname_new"
        app.admin_options = options[:80]
        self.ctx.store.save(app)
        rows = [[Button(value, views.acb(app, pick, i))] for i, value in enumerate(app.admin_options)]
        rows.append([Button("✍️ Yangisini yozish", views.acb(app, new))])
        title = "Manba turini" if need == "source_type" else f"Manba nomini ({app.source_type})"
        await self._say(admin, f"Ariza #{app.id}: {title} tanlang:", Inline(rows))

    async def _apply(self, admin: User, app: Application, need: str,
                     change: Callable[[Application], None]) -> bool:
        if not await self._check_need(admin, app, need):
            return False
        settings = await self.ctx.settings()
        change(app)
        app.revision += 1
        needs = admin_needs(app, settings)
        app.admin_notified = ",".join(needs) or None
        self.ctx.store.save(app)
        if needs:
            await self._say(admin, "✅ Saqlandi.")
            await self._say(admin, *views.admin_card(app, settings, needs))
            return True
        try:
            await self.flow.advance(app)
        except SheetsError:
            await self._say(
                admin, f"✅ Saqlandi, lekin jadval ishlamagani uchun mijozga yuborilmadi (ariza #{app.id}).",
                Inline([[Button("📤 Mijozga yuborish", views.acb(app, "push"))]]),
            )
            return True
        await self._say(admin, f"✅ Saqlandi. Ariza #{app.id} mijozga tasdiqlash uchun yuborildi.")
        return True

    async def input(self, admin: User, text: str) -> None:
        pending = self.ctx.store.admin_input(admin.id)
        if pending is None:
            return
        app_id, need = pending
        found = self.ctx.store.get(app_id)
        if found is None or found.closed:
            self.ctx.store.clear_admin_input(admin.id)
            await self._say(admin, CLOSED_TEXT, MAIN_MENU)
            return
        async with self.ctx.locks[found.user_id]:
            app = self.ctx.store.get(app_id)
            if app.closed:
                self.ctx.store.clear_admin_input(admin.id)
                await self._say(admin, CLOSED_TEXT, MAIN_MENU)
                return
            settings = await self.ctx.settings()
            try:
                change = self._parse_input(need, text, settings.currency)
            except InputError as error:
                await self._say(admin, f"⚠️ {error}")
                return
            self.ctx.store.clear_admin_input(admin.id)
            if await self._apply(admin, app, need, change) and need == "source_name":
                await self._say(
                    admin,
                    "ℹ️ Nom shu arizaga yozildi. Keyingi mijozlarga ham ko‘rinishi uchun uni "
                    f"«{self.ctx.repo.names.lists}» varag‘iga qo‘shing.",
                )

    def _parse_input(self, need: str, text: str, currency: str) -> Callable[[Application], None]:
        if need == "price":
            amount = parse_money(text, currency)
            if amount <= 0:
                raise InputError("Summa 0 dan katta bo‘lishi kerak. Masalan: 1200")

            def set_price(app: Application) -> None:
                app.price_text = str(amount)
                app.overpay_ok = None

            return set_price
        if need == "commission":
            return self._set_commission(parse_money(text, "USD"))
        value = " ".join(text.split())
        if not value or len(value) > 60:
            raise InputError("Nom 1 dan 60 tagacha belgidan iborat bo‘lsin. Masalan: Agent")
        return lambda app: setattr(app, need, value)

    async def _reject(self, admin: User, app: Application) -> None:
        if app.step == WRITING:
            await self._say(admin, "Ariza hozir yozilmoqda.")
            return
        warning = ""
        if app.attempted_row:
            warning = (
                f"\n⚠️ Bu arizani yozishga urinish bo‘lgan: {app.flight_route} → "
                f"{format_date(app.flight_date)} reys varag‘ining {app.attempted_row}-qatorida "
                "uning ma’lumoti qolmaganini tekshiring."
            )
        chat_id, app_id = app.chat_id, app.id
        self.ctx.store.finish(app, CANCELLED)
        await self.ctx.send(chat_id, "❌ Arizangiz administrator tomonidan bekor qilindi.", MAIN_MENU)
        await self._say(admin, f"Ariza #{app_id} rad etildi.{warning}")

    async def show(self, admin: User, app: Application) -> None:
        settings = await self.ctx.settings()
        label = views.STEP_LABELS.get(app.step, "to‘ldirilmoqda")
        lines = [f"📄 Ariza #{app.id} — {label}", "",
                 *views.record_lines(app, settings, with_commission=True)]
        if app.attempted_row and app.step in SUBMITTED:
            lines.append(f"Yozishga urinilgan jadval qatori: {app.attempted_row}")
        rows: list[list[Button]] = []
        if app.step == WAITING:
            needs = admin_needs(app, settings)
            rows = views.admin_need_buttons(app, needs) or [
                [Button("📤 Mijozga yuborish", views.acb(app, "push"))]
            ]
        elif app.step == FAILED:
            rows = [[Button("🔄 Qayta yozish", views.acb(app, "retry"))]]
        elif app.step == DUPLICATE:
            if app.duplicate_flight_id:
                old_date = (
                    format_date(date.fromisoformat(app.duplicate_flight_day))
                    if app.duplicate_flight_day else (app.duplicate_flight_route or "oldingi sana")
                )
                lines.append(f"Oldingi ro‘yxatga olingan sana: {old_date} ({app.duplicate_flight_route})")
                rows = [
                    [Button("✅ Ha, bu sanaga o‘tkazilsin", views.acb(app, "move"))],
                    [Button("🔒 Yo‘q, o‘z sanasida qolsin", views.acb(app, "keep_old"))],
                ]
            else:
                rows = [[Button("✅ Baribir yangi qator yozish", views.acb(app, "force"))]]
        if app.step != WRITING:
            rows.append([Button("❌ Rad etish", views.acb(app, "reject"))])
        await self._say(admin, "\n".join(lines), Inline(rows) if rows else None)

    async def list_applications(self, admin: User) -> None:
        apps = [
            app for app in self.ctx.store.open_applications()
            if app.flight_id or app.passport_no or app.phone
        ]
        if not apps:
            await self._say(admin, "Tugallanmagan ariza yo‘q.")
            return
        rows = []
        for app in apps[-40:]:
            name = " ".join(part for part in (app.first_name, app.last_name) if part) or "—"
            label = views.STEP_LABELS.get(app.step, "to‘ldirilmoqda")
            rows.append([Button(f"#{app.id} · {name} · {label}", views.acb(app, "view"))])
        await self._say(admin, f"Tugallanmagan arizalar: {len(apps)} ta", Inline(rows))

    async def check(self, admin: User) -> None:
        self.ctx.repo.forget_cache()
        problems = await self.ctx.run(self.ctx.repo.check_structure)
        if problems:
            await self._say(admin, "⚠️ Jadvalda muammolar:\n• " + "\n• ".join(problems))
            return
        today = self.ctx.today()
        flights = await self.ctx.run(self.ctx.repo.open_flights, today)
        lines = [f"✅ Jadval tuzilishi to‘g‘ri ({format_date(today)}).",
                 f"Ochiq reyslar: {len(flights)} ta."]
        lines += [f"• {views.flight_label(flight, today)}" for flight in flights]
        lines += [f"ℹ️ {note}" for note in await self.ctx.run(self.ctx.repo.notes, today)]
        await self._say(admin, "\n".join(lines))
