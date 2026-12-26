#!/usr/bin/env python3
"""Набор фигурок лампы — ``assets/lamp/figures.txt`` (#5119 в rob_box_project).

Рисунки — Fluent Emoji Flat (Microsoft, лицензия MIT), пакет ``@iconify-json/fluent-emoji-flat``: ``icons.json`` и
``chars.json``. Каждый переведён в точки в четырёх размерах: от крошки до рисунка во всю лампу. Чего там нет — флаги
стран — эмодзи SerenityOS: рисованы от руки, 10 точек в высоту, лицензия BSD-2-Clause (каталог ``Base/res/emoji`` из
https://github.com/SerenityOS/serenity). Кого эмодзи не удались, нарисованы здесь же (:data:`DRAWN`). Русские имена —
Unicode CLDR (``common`` из https://github.com/unicode-org/cldr, release-46), порядок и группы —
https://unicode.org/Public/emoji/16.0/emoji-test.txt; лицензия обоих — Unicode-3.0.

    python tools/lamp_figures.py fluent-emoji-flat serenity/Base/res/emoji cldr/common emoji-test.txt \\
        assets/lamp/figures.txt

Строка набора: ``dragon|дракон,огнедышащий|0a8c1e ffd200|..AA../.AoBA.|0a8c1e|...`` — имя для модели, имена для
человека, цвета A, B, … и ряды точек самого мелкого рисунка, потом то же для тех, что крупнее. ``.`` — пусто, ``o`` —
глаз: он тёмный и умеет закрываться, ``x`` — прорезь: рот, окно. Нужны numpy, Pillow и resvg-py; колонке — нет.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
import xml.etree.ElementTree as ElementTree
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Optional

from PIL import Image

from lamp_pixels import Dots, traced

#: Группы, которых лампе не нужно: буквы и цифры в рамках (есть надписи), кнопки, знаки в аэропорту, причёски.
SKIPPED_GROUPS = {"alphanum", "keycap", "av-symbol", "transport-sign", "hair-style", "gender", "currency", "zodiac",
                  "religion", "other-symbol"}
#: Циферблаты (лампа сама показывает часы), то, чего в доме с детьми не показывают, и квадратики с видом: закат и ночной
#: город лампа рисует во весь экран.
SKIPPED = {chr(code) for code in range(0x1F550, 0x1F568)} | set("🖕🔞🏩🤰🤱🫦🔯🫃🫄" "🌁🌃🏙🌄🌅🌆🌇🌉🌌🌫🎆🎇🏞🚵🗾")
#: Составные знаки — семьи, пары, профессии. Из них нужны только эти.
JOINED = {"🧑‍🚀", "🧑‍🚒", "🧑‍🎄", "🐻‍❄", "🐈‍⬛", "🐕‍🦺", "🐦‍⬛", "🐦‍🔥", "🏴‍☠", "🍋‍🟩", "🍄‍🟫", "❤‍🔥"}
#: Как это зовут дома; первое имя — главное. В CLDR — «морда лисицы» и «Санта-Клаус».
NAMES = {
    "🐈": "кошка, кот, котик, котёнок, киска", "🐕": "собака, собачка, пёс, щенок, щеночек",
    "🐁": "мышь, мышка, мышонок", "🐇": "заяц, зайца, зайчик, зайка, кролик", "🦊": "лиса, лисичка, лисёнок",
    "🐺": "волк, волчонок", "🐻": "медведь, мишка, медвежонок", "🐻‍❄": "белый медведь", "🧸": "плюшевый мишка",
    "🐼": "панда", "🐨": "коала", "🦁": "лев, львёнок", "🐯": "тигрёнок", "🐿": "белка, белочка, бурундук",
    "🦔": "ёж, ежа, ёжик", "🦝": "енот", "🐹": "хомяк, хомячок", "🐢": "черепаха, черепашка",
    "🐸": "лягушка, лягушонок, жаба", "🐖": "свинья, свинка, поросёнок", "🐄": "корова, коровка",
    "🐎": "лошадь, лошадка, конь", "🎠": "карусель", "🐑": "овца, овечка", "🐐": "коза, козочка",
    "🐒": "обезьяна, обезьянка", "🐘": "слон, слоник, слонёнок", "🐫": "верблюд", "🦌": "олень, оленёнок",
    "🦆": "утка, уточка, утёнок", "🐧": "пингвин, пингвинчик", "🦉": "сова, совёнок, филин", "🐟": "рыба, рыбка, рыбки",
    "🐝": "пчела, пчёлка", "🐞": "божья коровка", "🦄": "единорог", "🦖": "динозавр", "🦕": "диплодок",
    "🌼": "ромашка, цветок, цветочек", "🌹": "роза, розочка", "🌲": "ёлка, ёлочка", "🎄": "новогодняя ёлка",
    "❤": "сердце, сердечко", "⭐": "звезда, звёздочка", "🌠": "падающая звезда", "🌙": "месяц", "🌕": "луна",
    "🪐": "планета, Сатурн",
    "☁": "облако, туча, тучка", "🌧": "дождь, дождик", "⚡": "молния", "⛈": "гроза", "🌩": "туча с молнией",
    "🔥": "огонь, костёр, пламя", "☂": "зонт, зонтик", "⛰": "гора, горы", "🏠": "дом, домик", "🍎": "яблоко, яблочко",
    "🍊": "апельсин", "🍓": "клубника", "🍳": "яичница", "🎂": "торт, тортик", "🍰": "пирожное", "🥟": "пельмень",
    "🍬": "конфета, конфетка", "🎃": "тыква", "👻": "привидение", "🚗": "машина, машинка",
    "⛵": "парусник, кораблик, лодка, лодочка, яхта", "🚢": "корабль", "✈": "самолёт, самолётик",
    "🚂": "паровоз, паровозик", "🛷": "санки, сани", "🎈": "воздушный шар, воздушный шарик, шарик",
    "⚽": "футбольный мяч, мяч, мячик", "🏀": "баскетбольный мяч", "👍": "палец вверх, лайк, класс",
    "🎅": "Дед Мороз", "🦸": "супергерой", "🧙": "волшебник, маг",
    "🧑‍🚀": "космонавт, астронавт", "🎩": "шляпа, цилиндр", "👒": "шляпка", "🎒": "рюкзак, портфель",
    "💎": "алмаз, бриллиант", "⚔": "меч, мечи", "📖": "книга, книжка", "🎹": "пианино", "🔔": "колокольчик, колокол",
    "🖱": "компьютерная мышь", "🏴‍☠": "пиратский флаг, пират", "🇷🇺": "флаг России, российский флаг, русский флаг",
    "🇺🇸": "флаг США, американский флаг, флаг Америки",
    "👽": "инопланетянин, пришелец", "🛸": "летающая тарелка, НЛО", "🥔": "картошка",
    "☕": "кофе, чашка кофе", "🍵": "чай, чашка чая", "🍺": "пиво", "🍷": "вино", "🥛": "молоко", "🥩": "мясо",
    "🍀": "клевер", "🍁": "лист, листок, кленовый лист", "🥇": "медаль, золотая медаль", "💋": "поцелуй", "🗺": "карта",
    "🐦": "птица, птичка, воробей", "🥊": "боксёр, боксёрская перчатка", "✋": "рука, ладонь", "😇": "ангел",
    "🇬🇧": "флаг Великобритании, британский флаг, английский флаг, флаг Англии", "🇨🇳": "китайский флаг",
    "🇫🇷": "французский флаг", "🇩🇪": "немецкий флаг", "🇮🇹": "итальянский флаг", "🇯🇵": "японский флаг",
    "🇪🇸": "испанский флаг", "🇹🇷": "турецкий флаг", "🇧🇾": "белорусский флаг",
    "🦛": "бегемот, гиппопотам", "🦏": "носорог", "🌽": "кукуруза", "🧃": "сок", "🥕": "морковь, морковка",
    "🥒": "огурец, огурчик", "🍅": "помидор, помидорка", "🍉": "арбуз", "🌳": "дерево, дуб",
    "🤖": "робот, роботик", "🚀": "ракета", "🚜": "трактор", "🏍": "мотоцикл, мотик", "🏎": "гоночная машина, болид",
    "🚒": "пожарная машина, пожарка", "🚓": "полицейская машина", "🚑": "скорая помощь, скорая", "🚌": "автобус",
    "🚚": "грузовик", "🚁": "вертолёт", "🏰": "замок", "👸": "принцесса, королева", "🤴": "принц, король",
    "🤶": "Снегурочка", "🧚": "фея", "🧜": "русалка, русалочка", "🧛": "вампир, Дракула", "🧝": "эльф", "🧞": "джинн",
    "🥷": "ниндзя", "💀": "череп, скелет", "😈": "чертёнок, чёртик, чёрт", "🪆": "матрёшка", "🤡": "клоун",
    "👮": "полицейский", "👷": "строитель", "🏂": "сноубордист", "⛷": "лыжник, горнолыжник",
    "🏄": "сёрфер, сёрфингист", "🏊": "пловец", "🚴": "велосипедист", "🕺": "танцор", "💃": "танцовщица",
    "🧗": "альпинист, скалолаз", "🏋": "штангист", "🤸": "акробат, гимнаст", "🤹": "жонглёр",
    "🤺": "фехтовальщик, мушкетёр", "🪗": "аккордеон, баян, гармошка",
}
#: Слова CLDR, по которым фигурку не попросят: «легковой», «смеяться», «под».
IDLE = re.compile("(?:ый|ий|ой|ая|яя|ое|ее|ые|ие|ться|[аеиоуыязс]ть|ти)$")
IDLE_WORDS = set("под без так что три сто чуть-чуть ночью вечером утром замке ведьма рыцарь пол поле поло "
                 "мешки".split())
#: Лица CLDR зовёт глаголами; у колонки «собака спит» — про собаку, а это — «смайлик спит».
DOES = set("бежит беспокоится болит боится бьется воняет вырвет грустит дует думает звенит зевает злится идет кипит "
           "краснеет кровоточит мерзнет мутит обнимает пишет плачет плывет подмигивает подсматривает показывает "
           "пульсирует размышляет сердится скучает следует смеется спит страдает стучат тает тошнит узнает улыбается "
           "умоляет учет ухмыляется целует чихает закончится плавится приземляется садится стесняется".split())

#: Во сколько точек рисунок, в высоту и в ширину: крошка в сценку, двое рядом, один на своём месте, один во всю лампу.
#: С чёрной каймой, которую добавит колонка, самых крупных по кругу встаёт ровно два.
SIZES = ((6, 7), (9, 10), (11, 12), (14, 14))
#: У кого бывают глаза. Остальные дырочки — окна, розетки и кнопки: моргать им незачем.
ALIVE = ("animal", "face", "cat-face", "monkey-face", "person")

#: Кто в наборе смотрит вправо. На лампе влево смотрят все, а повернуть умеет колонка.
RIGHTWARDS = set("🚀✈🛩")

#: Эмодзи, которых в точках не узнать, нарисованы здесь: мелко и крупно, ``o`` — глаз.
DRAWN = {
    "🏂": ({"R": "ff140a", "B": "005aff", "S": "ff964b", "Y": "ffaa00", "W": "a5aab9", "G": "28c83c"}, """
