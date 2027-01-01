"""Художник: рисует тех, кого нет в наборе фигурок лампы, и картины для рамки — и сам смотрит, что вышло (ADR-0148).

До 28.12 незнакомого героя выкладывала буквами модель, которая придумывает сценку: выходило неузнаваемо, а сама она
этого не видела — «с каждой просьбой хуже». Теперь несколько рисунков сразу делает модель картинок, :mod:`station_dots`
переводит их в точки, а зрячая модель смотрит на эти точки и говорит, на каких просьбу узнаёшь. Герой остаётся дома, и
второй раз готов сразу. Всё это в подписке MiniMax: один герой — десятая доля процента её недельного запаса.

Памятник, здание, машину художник сначала смотрит на снимке (:mod:`station_sight`): по памяти модель описывает их вообще. А
пиксельную картинку из чата не рисует вовсе: её точки переносит на лампу :mod:`station_pixelart`."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import ssl
import subprocess
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed, wait
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_deepseek
import station_dots
import station_lux as lux
import station_pixelart
import station_sight
from station_keep import keep
from station_words import alike, quoted, words_of

_URL, _KEY = "https://api.minimax.io/v1", "MINIMAX_API_KEY"
#: Сколько ждём рисунки, сколько — опоздавшие, когда первые готовы, и сколько — слова зрячей модели, с. Обычно рисунки
#: выходят за 12, слова — за 5, а одно соединение из пяти в плохой час зависает насовсем (замер 29.12).
_DRAW_S, _LATE_S, _LOOK_S = 45, 8, 25
#: Рисунки в точки, с: колонке нужно по две на каждый.
_DOTS_S = 60
#: Столько героев помним: каждый — около двух килобайт. Первое слово их строки: плоские, до 31.12, начинались с hero.
_KEPT, _SLUG = 300, "shaded"
#: Имя из фильма облако не пропускает: такой у отказа код.
_REFUSED = "1026"


class _Commission(NamedTuple):
    """Заказ: слова, чем рисовать и сколько таких рисунков, во что их перевести и как положить рядом для зрячей модели.
    ``model`` — картинка, с которой рисуют. Запросов два: зависнет один — останется другой. Больше десяти в минуту облако
    не берёт."""

    words: str
    styles: tuple
    into: str
    beside: Callable[[list], bytes]
    model: str = ""


#: Герой: в четырнадцати точках видны крупные куски, а круглым его делают свет слева сверху и тень справа. До 31.12
#: рисовали аппликацию из бумаги, плоскую: самовар и рука робота выходили одинаковыми пятнами.
_HERO = _Commission(
    "{craft}, very large square pixels, of {look}. A few very large simple {stuff}, oversized head with huge black eyes "
    "if it is a character, simple calm pose, thick stubby limbs, no thin parts, no small details, strong contrast between "
    "neighboring parts. Strong light from the upper left: bright highlights and deep shadows on its volume. Vivid "
    "saturated colors, the subject alone fills the whole frame, isolated on a plain solid {back} background, no text, no "
    "ground, no shadow on the background",
    (("Pixel art sprite, 16x16 pixels", "shapes", 2), ("Pixel art icon, 16x16 pixels", "rounded blocks", 1)),
    "figure", station_dots.sheet)
#: Герой с присланной картинки: облаку её дают образцом, и кошка выходит та же самая и в той же позе. Точечных рисунков и
#: объёмных фигурок оно с образца не упрощает, и в точках от них шум. Поэтому — плоские (31.12).
_ALIKE = _Commission(
    "{craft} of {look}. The same subject in the same pose as in the reference picture. A few very large simple {stuff}, thick "
    "limbs, no thin parts, no small details, strong contrast between neighboring parts. Vivid saturated colors, the subject "
    "alone fills the whole frame, isolated on a plain solid {back} background, no text, no ground, no border, no shadow on "
    "the background",
    (("Flat vector cartoon, few flat bright colors, no gradients", "bold flat shapes", 2),) * 2, "flat", station_dots.sheet)
#: А с портрета — одна голова, крупно: у человека по пояс лицо выходит в шесть точек, и глаз на нём не видно.
_FACE = _Commission(
    "{craft}, only the head, very large, of {look}. The same face as in the reference picture. Huge round white eyes with "
    "small black pupils, a few very large simple {stuff}, no small details, strong contrast between neighboring parts. Vivid "
    "saturated colors, the head alone fills the whole frame, isolated on a plain solid {back} background, no text, no body, "
    "no border, no shadow",
    (("Simple flat emoji face", "shapes", 2),) * 2, "flat", station_dots.sheet)
#: Голова по словам. Целый пони в четырнадцати точках — голубое пятно: 01.01 дети четыре раза сказали «переделай», а лучше
#: не стало. В профиль, как шахматный конь, его узнаёшь по одной гриве; «only the head» облако пропускало мимо ушей.
_CLOSE = _Commission(
    "{craft}: a close-up of the HEAD AND NECK ONLY of {look}. A side view is a profile, like a chess knight. The neck is cut by "
    "the bottom edge of the picture, there is no body and no legs. Huge round eyes, a few very large simple {stuff}, no small "
    "details, strong contrast between neighboring parts. Vivid saturated flat colors, the head fills the whole frame, isolated "
    "on a plain solid {back} background, no text, no border, no shadow",
    (("Flat vector emoji icon, few flat bright colors, no gradients", "bold flat shapes", 2),) * 2, "head", station_dots.sheet)
#: Картина: чёрное на диодах не горит, и рисунок висит прямо на стене.
_WALL = _Commission(
    "{craft} of {look}. Large simple {stuff}, vivid saturated colors, strong contrast, no small details, no text, the "
    "subject fills the whole square frame, plain pure black background",
    (("Children's paper cut-out applique", "pieces of bright solid-color paper", 1),
     ("Bold flat vector poster", "flat shapes", 1)),
    "wall", station_dots.walls)
#: Фон и краски, которые с ним сольются: по фону героя и вырезаем.
_BACKS = (("magenta #ff00ff", "red pink purple violet lilac magenta crimson scarlet coral rose raspberry burgundy"),
          ("green #00ff00", "green lime olive emerald"), ("cyan #00ffff", "blue cyan turquoise teal azure"))
_LOOK = ("{count} pixel-art pictures in a row, numbered from left to right starting with 1. Each is meant to show: "
         "{look}. For each say honestly in a few words what it looks like by itself. Then choose the one a child would "
         "recognize best, and say which way it faces: towards the left edge, towards the right edge, or front; a thing "
         "without eyes and a face — none. Answer only with JSON: {{\"seen\": [\"...\"], \"best\": 1, \"faces\": "
         "\"left|right|front|none\"}}")
#: Что увидеть на снимке: художнику он не покажет, перескажет. Сколько букв его слов берём.
_SIGHT, _TELLS = ("This is a photo from the article «{article}». Describe its one main subject for an artist who will draw "
                  "it very small and cannot see the photo: what it is, its pose, its two or three biggest shapes, what "
                  "makes it recognizable, its colors as if brightly lit by the sun. Leave out water, smoke, people and "
                  "everything behind it. Decent words only: never say that a statue is naked. English, one sentence, at "
                  "most 35 words."), 300
#: Как рассказать художнику о картине, которую просит человек.
TELL = """Человек голосом просит картину для рамки на стене: экран 64×64 точки. Перескажи просьбу художнику. Верни
только JSON, без пояснений:
{"name": "Дракон над замком", "look": "green dragon breathing fire above a castle at night, full moon"}
name — что на картине, по-русски, до пяти слов, с большой буквы.
look — по-английски, до 30 слов: кто и что на ней, приметы и цвета, что происходит, где и когда. Герой известный — его
имя и приметы.
Просьбу услышали на слух, в ней бывают ослышки: пойми, что хотели увидеть. Просто назвали зверя или предмет — дай ему
дело в его характере и место. Одна-две фигуры крупно, без мелочей и надписей. Всё, о чём просили, — на картине
обязательно.
Говорят с тобой, а ты — Игорёк, умная колонка: «нарисуй себя» — это весёлый рыжий мальчик с веснушками."""


class Painting(NamedTuple):
    """Картина для рамки: имя и точки R, G, B подряд, 64×64."""

    name: str
    rgb: bytes


class Refused(RuntimeError):
    """Облако ответило отказом: код и его слова."""


def asked(path: str, body: dict, within: float) -> dict:
    """Вопрос MiniMax → ответ."""
    import certifi  # noqa: PLC0415

    request = urllib.request.Request(f"{_URL}/{path}", json.dumps(body).encode(), {
        "Authorization": f"Bearer {os.environ.get(_KEY, '').strip()}", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=within,
                                context=ssl.create_default_context(cafile=certifi.where())) as response:
        answer = json.load(response)
    told = answer.get("base_resp") or {}
    if told.get("status_code"):
        raise Refused(f"{told['status_code']} {told.get('status_msg', '')}")
    return answer


def nameless(look: str) -> str:
    """Описание без имён: «Batman in dark gray suit, side view» → «dark gray suit, side view». По приметам выходит тот
    же герой."""
    parts = (" ".join(word for word in part.split() if not word[0].isupper()) for part in look.split(","))
    plain = (re.sub(r"^(?:(?:the|a|an|of|from|in|with|and|by)(?: |$))+", "", part) for part in parts)
    return ", ".join(filter(None, plain))


def _named_or_not(act: Callable, look: str):
    """``act`` с описанием героя, а не пропустило облако его имя — то же без имён."""
    try:
        return act(look)
    except Refused as exc:
        if not str(exc).startswith(_REFUSED):
            raise
        return act(nameless(look))


def _back(look: str) -> str:
    """Фон, краски которого в описании нет; есть любая — та, о которой сказано меньше."""
    words = re.findall(r"[a-z]+", look.lower())
    return min(_BACKS, key=lambda back: sum(words.count(word) for word in back[1].split()))[0]


class Artist:
    """Рисует и помнит нарисованных. Ждёт облако, поэтому звать — из своего потока."""

    def __init__(self, base: Path, log: Callable[[str], None], tell: Optional[Callable[[str], str]] = None, *,
                 ask: Callable = asked, run=subprocess.run, sight: Callable[[str], tuple] = station_sight.photo_of
                 ) -> None:
        """``tell`` — модель, которая перескажет художнику просьбу человека (:data:`TELL`), ``sight`` — снимок из статьи с
        таким именем."""
        self._book, self._log, self._tell, self._ask, self._run = base / "lamp_heroes.txt", log, tell, ask, run
        self._sight, self._lock = sight, threading.Lock()

    def names(self) -> list:
        """Кого здесь уже рисовали со светом и тенью, новые — в конце. О плоских модели не говорим: пусть опишет их, и
        художник нарисует заново."""
        return [line.split("|", 2)[1] for line in self._lines() if line.startswith(f"{_SLUG}|")]

    def known(self, name: str, flat: bool = False) -> Optional[lux.Figure]:
        """Герой, которого уже рисовали, по имени в любой форме. ``flat`` — сойдёт и плоский, каких рисовали до 31.12."""
        return next((lux.figure_of(line) for line in self._lines()
                     if _of(line, name) and (flat or line.startswith(f"{_SLUG}|"))), None)

    def draw(self, name: str, look: str, article: str = "", sitter: Optional[station_sight.Sitter] = None,
             close: bool = False) -> Optional[lux.Figure]:
        """Нарисовать героя: ``look`` — кто это и по чему его узнают, по-английски, ``article`` — статья Википедии о нём,
        ``sitter`` — картинка, с которой его рисуют; не вышло с неё — по словам. ``close`` — одну голову, крупно. Не вышло
        совсем — ``None``."""
        drawn = faces = ""
        if sitter:
            order = _CLOSE if close else _FACE if sitter.face else _ALIKE
            drawn, faces = self._best(name, look, order._replace(model=sitter.picture))
        if not drawn:
            drawn, faces = self._best(name, self._sighted(look, article) if article else look, _CLOSE if close else _HERO)
        if not drawn:
            return None
        return lux.figure_of(self._keep(
            name, _turned(drawn) if faces == "right" else _faceless(drawn) if faces == "none" else drawn))

    def see(self, picture: bytes, words: str) -> station_sight.Seen:
        """Что на картинке, которую прислали, или ответ, если о ней спросили (:func:`station_sight.seen`). Пока облако смотрит,
        колонка проверяет, не пиксельная ли она."""
        if station_sight.asks(words):
            return station_sight.seen(picture, words, self._ask, self._log)
        with ThreadPoolExecutor(1, thread_name_prefix="pixels") as hand:
            return station_sight.seen(picture, words, self._ask, self._log, hand.submit(self._exact, picture).result)

    def people(self, sitter: station_sight.Sitter) -> list:
        """Посмотреть на тот же снимок ещё раз: кто на нём вместе (:func:`station_sight.together`)."""
        return station_sight.together(sitter.picture, "", self._ask, self._log)

    def paint(self, what: str) -> Optional[Painting]:
        """Написать картину по словам человека. Не вышло — ``None``."""
        name, look = self._told(what)
        drawn, _ = self._best(name, look, _WALL)
        return Painting(name, base64.b64decode(drawn)) if drawn else None

    # ---------------------------------------------------------------- как

    def _exact(self, picture: bytes) -> list:
        """Рисунки с пиксельной картинки, точка в точку, — в память, к прочим героям. Их имена слева направо; картинка не
        пиксельная — пусто."""
        try:
            drawings = self._counted(picture, station_pixelart.__file__)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self._log(f"🎨 не понял, пиксельная ли картинка: {type(exc).__name__}: {exc}")
            return []
        names = station_sight.called(station_sight.address(picture), len(drawings), self._ask, self._log) if drawings else []
        for name, drawn in zip(names, drawings):
            self._keep(name, drawn)
        if names:
            self._log(f"🎨 картинка пиксельная, беру её точки: {', '.join(names)}")
        return names

    def _told(self, what: str) -> tuple:
        """Имя картины и её описание по-английски. Модель молчит — художник поймёт и слова человека."""
        try:
            said = self._tell(f"Просьба: {what}")
            told = json.loads(said[said.find("{"):said.rfind("}") + 1])
            return lux.titled(str(told["name"])), str(told["look"])
        except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
            self._log(f"🎨 не пересказал: {type(exc).__name__}: {exc}")
            return lux.titled(what), what

    def _sighted(self, look: str, article: str) -> str:
        """Описание героя вместе с тем, что видно на снимке. Снимка нет или его не разглядеть — прежнее."""
        try:
            kind, picture = self._sight(article)
            if not picture:
                self._log(f"🔎 снимка в статье {quoted(article)} нет")
                return look
            shown = f"data:{kind};base64,{base64.b64encode(picture).decode()}"
            said = " ".join(str(self._ask("coding_plan/vlm", {
                "prompt": _SIGHT.format(article=article), "image_url": shown}, _LOOK_S)["content"]).split())[:_TELLS]
        except (OSError, ValueError, ArithmeticError, LookupError, TypeError, Refused) as exc:
            self._log(f"🔎 {quoted(article)} не посмотрел: {type(exc).__name__}: {exc}")
            return look
        self._log(f"🔎 {quoted(article)} на снимке: {said}")
        return f"{look.rstrip('. ')}. On a photo: {said}"

    def _best(self, name: str, look: str, order: _Commission) -> tuple:
        """Лучший рисунок — там, где просьбу узнают, — и куда на нём смотрят. Не вышло ни одного — пусто."""
        try:
            drafts = [draft for draft in _named_or_not(lambda words: self._drafts(words, order), look) if draft]
            if not drafts:
                raise ValueError("на рисунках пусто")
        except (OSError, ValueError, KeyError, TypeError, Refused, subprocess.SubprocessError) as exc:
            self._log(f"🎨 {quoted(name)} не нарисовал: {type(exc).__name__}: {exc}")
            return "", ""
        try:
            best, faces, seen = _named_or_not(lambda words: self._look(words, order.beside(drafts), len(drafts)), look)
        except (OSError, ValueError, KeyError, TypeError, Refused) as exc:  # рисунок и без её слов лучше, чем никакого
            self._log(f"🎨 не разглядел: {type(exc).__name__}: {exc}")
            best, faces, seen = 0, "", []
        best = best if 0 <= best < len(drafts) else 0
        look = f" — {quoted(seen[best])}" if best < len(seen) else ""  # это может быть и чья-то фотография
        self._log(f"🎨 {quoted(name)}: {best + 1} из {len(drafts)}{look}")
        return drafts[best], faces

    def _drafts(self, look: str, order: _Commission) -> list:
        """Рисунки в точках. Первые готовы — остальных ждём недолго."""
        hands = ThreadPoolExecutor(len(order.styles), thread_name_prefix="artist")
        try:
            jobs = [hands.submit(self._drawn, look, order, *style) for style in order.styles]
            with contextlib.suppress(TimeoutError):
                next((job for job in as_completed(jobs, _DRAW_S + _DOTS_S) if not job.exception()), None)
            done = wait(jobs, _LATE_S).done
        finally:
            hands.shutdown(wait=False)
        drafts = [draft for job in jobs if job in done and not job.exception() for draft in job.result()]
        if not drafts:
            raise next((job.exception() for job in jobs if job in done), TimeoutError("облако рисунков молчит"))
        return drafts

    def _drawn(self, look: str, order: _Commission, craft: str, stuff: str, count: int) -> list:
        """Рисунки одним запросом — и сразу в точки."""
        after = {"subject_reference": [{"type": "character", "image_file": order.model}]} if order.model else {}
        answer = self._ask("image_generation", {
            "model": "image-01", "prompt": order.words.format(craft=craft, stuff=stuff, look=look, back=_back(look)),
            "width": 512, "height": 512, "n": count, "response_format": "base64", "prompt_optimizer": False, **after},
            _DRAW_S)
        return self._counted(json.dumps(answer["data"]["image_base64"]).encode(), station_dots.__file__, order.into)

    def _counted(self, what: bytes, *program: str) -> list:
        """Точки — отдельной программой и не в первую очередь: колонке и без того есть что считать."""
        done = self._run(["nice", "-n", "10", sys.executable, "-X", "utf8", *program], input=what, capture_output=True,
                         timeout=_DOTS_S)
        if done.returncode:
            raise ValueError(done.stderr.decode("utf-8", "replace").strip()[-160:])
        return json.loads(done.stdout)

    def _look(self, look: str, picture: bytes, count: int) -> tuple:
        """Посмотреть на рисунки в точках: какой лучше (с нуля), куда на нём смотрят и что видно на каждом."""
        shown = base64.b64encode(picture).decode()
        said = self._ask("coding_plan/vlm", {"prompt": _LOOK.format(count=count, look=look),
                                             "image_url": f"data:image/png;base64,{shown}"}, _LOOK_S)["content"]
        told = json.loads(said[said.find("{"):said.rfind("}") + 1])
        return int(told["best"]) - 1, str(told.get("faces")), [str(one) for one in told.get("seen") or []]

    # ---------------------------------------------------------------- память

    def _lines(self) -> list:
        try:
            return self._book.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []

    def _keep(self, name: str, drawn: str) -> str:
        """Запомнить героя вместо прежнего с тем же именем. Отдаёт его строку."""
        line = f"{_SLUG}|{' '.join(re.split(r'[|,\s]+', name)).strip()}|{drawn}"
        with self._lock:
            others = [other for other in self._lines() if not _of(other, name)]
            keep(self._book, "".join(f"{one}\n" for one in [*others, line][-_KEPT:]))
        return line


def _of(line: str, name: str) -> bool:
    """Строка набора — об этом герое."""
    words = words_of(name)
    return bool(words) and alike(words_of(line.split("|", 2)[1]), words)


def _turned(figure: str) -> str:
    """Рисунок, который смотрит вправо, — влево, как все в наборе."""
    fields = figure.split("|")
    fields[1::2] = ["/".join(row[::-1] for row in rows.split("/")) for rows in fields[1::2]]
    return "|".join(fields)


def _faceless(figure: str) -> str:
    """У самовара глаз нет: тёмные точки, которые сошли за них, — прорези, и моргать они не будут."""
    fields = figure.split("|")
    fields[1::2] = [rows.replace("o", "x") for rows in fields[1::2]]
    return "|".join(fields)


def artist_here(base: Path, log: Callable[[str], None]) -> Optional[Artist]:
    """Художник, если есть чем рисовать: ключ MiniMax."""
    if not os.environ.get(_KEY, "").strip():
        return None
    return Artist(base, log, station_deepseek.asker(TELL, timeout=20, temperature=0.7, max_tokens=200))
