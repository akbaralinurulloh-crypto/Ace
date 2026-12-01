"""Jurnalga pasport raqami, telefon, sana va token to‘liq tushmasligi uchun."""
from __future__ import annotations

import logging
import re

_RULES = (
    (re.compile(r"\d{6,}:[A-Za-z0-9_-]{30,}"), "<token>"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
     "<kalit>"),
    # MRZ qatori
    (re.compile(r"[A-Z0-9<]*<<[A-Z0-9<]{3,}"), "<mrz>"),
    (re.compile(r"\b([A-Za-z]{2})\s?\d{5}(\d{2})\b"), r"\1*****\2"),
    (re.compile(r"\+?\b\d{7,13}(\d{2})\b"), r"*******\1"),
    (re.compile(r"\b\d{2}\.\d{2}\.(?:19|20)\d{2}\b"), "**.**.****"),
)


def redact(text: str) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # Tayyor matn, shu jumladan xato izi ham tozalanadi.
        return redact(super().format(record))


def setup_logging(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.basicConfig(level=level, handlers=[handler], force=True)
