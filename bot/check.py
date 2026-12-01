"""Jadvalni tekshirish.

    python -m bot.check                    # faqat o‘qiydi, hech narsa yozmaydi
    python -m bot.check --bot-varaqlari    # ixtiyoriy ikkita bot varag‘ini qo‘shadi

Natijada mijozlarning shaxsiy ma’lumotlari chiqarilmaydi.
"""
from __future__ import annotations

import argparse
import sys
from datetime import date

from gspread.utils import ValueInputOption

from .config import ConfigError, load_config
from .formats import format_date, format_number, today_tashkent
from .gsheets import GSpreadBackend
from .sheets import (
    ALL_COLUMNS, INPUT_COLUMNS, SETTING_COLUMNS, USER_COLUMNS, SheetNames, SheetsError,
    SheetsRepository,
)

SETTING_ROWS = [
    ["Valyuta", "USD", "To‘lov summalari valyutasi"],
    ["Komissiya qoidasi", "admin",
     "admin — administrator kiritadi; bo‘sh — yozilmaydi; qat’iy — bir xil summa; "
     "foiz — to‘lashi kerak summadan foiz (faqat dollarda)"],
    ["Komissiya qiymati", "", "Faqat «qat’iy» (dollar) yoki «foiz» uchun"],
    ["Komissiya mijozga ko‘rsatilsin", "ha", "ha yoki yo‘q"],
    ["Kirish rejimi", "ochiq",
     "ochiq — hamma kiradi; yopiq — faqat «Bot foydalanuvchilari» varag‘idagilar"],
]


def bot_sheet_layouts(names: SheetNames) -> dict[str, list[list[str]]]:
    return {
        names.settings: [list(SETTING_COLUMNS.values()), *SETTING_ROWS],
        names.users: [list(USER_COLUMNS.values())],
    }


def create_bot_sheets(backend: GSpreadBackend, names: SheetNames) -> None:
    """Faqat yo‘q varaqni qo‘shadi. Mavjud varaqlarga tegmaydi."""
    spreadsheet = backend.spreadsheet
    existing = {sheet.title for sheet in spreadsheet.worksheets()}
    for title, rows in bot_sheet_layouts(names).items():
        if title in existing:
            print(f"= «{title}» mavjud, o‘zgartirilmadi.")
            continue
        worksheet = spreadsheet.add_worksheet(title=title, rows=200, cols=max(len(rows[0]), 5))
        worksheet.update(values=rows, range_name="A1", value_input_option=ValueInputOption.raw)
        worksheet.freeze(rows=1)
        worksheet.format("1:1", {"textFormat": {"bold": True}})
        print(f"+ «{title}» qo‘shildi.")


def describe(repo: SheetsRepository, today: date) -> list[str]:
    workbook = repo.workbook()
    lines = [f"Reys varaqlari: {len(workbook.tabs)} ta"]
    for tab in workbook.tabs:
        if tab.problem:
            lines.append(f"  ✗ {tab.problem}")
            continue
        automatic = ", ".join(sorted(ALL_COLUMNS[key] for key in tab.automatic_columns())) or "yo‘q"
        when = format_date(tab.date) if tab.date else "sana yo‘q"
        free = tab.free_row()
        lines.append(
            f"  • «{tab.info.title}»: {when}, {tab.route or 'yo‘nalish yo‘q'}; "
            f"sarlavha {tab.header_row}-qatorda, oxirgi qator {tab.last_row}, "
            f"birinchi bo‘sh qator {free or 'yo‘q'}, mijozlar {len(tab.customers())}; "
            f"formulali: {automatic}"
        )
        blocked = [
            ALL_COLUMNS[key] for key in INPUT_COLUMNS
            if free and str(tab.formula(free, key)).startswith("=")
        ]
        if blocked:
            lines.append(
                f"    ✗ Kiritish ustunida formula bor, bot yozolmaydi: {', '.join(blocked)}"
            )
    open_flights = repo.open_flights(today)
    lines.append(f"Ochiq reyslar: {len(open_flights)} ta")
    if workbook.tabs:
        options = repo.options(open_flights[0].id if open_flights else None)
        commissions = ", ".join(format_number(v) for v in options.commissions) or "ro‘yxat yo‘q"
        lines += [
            f"Manba turlari: {', '.join(options.source_types)}",
            f"Chiqish shaharlari: {', '.join(options.departures)}",
            f"Komissiya variantlari: {commissions}",
        ]
    lines += [f"Manba nomlari ({kind}): {len(names)} ta" for kind, names in repo.sources().items()]
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Google Sheets jadvalini tekshirish")
    parser.add_argument(
        "--bot-varaqlari", action="store_true",
        help="«Bot sozlamalari» va «Bot foydalanuvchilari» varaqlarini qo‘shish",
    )
    options = parser.parse_args()
    today = today_tashkent()
    try:
        config = load_config(need_bot=False)
        backend = GSpreadBackend(config.spreadsheet_id, config.credentials)
        repo = SheetsRepository(backend, config.sheet_names)
        if options.bot_varaqlari:
            create_bot_sheets(backend, config.sheet_names)
        problems = repo.check_structure()
        print("\n".join(describe(repo, today)))
        for note in repo.notes(today):
            print(f"ℹ️ {note}")
    except (ConfigError, SheetsError) as error:
        print(f"Xato: {error}")
        return 1
    except Exception as error:  # gspread xatosini tushunarli ko‘rsatamiz
        print(f"Xato: {type(error).__name__}. Jadval ID, kalit va ulashish ruxsatini tekshiring.")
        return 1
    if problems:
        print("Muammolar:")
        for problem in problems:
            print(f"  • {problem}")
        return 1
    print("✅ Jadval tuzilishi to‘g‘ri.")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
