"""aiogram bilan bog‘lovchi yupqa qatlam."""
from __future__ import annotations

import io
import logging

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import (
    BotCommand, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton,
    Message, ReplyKeyboardMarkup,
)

from .context import User
from .service import BotService
from .ui import Inline, Keyboard, Menu

log = logging.getLogger(__name__)

MESSAGE_LIMIT = 4000
FILE_LIMIT = 15 * 1024 * 1024

COMMANDS = [
    BotCommand(command="start", description="Bosh menyu"),
    BotCommand(command="bekor", description="Arizani bekor qilish"),
    BotCommand(command="id", description="Telegram ID raqamim"),
]


def to_markup(keyboard: Keyboard) -> InlineKeyboardMarkup | ReplyKeyboardMarkup | None:
    if isinstance(keyboard, Inline):
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=b.text, callback_data=b.data) for b in row]
            for row in keyboard.rows
        ])
    if isinstance(keyboard, Menu):
        rows = [[KeyboardButton(text=text) for text in row] for row in keyboard.rows]
        if keyboard.contact_button:
            rows.insert(0, [KeyboardButton(text=keyboard.contact_button, request_contact=True)])
        return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)
    return None


def split_text(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        if current and len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    return parts + [current] if current else parts


class TelegramMessenger:
    def __init__(self, bot: Bot):
        self.bot = bot

    async def send(self, chat_id: int, text: str, keyboard: Keyboard = None) -> None:
        parts = split_text(text)
        for number, part in enumerate(parts, start=1):
            markup = to_markup(keyboard) if number == len(parts) else None
            try:
                # parse_mode ishlatilmaydi: mijoz yozgan matn belgilash sifatida talqin qilinmaydi.
                await self.bot.send_message(chat_id, part, reply_markup=markup)
            except TelegramForbiddenError:
                log.warning("Xabar yetkazilmadi: foydalanuvchi botni bloklagan yoki /start bosmagan.")
                return
            except TelegramRetryAfter as error:
                log.warning("Telegram cheklovi: %s soniya kutish kerak.", error.retry_after)
                raise


def build_router(service: BotService) -> Router:
    router = Router()
    # Pasport ma’lumotlari guruhlarda yig‘ilmaydi.
    router.message.filter(F.chat.type == "private")

    def user_of(message: Message) -> User:
        return User(message.from_user.id, message.chat.id)

    @router.message(F.contact)
    async def on_contact(message: Message) -> None:
        await service.contact(user_of(message), message.contact.phone_number)

    @router.message(F.photo | F.document)
    async def on_photo(message: Message, bot: Bot) -> None:
        if message.photo:
            source = message.photo[-1]  # eng katta o‘lcham
        elif (message.document.mime_type or "").startswith("image/"):
            source = message.document
        else:
            await service.unsupported(user_of(message))
            return
        if (source.file_size or 0) > FILE_LIMIT:
            await message.answer("Fayl juda katta. 15 MB dan kichik rasm yuboring.")
            return

        async def download() -> bytes:
            buffer = io.BytesIO()  # faqat xotirada, diskka yozilmaydi
            await bot.download(source.file_id, destination=buffer)
            return buffer.getvalue()

        await service.photo(user_of(message), download)

    @router.message(F.text.startswith("/"))
    async def on_command(message: Message) -> None:
        words = message.text[1:].split()
        name = words[0].split("@")[0].lower() if words else ""
        await service.command(user_of(message), name)

    @router.message(F.text)
    async def on_text(message: Message) -> None:
        await service.text(user_of(message), message.text.strip())

    @router.message()
    async def on_other(message: Message) -> None:
        await service.unsupported(user_of(message))

    @router.callback_query()
    async def on_callback(query: CallbackQuery) -> None:
        if query.message is None or query.message.chat.type != "private":
            await query.answer()
            return
        user = User(query.from_user.id, query.message.chat.id)
        answer = None
        try:
            answer = await service.callback(user, query.data or "")
        finally:
            try:
                await query.answer(answer)
            except Exception as error:  # eskirgan so‘rovga javob berib bo‘lmaydi
                log.info("Tugma javobi yuborilmadi: %s", type(error).__name__)

    return router


def build_dispatcher(service: BotService) -> Dispatcher:
    dispatcher = Dispatcher()
    dispatcher.include_router(build_router(service))
    return dispatcher