.RRR..
.SoSRY
.SSSY.
SBBBS.
.WWW..
GGGGGG
""", """
..RRR....
.RRRRR...
.SoSoR.YY
..SSSYYY.
.BBBBB...
SBBBBBBS.
..WWWW...
.WW..WW..
GGGGGGGGG
""", """
...RRRR....
..RRRRRR...
..SoSoSR.YY
..SSSSS.YYY
...SSSYYYY.
.BBBBBBBB..
SS.BBBBB.SS
...BBBBB...
...WWWWW...
.GWWW.WWWG.
GGGGGGGGGGG
""", """
....RRRRR.....
...RRRRRRR....
...RRRRRRRR...
...SoSSoSRR.YY
...SSSSSSS.YYY
....SSSSSYYYY.
..BBBBBBBYY...
.BBBBBBBBBBB..
SS.BBBBBBB.BSS
...BBBBBBB....
...WWWWWWW....
..WWW..WWWW...
.GWW.....WWGG.
GGGGGGGGGGGGGG
"""),
    "⛷": ({"R": "ff140a", "B": "005aff", "S": "ff964b", "Y": "ffaa00", "W": "a5aab9", "P": "5a5f6e"}, """
.BBB...
.SoB..P
.RRR.P.
SRRRSP.
.WWWP..
YYYYYYY
""", """
..BBB.....
.BBBBB....
.SoSB....P
..SSS...P.
SRRRRRRSP.
..RRRR.P..
..WWWWP...
.WW..WWP..
YYYYYYYYYY
""", """
...BBBB....
..BBBBBB...
..SoSSBB...
..SSSS....P
.RRRRR...P.
SRRRRRR.P..
S.RRRRSSP..
..RRRR.P...
..WWWWP....
YWWW.WW....
.YYYYYYYYYY
""", """
.....BBBB.....
....BBBBBB....
....SoSSBB....
....SSSSS....P
...RRRRRR...P.
..RRRRRRRR.P..
SSRRRRRRSSP...
...RRRRR.P....
...RRRRRP.....
...WWWWP......
..WWWWW.......
.WWW.WWW......
YWW..YWWYYYY..
.YYYYYYYYYYYYY
"""),
    "🛹": ({"P": "ff28aa", "W": "a5aab9"}, """
