"""Pasport rasmini shu serverning o‘zida o‘qish (RapidOCR, ONNX).

Rasm hech qanday tashqi xizmatga yuborilmaydi va diskka yozilmaydi: u faqat
xotirada ishlanadi va funksiya tugagach yo‘qoladi. OCR modellari kutubxona
paketi bilan birga o‘rnatiladi.
"""
from __future__ import annotations

import io
import logging
import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import numpy as np
from PIL import Image, ImageOps

from .mrz import MrzResult, normalize_line, parse_mrz

log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = 40_000_000

MAX_SIDE = 2200
MIN_SIDE = 400


@dataclass
class PassportRead:
    data: MrzResult
    # "bad_file" | "too_small" | "dark" | "blurry" | "no_mrz" | None
    problem: str | None = None


def _load(content: bytes) -> Image.Image:
    with Image.open(io.BytesIO(content)) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    if max(image.size) > MAX_SIDE:
        image.thumbnail((MAX_SIDE, MAX_SIDE))
    return image


def _quality_problem(image: Image.Image) -> str | None:
    """O‘qib bo‘lmaganda foydalanuvchiga aniqroq maslahat berish uchun."""
    gray = image.convert("L")
    gray.thumbnail((1000, 1000))
    pixels = np.asarray(gray, dtype=np.float32)
    if pixels.mean() < 60:
        return "dark"
    laplacian = (
        pixels[:-2, 1:-1] + pixels[2:, 1:-1] + pixels[1:-1, :-2] + pixels[1:-1, 2:]
        - 4 * pixels[1:-1, 1:-1]
    )
    if laplacian.var() < 40:
        return "blurry"
    return None


def _bottom_part(image: Image.Image) -> Image.Image:
    part = image.crop((0, int(image.height * 0.5), image.width, image.height))
    if part.width < 1600:
        scale = 1600 / part.width
        part = part.resize((1600, max(1, int(part.height * scale))), Image.LANCZOS)
    return part


def _variants(image: Image.Image) -> Iterator[Image.Image]:
    yield image
    bottom = _bottom_part(image)
    yield bottom
    yield ImageOps.autocontrast(bottom.convert("L"), cutoff=1).convert("RGB")


def merge_rows(boxes, texts) -> list[str]:
    """Bir qatorga tushgan bo‘laklarni chapdan o‘ngga birlashtiradi."""
    items = []
    for box, text in zip(boxes, texts):
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        items.append((sum(ys) / len(ys), max(ys) - min(ys), min(xs), text))
    rows: list[list[tuple]] = []
    for item in sorted(items):
        if rows:
            previous = rows[-1][-1]
            if abs(item[0] - previous[0]) < 0.6 * min(item[1], previous[1]):
                rows[-1].append(item)
                continue
        rows.append([item])
    merged = ["".join(part[3] for part in sorted(row, key=lambda part: part[2])) for row in rows]
    # Birlashtirish xato bo‘lsa ham, bo‘laklarning o‘zi tekshirilsin.
    return merged + [text for text in texts if text not in merged]


def _mostly_vertical(boxes) -> bool:
    tall = 0
    for box in boxes:
        xs = [float(point[0]) for point in box]
        ys = [float(point[1]) for point in box]
        tall += (max(ys) - min(ys)) > 1.5 * (max(xs) - min(xs))
    return tall * 2 > len(boxes)


def _looks_like_mrz(lines: list[str]) -> bool:
    return any(len(line) >= 25 and line.count("<") >= 3 for line in map(normalize_line, lines))


class PassportReader:
    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.Lock()

    def warm_up(self) -> None:
        self._get_engine()

    def _get_engine(self):
        with self._lock:
            if self._engine is None:
                from rapidocr import RapidOCR

                self._engine = RapidOCR(params={
                    "Global.log_level": "error",
                    # Juda ko‘p oqim ishni sekinlashtiradi.
                    "EngineConfig.onnxruntime.intra_op_num_threads": min(8, os.cpu_count() or 1),
                })
            return self._engine

    def _recognize(self, image: Image.Image) -> tuple[list[str], bool]:
        """(matn qatorlari, matn asosan tik joylashganmi)."""
        output = self._get_engine()(np.asarray(image))
        if output.boxes is None or output.txts is None:
            return [], False
        return merge_rows(output.boxes, output.txts), _mostly_vertical(output.boxes)

    def read(self, content: bytes, today: date) -> PassportRead:
        try:
            image = _load(content)
        except (OSError, ValueError, Image.DecompressionBombError):
            return PassportRead(MrzResult(), "bad_file")
        if min(image.size) < MIN_SIDE:
            return PassportRead(MrzResult(), "too_small")

        # Turli variantlardan topilgan qismlar bitta natijaga yig‘iladi.
        best = MrzResult()

        def collect(lines: list[str]) -> bool:
            result = parse_mrz(lines, today)
            if result.verified and not best.verified:
                best.passport_no, best.birth_date = result.passport_no, result.birth_date
            best.first_name = best.first_name or result.first_name
            best.last_name = best.last_name or result.last_name
            return best.complete

        first_lines, vertical = self._recognize(image)
        if collect(first_lines):
            return PassportRead(best)
        # Matn tik bo‘lsa rasm yonboshlagan, aks holda to‘g‘ri yoki teskari.
        for angle in (90, 270) if vertical else (0, 180):
            rotated = image if angle == 0 else image.rotate(angle, expand=True)
            for number, variant in enumerate(_variants(rotated)):
                if angle == 0 and number == 0:
                    continue  # yuqorida o‘qilgan
                lines, _ = self._recognize(variant)
                if collect(lines):
                    return PassportRead(best)
                # Aylantirilgan rasmda MRZ umuman ko‘rinmasa, qolgan variantlar shart emas.
                if angle != 0 and number == 0 and not _looks_like_mrz(lines):
                    break
            if best.verified:
                return PassportRead(best)
        if best.verified:
            return PassportRead(best)
        return PassportRead(MrzResult(), _quality_problem(image) or "no_mrz")
