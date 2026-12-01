"""Railway «Raw Editor» uchun o‘zgaruvchilarni nusxalash xotirasiga soladi (Windows).

    python railway_nusxa.py              # nusxalaydi
    python railway_nusxa.py --tekshir    # faqat tekshiradi, nusxalamaydi
    python railway_nusxa.py --korsat     # vaqtincha faylni Notepad’da ochadi, keyin o‘chiradi

Qiymatlar terminalga chiqarilmaydi. Faqat «--korsat» ularni vaqtincha faylga yozadi.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from bot.config import ConfigError, load_config


def main() -> int:
    try:
        config = load_config()
    except ConfigError as error:
        print(f"Xato: {error}")
        return 1
    if not config.admin_ids:
        print("Xato: .env faylida ADMIN_IDS bo‘sh.")
        return 1
    variables = {
        "BOT_TOKEN": config.bot_token,
        "SPREADSHEET_ID": config.spreadsheet_id,
        "ADMIN_IDS": ",".join(str(item) for item in sorted(config.admin_ids)),
        "DATABASE_PATH": "/data/arizalar.db",
        "GOOGLE_CREDENTIALS_JSON": json.dumps(config.credentials, separators=(",", ":")),
    }
    print("Tayyor o‘zgaruvchilar: " + ", ".join(variables))
    if "--tekshir" in sys.argv:
        return 0
    if "--korsat" in sys.argv:
        path = Path(__file__).with_name("railway-maxfiy.json")
        try:
            path.write_text(json.dumps(variables, indent=2), encoding="ascii")
            subprocess.Popen(["notepad", str(path)])
            input(
                "Notepad’da Ctrl+A, Ctrl+C bosing va Railway’ga joylang.\n"
                "Tugatgach, Notepad’ni yopib, shu yerda Enter bosing (fayl o‘chiriladi)..."
            )
        finally:
            path.unlink(missing_ok=True)
            print("Maxfiy fayl o‘chirildi.")
        return 0
    # json.dumps natijasi faqat ASCII, shuning uchun clip.exe buzmaydi.
    subprocess.run(["clip"], input=json.dumps(variables, indent=2).encode("ascii"), check=True)
    print("✅ Nusxalandi. Railway → Ace → Variables → Raw Editor → JSON, so‘ng Ctrl+V.")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