P.....P
.PPPPP.
.W...W.
""", """
P........P
.PPPPPPPP.
..W....W..
""", """
PP........PP
.PPPPPPPPPP.
..WW....WW..
""", """
PP..........PP
.PPPPPPPPPPPP.
..WW......WW..
"""),
    "🦈": ({"B": "3c6ebe", "D": "1e3c82", "W": "a5aab9", "R": "ff140a"}, """
...B...
.BBBB.B
BoBBBBB
WRRBBB.
.WWW.BB
""", """
....BB....
..BBBB...B
.BBBBBB.BB
BoBBBBBBB.
WRRBBBBBB.
.WWWWW..BB
...WW....B
""", """
.....BB.....
....BBB....B
..BBBBBB..BB
.BBBBBBBB.BB
BoBBBDBBBBB.
BBBBDBDBBBB.
WWRRRBBBB.BB
.WWWWWWB...B
...WWW......
....WB......
""", """
.......B......
......BB......
.....BBB.....B
...BBBBBB...BB
..BBBBBBBB.BB.
.BBBBBBBBBBBB.
BBoBBBDBBBBBB.
BBBBBDBDBBBBB.
WWRRRRBBBBB.BB
.WWWWWWWBB...B
...WWWWW......
.....WBB......
......BB......
"""),
}

GAMMA = 1.8        #: у светодиодов её нет: цвет с экрана компьютера на лампе вышел бы блёклым
DARK = 60          #: темнее — чёрный контур
NAVY = (16, 24, 66)  #: контур, выходящий к краю: силуэт должен быть виден на чёрном
INK = (75, 105, 195)  #: чёрное целиком — нота, следы: светится вместо чёрного
BRIGHT = 480       #: r + g + b, больше — не белее, а только жарче
FAINT = 150        #: ярче этого должен быть хотя бы один цвет фигурки
STEP = 15          #: цвета ближе друг к другу на лампе не отличить
COLOURS = 26       #: по букве на цвет


def notes(cldr: Path, language: str) -> dict:
    """Знак → [имя, слова через « | »]."""
    found: dict = {}
    for folder in ("annotations", "annotationsDerived"):
        for note in ElementTree.parse(cldr / folder / f"{language}.xml").iter("annotation"):
            found.setdefault(note.get("cp"), ["", ""])[note.get("type") != "tts"] = note.text or ""
    return found


def mark_of(codes: list) -> str:
    """Знак по его кодам. ``FE0F`` — «покажи цветным» — в одних таблицах есть, в других нет."""
    return "".join(chr(int(code, 16)) for code in codes).replace("\ufe0f", "")


def groups(emoji_test: Path) -> dict:
    """Знак → подгруппа, в том порядке, в каком их показывает телефон."""
    found, group = {}, ""
    for line in emoji_test.read_text(encoding="utf-8").splitlines():
        if line.startswith("# subgroup:"):
            group = line.split(":")[1].strip()
        elif line and line[0] != "#":
            found.setdefault(mark_of(line.split(";")[0].split()), group)
    return found


def by_hand(picture: Image.Image) -> Dots:
    """Точки готового пиксельного рисунка цветами светодиодов.

    Чёрное на лампе не горит: глаза и рот так и остаются прорезями, а контур, который держит силуэт, — тёмно-синий."""
    width, height = picture.size
    seen = {place: rgb[:3] for place in ((x, y) for y in range(height) for x in range(width))
            if (rgb := picture.getpixel(place))[3] >= 128}
    dark = {place for place, rgb in seen.items() if max(rgb) < DARK}

    def around(place: tuple) -> list:
        return [(place[0] + 1, place[1]), (place[0] - 1, place[1]), (place[0], place[1] + 1), (place[0], place[1] - 1)]

    edge = [place for place in dark if any(near not in seen for near in around(place))]
    outline = set(edge)
    while edge:
        edge += [near for near in around(edge.pop()) if near in dark and near not in outline and not outline.add(near)]

    lit = {place: [255 * (part / 255) ** GAMMA for part in rgb] for place, rgb in seen.items() if place not in dark}
    # Паук и ночь тёмные целиком: на лампе их было бы не разглядеть
    lift = max(1, FAINT / max((max(led) for led in lit.values()), default=FAINT))

    contour = NAVY if lit else INK

    def shine(place: tuple):
        if place not in lit:
            return contour if place in outline else None
        share = min(lift, BRIGHT / max(1, sum(lit[place])))
        return tuple(min(255, STEP * round(part * share / STEP)) for part in lit[place])

    drawn = [(x, y) for x, y in seen if shine((x, y))]
    left, top = (min(place[axis] for place in drawn) for axis in (0, 1))
    right, bottom = (max(place[axis] for place in drawn) + 1 for axis in (0, 1))
    rows = [[shine((x, y)) for x in range(left, right)] for y in range(top, bottom)]
    colours = list(dict.fromkeys(dot for row in rows for dot in row if dot))
    letters = {None: ".", **{colour: chr(65 + place) for place, colour in enumerate(colours)}}
    return Dots(colours, ["".join(letters[dot] for dot in row) for row in rows])


def vectors(pack: Path) -> dict:
    """Знак → рисунок SVG из пакета iconify."""
    icons = json.loads((pack / "icons.json").read_text(encoding="utf-8"))
    names = json.loads((pack / "chars.json").read_text(encoding="utf-8"))
    found = {}
    for code, name in names.items():
        icon = icons["icons"].get(name)
        if icon:
            size = f"{icon.get('width', icons['width'])} {icon.get('height', icons['height'])}"
            found.setdefault(mark_of(code.split("-")), (
                '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                f'viewBox="0 0 {size}">{icon["body"]}</svg>'))
    return found


def ours(mark: str) -> list:
    """Рисунки из :data:`DRAWN`, от мелкого к крупному."""
    paints, *arts = DRAWN[mark]
    letters = {letter: chr(65 + place) for place, letter in enumerate(paints)}
    return [Dots([tuple(bytes.fromhex(paint)) for paint in paints.values()],
                 ["".join(letters.get(dot, dot) for dot in row) for row in art.split()]) for art in arts]


def drawings(mark: str, group: str, trace: str, hand: Optional[Path]) -> list:
    """Рисунки знака точками, от мелкого к крупному; сделанный от руки — один. Не вышло ни одного — пусто."""
    if mark in DRAWN:
        return ours(mark)
    if trace:
        made = traced(trace, SIZES, alive=group.startswith(ALIVE))
        if mark in RIGHTWARDS:
            made = [dots._replace(rows=[row[::-1] for row in dots.rows]) for dots in made]
    else:
        with Image.open(hand) as picture:
            made = [by_hand(picture.convert("RGBA"))]
    fit = [dots for dots in made if dots and len(dots.colours) <= COLOURS and len(dots.rows) <= 14
           and len(dots.rows[0]) <= 16]
    return sorted(fit, key=lambda dots: len(dots.rows) * len(dots.rows[0]))


def slug_of(mark: str, english: str) -> str:
    """Имя для модели: ``t_rex``; у флагов — код страны: ``flag_ru``."""
    letters = [ord(sign) - 0x1F1E6 for sign in mark]
    if len(letters) == 2 and all(0 <= letter < 26 for letter in letters):
        return "flag_" + "".join(chr(97 + letter) for letter in letters)
    plain = unicodedata.normalize("NFKD", english.lower().replace("’", "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "_", plain).strip("_")


def figures(pack: Path, emoji: Path, cldr: Path, emoji_test: Path) -> list:
    russian, english = notes(cldr, "ru"), notes(cldr, "en")
    hands = {mark_of(re.findall(r"U\+([0-9A-Fa-f]+)", path.stem)): path for path in sorted(emoji.glob("*.png"))}
    traces, group_of = vectors(pack), groups(emoji_test)
    marks = [mark for mark, group in group_of.items()
             if (mark in traces or mark in hands) and russian.get(mark, [""])[0]
             and group not in SKIPPED_GROUPS and mark not in SKIPPED
             and ("\u200d" not in mark or mark in JOINED) and not re.search("[\U0001F3FB-\U0001F3FF]", mark)]
    at_home = {mark: names.split(", ") for mark, names in NAMES.items()}
    owner = {name.lower(): mark for mark, own in at_home.items() for name in own}

    def called(tts: str) -> str:
        """Имя из CLDR так, как его скажут: «флаг: Россия» — «флаг Россия», «спит» — «смайлик спит»."""
        return ("смайлик " if tts in DOES else "") + tts.replace("флаг: ", "флаг ").replace(",", "")

    names = {mark: list(dict.fromkeys(at_home.get(mark, []) + [tts for tts in [called(russian[mark][0])]
                                                               if owner.get(tts.lower(), mark) == mark]))
             for mark in marks}
    known = {name.lower() for own in names.values() for name in own}
    words = {mark: [word.strip() for word in russian[mark][1].split("|") if len(word.strip()) > 2 and "," not in word
                    and (" " in word.strip() or not (IDLE.search(word.strip()) or word.strip() in IDLE_WORDS | DOES))]
             for mark in marks}
    owners = Counter(word.lower() for own in words.values() for word in set(own))
    with ProcessPoolExecutor() as crew:
        drawn = crew.map(drawings, marks, [group_of[mark] for mark in marks], [traces.get(mark, "") for mark in marks],
                         [hands.get(mark) for mark in marks], chunksize=16)
        drawn = dict(zip(marks, drawn))
    lines = []
    for mark in marks:
        made = drawn[mark]
        if not made or not names[mark]:
            continue
        # Слово, которое есть у одной фигурки, — ещё одно её имя: «сакура» — это цветок вишни
        own = [word for word in words[mark] if owners[word.lower()] == 1 and word.lower() not in known]
        lines.append("|".join((slug_of(mark, english[mark][0]), ",".join([*names[mark], *own]), *(
            part for dots in made for part in (" ".join(bytes(paint).hex() for paint in dots.colours),
                                               "/".join(dots.rows))))))
    return lines


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for name in ("pack", "emoji", "cldr", "emoji_test", "out"):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    lines = figures(args.pack, args.emoji, args.cldr, args.emoji_test)
    slugs = Counter(line.partition("|")[0] for line in lines)
    if len(slugs) != len(lines):
        raise SystemExit(f"одинаковые имена: {[slug for slug, times in slugs.items() if times > 1]}")
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"фигурок {len(lines)}, {args.out.stat().st_size // 1024} КБ: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
