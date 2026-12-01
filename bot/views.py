"""Foydalanuvchi va administrator ko‘radigan matnlar hamda tugmalar."""
from __future__ import annotations

from datetime import date

from .formats import format_date, format_date_uz, format_money, format_number
from .sheets import Flight, Settings
from .storage import PASSPORT_FIELDS, Application
from .ui import BTN_CANCEL, Button, Inline

FIELD_LABELS = {
    "flight": "Reys",
    "first_name": "Ism",
    "last_name": "Familiya",
    "birth_date": "Tug‘ilgan sana",
    "passport_no": "Pasport seriya raqami",
    "phone": "Telefon raqami",
    "paid": "Qilgan to‘lovi",
    "source_type": "Manba turi",
    "source_name": "Manba nomi (agent / target)",
    "departure": "Chiqish shahri",
}

NEED_LABELS = {
    "price": "reys narxi",
    "source_type": "manba turi",
    "source_name": "manba nomi",
    "commission": "komissiya",
}

STEP_LABELS = {
    "waiting_admin": "administratorni kutmoqda",
    "failed": "jadvalga yozilmagan",
    "duplicate_review": "takroriy ariza",
    "writing": "yozilmoqda",
    "confirm": "mijoz tasdig‘ini kutmoqda",
}

PASSPORT_PHOTO_TEXT = (
    "📷 Pasport rasmini yuboring. Ma’lumotlari aniq ko‘rinishi uchun pasportning kerakli "
    "tomonini to‘liq va tiniq suratga oling.\n\n"
    "Rasmli sahifa pastidagi «<<<» belgili ikki qator ham to‘liq ko‘rinsin. "
    "Tiniqroq o‘qilishi uchun rasmni fayl sifatida ham yuborishingiz mumkin."
)

OCR_PROBLEMS = {
    "bad_file": "Bu faylni rasm sifatida ochib bo‘lmadi.",
    "too_small": "Rasm juda kichik.",
    "dark": "Rasm juda qorong‘i. Yorug‘roq joyda suratga oling.",
    "blurry": "Rasm xira. Kamerani qimirlatmay, tiniq suratga oling.",
    "no_mrz": (
        "Pasport ma’lumotlarini o‘qib bo‘lmadi. Rasmli sahifa to‘liq, tekis va yaltirashsiz "
        "tushsin, pastki ikki qator kesilmasin."
    ),
}


def cb(app: Application, action: str, arg: object = None) -> str:
    return f"c:{app.id}:{action}" + ("" if arg is None else f":{arg}")


def acb(app: Application, action: str, arg: object = None) -> str:
    return f"a:{app.id}:{action}" + ("" if arg is None else f":{arg}")


def cancel_button(app: Application) -> Button:
    return Button(BTN_CANCEL, cb(app, "cancel"))


def cancel_only(app: Application) -> Inline:
    return Inline([[cancel_button(app)]])


def resume_button(app: Application) -> Button:
    return Button("▶️ Davom ettirish", cb(app, "resume"))


def flight_label(flight: Flight, today: date) -> str:
    # Jadvalda joylar soni yuritilmaydi, shuning uchun son ko‘rsatilmaydi.
    text = f"✈️ {flight.route} → {format_date_uz(flight.date, today)}"
    if flight.airline:
        text += f" · {flight.airline}"
    return text + (" (joy qolmagan)" if flight.full else "")


def flights_keyboard(app: Application, flights: list[Flight], today: date) -> Inline:
    rows = [[Button(flight_label(f, today), cb(app, "flight", f.id))] for f in flights[:90]]
    return Inline(rows + [[cancel_button(app)]])


def passport_lines(app: Application, missing: str = "—") -> list[str]:
    born = format_date(app.birth_date) if app.birth_date else missing
    return [
        f"Ism: {app.first_name or missing}",
        f"Familiya: {app.last_name or missing}",
        f"Tug‘ilgan sana: {born}",
        f"Pasport seriya raqami: {app.passport_no or missing}",
    ]


def passport_review(app: Application) -> tuple[str, Inline]:
    text = "\n".join(
        ["🛂 Pasport ma’lumotlari:", "", *passport_lines(app), "",
         "Pasportingiz bilan solishtiring. Pastki qatorda apostrof (') yozilmaydi, "
         "kerak bo‘lsa ism yoki familiyani tahrirlang."]
    )
    keyboard = Inline([
        [Button("✅ To‘g‘ri", cb(app, "pok", app.revision)),
         Button("✏️ Tahrirlash", cb(app, "pedit"))],
        [Button("📷 Qayta yuborish", cb(app, "retake")), cancel_button(app)],
    ])
    return text, keyboard


def passport_edit_keyboard(app: Application) -> Inline:
    rows = [[Button(FIELD_LABELS[name], cb(app, "field", name))] for name in PASSPORT_FIELDS]
    return Inline(rows + [[Button("⬅️ Orqaga", cb(app, "resume"))]])


def edit_menu(app: Application) -> Inline:
    def item(name: str) -> Button:
        return Button(FIELD_LABELS[name], cb(app, "field", name))

    rows = [
        [item("flight")],
        [item("first_name"), item("last_name")],
        [item("birth_date"), item("passport_no")],
        [Button("📷 Pasportni qayta yuborish", cb(app, "retake"))],
        [item("phone"), item("paid")],
        [item("source_type"), item("source_name")],
    ]
    if app.departure_needed:
        rows.append([item("departure")])
    return Inline(rows + [[Button("⬅️ Orqaga", cb(app, "resume"))]])


