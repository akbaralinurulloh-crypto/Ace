"""Reys jadvali bilan ishlash qoidalari.

Har bir reys alohida varaqda: tepada reys sanasi, yo‘nalishi va avia
kompaniyasi, pastda mijozlar jadvali. Ustunlar sarlavha matni bo‘yicha topiladi.

Bot faqat tanlangan reys varag‘ining butunlay bo‘sh qatoriga yozadi. Formulali
kataklarga va mavjud ma’lumotga tegmaydi, qator va varaq qo‘shmaydi.

Bu modul gspread’ga bog‘liq emas: jadvalga `SheetBackend` orqali murojaat qiladi.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from .formats import (
    format_date, money_to_cell, parse_cell_date, parse_cell_money, passport_key,
    phone_key, plain_apostrophes,
)

log = logging.getLogger(__name__)


class SheetsError(Exception):
    """Jadval bilan bog‘liq xato."""


class SheetsUnavailable(SheetsError):
    """Ulanib bo‘lmadi yoki ruxsat yetarli emas."""


class SchemaError(SheetsError):
    """Zarur sarlavha topilmadi, takrorlangan yoki jadval tuzilishi mos emas."""


class VerifyError(SheetsError):
    """Qator yuborildi, lekin tekshiruvdan o‘tmadi."""


class DuplicateRecord(Exception):
    def __init__(self, numbers: list[str]):
        super().__init__("duplicate")
        self.numbers = numbers


@dataclass(frozen=True)
class ExistingRegistration:
    flight_id: str
    flight_title: str
    flight_date: date | None
    flight_route: str
    numbers: list[str]
    rows: list[int]


class DuplicateOtherFlight(Exception):
    def __init__(self, existing: ExistingRegistration):
        super().__init__("duplicate_other_flight")
        self.existing = existing


class FlightUnavailable(Exception):
    """Reys varag‘i topilmadi, sanasi o‘zgargan yoki o‘tgan."""


class NoSeats(FlightUnavailable):
    """Reys varag‘ida bo‘sh qator qolmagan."""


@dataclass(frozen=True)
class SheetInfo:
    id: str  # varaq nomi o‘zgarsa ham saqlanadigan raqam (gid)
    title: str


class SheetBackend(Protocol):
    def list_sheets(self) -> list[SheetInfo]: ...

    def read(self, titles: list[str], *, formulas: bool = False) -> list[list[list[Any]]]:
        """Har bir varaq qiymatlari (yoki formulalari), berilgan tartibda."""

    def write_cells(self, title: str, cells: list[tuple[int, int, Any]]) -> None:
        """(qator 1 dan, ustun 0 dan, qiymat) — hammasi bitta so‘rovda yoziladi."""

    def dropdowns(self, title: str, row: int) -> dict[int, list[str]]:
        """Qatordagi ochiladigan ro‘yxatlar: ustun (0 dan) → variantlar."""


@dataclass(frozen=True)
class SheetNames:
    lists: str = "Sozlamalar"  # jadvaldagi agent va manba ro‘yxatlari
    settings: str = "Bot sozlamalari"  # ixtiyoriy
    users: str = "Bot foydalanuvchilari"  # ixtiyoriy


# --- ustunlar -----------------------------------------------------------------

CUSTOMER_COLUMNS = {
    "no": "№",
    "first_name": "Ism",
    "last_name": "Familiya",
    "birth_date": "Tug‘ilgan sana",
    "passport_no": "Pasport seriya raqami",
    "phone": "Telefon raqami",
    "price": "To‘lashi kerak summa",
    "paid": "Qilgan to‘lovi",
    "remaining": "Qancha qoldi",
    "commission": "Komissiya ($)",
    "source_type": "Manba turi",
    "source_name": "Manba nomi (agent / target)",
    "flight_date": "Reys sanasi",
}
OPTIONAL_COLUMNS = {
    "departure": "Chiqish shahri",
    "route": "Yo‘nalish",
    "airline": "Avia kompaniya",
    "payment_status": "To‘lov holati",
}
ALL_COLUMNS = {**CUSTOMER_COLUMNS, **OPTIONAL_COLUMNS}
# Bot to‘ldiradigan kataklar.
INPUT_COLUMNS = (
    "first_name", "last_name", "birth_date", "passport_no", "phone", "price", "paid",
    "commission", "source_type", "source_name", "departure",
)
# Odatda formula hisoblaydi. Ustunda formula bo‘lmasagina bot yozadi.
CALCULATED_COLUMNS = ("no", "remaining", "flight_date")

FLIGHT_LABELS = {"date": "Reys sanasi:", "route": "Yo‘nalish:", "airline": "Avia kompaniya:"}
LIST_COLUMNS = {"agents": "Agentlar (ism)", "others": "Target / boshqa manbalar"}

HEADER_SCAN_ROWS = 15
# Qatorda shuncha zarur sarlavha bo‘lsa, varaq reys varag‘i deb hisoblanadi.
HEADER_THRESHOLD = 7
DEFAULT_CAPACITY = 200
DEFAULT_SOURCE_TYPES = ("Agent", "Target", "Boshqa")
DEFAULT_DEPARTURES = ("Toshkent", "Namangan")


def normalize_header(value: object) -> str:
    return " ".join(plain_apostrophes(str(value)).split()).casefold()


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def _at(grid: list[list[Any]], row: int, column: int) -> Any:
    """Qator 1 dan, ustun 0 dan sanaladi. Yo‘q katak bo‘sh hisoblanadi."""
    if 1 <= row <= len(grid) and column < len(grid[row - 1]):
        return grid[row - 1][column]
    return ""


def _is_formula(value: object) -> bool:
    return isinstance(value, str) and value.startswith("=")


def _date_in(value: object) -> date | None:
    """«14.11.2026», «14.11.2026 (Shanba)» yoki seriya raqami."""
    parsed = parse_cell_date(value)
    if parsed is None and isinstance(value, str):
        match = re.match(r"\s*(\d{1,2}\.\d{1,2}\.\d{4})", value)
        parsed = parse_cell_date(match.group(1)) if match else None
    return parsed


def _flag(value: object) -> bool | None:
    text = plain_apostrophes(_text(value)).casefold()
    if text in {"ha", "+", "1", "true"}:
        return True
    if text in {"yo'q", "yoq", "-", "0", "false"}:
        return False
    return None


@dataclass
class Table:
    rows: list[tuple[int, dict[str, Any]]]

    @classmethod
    def parse(cls, sheet: str, values: list[list[Any]], columns: dict[str, str],
              required: Iterable[str]) -> Table:
        """Sarlavhasi birinchi qatorda turgan oddiy varaq."""
        header = [normalize_header(cell) for cell in (values[0] if values else [])]
        index: dict[str, int] = {}
        for key, title in columns.items():
            found = [i for i, cell in enumerate(header) if cell == normalize_header(title)]
            if len(found) > 1:
                raise SchemaError(f"«{sheet}» varag‘ida «{title}» sarlavhasi takrorlangan.")
            if found:
                index[key] = found[0]
        missing = [columns[key] for key in required if key not in index]
        if missing:
            raise SchemaError(f"«{sheet}» varag‘ida sarlavha topilmadi: {', '.join(missing)}.")
        rows = []
        for number, raw in enumerate(values[1:], start=2):
            row = {key: (raw[i] if i < len(raw) else "") for key, i in index.items()}
            if any(_text(cell) for cell in row.values()):
                rows.append((number, row))
        return cls(rows)


# --- reys varag‘i ----------------------------------------------------------------

@dataclass
class FlightTab:
    info: SheetInfo
    header_row: int
    index: dict[str, int]
    values: list[list[Any]]
    formulas: list[list[Any]]
    date: date | None = None
    route: str = ""
    airline: str = ""
    problem: str | None = None

    def value(self, row: int, key: str) -> Any:
        return _at(self.values, row, self.index[key]) if key in self.index else ""

    def formula(self, row: int, key: str) -> Any:
        return _at(self.formulas, row, self.index[key]) if key in self.index else ""

    def automatic_columns(self) -> set[str]:
        """Formula to‘ldiradigan ustunlar (ARRAYFORMULA ham)."""
        return {
            key for key in CALCULATED_COLUMNS
            if key in self.index and any(
                _is_formula(self.formula(row, key))
                for row in range(self.header_row, len(self.formulas) + 1)
            )
        }

    @property
    def last_row(self) -> int:
        """Jadval formulalari yetib boradigan oxirgi qator."""
        with_formula = [
            row for row in range(self.header_row + 1, len(self.formulas) + 1)
            if any(_is_formula(self.formula(row, key)) for key in CALCULATED_COLUMNS)
        ]
        if with_formula and max(with_formula) > self.header_row + 1:
            return max(with_formula)
        return self.header_row + DEFAULT_CAPACITY

    def is_free(self, row: int) -> bool:
        """«№» va formulalardan boshqa hech narsa yozilmagan qator."""
        cells = self.formulas[row - 1] if row <= len(self.formulas) else []
        return all(
            column == self.index.get("no") or _is_formula(cell) or not _text(cell)
            for column, cell in enumerate(cells)
        )

    def free_row(self) -> int | None:
        return next(
            (row for row in range(self.header_row + 1, self.last_row + 1) if self.is_free(row)), None
        )

    def customers(self) -> list[tuple[int, dict[str, Any]]]:
        result = []
        for row in range(self.header_row + 1, len(self.values) + 1):
            if any(_text(self.value(row, key)) for key in ("first_name", "last_name", "passport_no")):
                result.append((row, {key: self.value(row, key) for key in self.index}))
        return result


def _find_header(grid: list[list[Any]]) -> tuple[int, dict[str, list[int]]] | None:
    wanted = {normalize_header(title): key for key, title in ALL_COLUMNS.items()}
    best: tuple[int, int, dict[str, list[int]]] | None = None
    for number, cells in enumerate(grid[:HEADER_SCAN_ROWS], start=1):
        found: dict[str, list[int]] = {}
        for column, cell in enumerate(cells):
            key = wanted.get(normalize_header(cell))
            if key:
                found.setdefault(key, []).append(column)
        score = sum(key in found for key in CUSTOMER_COLUMNS)
        if score >= HEADER_THRESHOLD and (best is None or score > best[0]):
            best = (score, number, found)
    return None if best is None else (best[1], best[2])


def _flight_details(grid: list[list[Any]], header_row: int) -> dict[str, Any]:
    labels = {normalize_header(title): key for key, title in FLIGHT_LABELS.items()}
    details: dict[str, Any] = {}
    for cells in grid[: header_row - 1]:
        for column, cell in enumerate(cells):
            key = labels.get(normalize_header(cell))
            if not key or key in details:
                continue
            # Birlashtirilgan kataklar tufayli qiymat bir necha katak narida bo‘lishi mumkin.
            for value in cells[column + 1:]:
                if normalize_header(value) in labels:
                    break
                if _text(value):
                    details[key] = value
                    break
    return details


def parse_flight_tab(info: SheetInfo, values: list[list[Any]],
                     formulas: list[list[Any]]) -> FlightTab | None:
    """Reys varag‘i bo‘lmasa None. Sarlavhasi buzilgan bo‘lsa, `problem` to‘ladi."""
    header = _find_header(values)
    if header is None:
        return None
    header_row, found = header
    problem = None
    repeated = [ALL_COLUMNS[key] for key, columns in found.items() if len(columns) > 1]
    missing = [title for key, title in CUSTOMER_COLUMNS.items() if key not in found]
    if missing:
        problem = f"«{info.title}» varag‘ida sarlavha topilmadi: {', '.join(missing)}."
    elif repeated:
        problem = f"«{info.title}» varag‘ida sarlavha takrorlangan: {', '.join(repeated)}."
    details = _flight_details(values, header_row)
    return FlightTab(
        info, header_row, {key: columns[0] for key, columns in found.items()}, values, formulas,
        _date_in(details.get("date")), _text(details.get("route")), _text(details.get("airline")),
        problem,
    )


# --- ma’lumot turlari ---------------------------------------------------------

@dataclass(frozen=True)
class Flight:
    id: str
    route: str
    date: date
    airline: str = ""
    full: bool = False
    has_departure: bool = False

    def is_open(self, today: date) -> bool:
        return self.date >= today


@dataclass(frozen=True)
class FormOptions:
    """Reys varag‘idagi ochiladigan ro‘yxatlar."""

    source_types: tuple[str, ...] = DEFAULT_SOURCE_TYPES
    departures: tuple[str, ...] = DEFAULT_DEPARTURES
    commissions: tuple[Decimal, ...] = ()


@dataclass(frozen=True)
class Settings:
    currency: str = "USD"
    commission_rule: str = "admin"  # admin | bosh | qatiy | foiz
    commission_value: Decimal | None = None
    show_commission: bool = True
    access_mode: str = "ochiq"  # ochiq | yopiq
    warnings: tuple[str, ...] = ()


_COMMISSION_RULES = {
    "admin": "admin", "bo'sh": "bosh", "bosh": "bosh",
    "qat'iy": "qatiy", "qatiy": "qatiy", "foiz": "foiz",
}

SETTING_COLUMNS = {"key": "Kalit", "value": "Qiymat", "note": "Izoh"}
SETTING_REQUIRED = ("key", "value")
USER_COLUMNS = {
    "id": "Telegram ID",
    "name": "Ism",
    "access": "Ruxsat",
    "stats": "Statistika",
    "commission": "Komissiya",
}
USER_REQUIRED = ("id",)


def parse_settings(rows: Iterable[dict[str, Any]]) -> Settings:
    values = {
        normalize_header(row.get("key", "")): _text(row.get("value")) for row in rows
    }

    def get(key: str) -> str:
        return values.get(normalize_header(key), "")

    warnings: list[str] = []
    currency = get("Valyuta") or "USD"

    raw_rule = plain_apostrophes(get("Komissiya qoidasi")).casefold()
    rule = _COMMISSION_RULES.get(raw_rule or "admin")
    if rule is None:
        rule = "admin"
        warnings.append("«Komissiya qoidasi» tushunarsiz, komissiya administratordan so‘raladi.")
    value = parse_cell_money(get("Komissiya qiymati").rstrip("%").strip())
    if rule in {"qatiy", "foiz"}:
        if value is None or value < 0 or (rule == "foiz" and value > 100):
            rule = "admin"
            warnings.append("«Komissiya qiymati» noto‘g‘ri, komissiya administratordan so‘raladi.")
    if rule == "foiz" and currency.casefold() not in {"usd", "$"}:
        # Komissiya dollarda yoziladi, valyuta kursini taxmin qilib bo‘lmaydi.
        rule = "admin"
        warnings.append("Narx dollarda emas, foizli komissiyani hisoblab bo‘lmaydi.")

    show = _flag(get("Komissiya mijozga ko‘rsatilsin"))

    raw_mode = plain_apostrophes(get("Kirish rejimi")).casefold()
    mode = raw_mode or "ochiq"
    if mode not in {"ochiq", "yopiq"}:
        mode = "yopiq"
        warnings.append("«Kirish rejimi» tushunarsiz, xavfsizlik uchun «yopiq» deb olindi.")

    return Settings(currency, rule, value, True if show is None else show, mode, tuple(warnings))


@dataclass(frozen=True)
class UserEntry:
    allowed: bool = True
    stats: bool = False
    commission: bool = False


@dataclass(frozen=True)
class CustomerRecord:
    first_name: str
    last_name: str
    birth_date: date
    passport_no: str
    phone: str
    price: Decimal
    paid: Decimal
    commission: Decimal | None
    source_type: str
    source_name: str
    flight_id: str
    flight_date: date
    departure: str | None = None

    @property
    def remaining(self) -> Decimal:
        return self.price - self.paid

    def cells(self) -> dict[str, Any]:
        """«№»dan tashqari hamma ustun qiymati."""
        return {
            "first_name": self.first_name,
            "last_name": self.last_name,
            "birth_date": format_date(self.birth_date),
            "passport_no": self.passport_no,
            "phone": self.phone,
            "price": money_to_cell(self.price),
            "paid": money_to_cell(self.paid),
            "remaining": money_to_cell(self.remaining),
            "commission": None if self.commission is None else money_to_cell(self.commission),
            "source_type": self.source_type,
            "source_name": self.source_name,
            "departure": self.departure,
            "flight_date": format_date(self.flight_date),
        }


@dataclass
class Duplicates:
    passport: list[str] = field(default_factory=list)  # bir xil pasport, shu reys
    phone: list[str] = field(default_factory=list)  # bir xil telefon, shu reys


@dataclass
class WriteResult:
    number: str
    row: int
    phone_duplicates: list[str] = field(default_factory=list)


def _same_cell(expected: object, actual: object) -> bool:
    if expected is None:
        return _text(actual) == ""
    if isinstance(expected, (int, float)):
        number = parse_cell_money(actual)
        return number is not None and abs(number - Decimal(str(expected))) < Decimal("0.005")
    return _text(actual) == str(expected).strip()


def _wrong_cells(tab: FlightTab, row: int, record: CustomerRecord) -> list[str]:
    """Qatorda yozuvdan farq qiladigan kiritish ustunlari."""
    cells = record.cells()
    return [
        ALL_COLUMNS[key] for key in INPUT_COLUMNS
        if key in tab.index and not _same_cell(cells[key], tab.value(row, key))
    ]


def _label(row_number: int, row: dict[str, Any]) -> str:
    return _text(row.get("no")) or f"{row_number}-qator"


def _find_duplicates(tab: FlightTab, passport: str, phone: str | None) -> Duplicates:
    found = Duplicates()
    for number, row in tab.customers():
        if passport_key(row.get("passport_no")) == passport_key(passport):
            found.passport.append(_label(number, row))
        elif phone and phone_key(row.get("phone")) == phone_key(phone):
            found.phone.append(_label(number, row))
    return found


def _find_passport_in_other_tabs(workbook: Workbook, target_flight_id: str,
                                 passport: str) -> ExistingRegistration | None:
    target_key = passport_key(passport)
    for tab in workbook.tabs:
        if tab.info.id == target_flight_id:
            continue
        rows: list[int] = []
        numbers: list[str] = []
        flight_date = tab.date
        for row_number, row in tab.customers():
            if passport_key(row.get("passport_no")) == target_key:
                rows.append(row_number)
                numbers.append(_label(row_number, row))
                if flight_date is None:
                    flight_date = _date_in(row.get("flight_date"))
        if rows:
            return ExistingRegistration(
                tab.info.id, tab.info.title, flight_date, tab.route, numbers, rows,
            )
    return None


def _clear_row_cells(tab: FlightTab, row: int) -> list[tuple[int, int, Any]]:
    """Qatordagi formulasiz kataklarni tozalaydi, formulalarga tegmaydi."""
    cells: list[tuple[int, int, Any]] = []
    for key in (*INPUT_COLUMNS, *CALCULATED_COLUMNS):
        if key not in tab.index or _is_formula(tab.formula(row, key)):
            continue
        column = tab.index[key]
        if _text(tab.value(row, key)) or _text(tab.formula(row, key)):
            cells.append((row, column, ""))
    return cells


def _list_values(grid: list[list[Any]], column: int) -> list[str]:
    """Ro‘yxatni o‘qiydi: uch bo‘sh katakdan keyingi izohlar kirmaydi."""
    values: list[str] = []
    blanks = 0
    for row in range(2, len(grid) + 1):
        text = _text(_at(grid, row, column))
        if not text:
            blanks += 1
            if blanks >= 3:
                break
            continue
        blanks = 0
        # «Agent 3» kabi to‘ldirilmagan namuna nomlari va uzun izohlar olinmaydi.
        if len(text) <= 50 and not re.fullmatch(r"Agent \d+", text) and text not in values:
            values.append(text)
    return values


@dataclass
class Workbook:
    titles: list[str]
    tabs: list[FlightTab]


class SheetsRepository:
    CACHE_SECONDS = 20.0

    def __init__(self, backend: SheetBackend, names: SheetNames | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.backend = backend
        self.names = names or SheetNames()
        self._clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}
        # Bot bitta nusxada ishlaydi: qator tanlash va yozish navbat bilan bajariladi.
        self._write_lock = threading.Lock()

    def _cached(self, key: str, loader: Callable[[], Any]) -> Any:
        now = self._clock()
        cached = self._cache.get(key)
        if cached and now - cached[0] < self.CACHE_SECONDS:
            return cached[1]
        try:
            value = loader()
        except SheetsUnavailable:
            # Jadval vaqtincha ishlamasa, oxirgi o‘qilgan qiymat ishlatiladi.
            if cached:
                return cached[1]
            raise
        self._cache[key] = (now, value)
        return value

    def forget_cache(self) -> None:
        self._cache.clear()

    # o‘qish ------------------------------------------------------------------

    def _load_workbook(self) -> Workbook:
        sheets = self.backend.list_sheets()
        bot_sheets = {self.names.lists, self.names.settings, self.names.users}
        candidates = [sheet for sheet in sheets if sheet.title not in bot_sheets]
        values = self.backend.read([sheet.title for sheet in candidates])
        found = [
            (sheet, grid) for sheet, grid in zip(candidates, values) if _find_header(grid)
        ]
        formulas = self.backend.read([sheet.title for sheet, _ in found], formulas=True)
        tabs = [
            parse_flight_tab(sheet, grid, formula_grid)
            for (sheet, grid), formula_grid in zip(found, formulas)
        ]
        return Workbook([sheet.title for sheet in sheets], tabs)

    def workbook(self, *, fresh: bool = False) -> Workbook:
        if fresh:
            workbook = self._load_workbook()
            self._cache["workbook"] = (self._clock(), workbook)
            return workbook
        return self._cached("workbook", self._load_workbook)

    def _tab(self, workbook: Workbook, flight_id: str) -> FlightTab | None:
        return next((tab for tab in workbook.tabs if tab.info.id == flight_id), None)

    def flights(self) -> list[Flight]:
        """Sanasi va yo‘nalishi to‘ldirilgan, sarlavhasi butun reys varaqlari."""
        return [
            Flight(tab.info.id, tab.route, tab.date, tab.airline, tab.free_row() is None,
                   "departure" in tab.index)
            for tab in self.workbook().tabs
            if tab.problem is None and tab.date and tab.route
        ]

    def open_flights(self, today: date) -> list[Flight]:
        return sorted((f for f in self.flights() if f.is_open(today)), key=lambda f: (f.date, f.route))

    def flight(self, flight_id: str) -> Flight | None:
        return next((f for f in self.flights() if f.id == flight_id), None)

    def header_problems(self) -> list[str]:
        return [tab.problem for tab in self.workbook().tabs if tab.problem]

    def options(self, flight_id: str | None = None) -> FormOptions:
        workbook = self.workbook()
        tab = self._tab(workbook, flight_id) if flight_id else None
        tab = tab or next((item for item in workbook.tabs if item.problem is None), None)
        if tab is None:
            return FormOptions()

        def load() -> FormOptions:
            lists = self.backend.dropdowns(tab.info.title, tab.header_row + 1)

            def column(key: str) -> list[str]:
                return lists.get(tab.index[key], []) if key in tab.index else []

            commissions = tuple(
                number for value in column("commission")
                if (number := parse_cell_money(value)) is not None
            )
            return FormOptions(
                tuple(column("source_type")) or DEFAULT_SOURCE_TYPES,
                tuple(column("departure")) or DEFAULT_DEPARTURES,
                commissions,
            )

        return self._cached(f"options:{tab.info.id}", load)

    def sources(self, *, fresh: bool = False) -> dict[str, list[str]]:
        """Manba turi → nomlar. Nomlar jadvalning ro‘yxat varag‘idan olinadi."""
        if fresh:
            self._cache.pop("sources", None)
        types = self.options().source_types

        def load() -> dict[str, list[str]]:
            if self.names.lists not in self.workbook().titles:
                return {}
            grid = self.backend.read([self.names.lists])[0]
            header = [normalize_header(cell) for cell in (grid[0] if grid else [])]
            lists = {
                key: _list_values(grid, header.index(normalize_header(title)))
                if normalize_header(title) in header else []
                for key, title in LIST_COLUMNS.items()
            }
            if not lists["agents"] and not lists["others"]:
                return {}
            targets = [name for name in lists["others"] if name.casefold().startswith("target")]
            rest = [name for name in lists["others"] if name not in targets]
            result = {}
            for kind in types:
                if kind.casefold() == "agent":
                    result[kind] = lists["agents"]
                elif kind.casefold() == "target":
                    result[kind] = targets or lists["others"]
                elif kind.casefold() == "boshqa":
                    result[kind] = rest or lists["others"]
                else:
                    # «Instagram», «Telegram», «Tavsiya»: nomida shu so‘z bor manbalar.
                    # Mos nom bo‘lmasa ro‘yxat bo‘sh qoladi va nomni administrator belgilaydi.
                    result[kind] = [n for n in lists["others"] if kind.casefold() in n.casefold()]
            return result

        return self._cached("sources", load)

    def _optional_table(self, title: str, columns: dict[str, str],
                        required: Iterable[str]) -> Table:
        if title not in self.workbook().titles:
            return Table([])
        return Table.parse(title, self.backend.read([title])[0], columns, required)

    def settings(self) -> Settings:
        """«Bot sozlamalari» varag‘i bo‘lmasa, boshlang‘ich qoidalar ishlaydi."""
        def load() -> Settings:
            table = self._optional_table(self.names.settings, SETTING_COLUMNS, SETTING_REQUIRED)
            return parse_settings(row for _, row in table.rows)

        return self._cached("settings", load)

    def users(self) -> dict[int, UserEntry]:
        def load() -> dict[int, UserEntry]:
            table = self._optional_table(self.names.users, USER_COLUMNS, USER_REQUIRED)
            users = {}
            for _, row in table.rows:
                identifier = _text(row.get("id"))
                if not identifier.isdigit():
                    continue
                access = _flag(row.get("access"))
                # Bo‘sh «Ruxsat» — ro‘yxatga qo‘shilgan, ya’ni ruxsat bor.
                # Tushunarsiz yozuv esa ruxsat bermaydi.
                allowed = access is True or not _text(row.get("access"))
                users[int(identifier)] = UserEntry(
                    allowed, _flag(row.get("stats")) is True, _flag(row.get("commission")) is True
                )
            return users

        return self._cached("users", load)

    def customers(self) -> Table:
        """Hamma reys varaqlaridagi mijozlar (statistika va komissiyalar uchun)."""
        broken = self.header_problems()
        if broken:
            raise SchemaError(" ".join(broken))
        rows = []
        for tab in self.workbook().tabs:
            for number, row in tab.customers():
                when = tab.date or _date_in(row.get("flight_date"))
                rows.append((number, {
                    **row,
                    "flight_id": tab.info.id,
                    "flight_date": format_date(when) if when else _text(row.get("flight_date")),
                }))
        return Table(rows)

    def find_duplicates(self, passport: str, phone: str | None, flight_id: str) -> Duplicates:
        tab = self._tab(self.workbook(), flight_id)
        return Duplicates() if tab is None else _find_duplicates(tab, passport, phone)

    # yozish ------------------------------------------------------------------

    def write_customer(self, record: CustomerRecord, today: date, *,
                       attempted_row: int | None = None, allow_duplicate: bool = False,
                       move_from_flight_id: str | None = None,
                       on_attempt: Callable[[int], None] = lambda row: None) -> WriteResult:
        """Bo‘sh qatorga yozadi va qayta o‘qib tekshiradi."""
        with self._write_lock:
            workbook = self.workbook(fresh=True)
            tab = self._tab(workbook, record.flight_id)
            if tab is None:
                raise FlightUnavailable
            if tab.problem:
                raise SchemaError(tab.problem)

            if attempted_row is not None:
                written = self._already_written(tab, record, attempted_row, allow_duplicate)
                if written is not None:
                    result = self._verify(tab, written, record)
                    if move_from_flight_id:
                        self._clear_passport_in_tab(workbook, move_from_flight_id, record.passport_no)
                        self.forget_cache()
                    return result

            if tab.date != record.flight_date or tab.date < today:
                raise FlightUnavailable
            row = tab.free_row()
            if row is None:
                raise NoSeats

            duplicates = _find_duplicates(tab, record.passport_no, record.phone)
            if duplicates.passport and not allow_duplicate:
                raise DuplicateRecord(duplicates.passport)
            if not allow_duplicate and not move_from_flight_id:
                other = _find_passport_in_other_tabs(workbook, record.flight_id, record.passport_no)
                if other is not None:
                    raise DuplicateOtherFlight(other)

            cells = self._plan(tab, row, record)
            on_attempt(row)
            self.backend.write_cells(tab.info.title, cells)

            after = parse_flight_tab(tab.info, *self._read_tab(tab.info.title))
            if after is None or after.problem:
                raise VerifyError(
                    f"«{tab.info.title}», {row}-qator: yozishdan keyin sarlavhalar o‘zgargan."
                )
            result = self._verify(after, row, record)
            if move_from_flight_id:
                self._clear_passport_in_tab(workbook, move_from_flight_id, record.passport_no)
            result.phone_duplicates = duplicates.phone
            self.forget_cache()
            return result

    def _clear_passport_in_tab(self, workbook: Workbook, flight_id: str, passport: str) -> None:
        old_tab = self._tab(workbook, flight_id)
        if old_tab is None:
            return
        target_key = passport_key(passport)
        for row_number, row_data in old_tab.customers():
            if passport_key(row_data.get("passport_no")) == target_key:
                cells = _clear_row_cells(old_tab, row_number)
                if cells:
                    self.backend.write_cells(old_tab.info.title, cells)

    def _read_tab(self, title: str) -> tuple[list[list[Any]], list[list[Any]]]:
        return self.backend.read([title])[0], self.backend.read([title], formulas=True)[0]

    @staticmethod
    def _already_written(tab: FlightTab, record: CustomerRecord, attempted_row: int,
                         allow_duplicate: bool) -> int | None:
        """Oldingi urinish yozib ulgurgan, lekin javob yetib kelmagan bo‘lishi mumkin."""
        candidates = [attempted_row]
        if not allow_duplicate:
            # Qatorlar saralangan bo‘lishi mumkin. Ruxsat berilgan takroriy arizada esa
            # eski yozuvni o‘zimizniki deb olmaslik uchun faqat o‘sha qator tekshiriladi.
            candidates += [row for row, _ in tab.customers()]
        return next((row for row in candidates if not _wrong_cells(tab, row, record)), None)

    @staticmethod
    def _plan(tab: FlightTab, row: int, record: CustomerRecord) -> list[tuple[int, int, Any]]:
        values = record.cells()
        automatic = tab.automatic_columns()
        planned: list[tuple[int, int, Any]] = []
        for key in INPUT_COLUMNS:
            if key not in tab.index:
                continue
            if _is_formula(tab.formula(row, key)):
                raise SchemaError(
                    f"«{tab.info.title}», {row}-qator: «{ALL_COLUMNS[key]}» katagida formula bor."
                )
            if values[key] is not None:
                planned.append((row, tab.index[key], values[key]))
        for key in CALCULATED_COLUMNS:
            if key in automatic or _text(tab.formula(row, key)):
                continue
            if key == "no":
                numbers = [parse_cell_money(item.get("no")) for _, item in tab.customers()]
                value: Any = max((int(n) for n in numbers if n is not None and n > 0), default=0) + 1
            else:
                value = values[key]
            planned.append((row, tab.index[key], value))
        return planned

    @staticmethod
    def _verify(tab: FlightTab, row: int, record: CustomerRecord) -> WriteResult:
        wrong = _wrong_cells(tab, row, record)

        remaining = tab.value(row, "remaining")
        # Formula nol qoldiqni bo‘sh ko‘rsatishi mumkin.
        if not (record.remaining == 0 and not _text(remaining)):
            if not _same_cell(money_to_cell(record.remaining), remaining):
                wrong.append(CUSTOMER_COLUMNS["remaining"])
        if _date_in(tab.value(row, "flight_date")) != record.flight_date:
            wrong.append(CUSTOMER_COLUMNS["flight_date"])
        number = _text(tab.value(row, "no"))
        if not number:
            wrong.append(CUSTOMER_COLUMNS["no"])

        if wrong:
            raise VerifyError(
                f"«{tab.info.title}», {row}-qator tekshiruvdan o‘tmadi. "
                f"Mos kelmagan ustunlar: {', '.join(wrong)}."
            )
        return WriteResult(number, row)

    # tekshiruv ----------------------------------------------------------------

    def check_structure(self) -> list[str]:
        """Botning ishlashiga xalaqit beradigan muammolar."""
        self.forget_cache()
        try:
            workbook = self.workbook()
        except SheetsError as error:
            return [str(error)]
        problems = [tab.problem for tab in workbook.tabs if tab.problem]
        if not workbook.tabs:
            problems.append("Birorta ham reys varag‘i topilmadi.")
        for load in (self.settings, self.users):
            try:
                load()
            except SheetsError as error:
                problems.append(str(error))
        try:
            problems.extend(self.settings().warnings)
        except SheetsError:
            pass
        return list(dict.fromkeys(problems))

    def notes(self, today: date) -> list[str]:
        """Xato emas, lekin administrator bilishi kerak bo‘lgan holatlar."""
        workbook = self.workbook()
        notes = [
            f"«{tab.info.title}» varag‘ida mijozlar bor, lekin tepasida reys sanasi yoki "
            "yo‘nalishi to‘ldirilmagan: bot bu reysni ko‘rsatmaydi."
            for tab in workbook.tabs
            if tab.problem is None and tab.customers() and not (tab.date and tab.route)
        ]
        if not self.open_flights(today):
            notes.append(
                "Ochiq reys yo‘q. Kelgusi reys varag‘ining tepasida sana va yo‘nalishni to‘ldiring."
            )
        if not self.sources():
            notes.append("Manba ro‘yxati bo‘sh: manbani har safar administrator belgilaydi.")
        return notes
