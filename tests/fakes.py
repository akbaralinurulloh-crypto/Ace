"""Testlar uchun xotiradagi jadval, Telegram va OCR. Hamma ma’lumot to‘qima.

Soxta jadval haqiqiy tuzilishni takrorlaydi: har bir reys alohida varaqda,
tepada reys ma’lumoti, 6-qatorda sarlavha, avtomatik ustunlarda formula.
"""
from __future__ import annotations

from datetime import date

from bot.check import bot_sheet_layouts
from bot.context import Context, User
from bot.mrz import MrzResult
from bot.ocr import PassportRead
from bot.service import BotService
from bot.sheets import SheetInfo, SheetNames, SheetsRepository, SheetsUnavailable
from bot.storage import Store
from bot.ui import Inline

TODAY = date(2026, 11, 30)
ADMIN = User(900, 900)
CLIENT = User(100, 100)

HEADER_ROW = 6
HEADER = [
    "№", "Ism", "Familiya", "Tug'ilgan sana", "Pasport seriya raqami", "Telefon raqami",
    "To'lashi kerak summa", "Qilgan to'lovi", "Qancha qoldi", "Komissiya ($)", "Manba turi",
    "Manba nomi (agent / target)", "Reys sanasi", "Yo'nalish", "Avia kompaniya",
    "Chiqish shahri", "To'lov holati",
]
AUTOMATIC = ("№", "Qancha qoldi", "Reys sanasi", "Yo'nalish", "Avia kompaniya", "To'lov holati")
DROPDOWNS = {
    "Manba turi": ["Agent", "Target", "Boshqa"],
    "Chiqish shahri": ["Toshkent", "Namangan"],
    "Komissiya ($)": [str(value) for value in range(10, 101, 10)],
}
LISTS = [
    ["Agentlar (ism)", "", "Target / boshqa manbalar"],
    ["Agent Bir", "", "Target - Instagram"],
    ["Agent 2", "", "Tavsiya (mijoz orqali)"],  # «Agent 2» — to‘ldirilmagan namuna
    [], [], [],
    ["Sariq kataklarni o‘zingiz o‘zgartiring: bu uzun izoh, manba nomi emas."],
]


class Formula:
    def __init__(self, compute):
        self.compute = compute


