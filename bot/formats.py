"""Sana, pul, telefon, ism va pasport raqamini tekshirish hamda formatlash.

Foydalanuvchi noto‘g‘ri qiymat kiritsa, `InputError` ko‘tariladi. Uning matni
to‘g‘ridan-to‘g‘ri foydalanuvchiga ko‘rsatiladi, shuning uchun unda har doim
to‘g‘ri format namunasi bo‘ladi.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

# O‘zbekistonda yozgi vaqt yo‘q, shuning uchun qat’iy siljish yetarli.
TASHKENT = timezone(timedelta(hours=5))

MONTHS = (
    "yanvar", "fevral", "mart", "aprel", "may", "iyun",
    "iyul", "avgust", "sentabr", "oktabr", "noyabr", "dekabr",
)

MAX_MONEY = Decimal("1000000000000")

_APOSTROPHES = "‘’ʻʼ`´′"
_APOSTROPHE_TABLE = str.maketrans({c: "'" for c in _APOSTROPHES})
_CYRILLIC_LOOKALIKES = str.maketrans("АВЕКМНОРСТУХ", "ABEKMHOPCTYX")

_CURRENCY_ALIASES = {
    "usd": ("usd", "$", "dollar", "doll"),
    "uzs": ("uzs", "so'm", "som", "sum", "сум", "сўм"),
    "so'm": ("uzs", "so'm", "som", "sum", "сум", "сўм"),
}


class InputError(ValueError):
    """Foydalanuvchi kiritgan qiymat noto‘g‘ri."""


def today_tashkent() -> date:
    return datetime.now(TASHKENT).date()


def plain_apostrophes(text: str) -> str:
    return text.translate(_APOSTROPHE_TABLE)


# --- pul ---------------------------------------------------------------------

_PLAIN_NUMBER = re.compile(r"\d+(?:[.,]\d{1,2})?")
_GROUPED_NUMBER = re.compile(r"\d{1,3}(?P<sep>[ .,])\d{3}(?:(?P=sep)\d{3})*(?:(?!(?P=sep))[.,]\d{1,2})?")


def parse_money(text: str, currency: str) -> Decimal:
    """«1200», «1 200», «1,200», «1200.50» ko‘rinishidagi summani o‘qiydi.

    Faqat sozlangan valyuta belgisi qabul qilinadi: boshqa valyutada yozilgan
    summani jim turib shu valyuta deb olish mumkin emas.
    """
    example = f"Summani {currency} valyutasida faqat raqam bilan yozing. Masalan: 500 yoki 1 200.50"
    value = plain_apostrophes(text or "").replace(" ", " ").replace(" ", " ").strip().lower()
    code = plain_apostrophes(currency).strip().lower()
    aliases = _CURRENCY_ALIASES.get(code, (code,))
    if code == "$":
        aliases = _CURRENCY_ALIASES["usd"]
    for alias in sorted(aliases, key=len, reverse=True):
        if not alias:
            continue
        if value.endswith(alias):
            value = value[: -len(alias)].strip()
            break
        if value.startswith(alias):
            value = value[len(alias):].strip()
            break
    if value.startswith(("-", "−")):
        raise InputError(f"Summa manfiy bo‘lishi mumkin emas.\n{example}")

    match = _GROUPED_NUMBER.fullmatch(value)
    if match:
        separator = match.group("sep")
        value = value.replace(separator, "")
    elif not _PLAIN_NUMBER.fullmatch(value):
        raise InputError(f"Summani tushunmadim.\n{example}")
    try:
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation as exc:
        raise InputError(f"Summani tushunmadim.\n{example}") from exc
    if amount > MAX_MONEY:
        raise InputError(f"Summa juda katta.\n{example}")
    return amount


def format_number(amount: Decimal) -> str:
    sign = "−" if amount < 0 else ""
    amount = abs(amount)
    if amount == amount.to_integral_value():
        return sign + f"{int(amount):,}".replace(",", " ")
    return sign + f"{amount:,.2f}".replace(",", " ")


def format_money(amount: Decimal, currency: str) -> str:
    return f"{format_number(amount)} {currency}"


def money_to_cell(amount: Decimal) -> int | float:
    if amount == amount.to_integral_value():
        return int(amount)
    return float(amount)


def parse_cell_money(value: object) -> Decimal | None:
    """Jadval katagidagi summa. O‘qib bo‘lmasa None (taxmin qilinmaydi)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    text = str(value).replace(" ", " ").replace(" ", " ").strip()
    if not text:
        return None
    sign = 1
    if text.startswith(("-", "−")):
        sign, text = -1, text[1:].strip()
    try:
        return sign * parse_money(text, "USD")
    except InputError:
        return None


