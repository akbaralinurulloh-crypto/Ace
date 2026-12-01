"""📊 Statistika va 💰 Komissiyalar. Hamma raqam jadvaldagi yozuvlardan olinadi.

Jadvalda kerakli ma’lumot bo‘lmasa, tegishli ko‘rsatkich chiqarilmaydi.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any

from .formats import format_date, format_money, format_number, parse_cell_date, parse_cell_money
from .sheets import Flight, Table


def _text(value: object) -> str:
    return "" if value is None else str(value).strip()


def _customers(table: Table) -> list[dict[str, Any]]:
    return [
        row for _, row in table.rows
        if any(_text(row.get(key)) for key in ("first_name", "last_name", "passport_no"))
    ]


def _flight_label(row: dict[str, Any], flights: dict[str, Flight]) -> str | None:
    when = parse_cell_date(row.get("flight_date"))
    date_text = format_date(when) if when else _text(row.get("flight_date"))
    if not date_text:
        return None
    flight = flights.get(_text(row.get("flight_id")))
    return f"{date_text} ({flight.route})" if flight else date_text


def _amounts(rows: list[dict[str, Any]], key: str) -> tuple[list[Decimal], int]:
    """(o‘qilgan summalar, to‘ldirilgan, lekin o‘qib bo‘lmagan kataklar soni)."""
    values, unreadable = [], 0
    for row in rows:
        number = parse_cell_money(row.get(key))
        if number is not None:
            values.append(number)
        elif _text(row.get(key)):
            unreadable += 1
    return values, unreadable


def _unreadable_note(count: int) -> list[str]:
    return [f"   ⚠️ {count} ta qatordagi summa o‘qilmadi va hisobga kirmadi."] if count else []


def _date_order(label: str) -> tuple:
    when = parse_cell_date(label[:10])
    return (0, when.toordinal(), label) if when else (1, 0, label)


def statistics_text(table: Table, flights: list[Flight], currency: str) -> str:
    rows = _customers(table)
    by_id = {flight.id: flight for flight in flights}
    lines = ["📊 Statistika", "", f"👥 Jami mijozlar: {len(rows)}"]
    if not rows:
        return "\n".join(lines)

    per_flight = Counter(label for row in rows if (label := _flight_label(row, by_id)))
    if per_flight:
        lines += ["", "✈️ Reyslar bo‘yicha:"]
        lines += [f"• {label}: {per_flight[label]} ta" for label in sorted(per_flight, key=_date_order)]

    paid, bad_paid = _amounts(rows, "paid")
    if paid:
        lines += ["", f"💵 To‘langan summa: {format_money(sum(paid), currency)}"]
        lines += _unreadable_note(bad_paid)

    remaining, bad_remaining = _amounts(rows, "remaining")
    if remaining:
        debt = sum((value for value in remaining if value > 0), Decimal(0))
        over = -sum((value for value in remaining if value < 0), Decimal(0))
        lines += ["", f"🧾 Qolgan summa: {format_money(debt, currency)}"]
        if over:
            lines.append(f"↩️ Ortiqcha to‘lov: {format_money(over, currency)}")
        lines += _unreadable_note(bad_remaining)

    sources: defaultdict[str, Counter] = defaultdict(Counter)
    for row in rows:
        kind, name = _text(row.get("source_type")), _text(row.get("source_name"))
        if kind or name:
            sources[kind or "Turi ko‘rsatilmagan"][name or "Nomi ko‘rsatilmagan"] += 1
    if sources:
        lines += ["", "🏷 Manba bo‘yicha:"]
        for kind, names in sorted(sources.items(), key=lambda item: -sum(item[1].values())):
            lines.append(f"• {kind}: {sum(names.values())} ta")
            lines += [f"   – {name}: {count} ta" for name, count in names.most_common()]
    return "\n".join(lines)


def commissions_text(table: Table, flights: list[Flight]) -> str:
    rows = _customers(table)
    by_id = {flight.id: flight for flight in flights}
    filled = [(row, value) for row in rows
              if (value := parse_cell_money(row.get("commission"))) is not None]
    _, unreadable = _amounts(rows, "commission")
    if not filled:
        return "\n".join(["💰 Komissiyalar", "", "Jadvalda komissiya ma’lumoti yo‘q.",
                          *_unreadable_note(unreadable)])

    by_source: defaultdict[str, Decimal] = defaultdict(Decimal)
    by_flight: defaultdict[str, Decimal] = defaultdict(Decimal)
    for row, value in filled:
        source = " — ".join(
            part for part in (_text(row.get("source_type")), _text(row.get("source_name"))) if part
        )
        if source:
            by_source[source] += value
        if label := _flight_label(row, by_id):
            by_flight[label] += value

    total = sum(value for _, value in filled)
    lines = ["💰 Komissiyalar", "", f"Jami: {format_number(total)} $ ({len(filled)} ta yozuv)"]
    empty = len(rows) - len(filled) - unreadable
    if empty:
        lines.append(f"Komissiyasi bo‘sh yozuvlar: {empty} ta")
    lines += _unreadable_note(unreadable)
    if by_source:
        lines += ["", "🏷 Manba bo‘yicha:"]
        lines += [f"• {name}: {format_number(value)} $"
                  for name, value in sorted(by_source.items(), key=lambda item: -item[1])]
    if by_flight:
        lines += ["", "✈️ Reyslar bo‘yicha:"]
        lines += [f"• {label}: {format_number(by_flight[label])} $"
                  for label in sorted(by_flight, key=_date_order)]
    return "\n".join(lines)
