"""Barcha oqimlar uchun umumiy bog‘liqliklar."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .formats import today_tashkent
from .ocr import PassportReader
from .sheets import Settings, SheetsRepository
from .storage import Store
from .ui import Keyboard, Messenger

log = logging.getLogger(__name__)

ALERT_INTERVAL_SECONDS = 600


@dataclass(frozen=True)
class User:
    id: int
    chat_id: int


@dataclass
class Context:
    repo: SheetsRepository
    store: Store
    messenger: Messenger
    reader: PassportReader
    admin_ids: frozenset[int]
    today: Callable[[], date] = today_tashkent
    clock: Callable[[], float] = time.monotonic
    # Bitta foydalanuvchining arizasi bir vaqtda ikki marta o‘zgarmasin.
    locks: defaultdict[int, asyncio.Lock] = field(default_factory=lambda: defaultdict(asyncio.Lock))
    ocr_slots: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(2))
    _alerted: dict[str, float] = field(default_factory=dict)

    async def run(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Bloklaydigan chaqiruvni alohida oqimda bajaradi."""
        return await asyncio.to_thread(function, *args, **kwargs)

    async def settings(self) -> Settings:
        return await self.run(self.repo.settings)

    async def send(self, chat_id: int, text: str, keyboard: Keyboard = None) -> None:
        await self.messenger.send(chat_id, text, keyboard)

    async def notify_admins(self, text: str, keyboard: Keyboard = None) -> None:
        for admin_id in sorted(self.admin_ids):
            try:
                await self.messenger.send(admin_id, text, keyboard)
            except Exception as error:  # bitta admin tufayli qolganlari xabarsiz qolmasin
                log.error("Administratorga xabar yuborilmadi: %s", type(error).__name__)

    async def alert_admins(self, key: str, text: str) -> None:
        """Takrorlanadigan xato haqida 10 daqiqada ko‘pi bilan bir marta xabar beradi."""
        now = self.clock()
        if key in self._alerted and now - self._alerted[key] < ALERT_INTERVAL_SECONDS:
            return
        self._alerted[key] = now
        await self.notify_admins(text)