class FakeBackend:
    def __init__(self, *, lists=True):
        self.sheets: dict[str, list[list]] = {}
        self.ids: dict[str, str] = {}
        self.dropdown_lists = dict(DROPDOWNS)
        self.down = False
        self.lose_response = False
        self.corrupt_column: str | None = None
        self.writes = 0
        self.written_cells: list[tuple[str, int, str]] = []
        self.add_sheet("Yo'riqnoma", [["REYS JADVALI"], ["Ism", "Familiya", "Tug'ilgan sana"]])
        self.add_sheet("Umumiy hisobot", [["Reys", "Reys sanasi", "Yo'nalish"], ["№", "Agent"]])
        if lists:
            self.add_sheet("Sozlamalar", [list(row) for row in LISTS])

    # SheetBackend --------------------------------------------------------------

    def _check(self):
        if self.down:
            raise SheetsUnavailable("Google Sheets bilan aloqa xatosi: Test.")

    def list_sheets(self):
        self._check()
        return [SheetInfo(self.ids[title], title) for title in self.sheets]

    def read(self, titles, *, formulas=False):
        self._check()
        return [self._render(title, formulas) for title in titles]

    def write_cells(self, title, cells):
        self._check()
        grid = self.sheets[title]
        for row, column, value in cells:
            assert value is not None
            while len(grid) < row:
                grid.append([])
            while len(grid[row - 1]) <= column:
                grid[row - 1].append("")
            assert not isinstance(grid[row - 1][column], Formula), "formula ustidan yozildi"
            if value != "":
                assert grid[row - 1][column] == "" or self._name(title, column) == "№", "ustidan yozildi"
            name = self._name(title, column)
            self.written_cells.append((title, row, name))
            grid[row - 1][column] = "boshqa" if name == self.corrupt_column else value
        self.writes += 1
        if self.lose_response:
            self.lose_response = False
            raise SheetsUnavailable("Google Sheets bilan aloqa xatosi: ReadTimeout.")

    def dropdowns(self, title, row):
        self._check()
        header = self.sheets[title][HEADER_ROW - 1]
        return {header.index(name): list(values)
                for name, values in self.dropdown_lists.items() if name in header}

    # ichki ---------------------------------------------------------------------

    def _name(self, title, column):
        header = self.sheets[title][HEADER_ROW - 1] if len(self.sheets[title]) >= HEADER_ROW else []
        return header[column] if column < len(header) else ""

    def _render(self, title, formulas):
        grid = []
        for number, row in enumerate(self.sheets[title], start=1):
            cells = []
            for cell in row:
                if isinstance(cell, Formula):
                    cell = "=F()" if formulas else cell.compute(title, number)
                cells.append(cell)
            while cells and cells[-1] == "":  # API oxirgi bo‘sh kataklarni qaytarmaydi
                cells.pop()
            grid.append(cells)
        while grid and not grid[-1]:
            grid.pop()
        return grid

    def _same_row(self, title, row, name):
        header = self.sheets[title][HEADER_ROW - 1]
        if name not in header:
            return ""
        cells = self.sheets[title][row - 1]
        position = header.index(name)
        return cells[position] if position < len(cells) else ""

    def _formula_for(self, name):
        def value(title, row):
            def get(column):
                return self._same_row(title, row, column)

            if not get("Ism"):
                return ""
            details = self.sheets[title][1]
            if name == "№":
                return row - HEADER_ROW
            if name == "Qancha qoldi":
                price, paid = get("To'lashi kerak summa"), get("Qilgan to'lovi")
                return "" if "" in (price, paid) else price - paid
            if name == "Reys sanasi":
                return f"{details[2]} (Shanba)"
            if name == "Yo'nalish":
                return details[6]
            if name == "Avia kompaniya":
                return details[9]
            return "To'liq to'langan"

        return Formula(value)

    # yordamchilar ----------------------------------------------------------------

    def add_sheet(self, title, grid, sheet_id=None):
        self.sheets[title] = grid
        self.ids[title] = sheet_id or str(1000 + len(self.ids))

    def add_flight(self, sheet_id="111", route="Toshkent - Madina", when="15.04.2027",
                   title=None, airline="Sinov Air", capacity=5, header=None, automatic=AUTOMATIC):
        title = title or f"REYS {sheet_id}"
        header = list(header or HEADER)
        grid = [
            ["REYS № 1"],
            # Birlashtirilgan kataklar tufayli yorliq va qiymat orasida bo‘sh katak bor.
            ["Reys sanasi:", "", when, "Shanba", "Yo'nalish:", "", route, "Avia kompaniya:", "", airline],
            ["Yo'lovchilar", "Toshkentdan", "Namangandan", "Jami kerak"],
            [0, 0, 0, 0],
            [],
            header,
        ]
        for _ in range(capacity):
            grid.append([self._formula_for(name) if name in automatic else "" for name in header])
        self.add_sheet(title, grid, sheet_id)
        return title

    def put(self, title, row, **by_header):
        """Qo‘lda yozilgan katak. Kalit — sarlavha nomi."""
        header = self.sheets[title][HEADER_ROW - 1]
        cells = self.sheets[title][row - 1]
        for name, value in by_header.items():
            position = header.index(name)
            cells.extend([""] * (position + 1 - len(cells)))
            cells[position] = value

    def rows(self, title="REYS 111"):
        """Ism yozilgan qatorlar, hisoblangan qiymatlari bilan."""
        grid = self._render(title, False)
        header = self.sheets[title][HEADER_ROW - 1]
        result = []
        for cells in grid[HEADER_ROW:]:
            row = {name: (cells[i] if i < len(cells) else "") for i, name in enumerate(header)}
            if row.get("Ism"):
                result.append(row)
        return result

    def bot_sheet(self, kind):
        names = SheetNames()
        title = names.settings if kind == "settings" else names.users
        if title not in self.sheets:
            self.add_sheet(title, [list(row) for row in bot_sheet_layouts(names)[title]])
        return self.sheets[title]

    def setting(self, key, value):
        for row in self.bot_sheet("settings")[1:]:
            if row[0] == key:
                row[1] = value
                return
        raise KeyError(key)

    def add_user(self, **by_header):
        table = self.bot_sheet("users")
        assert not set(by_header) - set(table[0])
        table.append([by_header.get(name, "") for name in table[0]])


