"""Botni ishga tushirish: python -m bot"""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot

from .config import ConfigError, load_config
from .context import Context
from .gsheets import GSpreadBackend
from .logsafe import setup_logging
from .ocr import PassportReader
from .service import BotService
from .sheets import SheetsError, SheetsRepository
from .storage import Store
from .telegram_app import COMMANDS, TelegramMessenger, build_dispatcher

log = logging.getLogger("bot")


async def _daily_purge(service: BotService, days: int) -> None:
    while True:
        removed = service.purge(days)
        if removed:
            log.info("%s ta eski qoralama o‘chirildi.", removed)
        await asyncio.sleep(24 * 3600)


async def main() -> None:
    setup_logging()
    config = load_config()
    store = Store(config.database_path)
    repo = SheetsRepository(
        GSpreadBackend(config.spreadsheet_id, config.credentials), config.sheet_names
    )
    reader = PassportReader()
    reader.warm_up()

    bot = Bot(config.bot_token)
    context = Context(repo=repo, store=store, messenger=TelegramMessenger(bot),
                      reader=reader, admin_ids=config.admin_ids)
    service = BotService(context)
    purge = None
    try:
        await bot.set_my_commands(COMMANDS)
        if not config.admin_ids:
            log.warning("ADMIN_IDS bo‘sh: bot sozlash rejimida, faqat Telegram ID ni aytadi.")
        try:
            problems = await context.run(repo.check_structure)
        except SheetsError as error:
            problems = [str(error)]
        if problems:
            for problem in problems:
                log.error("Jadval: %s", problem)
            await context.notify_admins("⚠️ Jadvalda muammolar:\n• " + "\n• ".join(problems))
        await service.recover()
        purge = asyncio.create_task(_daily_purge(service, config.draft_days))
        log.info("Bot ishga tushdi.")
        await build_dispatcher(service).start_polling(bot)
    finally:
        if purge:
            purge.cancel()
        await bot.session.close()
        store.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except ConfigError as error:
        sys.exit(f"Sozlash xatosi: {error}")
    except KeyboardInterrupt:
        pass