def input_prompt(app: Application, name: str, currency: str) -> str:
    if name == "first_name":
        return "Faqat ismingizni pasportdagidek yozing, otangizning ismisiz. Masalan: ALISHER"
    if name == "last_name":
        return "Familiyangizni pasportdagidek yozing. Masalan: KARIMOV"
    if name == "birth_date":
        return "Tug‘ilgan sanani kun.oy.yil ko‘rinishida yozing. Masalan: 12.08.1990"
    if name == "passport_no":
        return "Pasport seriya raqamini yozing. Masalan: AA1234567"
    if name == "phone":
        return (
            "📞 Telefon raqamingizni yuboring yoki “Telefon raqamimni ulashish” tugmasini bosing.\n"
            "Masalan: +998901234567"
        )
    price = f"Reys narxi: {format_money(app.price, currency)}\n" if app.price is not None else ""
    return (
        f"💵 {price}Qilgan to‘lovingiz qancha? Summani {currency} valyutasida faqat raqam bilan yozing.\n"
        "Masalan: 500 yoki 1 200.50. To‘lov qilinmagan bo‘lsa, 0 yozing."
    )


def overpay_text(app: Application, currency: str) -> str:
    return (
        "⚠️ Ortiqcha to‘lov bor.\n"
        f"To‘lashi kerak summa: {format_money(app.price, currency)}\n"
        f"Qilgan to‘lovi: {format_money(app.paid, currency)}\n"
        f"Ortiqcha: {format_money(-app.remaining, currency)}\n\n"
        "Summa to‘g‘rimi?"
    )


def _money_or_dash(amount, currency: str) -> str:
    return "—" if amount is None else format_money(amount, currency)


def record_lines(app: Application, settings: Settings, *, with_commission: bool) -> list[str]:
    flight_date = (
        f"{format_date_uz(app.flight_date)} ({format_date(app.flight_date)})"
        if app.flight_date else "—"
    )
    lines = [
        *passport_lines(app),
        f"Telefon raqami: {app.phone or '—'}",
        f"To‘lashi kerak summa: {_money_or_dash(app.price, settings.currency)}",
        f"Qilgan to‘lovi: {_money_or_dash(app.paid, settings.currency)}",
        f"Qancha qoldi: {_money_or_dash(app.remaining, settings.currency)}",
    ]
    if with_commission:
        commission = "—" if app.commission is None else f"{format_number(app.commission)} $"
        lines.append(f"Komissiya ($): {commission}")
    lines += [
        f"Manba turi: {app.source_type or '—'}",
        f"Manba nomi: {app.source_name or '—'}",
        f"Reys sanasi: {flight_date}",
        f"Yo‘nalish: {app.flight_route or '—'}",
    ]
    if app.departure_needed:
        lines.append(f"Chiqish shahri: {app.departure or '—'}")
    return lines


def summary(app: Application, settings: Settings, *, with_commission: bool) -> tuple[str, Inline]:
    lines = ["📋 Ma’lumotlarni tekshiring:", "", "№: jadvalga yozilganda beriladi",
             *record_lines(app, settings, with_commission=with_commission)]
    if app.remaining is not None and app.remaining < 0:
        lines += ["", f"⚠️ Ortiqcha to‘lov: {format_money(-app.remaining, settings.currency)}"]
    lines += ["", "«Tasdiqlash» bosilmaguncha ma’lumotlar jadvalga yozilmaydi."]
    keyboard = Inline([
        [Button("✅ Tasdiqlash", cb(app, "ok", app.revision))],
        [Button("✏️ Tahrirlash", cb(app, "edit")), cancel_button(app)],
    ])
    return "\n".join(lines), keyboard


# --- administrator ------------------------------------------------------------

def admin_need_buttons(app: Application, needs: list[str]) -> list[list[Button]]:
    rows = []
    if "price" in needs:
        rows.append([Button("💵 Narxni kiritish", acb(app, "price"))])
    if "source_type" in needs:
        rows.append([Button("🏷 Manba turini belgilash", acb(app, "stype"))])
    elif "source_name" in needs:
        rows.append([Button("👤 Manba nomini belgilash", acb(app, "sname"))])
    if "commission" in needs:
        rows.append([Button("💰 Komissiyani kiritish", acb(app, "comm")),
                     Button("⏭ Bo‘sh qoldirish", acb(app, "comm_skip"))])
    return rows


def admin_card(app: Application, settings: Settings, needs: list[str]) -> tuple[str, Inline]:
    wanted = ", ".join(NEED_LABELS[name] for name in needs)
    lines = [f"🔔 Ariza #{app.id} bo‘yicha qaroringiz kerak: {wanted}.", "",
             *record_lines(app, settings, with_commission=True)]
    if app.remaining is not None and app.remaining < 0:
        lines.append(f"⚠️ Ortiqcha to‘lov: {format_money(-app.remaining, settings.currency)}")
    rows = admin_need_buttons(app, needs)
    rows.append([Button("❌ Rad etish", acb(app, "reject"))])
    return "\n".join(lines), Inline(rows)
