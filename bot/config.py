"""Server sozlamalari. Token va kalitlar faqat .env yoki server muhitida turadi."""
from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .sheets import SheetNames

ROOT = Path(__file__).resolve().parent.parent


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    bot_token: str
    spreadsheet_id: str
    credentials: dict[str, Any]
    admin_ids: frozenset[int]
    database_path: Path
    sheet_names: SheetNames
    draft_days: int


def _spreadsheet_id(value: str) -> str:
    """To‘liq havola yoki faqat ID qabul qilinadi."""
    if "/spreadsheets/d/" in value:
        return value.split("/spreadsheets/d/", 1)[1].split("/", 1)[0]
    return value


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def _credentials(env: Mapping[str, str]) -> dict[str, Any]:
    try:
        if env.get("GOOGLE_CREDENTIALS_JSON"):
            return json.loads(env["GOOGLE_CREDENTIALS_JSON"])
        path = _path(env.get("GOOGLE_CREDENTIALS_FILE") or "credentials.json")
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ConfigError(f"Google kalit fayli topilmadi: {error.filename}") from error
    except json.JSONDecodeError as error:
        raise ConfigError("Google kaliti to‘g‘ri JSON emas.") from error


def load_config(env: Mapping[str, str] | None = None, *, need_bot: bool = True) -> Config:
    if env is None:
        load_dotenv(ROOT / ".env", encoding="utf-8-sig")
        env = os.environ
    token = env.get("BOT_TOKEN", "").strip()
    spreadsheet = _spreadsheet_id(env.get("SPREADSHEET_ID", "").strip())
    missing = [name for name, value in (("BOT_TOKEN", token if need_bot else "-"),
                                        ("SPREADSHEET_ID", spreadsheet)) if not value]
    if missing:
        raise ConfigError(f".env faylida to‘ldirilmagan: {', '.join(missing)}")
    raw_admins = [part for part in env.get("ADMIN_IDS", "").replace(";", ",").split(",") if part.strip()]
    if not all(part.strip().isdigit() for part in raw_admins):
        raise ConfigError("ADMIN_IDS faqat vergul bilan ajratilgan raqamlar bo‘lsin.")
    defaults = SheetNames()
    return Config(
        bot_token=token,
        spreadsheet_id=spreadsheet,
        credentials=_credentials(env),
        admin_ids=frozenset(int(part) for part in raw_admins),
        database_path=_path(env.get("DATABASE_PATH") or "data/arizalar.db"),
        sheet_names=SheetNames(
            lists=env.get("SHEET_ROYXATLAR") or defaults.lists,
            settings=env.get("SHEET_BOT_SOZLAMALARI") or defaults.settings,
            users=env.get("SHEET_BOT_FOYDALANUVCHILARI") or defaults.users,
        ),
        draft_days=int(env.get("DRAFT_DAYS") or 30),
    )