class FakeMessenger:
    def __init__(self):
        self.sent: list[tuple[int, str, object]] = []

    async def send(self, chat_id, text, keyboard=None):
        self.sent.append((chat_id, text, keyboard))


def good_passport(**changes):
    data = MrzResult(last_name="TESTOV", first_name="SINOV", birth_date=date(1990, 8, 12),
                     passport_no="AA1234567")
    for key, value in changes.items():
        setattr(data, key, value)
    return PassportRead(data)


class FakeReader:
    def __init__(self):
        self.results: list[PassportRead] = []

    def read(self, content, today):
        return self.results.pop(0) if self.results else good_passport()


class World:
    def __init__(self, database=":memory:", backend=None, admins=(ADMIN.id,)):
        if backend is None:
            backend = FakeBackend()
            backend.add_flight()
        self.backend = backend
        self.repo = SheetsRepository(backend)
        self.repo.CACHE_SECONDS = 0  # testlarda jadval o‘zgarishi darhol ko‘rinsin
        self.store = Store(database)
        self.messenger = FakeMessenger()
        self.reader = FakeReader()
        self.ctx = Context(repo=self.repo, store=self.store, messenger=self.messenger,
                           reader=self.reader, admin_ids=frozenset(admins), today=lambda: TODAY)
        self.service = BotService(self.ctx)

    # foydalanuvchi harakatlari --------------------------------------------------

    async def text(self, user, text):
        await self.service.text(user, text)

    async def photo(self, user=CLIENT):
        async def download():
            return b"image"

        await self.service.photo(user, download)

    def buttons(self, user, label):
        """Chatdagi eng oxirgi mos tugmaning callback ma’lumoti."""
        for chat_id, _, keyboard in reversed(self.messenger.sent):
            if chat_id == user.chat_id and isinstance(keyboard, Inline):
                for row in keyboard.rows:
                    for button in row:
                        if label in button.text:
                            return button.data
        raise AssertionError(f"Tugma topilmadi: {label!r}\n{self.transcript(user)}")

    async def press(self, user, label):
        return await self.service.callback(user, self.buttons(user, label))

    # tekshiruv ------------------------------------------------------------------

    def texts(self, user, since=0):
        return [text for chat_id, text, _ in self.messenger.sent[since:] if chat_id == user.chat_id]

    def transcript(self, user):
        return "\n---\n".join(self.texts(user)[-6:])

    def said(self, user, fragment, since=0):
        return any(fragment in text for text in self.texts(user, since))

    def step(self, user=CLIENT):
        app = self.store.current(user.id)
        return None if app is None else app.step

    # tayyor bosqichlar -----------------------------------------------------------

    async def to_payment(self, user=CLIENT, flight="Madina", phone="+998901112233"):
        await self.text(user, "➕ Mijoz qo‘shish")
        await self.press(user, flight)
        await self.photo(user)
        await self.press(user, "To‘g‘ri")
        await self.service.contact(user, phone)

    async def to_source_done(self, user=CLIENT, paid="500", **kwargs):
        await self.to_payment(user, **kwargs)
        await self.text(user, paid)
        await self.press(user, "Agent")
        await self.press(user, "Agent Bir")
        if self.step(user) == "departure":
            await self.press(user, "Toshkent")

    async def admin_price(self, price="1200"):
        await self.press(ADMIN, "Narxni kiritish")
        await self.text(ADMIN, price)

    async def admin_commission(self, label="50 $"):
        await self.press(ADMIN, "Komissiyani kiritish")
        await self.press(ADMIN, label)

    async def to_summary(self, user=CLIENT, paid="500", price="1200", **kwargs):
        await self.to_source_done(user, paid=paid, **kwargs)
        await self.admin_price(price)
        await self.admin_commission()
