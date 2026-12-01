"""Haqiqiy OCR modeli bilan, sun’iy chizilgan pasport rasmlarida sinov.

Bu haqiqiy telefon suratlarining o‘rnini bosmaydi.
"""
import io
from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from bot.mrz import check_digit
from bot.ocr import PassportReader

from .fakes import TODAY

FONTS = [Path(r"C:\Windows\Fonts\consola.ttf"), Path(r"C:\Windows\Fonts\cour.ttf"),
         Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf")]


def passport_image(font_path: Path) -> Image.Image:
    number, born, expiry = "AA1234567", "900812", "330101"
    first = "P<UZBTESTOV<<SINOV".ljust(44, "<")
    second = (f"{number}{check_digit(number)}UZB{born}{check_digit(born)}M"
              f"{expiry}{check_digit(expiry)}").ljust(42, "<") + "00"
    image = Image.new("RGB", (1250, 860), (232, 228, 214))
    draw = ImageDraw.Draw(image)
    label = ImageFont.truetype(str(font_path), 26)
    for y, text in ((40, "SINOV NAMUNASI / SPECIMEN"), (170, "TESTOV"), (250, "SINOV"),
                    (330, "12.08.1990"), (410, "AA1234567")):
        draw.text((430, y), text, fill=(30, 30, 30), font=label)
    draw.rectangle((70, 150, 350, 520), outline=(90, 90, 90), width=3)
    size = 40
    mono = ImageFont.truetype(str(font_path), size)
    while mono.getlength(second) > 1130:
        size -= 1
        mono = ImageFont.truetype(str(font_path), size)
    draw.text((60, 690), first, fill=(15, 15, 15), font=mono)
    draw.text((60, 755), second, fill=(15, 15, 15), font=mono)
    return image


def as_jpeg(image: Image.Image, quality: int = 90) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def reader():
    return PassportReader()


@pytest.fixture(scope="module", params=[path for path in FONTS if path.exists()], ids=lambda p: p.stem)
def image(request):
    return passport_image(request.param)


def assert_correct(result):
    data = result.data
    assert (data.passport_no, data.birth_date) == ("AA1234567", date(1990, 8, 12))
    assert (data.last_name, data.first_name) == ("TESTOV", "SINOV")


def test_clean_image(reader, image):
    assert_correct(reader.read(as_jpeg(image), TODAY))


def test_telegram_like_compressed_and_slightly_tilted(reader, image):
    tilted = image.rotate(2, expand=True, fillcolor=(70, 60, 50))
    tilted.thumbnail((1280, 1280))
    assert_correct(reader.read(as_jpeg(tilted, 70), TODAY))


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_image(reader, image, angle):
    assert_correct(reader.read(as_jpeg(image.rotate(angle, expand=True)), TODAY))


@pytest.mark.parametrize("spoil, problems", [
    (lambda im: im.filter(ImageFilter.GaussianBlur(9)), {"blurry", "no_mrz"}),
    # 4% yorug‘likdagi rasm ham o‘qiladi, shuning uchun butunlay qora rasm olinadi.
    (lambda im: ImageEnhance.Brightness(im).enhance(0.0), {"dark"}),
    (lambda im: im.crop((0, 0, im.width, 640)), {"no_mrz", "blurry"}),  # MRZ kesilgan
])
def test_unreadable_images_give_no_values(reader, image, spoil, problems):
    result = reader.read(as_jpeg(spoil(image)), TODAY)
    assert not result.data.verified and result.data.passport_no is None
    assert result.problem in problems


def test_not_an_image(reader):
    assert reader.read(b"bu rasm emas", TODAY).problem == "bad_file"
