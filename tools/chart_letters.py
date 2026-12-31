"""Буквы для графиков колонки: рисует их на ПК, чтобы ей самой не нужен был ни Pillow, ни файл шрифта.

    python tools/chart_letters.py DejaVuSans.ttf DejaVuSans-Bold.ttf

Пишет ``assets/chart/letters.bin``: сжатые вместе опись (JSON: размер → высота строки и для каждой буквы — где она лежит,
ширина и шаг) и сами буквы, байт на точку — насколько она закрашена. Шрифт — DejaVu, лицензия лежит рядом."""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

#: Подписи, заголовки графиков и название всей картинки: размер → жирные ли.
SIZES = {21: False, 26: True, 36: True}
LETTERS = ("абвгдеёжзийклмнопрстуфхцчшщъыьэюяАБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ0123456789"
           "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ .,:;/%°·–—+-()«»?!№<>=")


def drawn(font: "ImageFont.FreeTypeFont") -> tuple:
    """Высота строки, опись букв и их точки."""
    rise, fall = font.getmetrics()
    listed, dots = {}, b""
    for letter in LETTERS:
        step, (left, _, right, _) = round(font.getlength(letter)), font.getbbox(letter)
        wide = max(step, right) - min(0, left)
        shot = Image.new("L", (wide, rise + fall))
        ImageDraw.Draw(shot).text((-min(0, left), 0), letter, 255, font)
        listed[letter] = len(dots), wide, step
        dots += bytes(level // 17 * 17 for level in shot.tobytes())  # шестнадцати ступеней глазу хватает
    return rise + fall, listed, dots


def main() -> None:
    plain, bold = sys.argv[1:3]
    book, body = {}, b""
    for size, heavy in SIZES.items():
        high, listed, dots = drawn(ImageFont.truetype(bold if heavy else plain, size))
        book[size] = {"high": high, "at": len(body), "letters": listed}
        body += dots
    told = json.dumps(book, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = Path(__file__).resolve().parents[1] / "assets" / "chart" / "letters.bin"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(zlib.compress(struct.pack("!I", len(told)) + told + body, 9))
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
