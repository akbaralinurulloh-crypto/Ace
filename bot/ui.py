"""Telegram kutubxonasiga bog‘liq bo‘lmagan tugma va xabar turlari."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Button:
    text: str
    data: str


@dataclass(frozen=True)
class Inline:
    rows: list[list[Button]]


@dataclass(frozen=True)
class Menu:
    rows: list[list[str]]
    contact_button: str | None = None


Keyboard = Inline | Menu | None


class Messenger(Protocol):
    async def send(self, chat_id: int, text: str, keyboard: Keyboard = None) -> None: ...


BTN_FLIGHTS = "🗂 Reyslar"
BTN_ADD = "➕ Mijoz qo‘shish"
BTN_STATS = "📊 Statistika"
BTN_COMMISSIONS = "💰 Komissiyalar"
BTN_CANCEL = "❌ Bekor qilish"
BTN_CONTACT = "📱 Telefon raqamimni ulashish"

MENU_BUTTONS = (BTN_FLIGHTS, BTN_ADD, BTN_STATS, BTN_COMMISSIONS)
MAIN_MENU = Menu([[BTN_FLIGHTS, BTN_ADD], [BTN_STATS, BTN_COMMISSIONS]])
PHONE_MENU = Menu([[BTN_CANCEL]], contact_button=BTN_CONTACT)