# --- sana --------------------------------------------------------------------

def parse_date_text(text: str) -> date | None:
    value = (text or "").strip()
    match = re.fullmatch(r"(\d{1,2})[./\- ](\d{1,2})[./\- ](\d{4})", value)
    if match:
        day, month, year = (int(part) for part in match.groups())
    else:
        match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", value)
        if not match:
            return None
        year, month, day = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_cell_date(value: object) -> date | None:
    """Jadvaldagi sana: matn yoki Google Sheets seriya raqami."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        if not 1 <= value <= 200_000:
            return None
        return date(1899, 12, 30) + timedelta(days=int(value))
    return parse_date_text(str(value))


def format_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def format_date_uz(value: date, today: date | None = None) -> str:
    """«15-aprel». Bir yildan uzoq sana uchun yil ham yoziladi."""
    text = f"{value.day}-{MONTHS[value.month - 1]}"
    reference = today or today_tashkent()
    if abs((value - reference).days) >= 330:
        text += f" ({value.year})"
    return text


def parse_birth_date(text: str, today: date) -> date:
    value = parse_date_text(text)
    if value is None or value.year < 1900 or value > today:
        raise InputError("Sana noto‘g‘ri. Uni kun.oy.yil ko‘rinishida yozing. Masalan: 12.08.1990")
    return value


# --- telefon -----------------------------------------------------------------

def normalize_phone(text: str, *, from_contact: bool = False) -> str:
    example = "Telefon raqamini to‘liq yozing. Masalan: +998901234567"
    value = re.sub(r"[\s\-().]", "", text or "")
    if from_contact and value and not value.startswith("+"):
        value = "+" + value
    if not re.fullmatch(r"\+?\d+", value):
        raise InputError(f"Telefon raqami noto‘g‘ri.\n{example}")
    if value.startswith("+"):
        digits = value[1:]
        valid = 9 <= len(digits) <= 15 and not (digits.startswith("998") and len(digits) != 12)
    else:
        digits = value
        if len(digits) == 9:
            digits = "998" + digits
        valid = len(digits) == 12 and digits.startswith("998")
    if not valid:
        raise InputError(f"Telefon raqami noto‘g‘ri.\n{example}")
    return "+" + digits


def phone_key(value: object) -> str:
    """Solishtirish uchun: raqamning oxirgi 9 ta xonasi."""
    return re.sub(r"\D", "", str(value or ""))[-9:]


# --- ism va pasport ------------------------------------------------------------

def normalize_name(text: str) -> str:
    value = " ".join(plain_apostrophes(text or "").split()).upper()
    letters_ok = all(char.isalpha() or char in " '-" for char in value)
    if not value or len(value) > 60 or not value[0].isalpha() or not letters_ok:
        raise InputError("Faqat harflardan foydalaning, pasportdagidek yozing. Masalan: ALISHER")
    return value


def passport_key(value: object) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper().translate(_CYRILLIC_LOOKALIKES))


def normalize_passport_no(text: str) -> str:
    raw = re.sub(r"[\s\-№]", "", (text or "").upper()).translate(_CYRILLIC_LOOKALIKES)
    if not re.fullmatch(r"[A-Z0-9]{6,12}", raw) or not any(char.isdigit() for char in raw):
        raise InputError("Pasport seriya raqami noto‘g‘ri. Masalan: AA1234567")
    return raw


def mask_passport(value: str) -> str:
    if len(value) <= 4:
        return "***"
    return value[:2] + "*" * (len(value) - 4) + value[-2:]
