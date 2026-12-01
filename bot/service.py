"""Telegram’dan kelgan hodisalarni tegishli oqimga yo‘naltiradi.

Bu yerda ruxsatlar tekshiriladi va barcha xatolar ushlanadi.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from . import reports, views
from .admin import AdminFlow
from .context import Context, User
from .flow import STALE, SUBMITTED, WAITING, WRITING, FAILED, RegistrationFlow
from .sheets import SheetsError
from .storage import CANCELLED
from .ui import (
    BTN_ADD, BTN_COMMISSIONS, BTN_FLIGHTS, BTN_STATS, MAIN_MENU, MENU_BUTTONS, Button, Inline,
)

log = logging.getLogger(__name__)

RESTRICTED = "🔒 Bu bo‘lim faqat ruxsat etilgan foydalanuvchilar uchun."
ADMIN_ONLY = "🔒 Bu buyruq faqat administrator uchun."
WELCOME = (
    "Assalomu alaykum! Bu bot orqali reysga ro‘yxatdan o‘tishingiz mumkin.\n"
    "Boshlash uchun «➕ Mijoz qo‘shish» yoki «🗂 Reyslar» tugmasini bosing."
)


@dataclass(frozen=True)
class Permissions:
    stats: bool = False
    commission: bool = False


class BotService:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.flow = RegistrationFlow(ctx)
        self.admin = AdminFlow(ctx, self.flow)

    def is_admin(self, user: User) -> bool:
        return user.id in self.ctx.admin_ids

    # --- umumiy -----------------------------------------------------------------

    async def _guard(self, user: User, action: Callable[[], Awaitable]):
        try:
            return await action()
        except SheetsError as error:
            log.error("Jadval xatosi: %s", type(error).__name__)
            await self.ctx.alert_admins(f"sheets:{error}", f"🚨 Google Sheets xatosi: {error}")
            app = self.ctx.store.current(user.id)
            text = "⚠️ Jadval bilan bog‘lanishda muammo yuz berdi. Birozdan keyin qayta urinib ko‘ring."
            keyboard = MAIN_MENU
            if app:
                text += " Arizangiz saqlandi."
                keyboard = Inline([[views.resume_button(app)]])
            await self.ctx.send(user.chat_id, text, keyboard)
        except Exception as error:
            log.exception("Kutilmagan xato")
            await self.ctx.alert_admins(
                f"bug:{type(error).__name__}", f"🚨 Botda kutilmagan xato: {type(error).__name__}."
            )
            await self.ctx.send(
                user.chat_id, "⚠️ Kutilmagan xatolik yuz berdi. Birozdan keyin qayta urinib ko‘ring.",
                MAIN_MENU,
            )
        return None

    async def _permissions(self, user: User) -> Permissions | None:
        """Botga kirishga ruxsat bo‘lmasa None."""
        if self.is_admin(user):
            return Permissions(True, True)
        settings = await self.ctx.settings()
        entry = (await self.ctx.run(self.ctx.repo.users)).get(user.id)
        if entry is None:
            return Permissions() if settings.access_mode == "ochiq" else None
        return Permissions(entry.stats, entry.commission) if entry.allowed else None

    async def _enter(self, user: User) -> Permissions | None:
        if not self.ctx.admin_ids:
            await self.ctx.send(
                user.chat_id,
                f"Bot hali sozlanmagan. Telegram ID raqamingiz: {user.id}\n"
                "Administrator bo‘lsangiz, uni .env faylidagi ADMIN_IDS ga yozing.",
            )
            return None
        permissions = await self._permissions(user)
        if permissions is None:
            await self.ctx.send(
                user.chat_id,
                f"🔒 Botdan foydalanishga ruxsat yo‘q. Administratorga shu ID raqamni yuboring: {user.id}",
            )
        return permissions

    # --- hodisalar --------------------------------------------------------------

    async def command(self, user: User, name: str) -> None:
        async def run() -> None:
            if name == "id":
                await self.ctx.send(user.chat_id, f"Telegram ID raqamingiz: {user.id}")
                return
            if await self._enter(user) is None:
                return
            if name in ("start", "help", "yordam"):
                self.ctx.store.clear_admin_input(user.id)
                extra = ""
                if self.is_admin(user):
                    extra = "\n\nAdministrator buyruqlari: /arizalar, /tekshir, /bekor"
                await self.ctx.send(user.chat_id, WELCOME + extra, MAIN_MENU)
            elif name == "bekor":
                if self.is_admin(user) and self.ctx.store.admin_input(user.id):
                    self.ctx.store.clear_admin_input(user.id)
                    await self.ctx.send(user.chat_id, "Kiritish bekor qilindi.", MAIN_MENU)
                    return
                async with self.ctx.locks[user.id]:
                    app = self.ctx.store.current(user.id)
                    if app:
                        await self.flow.cancel(app)
                    else:
                        await self.ctx.send(user.chat_id, "Bekor qiladigan ariza yo‘q.", MAIN_MENU)
            elif name in ("arizalar", "tekshir"):
                if not self.is_admin(user):
                    await self.ctx.send(user.chat_id, ADMIN_ONLY, MAIN_MENU)
                elif name == "arizalar":
                    await self.admin.list_applications(user)
                else:
                    await self.admin.check(user)
            else:
                await self.ctx.send(user.chat_id, "Bunday buyruq yo‘q. Menyudan tanlang.", MAIN_MENU)

        await self._guard(user, run)

    async def text(self, user: User, text: str) -> None:
        async def run() -> None:
            permissions = await self._enter(user)
            if permissions is None:
                return
            if text in MENU_BUTTONS:
                self.ctx.store.clear_admin_input(user.id)
                await self._menu(user, text, permissions)
                return
            if self.is_admin(user) and self.ctx.store.admin_input(user.id):
                await self.admin.input(user, text)
                return
            async with self.ctx.locks[user.id]:
                app = self.ctx.store.current(user.id)
                if app:
                    await self.flow.text(app, text)
                else:
                    await self.ctx.send(user.chat_id, "Menyudagi tugmalardan birini tanlang.", MAIN_MENU)

        await self._guard(user, run)

    async def _menu(self, user: User, button: str, permissions: Permissions) -> None:
        if button in (BTN_ADD, BTN_FLIGHTS):
            async with self.ctx.locks[user.id]:
                await self.flow.start(user)
            return
        allowed = permissions.stats if button == BTN_STATS else permissions.commission
        if not allowed:
            await self.ctx.send(user.chat_id, RESTRICTED, MAIN_MENU)
            return
        table = await self.ctx.run(self.ctx.repo.customers)
        flights = await self.ctx.run(self.ctx.repo.flights)
        if button == BTN_STATS:
            currency = (await self.ctx.settings()).currency
            report = reports.statistics_text(table, flights, currency)
        else:
            assert button == BTN_COMMISSIONS
            report = reports.commissions_text(table, flights)
        await self.ctx.send(user.chat_id, report, MAIN_MENU)

    async def contact(self, user: User, phone: str) -> None:
        async def run() -> None:
            if await self._enter(user) is None:
                return
            async with self.ctx.locks[user.id]:
                app = self.ctx.store.current(user.id)
                if app and app.step == "input:phone":
                    await self.flow.set_value(app, "phone", phone, from_contact=True)
                else:
                    await self.ctx.send(user.chat_id, "Hozir telefon raqami so‘ralmayapti.", MAIN_MENU)

        await self._guard(user, run)

    async def photo(self, user: User, download: Callable[[], Awaitable[bytes]]) -> None:
        async def run() -> None:
            if await self._enter(user) is None:
                return
            async with self.ctx.locks[user.id]:
                app = self.ctx.store.current(user.id)
                if app:
                    await self.flow.photo(app, download)
                else:
                    await self.ctx.send(user.chat_id, "Avval «➕ Mijoz qo‘shish» tugmasini bosing.",
                                        MAIN_MENU)

        await self._guard(user, run)

    async def unsupported(self, user: User) -> None:
        async def run() -> None:
            if await self._enter(user) is None:
                return
            async with self.ctx.locks[user.id]:
                app = self.ctx.store.current(user.id)
                keyboard = Inline([[views.resume_button(app)]]) if app else MAIN_MENU
                await self.ctx.send(
                    user.chat_id,
                    "Bu turdagi xabar qabul qilinmaydi. Matn yoki pasport rasmini yuboring.", keyboard,
                )

        await self._guard(user, run)

    async def callback(self, user: User, data: str) -> str | None:
        parts = data.split(":", 3)
        if len(parts) < 3 or parts[0] not in ("a", "c") or not parts[1].isdigit():
            return STALE
        kind, app_id, action = parts[0], int(parts[1]), parts[2]
        arg = parts[3] if len(parts) > 3 else ""

        async def run() -> str | None:
            if kind == "a":
                if not self.is_admin(user):
                    return "Ruxsat yo‘q."
                return await self.admin.callback(user, app_id, action, arg)
            if await self._enter(user) is None:
                return None
            async with self.ctx.locks[user.id]:
                app = self.ctx.store.get(app_id)
                if app is None or app.user_id != user.id:
                    return STALE
                if app.closed:
                    return "Bu ariza yakunlangan."
                if action == "restart":
                    if app.step not in (WAITING, *SUBMITTED):
                        self.ctx.store.finish(app, CANCELLED)
                    await self.flow.new_application(user)
                    return None
                previous = self.ctx.store.current(user.id)
                self.ctx.store.set_current(user.id, app.id)
                answer = await self.flow.callback(app, action, arg)
                if previous and previous.id != app.id:
                    # Eski tugma yoki yakunlangan boshqa ariza to‘ldirilayotganini
                    # joriy holatdan chiqarib yubormasin.
                    if answer == STALE or self.ctx.store.get(app.id).closed:
                        self.ctx.store.set_current(user.id, previous.id)
                return answer

        return await self._guard(user, run)

    # --- ishga tushish va tozalash ------------------------------------------------

    async def recover(self) -> None:
        """Yozish paytida to‘xtab qolgan arizalarni administratorga qaytaradi."""
        for app in self.ctx.store.open_applications():
            if app.step != WRITING:
                continue
            app.step = FAILED
            self.ctx.store.save(app)
            await self.ctx.notify_admins(
                f"🚨 Bot qayta ishga tushdi: ariza #{app.id} yozilishi tugallanmagan. "
                "«Qayta yozish» takroriy qator yaratmaydi.",
                Inline([[Button("🔄 Qayta yozish", views.acb(app, "retry")),
                         Button("👁 Ko‘rish", views.acb(app, "view"))]]),
            )

    def purge(self, days: int) -> int:
        return self.ctx.store.purge_stale(days, keep_steps=(WAITING, *SUBMITTED))
