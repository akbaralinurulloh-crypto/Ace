"""Tugallanmagan arizalar (SQLite).

Google Sheets ishlamay qolsa yoki bot qayta ishga tushsa ham ariza yo‘qolmaydi.
Ariza yakunlangach yoki bekor qilingach, shaxsiy ma’lumotlar o‘chiriladi.
Pasport rasmi bu yerga umuman yozilmaydi.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from datetime import date
from decimal import Decimal
from pathlib import Path

DONE = "done"
CANCELLED = "cancelled"
CLOSED_STEPS = (DONE, CANCELLED)

PASSPORT_FIELDS = ("first_name", "last_name", "birth_date", "passport_no")


@dataclass
class Application:
    id: int
    user_id: int
    chat_id: int
    step: str = "flight"

    flight_id: str | None = None
    flight_route: str | None = None
    flight_day: str | None = None  # YYYY-MM-DD
    price_text: str | None = None  # har arizada administrator kiritadi

    first_name: str | None = None
    last_name: str | None = None
    birth_day: str | None = None  # YYYY-MM-DD
    passport_no: str | None = None
    passport_ok: bool = False
    manual_fields: list[str] = field(default_factory=list)
    ocr_failures: int = 0

    phone: str | None = None
    paid_text: str | None = None
    overpay_ok: str | None = None

    source_type: str | None = None
    source_name: str | None = None
    source_by_admin: bool = False
    options: list[str] = field(default_factory=list)  # mijozga ko‘rsatilgan variantlar
    admin_options: list[str] = field(default_factory=list)

    departure_needed: bool = False  # reys varag‘ida «Chiqish shahri» ustuni bor
    departure: str | None = None

    commission_text: str | None = None
    commission_decided: bool = False

    revision: int = 0
    admin_notified: str | None = None
    attempted_row: int | None = None  # yozishga urinilgan jadval qatori
    sheet_number: str | None = None
    allow_duplicate: bool = False
    duplicate_flight_id: str | None = None
    duplicate_flight_day: str | None = None
    duplicate_flight_route: str | None = None
    move_from_flight_id: str | None = None

    # Matnli qiymatlarning qulay ko‘rinishi ------------------------------------

    @property
    def price(self) -> Decimal | None:
        return None if self.price_text is None else Decimal(self.price_text)

    @property
    def paid(self) -> Decimal | None:
        return None if self.paid_text is None else Decimal(self.paid_text)

    @property
    def commission(self) -> Decimal | None:
        return None if self.commission_text is None else Decimal(self.commission_text)

    @property
    def remaining(self) -> Decimal | None:
        if self.price is None or self.paid is None:
            return None
        return self.price - self.paid

    @property
    def flight_date(self) -> date | None:
        return None if self.flight_day is None else date.fromisoformat(self.flight_day)

    @property
    def birth_date(self) -> date | None:
        return None if self.birth_day is None else date.fromisoformat(self.birth_day)

    @property
    def closed(self) -> bool:
        return self.step in CLOSED_STEPS

    def passport_value(self, name: str) -> str | None:
        return self.birth_day if name == "birth_date" else getattr(self, name)

    def missing_passport_fields(self) -> list[str]:
        return [name for name in PASSPORT_FIELDS if not self.passport_value(name)]

    def clear_passport(self) -> None:
        self.first_name = self.last_name = self.birth_day = self.passport_no = None
        self.passport_ok = False
        self.manual_fields = []

    def reset_commission(self) -> None:
        self.commission_text = None
        self.commission_decided = False

    def reset_source(self) -> None:
        self.source_type = self.source_name = None
        self.source_by_admin = False
        self.reset_commission()

    def clear_duplicate(self) -> None:
        self.allow_duplicate = False
        self.duplicate_flight_id = None
        self.duplicate_flight_day = None
        self.duplicate_flight_route = None
        self.move_from_flight_id = None


_COLUMNS = ("id", "user_id", "chat_id", "step")


class Store:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.RLock()
        with self._lock, self._db:
            # O‘chirilgan ma’lumotlar fayl ichida qolib ketmasin.
            self._db.execute("PRAGMA secure_delete = ON")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS applications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    chat_id INTEGER NOT NULL,
                    step TEXT NOT NULL,
                    data TEXT NOT NULL DEFAULT '{}',
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS current_application (
                    user_id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admin_input (
                    admin_id INTEGER PRIMARY KEY, app_id INTEGER NOT NULL, field TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        self._db.close()

    def create(self, user_id: int, chat_id: int) -> Application:
        with self._lock, self._db:
            cursor = self._db.execute(
                "INSERT INTO applications (user_id, chat_id, step, updated_at) VALUES (?, ?, 'flight', ?)",
                (user_id, chat_id, time.time()),
            )
            app = Application(cursor.lastrowid, user_id, chat_id)
        self.save(app)
        self.set_current(user_id, app.id)
        return app

    def save(self, app: Application) -> None:
        data = {key: value for key, value in asdict(app).items() if key not in _COLUMNS}
        with self._lock, self._db:
            self._db.execute(
                "UPDATE applications SET step = ?, data = ?, updated_at = ? WHERE id = ?",
                (app.step, json.dumps(data, ensure_ascii=False), time.time(), app.id),
            )

    def _select(self, where: str, params: tuple = ()) -> list[Application]:
        with self._lock:
            rows = self._db.execute(
                f"SELECT id, user_id, chat_id, step, data FROM applications WHERE {where} ORDER BY id",
                params,
            ).fetchall()
        known = {item.name for item in fields(Application)}
        return [
            Application(*row[:4], **{k: v for k, v in json.loads(row[4]).items() if k in known})
            for row in rows
        ]

    def get(self, app_id: int) -> Application | None:
        found = self._select("id = ?", (app_id,))
        return found[0] if found else None

    def current(self, user_id: int) -> Application | None:
        with self._lock:
            row = self._db.execute(
                "SELECT app_id FROM current_application WHERE user_id = ?", (user_id,)
            ).fetchone()
        app = self.get(row[0]) if row else None
        return None if app is None or app.closed else app

    def set_current(self, user_id: int, app_id: int) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO current_application (user_id, app_id) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET app_id = excluded.app_id",
                (user_id, app_id),
            )

    def open_applications(self) -> list[Application]:
        return self._select("step NOT IN (?, ?)", CLOSED_STEPS)

    def activity(self, since: float) -> tuple[dict[str, int], list[tuple], list[tuple]]:
        """Ofis uchun shaxsiy ma’lumotsiz ko‘rinish: bosqichlar soni, oxirgi o‘zgarishlar, yopilganlar."""
        with self._lock:
            counts = dict(self._db.execute(
                "SELECT step, COUNT(*) FROM applications GROUP BY step"
            ).fetchall())
            recent = self._db.execute(
                "SELECT id, step, updated_at FROM applications ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()
            closed = self._db.execute(
                "SELECT step, updated_at FROM applications WHERE step IN (?, ?) AND updated_at >= ?",
                (*CLOSED_STEPS, since),
            ).fetchall()
        return counts, recent, closed

    def finish(self, app: Application, step: str) -> None:
        """Arizani yopadi va shaxsiy ma’lumotlarni o‘chiradi."""
        clean = Application(app.id, app.user_id, app.chat_id, step, sheet_number=app.sheet_number)
        self.save(clean)
        app.step = step

    def purge_stale(self, days: int, keep_steps: tuple[str, ...]) -> int:
        """Uzoq vaqt tashlab qo‘yilgan qoralamalarni yopadi."""
        limit = time.time() - days * 86400
        marks = ",".join("?" * (len(keep_steps) + len(CLOSED_STEPS)))
        stale = self._select(
            f"updated_at < ? AND step NOT IN ({marks})", (limit, *keep_steps, *CLOSED_STEPS)
        )
        for app in stale:
            self.finish(app, CANCELLED)
        return len(stale)

    # administratorning navbatdagi javobi --------------------------------------

    def set_admin_input(self, admin_id: int, app_id: int, name: str) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO admin_input (admin_id, app_id, field) VALUES (?, ?, ?) "
                "ON CONFLICT(admin_id) DO UPDATE SET app_id = excluded.app_id, field = excluded.field",
                (admin_id, app_id, name),
            )

    def admin_input(self, admin_id: int) -> tuple[int, str] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT app_id, field FROM admin_input WHERE admin_id = ?", (admin_id,)
            ).fetchone()
        return (row[0], row[1]) if row else None

    def clear_admin_input(self, admin_id: int) -> None:
        with self._lock, self._db:
            self._db.execute("DELETE FROM admin_input WHERE admin_id = ?", (admin_id,))
