"""Pasportning mashina o‘qiydigan hududi (MRZ, ICAO 9303 TD3) tahlili.

Qoida: nazorat raqami to‘g‘ri chiqmagan qiymat «o‘qilmagan» hisoblanadi.
Hech qaysi qiymat taxmin bilan to‘ldirilmaydi.

Ism va familiyada nazorat raqami yo‘q, shuning uchun ularni mijoz baribir
tasdiqlaydi.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

_TO_DIGIT = str.maketrans("OQDILZSBG", "000112586")
_TO_LETTER = str.maketrans("012586", "OIZSBG")
_FILLER_LOOKALIKES = {"«": "<<", "‹": "<", "〈": "<", "⟨": "<", "＜": "<", "く": "<"}

LINE_LENGTH = 44


@dataclass
class MrzResult:
    last_name: str | None = None
    first_name: str | None = None
    birth_date: date | None = None
    passport_no: str | None = None

    @property
    def verified(self) -> bool:
        """Nazorat raqami bilan tekshiriladigan qatorni o‘qidikmi?"""
        return self.passport_no is not None and self.birth_date is not None

    @property
    def complete(self) -> bool:
        return self.verified and self.first_name is not None and self.last_name is not None


def check_digit(value: str) -> int:
    total = 0
    for index, char in enumerate(value):
        if char.isdigit():
            number = int(char)
        elif char == "<":
            number = 0
        else:
            number = ord(char) - ord("A") + 10
        total += number * (7, 3, 1)[index % 3]
    return total % 10


def normalize_line(text: str) -> str:
    value = text.upper()
    for source, target in _FILLER_LOOKALIKES.items():
        value = value.replace(source, target)
    return re.sub(r"[^A-Z0-9<]", "", value)


def _matches(field: str, digit: str) -> bool:
    return digit.isdigit() and check_digit(field) == int(digit)


def _birth_date(value: str, today: date) -> date | None:
    year, month, day = int(value[:2]), int(value[2:4]), int(value[4:6])
    for century in (2000, 1900):
        try:
            candidate = date(century + year, month, day)
        except ValueError:
            continue
        if candidate <= today:
            return candidate
    return None


def parse_second_line(line: str, today: date) -> tuple[str, date] | None:
    """Ikkinchi qatordan (pasport raqami, tug‘ilgan sana).

    Pasport raqami, tug‘ilgan sana va amal qilish muddatining uchala nazorat
    raqami ham mos kelishi shart.
    """
    for offset in range(4):
        part = line[offset:]
        if len(part) < 28:
            break
        number_raw, number_check = part[0:9], part[9].translate(_TO_DIGIT)
        nationality = part[10:13].translate(_TO_LETTER)
        birth = part[13:19].translate(_TO_DIGIT)
        birth_check = part[19].translate(_TO_DIGIT)
        sex = part[20]
        expiry = part[21:27].translate(_TO_DIGIT)
        expiry_check = part[27].translate(_TO_DIGIT)

        if sex not in "MF<" or not re.fullmatch(r"[A-Z<]{3}", nationality):
            continue
        if not (birth.isdigit() and expiry.isdigit()):
            continue
        if not (_matches(birth, birth_check) and _matches(expiry, expiry_check)):
            continue

        if nationality == "UZB":
            # O‘zbekiston pasporti: 2 ta harf va 7 ta raqam.
            fixed = number_raw[:2].translate(_TO_LETTER) + number_raw[2:].translate(_TO_DIGIT)
            candidates = [fixed] if re.fullmatch(r"[A-Z]{2}\d{7}", fixed) else []
        else:
            candidates = [number_raw]

        for candidate in candidates:
            number = candidate.rstrip("<")
            if len(number) < 5 or "<" in number or not _matches(candidate, number_check):
                continue
            born = _birth_date(birth, today)
            if born is not None:
                return number, born
    return None


def parse_first_line(line: str) -> tuple[str | None, str | None] | None:
    """Birinchi qatordan (familiya, ism). Ishonchsiz bo‘lak None bo‘ladi."""
    match = re.search(r"P[A-Z<][A-Z0-9<]{3}", line[:8])
    if not match:
        return None
    start = match.start()
    names = line[start + 5:].translate(_TO_LETTER)
    if "<<" not in names:
        return None
    surname_part, rest = names.split("<<", 1)
    given_part = rest.split("<<")[0]
    # Ismdan keyin to‘ldiruvchi belgi ko‘rinmasa, qator kesilgan bo‘lishi mumkin.
    terminated = "<" in rest or len(line) - start >= LINE_LENGTH - 1

    tokens = [token for token in given_part.split("<") if token]
    while tokens and re.fullmatch(r"[KCL]+", tokens[-1]):
        tokens.pop()
    if tokens:
        tokens[-1] = re.sub(r"[KCL]{3,}$", "", tokens[-1])

    surname = " ".join(token for token in surname_part.split("<") if token)
    # Faqat ismning o‘zi olinadi: undan keyingi bo‘laklar (otasining ismi) yozilmaydi.
    given = tokens[0] if terminated and tokens else ""
    valid = re.compile(r"[A-Z]+(?: [A-Z]+)*")
    return (
        surname if valid.fullmatch(surname) else None,
        given if valid.fullmatch(given) else None,
    )


def parse_mrz(lines: list[str], today: date) -> MrzResult:
    result = MrzResult()
    for raw in lines:
        line = normalize_line(raw)
        if not result.verified and len(line) >= 28:
            second = parse_second_line(line, today)
            if second:
                result.passport_no, result.birth_date = second
                continue
        if result.first_name is None or result.last_name is None:
            if len(line) >= 10 and "<" in line:
                first = parse_first_line(line)
                if first:
                    result.last_name = result.last_name or first[0]
                    result.first_name = result.first_name or first[1]
    return result
