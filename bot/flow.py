"""Mijoz qo‘shish suhbati.

Suhbat holati `Application` ichida saqlanadi, shuning uchun bot qayta ishga
tushsa ham ariza yo‘qolmaydi. `advance` yetishmayotgan birinchi ma’lumotni
so‘raydi; tahrirlash ham shu funksiya orqali yakuniy xulosaga qaytadi.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import views
from .context import Context, User
from .formats import (
    InputError, format_date, format_date_uz, format_money, format_number, normalize_name,
    normalize_passport_no, normalize_phone, parse_birth_date, parse_money,
)
from .sheets import (
    CustomerRecord, DuplicateOtherFlight, DuplicateRecord, ExistingRegistration,
    FlightUnavailable, NoSeats, Settings, SheetsError,
)
from .storage import CANCELLED, DONE, PASSPORT_FIELDS, Application
from .ui import BTN_CANCEL, MAIN_MENU, PHONE_MENU, Button, Inline

log = logging.getLogger(__name__)

WAITING = "waiting_admin"
CONFIRM = "confirm"
FAILED = "failed"
DUPLICATE = "duplicate_review"
WRITING = "writing"
# Mijoz tasdiqlab bo‘lgan arizalar: ularni endi faqat administrator o‘zgartiradi.
SUBMITTED = (WRITING, FAILED, DUPLICATE)

STALE = "Bu tugma eskirgan."
PASSPORT_INPUTS = tuple(f"input:{name}" for name in PASSPORT_FIELDS)


def apply_commission_rule(app: Application, settings: Settings) -> None:
    """Faqat tasdiqlangan qoida bo‘yicha. «admin» qoidasida bot hisoblamaydi."""
    rule = settings.commission_rule
    if rule == "qatiy":
        app.commission_text = str(settings.commission_value)
    elif rule == "foiz":
        app.commission_text = None if app.price is None else str(
            (app.price * settings.commission_value / 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
        )
    elif rule == "bosh" or not app.commission_decided:
        app.commission_text = None


def admin_needs(app: Application, settings: Settings) -> list[str]:
    needs = []
    if app.price is None:
        needs.append("price")
    if app.source_type is None:
        needs.append("source_type")
    if app.source_name is None:
        needs.append("source_name")
    if settings.commission_rule == "admin" and not app.commission_decided:
        needs.append("commission")
    return needs


def overpay_key(app: Application) -> str | None:
    if app.remaining is None or app.remaining >= 0:
        return None
    return f"{app.price}|{app.paid}"


def touch(app: Application) -> None:
    """Ma’lumot o‘zgardi: eski tasdiqlash tugmalari va admin kartasi bekor bo‘ladi."""
    app.revision += 1
    app.admin_notified = None


class RegistrationFlow:
    def __init__(self, ctx: Context):
        self.ctx = ctx

    async def _say(self, app: Application, text: str, keyboard=None) -> None:
        await self.ctx.send(app.chat_id, text, keyboard)

    # --- boshlash va reys -------------------------------------------------------

    async def start(self, user: User) -> None:
        app = self.ctx.store.current(user.id)
        if app and app.step not in (WAITING, *SUBMITTED):
            if app.flight_id or app.passport_no or app.phone:
                await self.ctx.send(
                    user.chat_id,
                    "Sizda tugallanmagan ariza bor. Davom ettirasizmi?",
                    Inline([[views.resume_button(app),
                             Button("🆕 Yangi ariza", views.cb(app, "restart"))]]),
                )
                return
        await self.new_application(user)

    async def _open_flights(self):
        flights = await self.ctx.run(self.ctx.repo.open_flights, self.ctx.today())
        problems = await self.ctx.run(self.ctx.repo.header_problems)
        if problems:
            text = "⚠️ Jadvalda muammo, bu reys(lar) ko‘rsatilmayapti:\n• " + "\n• ".join(problems)
            await self.ctx.alert_admins(text, text)
        return flights

    async def new_application(self, user: User) -> None:
        flights = await self._open_flights()
        if not flights:
            await self.ctx.send(user.chat_id, "Hozircha ochiq reys yo‘q.", MAIN_MENU)
            await self.ctx.alert_admins(
                "no-flights",
                "ℹ️ Mijoz reys tanlamoqchi edi, lekin ochiq reys yo‘q. Kelgusi reys varag‘ining "
                "tepasida sana va yo‘nalishni to‘ldiring.",
            )
            return
        app = self.ctx.store.current(user.id)
        unused = app and app.step == "flight" and not (app.flight_id or app.passport_no or app.phone)
        if not unused:
            app = self.ctx.store.create(user.id, user.chat_id)
        await self.show_flights(app, flights)

    async def show_flights(self, app: Application, flights=None) -> None:
        today = self.ctx.today()
        if flights is None:
            flights = await self._open_flights()
        app.step = "flight"
        self.ctx.store.save(app)
        if not flights:
            await self._say(app, "Hozircha ochiq reys yo‘q. Arizangiz saqlandi.",
                            Inline([[views.resume_button(app), views.cancel_button(app)]]))
            return
        await self._say(app, "✈️ Kerakli reysni tanlang:", views.flights_keyboard(app, flights, today))

    async def choose_flight(self, app: Application, flight_id: str) -> str | None:
        today = self.ctx.today()
        flight = await self.ctx.run(self.ctx.repo.flight, flight_id)
        if flight is None or not flight.is_open(today):
            await self._say(app, "Bu reys endi mavjud emas.")
            await self.show_flights(app)
            return None
        if flight.full:
            await self._say(app, "Kechirasiz, bu reysda joy qolmagan. Boshqa reysni tanlang.")
            await self.show_flights(app)
            return "Bu reysda joy qolmagan."
        changed = app.flight_id != flight.id or app.flight_day != flight.date.isoformat()
        if changed:
            app.price_text = None
            app.overpay_ok = None
            app.allow_duplicate = False
            app.attempted_row = None
            app.reset_commission()
            touch(app)
        app.flight_id = flight.id
        app.flight_route = flight.route
        app.flight_day = flight.date.isoformat()
        app.departure_needed = flight.has_departure
        if not flight.has_departure:
            app.departure = None
        self.ctx.store.save(app)
        await self._say(
            app, f"✅ Tanlandi: ✈️ {flight.route} → {format_date_uz(flight.date, today)}", MAIN_MENU
        )
        await self.advance(app)
        return None

    # --- navbatdagi savol ----------------------------------------------------------

    async def advance(self, app: Application) -> None:
        if not app.flight_id:
            await self.show_flights(app)
        elif not app.passport_ok:
            missing = app.missing_passport_fields()
            if len(missing) == len(PASSPORT_FIELDS):
                await self.ask_photo(app)
            elif missing:
                await self.ask_input(app, missing[0])
            else:
                await self.show_passport_review(app)
        elif not app.phone:
            await self.ask_input(app, "phone")
        elif app.paid is None:
            await self.ask_input(app, "paid")
        elif overpay_key(app) not in (None, app.overpay_ok):
            await self.ask_overpay(app)
        elif not app.source_by_admin and app.source_type is None:
            await self.ask_source_type(app)
        elif not app.source_by_admin and app.source_name is None:
            await self.ask_source_name(app)
        elif app.departure_needed and not app.departure:
            await self.ask_departure(app)
        else:
            await self.finalize(app)

    async def resume(self, app: Application) -> None:
        if app.step == WRITING:
            await self._say(app, "⏳ Ma’lumotlar jadvalga yozilmoqda.")
        elif app.step == FAILED:
            await self._say(app, "Arizangiz saqlangan, lekin jadvalga hali yozilmagan.",
                            Inline([[Button("🔄 Qayta urinish", views.cb(app, "retry"))]]))
        elif app.step == DUPLICATE:
            await self._say(app, "Takroriy ariza administrator tomonidan ko‘rib chiqilmoqda.")
        elif app.step.startswith("input:"):
            name = app.step.split(":", 1)[1]
            value = app.passport_value(name) if name in PASSPORT_FIELDS else (
                app.phone if name == "phone" else app.paid_text
            )
            if value:
                await self.advance(app)
            else:
                await self.ask_input(app, name)
        else:
            await self.advance(app)

    # --- pasport ----------------------------------------------------------------

    async def ask_photo(self, app: Application) -> None:
        app.step = "passport_photo"
        self.ctx.store.save(app)
        rows = [[views.cancel_button(app)]]
        if app.ocr_failures >= 2:
            rows.insert(0, [Button("✍️ Qo‘lda kiritish", views.cb(app, "manual"))])
        await self._say(app, views.PASSPORT_PHOTO_TEXT, Inline(rows))

    async def photo(self, app: Application, download: Callable[[], Awaitable[bytes]]) -> None:
        if app.step not in ("passport_photo", "passport_review", *PASSPORT_INPUTS):
            await self._say(app, "Hozir rasm kerak emas. Avval joriy savolga javob bering.",
                            Inline([[views.resume_button(app)]]))
            return
        await self._say(app, "⏳ Pasport o‘qilmoqda, biroz kuting…")
        try:
            content = await download()
        except Exception as error:
            log.error("Rasm yuklab olinmadi: %s", type(error).__name__)
            await self._say(app, "Rasmni yuklab olib bo‘lmadi. Iltimos, qayta yuboring.")
            return
        try:
            async with self.ctx.ocr_slots:
                result = await self.ctx.run(self.ctx.reader.read, content, self.ctx.today())
        except Exception as error:
            log.error("OCR xatosi: %s", type(error).__name__)
            await self.ctx.alert_admins("ocr", f"🚨 Pasportni o‘qish xizmatida xato: {type(error).__name__}.")
            result = None
        finally:
            del content  # rasm saqlanmaydi

        app.clear_passport()
        app.allow_duplicate = False
        touch(app)
        if result is None or not result.data.verified:
            app.ocr_failures += 1
            problem = views.OCR_PROBLEMS.get(result.problem if result else None,
                                             views.OCR_PROBLEMS["no_mrz"])
            await self._say(app, f"⚠️ {problem}\nIltimos, rasmni qayta yuboring.")
            await self.ask_photo(app)
            return
        data = result.data
        app.first_name, app.last_name = data.first_name, data.last_name
        app.passport_no = data.passport_no
        app.birth_day = data.birth_date.isoformat()
        self.ctx.store.save(app)
        missing = app.missing_passport_fields()
        if missing:
            labels = ", ".join(views.FIELD_LABELS[name] for name in missing)
            await self._say(
                app,
                f"⚠️ Quyidagilar o‘qilmadi: {labels}. Ularni yozing yoki rasmni qayta yuboring.",
                Inline([[Button("📷 Qayta yuborish", views.cb(app, "retake"))]]),
            )
        await self.advance(app)

    async def show_passport_review(self, app: Application) -> None:
        app.step = "passport_review"
        self.ctx.store.save(app)
        await self._say(app, *views.passport_review(app))

    # --- savollar -------------------------------------------------------------------

    async def ask_input(self, app: Application, name: str) -> None:
        app.step = f"input:{name}"
        self.ctx.store.save(app)
        # Jadval ishlamayotganda ham valyutaga bog‘liq bo‘lmagan savollar beriladi.
        currency = (await self.ctx.settings()).currency if name == "paid" else ""
        keyboard = PHONE_MENU if name == "phone" else views.cancel_only(app)
        await self._say(app, views.input_prompt(app, name, currency), keyboard)

    async def text(self, app: Application, text: str) -> None:
        if text == BTN_CANCEL:
            await self.cancel(app)
            return
        if app.step.startswith("input:"):
            await self.set_value(app, app.step.split(":", 1)[1], text)
            return
        if app.step == "passport_photo":
            await self._say(app, "Pasportning rasmini yuboring.", views.cancel_only(app))
            return
        if app.step in (WAITING, *SUBMITTED):
            await self._say(app, "⏳ Arizangiz administratorda. Yangi ariza uchun menyudan foydalaning.",
                            MAIN_MENU)
            return
        await self._say(app, "Iltimos, tugmalardan birini tanlang.",
                        Inline([[views.resume_button(app), views.cancel_button(app)]]))

    async def set_value(self, app: Application, name: str, raw: str, *, from_contact: bool = False) -> None:
        currency = (await self.ctx.settings()).currency if name == "paid" else ""
        try:
            if name in ("first_name", "last_name"):
                setattr(app, name, normalize_name(raw))
            elif name == "birth_date":
                app.birth_day = parse_birth_date(raw, self.ctx.today()).isoformat()
            elif name == "passport_no":
                app.passport_no = normalize_passport_no(raw)
            elif name == "phone":
                app.phone = normalize_phone(raw, from_contact=from_contact)
            elif name == "paid":
                app.paid_text = str(parse_money(raw, currency))
                app.overpay_ok = None
            else:
                return
        except InputError as error:
            await self._say(app, f"⚠️ {error}", PHONE_MENU if name == "phone" else views.cancel_only(app))
            return
        if name in PASSPORT_FIELDS and name not in app.manual_fields:
            app.manual_fields.append(name)
        if name in ("passport_no", "phone"):
            app.allow_duplicate = False
        touch(app)
        self.ctx.store.save(app)
        if name == "phone":
            await self._say(app, "✅ Telefon raqami qabul qilindi.", MAIN_MENU)
        await self.advance(app)

    async def ask_overpay(self, app: Application) -> None:
        settings = await self.ctx.settings()
        app.step = "overpay"
        self.ctx.store.save(app)
        await self._say(app, views.overpay_text(app, settings.currency), Inline([
            [Button("✅ Ha, to‘g‘ri", views.cb(app, "overyes", app.revision))],
            [Button("✏️ Summani o‘zgartirish", views.cb(app, "field", "paid")),
             views.cancel_button(app)],
        ]))

    async def ask_source_type(self, app: Application) -> None:
        sources = await self.ctx.run(self.ctx.repo.sources)
        if not sources:
            app.source_by_admin = True
            self.ctx.store.save(app)
            await self.advance(app)
            return
        app.step = "source_type"
        app.options = list(sources)
        self.ctx.store.save(app)
        rows = [[Button(kind, views.cb(app, "stype", i))] for i, kind in enumerate(app.options)]
        await self._say(app, "🏷 Manba turini tanlang:", Inline(rows + [[views.cancel_button(app)]]))

    async def ask_source_name(self, app: Application) -> None:
        sources = await self.ctx.run(self.ctx.repo.sources)
        names = sources.get(app.source_type, [])
        if not names:
            app.source_by_admin = True
            self.ctx.store.save(app)
            await self.advance(app)
            return
        app.step = "source_name"
        app.options = names[:80]
        self.ctx.store.save(app)
        rows = [[Button(name, views.cb(app, "sname", i))] for i, name in enumerate(app.options)]
        rows.append([Button("➕ Ro‘yxatda yo‘q", views.cb(app, "sname_other"))])
        rows.append([Button("⬅️ Manba turini o‘zgartirish", views.cb(app, "stype_back")),
                     views.cancel_button(app)])
        await self._say(app, f"👤 Manba nomini tanlang ({app.source_type}):", Inline(rows))

    async def ask_departure(self, app: Application) -> None:
        options = await self.ctx.run(self.ctx.repo.options, app.flight_id)
        app.step = "departure"
        app.options = list(options.departures)
        self.ctx.store.save(app)
        rows = [[Button(city, views.cb(app, "dep", i))] for i, city in enumerate(app.options)]
        await self._say(app, "🏙 Chiqish shahrini tanlang:", Inline(rows + [[views.cancel_button(app)]]))

    # --- yakunlash ------------------------------------------------------------------

    async def finalize(self, app: Application) -> None:
        settings = await self.ctx.settings()
        apply_commission_rule(app, settings)
        needs = admin_needs(app, settings)
        if needs:
            await self.wait_for_admin(app, settings, needs)
        else:
            await self.show_summary(app, settings)

    async def wait_for_admin(self, app: Application, settings: Settings, needs: list[str]) -> None:
        app.step = WAITING
        signature = ",".join(needs)
        notify = app.admin_notified != signature
        app.admin_notified = signature
        self.ctx.store.save(app)
        reason = "To‘lashi kerak summani administrator belgilaydi. " if "price" in needs else ""
        await self._say(
            app,
            f"⏳ {reason}Arizani yakunlash uchun administrator ma’lumot kiritishi kerak. "
            "Tayyor bo‘lgach, tasdiqlash uchun xabar yuboramiz.",
            Inline([[Button("✏️ Tahrirlash", views.cb(app, "edit")), views.cancel_button(app)]]),
        )
        if notify:
            await self.ctx.notify_admins(*views.admin_card(app, settings, needs))

    def _shows_commission(self, app: Application, settings: Settings) -> bool:
        return settings.show_commission or app.user_id in self.ctx.admin_ids

    async def show_summary(self, app: Application, settings: Settings) -> None:
        touch(app)  # faqat eng oxirgi xulosadagi tugma ishlaydi
        app.step = CONFIRM
        self.ctx.store.save(app)
        await self._say(app, *views.summary(
            app, settings, with_commission=self._shows_commission(app, settings)
        ))

    async def confirm(self, app: Application) -> None:
        # Ko‘rsatilgan va yoziladigan ma’lumot bir xil bo‘lishi kerak.
        try:
            settings = await self.ctx.settings()
        except SheetsError:
            settings = None  # `submit` xatoni qayd etadi va arizani saqlaydi
        if settings is not None:
            shown = app.commission
            apply_commission_rule(app, settings)
            if app.commission != shown or admin_needs(app, settings):
                self.ctx.store.save(app)
                await self._say(app, "ℹ️ Sozlamalar o‘zgardi. Ma’lumotlarni qayta tekshiring.")
                await self.advance(app)
                return
        # Holat `submit` ichida o‘zgaradi: bu xabar yuborilmay qolsa, ariza qotib qolmaydi.
        await self._say(app, "⏳ Ma’lumotlar jadvalga yozilmoqda…")
        await self.submit(app)

    async def submit(self, app: Application) -> bool:
        """Tasdiqlangan arizani jadvalga yozadi. Muvaffaqiyat faqat tekshiruvdan keyin."""

        def remember(row: int) -> None:
            app.attempted_row = row
            self.ctx.store.save(app)

        app.step = WRITING
        self.ctx.store.save(app)
        try:
            record = CustomerRecord(
                first_name=app.first_name, last_name=app.last_name, birth_date=app.birth_date,
                passport_no=app.passport_no, phone=app.phone, price=app.price, paid=app.paid,
                commission=app.commission, source_type=app.source_type,
                source_name=app.source_name, flight_id=app.flight_id, flight_date=app.flight_date,
                departure=app.departure,
            )
            result = await self.ctx.run(
                self.ctx.repo.write_customer, record, self.ctx.today(),
                attempted_row=app.attempted_row, allow_duplicate=app.allow_duplicate,
                move_from_flight_id=app.move_from_flight_id, on_attempt=remember,
            )
        except DuplicateRecord as duplicate:
            await self._on_duplicate(app, duplicate.numbers)
            return False
        except DuplicateOtherFlight as duplicate:
            await self._on_duplicate_other(app, duplicate.existing)
            return False
        except FlightUnavailable as error:
            await self._on_flight_gone(app, isinstance(error, NoSeats))
            return False
        except Exception as error:
            await self._on_write_failure(app, error)
            return False
        await self._on_success(app, record, result)
        return True

    async def _on_duplicate(self, app: Application, numbers: list[str]) -> None:
        app.step = DUPLICATE
        self.ctx.store.save(app)
        found = ", ".join(numbers)
        await self.ctx.notify_admins(
            f"⚠️ Takroriy ariza #{app.id}: {app.first_name} {app.last_name} pasporti shu reysga "
            f"allaqachon yozilgan (№ {found}). Yangi qator kiritilmadi, mavjud yozuv o‘zgarmadi.",
            Inline([
                [Button("✅ Baribir yangi qator yozish", views.acb(app, "force"))],
                [Button("👁 Ko‘rish", views.acb(app, "view")),
                 Button("❌ Rad etish", views.acb(app, "reject"))],
            ]),
        )
        await self._say(
            app,
            f"⚠️ Bu pasport ushbu reysga allaqachon ro‘yxatdan o‘tgan (№ {found}). "
            "Yangi yozuv kiritilmadi. Ariza ko‘rib chiqish uchun administratorga yuborildi.",
            MAIN_MENU,
        )

    async def _on_duplicate_other(self, app: Application, existing: ExistingRegistration) -> None:
        app.step = DUPLICATE
        app.duplicate_flight_id = existing.flight_id
        app.duplicate_flight_day = existing.flight_date.isoformat() if existing.flight_date else None
        app.duplicate_flight_route = existing.flight_route or existing.flight_title
        self.ctx.store.save(app)
        old_date = format_date(existing.flight_date) if existing.flight_date else existing.flight_title
        new_date = format_date(app.flight_date) if app.flight_date else (app.flight_route or "")
        found = ", ".join(existing.numbers)
        await self.ctx.notify_admins(
            f"⚠️ Takroriy ariza #{app.id}: {app.first_name} {app.last_name} ({app.passport_no})\n"
            f"Bu mijoz {old_date} sanasiga ({app.duplicate_flight_route}, № {found}) ro‘yxatga olingan.\n"
            f"O‘sha sanada qolsinmi yoki {new_date} sanasiga o‘tkazilsinmi?",
            Inline([
                [Button("✅ Ha, bu sanaga o‘tkazilsin", views.acb(app, "move"))],
                [Button("🔒 Yo‘q, o‘z sanasida qolsin", views.acb(app, "keep_old"))],
                [Button("👁 Ko‘rish", views.acb(app, "view"))],
            ]),
        )
        await self._say(
            app,
            f"⚠️ Bu mijoz {old_date} sanasiga ({app.duplicate_flight_route}, № {found}) "
            "allaqachon ro‘yxatga olingan. Yangi yozuv kiritilmadi.\n"
            f"O‘sha sanada qolishi yoki {new_date} sanasiga o‘tkazilishi uchun "
            "ariza administratorga yuborildi.",
            MAIN_MENU,
        )

    async def _on_flight_gone(self, app: Application, full: bool) -> None:
        reason = "Tanlangan reysda joy qolmadi" if full else "Tanlangan reys endi mavjud emas"
        route = f"{app.flight_route} → {format_date(app.flight_date)}"
        app.flight_id = app.flight_route = app.flight_day = app.price_text = None
        app.overpay_ok = None
        app.attempted_row = None
        app.clear_duplicate()
        app.reset_commission()
        touch(app)
        app.step = "flight"
        self.ctx.store.save(app)
        await self.ctx.notify_admins(f"ℹ️ Ariza #{app.id} yozilmadi: {reason.lower()} ({route}).")
        await self._say(app, f"⚠️ {reason}. Yozuv kiritilmadi. Ma’lumotlaringiz saqlandi.")
        try:
            await self.show_flights(app)
        except SheetsError:
            await self._say(app, "Reyslar ro‘yxatini keyinroq ko‘ring.",
                            Inline([[views.resume_button(app)]]))

    async def _on_write_failure(self, app: Application, error: Exception) -> None:
        app.step = FAILED
        self.ctx.store.save(app)
        reason = str(error) if isinstance(error, SheetsError) else f"kutilmagan xato ({type(error).__name__})"
        log.error("Ariza #%s yozilmadi: %s", app.id, type(error).__name__)
        await self.ctx.notify_admins(
            f"🚨 Ariza #{app.id} jadvalga yozilmadi.\nSabab: {reason}\n"
            "Ariza saqlandi. Muammoni bartaraf etib, «Qayta yozish»ni bosing.",
            Inline([
                [Button("🔄 Qayta yozish", views.acb(app, "retry"))],
                [Button("👁 Ko‘rish", views.acb(app, "view")),
                 Button("❌ Rad etish", views.acb(app, "reject"))],
            ]),
        )
        await self._say(
            app,
            "⚠️ Ma’lumotlarni jadvalga yozishda muammo yuz berdi. Ro‘yxatga olish hali "
            "yakunlanmadi. Arizangiz saqlandi va administratorga xabar yuborildi.",
            Inline([[Button("🔄 Qayta urinish", views.cb(app, "retry"))]]),
        )

    async def _on_success(self, app: Application, record: CustomerRecord, result) -> None:
        try:
            currency = (await self.ctx.settings()).currency
        except SheetsError:
            currency = ""
        lines = [
            "✅ Ma’lumotlaringiz ro‘yxatga olindi.",
            f"Reys sanasi: {format_date_uz(record.flight_date, self.ctx.today())}.",
            f"To‘lashingiz kerak: {format_money(record.price, currency).strip()}",
            f"Qoldiq: {format_money(record.remaining, currency).strip()}",
        ]
        if result.phone_duplicates:
            lines.append(
                "ℹ️ Shu telefon raqami bilan ushbu reysga boshqa yozuv ham bor "
                f"(№ {', '.join(result.phone_duplicates)})."
            )
        admin = [
            f"✅ Yangi mijoz yozildi: № {result.number} (ariza #{app.id})",
            f"{record.first_name} {record.last_name}",
            f"Reys: {app.flight_route} → {format_date(record.flight_date)} ({result.row}-qator)",
            f"To‘lashi kerak: {format_money(record.price, currency)}",
            f"Qilgan to‘lovi: {format_money(record.paid, currency)}",
            f"Qoldiq: {format_money(record.remaining, currency)}",
            "Komissiya ($): " + ("—" if record.commission is None else format_number(record.commission)),
            f"Manba: {record.source_type} — {record.source_name}",
            "💵 To‘lov miqdorini tekshiring: uni arizani to‘ldirgan shaxs kiritgan.",
        ]
        if app.manual_fields:
            labels = ", ".join(views.FIELD_LABELS[name] for name in app.manual_fields)
            admin.append(f"✍️ Qo‘lda yozilgan: {labels}. Pasport bilan solishtiring.")
        if record.remaining < 0:
            admin.append(f"⚠️ Ortiqcha to‘lov: {format_money(-record.remaining, currency)}")
        if result.phone_duplicates:
            admin.append(f"⚠️ Shu telefon va reys bo‘yicha boshqa yozuv: № {', '.join(result.phone_duplicates)}")
        if app.allow_duplicate:
            admin.append("⚠️ Takroriy ariza administrator ruxsati bilan yangi qatorga yozildi.")
        if app.move_from_flight_id:
            old_date = (
                format_date(date.fromisoformat(app.duplicate_flight_day))
                if app.duplicate_flight_day else (app.duplicate_flight_route or "oldingi sana")
            )
            lines.append(f"🔄 Mijoz {old_date} sanasidan olib ushbu sanaga o‘tkazildi.")
            admin.append(f"🔄 Mijoz {old_date} sanasidan olib yangi sanaga o‘tkazildi.")
        app.sheet_number = result.number
        self.ctx.store.finish(app, DONE)
        # Avval administrator: mijozga xabar yetmasa ham yozuv haqida bilsin.
        await self.ctx.notify_admins("\n".join(admin))
        await self._say(app, "\n".join(lines), MAIN_MENU)

    # --- bekor qilish va tugmalar ------------------------------------------------

    async def cancel(self, app: Application) -> None:
        if app.step in SUBMITTED:
            await self._say(app, "Tasdiqlangan arizani faqat administrator bekor qila oladi.", MAIN_MENU)
            return
        tell_admins = app.step == WAITING or app.admin_notified is not None
        self.ctx.store.finish(app, CANCELLED)
        await self._say(app, "❌ Ariza bekor qilindi. Jadvalga hech narsa yozilmadi.", MAIN_MENU)
        if tell_admins:
            await self.ctx.notify_admins(f"ℹ️ Ariza #{app.id} mijoz tomonidan bekor qilindi.")

    async def callback(self, app: Application, action: str, arg: str) -> str | None:
        """Tugma bosilishi. Qaytgan matn tugma ustida qisqa xabar bo‘lib chiqadi."""
        step = app.step
        if action == "retry":
            if step != FAILED:
                return STALE
            await self.submit(app)
        elif action == "resume":
            await self.resume(app)
        elif step in SUBMITTED:
            return STALE
        elif action == "cancel":
            await self.cancel(app)
        elif action == "flight" and step == "flight":
            return await self.choose_flight(app, arg)
        elif action == "pok" and step == "passport_review" and arg == str(app.revision):
            if app.missing_passport_fields():
                return STALE
            app.passport_ok = True
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "pedit" and step == "passport_review":
            await self._say(app, "Qaysi ma’lumotni tuzatasiz?", views.passport_edit_keyboard(app))
        elif action == "retake" and step in ("passport_review", "passport_photo", "edit_menu", *PASSPORT_INPUTS):
            app.clear_passport()
            app.clear_duplicate()
            touch(app)
            await self.ask_photo(app)
        elif action == "manual" and step == "passport_photo" and app.ocr_failures >= 2:
            await self.ask_input(app, "first_name")
        elif action == "field":
            return await self._edit_field(app, arg)
        elif action == "overyes" and step == "overpay" and arg == str(app.revision):
            app.overpay_ok = overpay_key(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "stype" and step == "source_type":
            kind = self._option(app, arg)
            if kind is None:
                return STALE
            if kind not in await self.ctx.run(self.ctx.repo.sources):
                await self.ask_source_type(app)
                return "Ro‘yxat yangilandi."
            app.reset_source()
            app.source_type = kind
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "sname" and step == "source_name":
            name = self._option(app, arg)
            if name is None:
                return STALE
            sources = await self.ctx.run(self.ctx.repo.sources)
            if name not in sources.get(app.source_type, []):
                await self.ask_source_name(app)
                return "Ro‘yxat yangilandi."
            app.source_name = name
            app.reset_commission()
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "dep" and step == "departure":
            city = self._option(app, arg)
            if city is None:
                return STALE
            app.departure = city
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "sname_other" and step == "source_name":
            app.source_by_admin = True
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif action == "stype_back" and step == "source_name":
            app.reset_source()
            touch(app)
            await self.ask_source_type(app)
        elif action == "ok" and step == CONFIRM and arg == str(app.revision):
            await self.confirm(app)
        elif action == "edit" and step in (CONFIRM, WAITING):
            app.step = "edit_menu"
            app.revision += 1
            self.ctx.store.save(app)
            await self._say(app, "✏️ Nimani o‘zgartirasiz?", views.edit_menu(app))
        else:
            return STALE
        return None

    @staticmethod
    def _option(app: Application, arg: str) -> str | None:
        if arg.isdigit() and int(arg) < len(app.options):
            return app.options[int(arg)]
        return None

    async def _edit_field(self, app: Application, name: str) -> str | None:
        step = app.step
        if name in PASSPORT_FIELDS:
            if step not in ("passport_review", "edit_menu", *PASSPORT_INPUTS):
                return STALE
            await self.ask_input(app, name)
            return None
        if step not in ("edit_menu", "overpay") or (step == "overpay" and name != "paid"):
            return STALE
        if name == "flight":
            await self.show_flights(app)
        elif name in ("phone", "paid"):
            await self.ask_input(app, name)
        elif name == "departure" and app.departure_needed:
            app.departure = None
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        elif name in ("source_type", "source_name"):
            if name == "source_type":
                app.reset_source()
            else:
                app.source_name = None
                app.source_by_admin = False
                app.reset_commission()
            touch(app)
            self.ctx.store.save(app)
            await self.advance(app)
        else:
            return STALE
        return None
