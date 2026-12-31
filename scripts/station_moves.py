"""Хореограф лампы: ставит движение, которого в наборе нет, — танец, спорт, трюк, работу, походку (ADR-0148).

До 29.12 «танцует» было одно на всех: картинка подпрыгивала. А узнают на шестнадцати точках именно движение. Поэтому:

1. образец — как это движение выглядит и во что одеты, из поиска: без него «кофин дэнс» вышел «танцем в гробу»;
2. позы — модель пишет суть движения и его крайние позы, а рисует и двигает код (:mod:`station_film`);
3. взгляд со стороны — зрячая модель смотрит на позы крупно и говорит, что мешает узнать;
4. поправка — и на лампу. Всё вместе — с четверть минуты.

Удачное остаётся дома: второй раз оно готово сразу, а новому герою достаются те же позы."""

from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, NamedTuple, Optional

import station_artist
import station_deepseek
import station_film
from station_keep import keep_json
from station_lamp_ask import complains
from station_words import alike, quoted, stem, words_of

#: Раз модель поправляет лист, который не сыграть; сколько ждём позы, взгляд со стороны и съёмку, с.
_TRIES, _WRITE_S, _LOOK_S, _FILM_S = 3, 25, 25, 60
#: Столько движений помним: в каждом — пара килобайт. Столько страниц поиска берём и столько знаков из них.
_KEPT, _PAGES, _PAGE_CHARS = 60, 6, 2400
#: Слова запроса, которые есть у любого движения: по ним одно от другого не отличить.
_COMMON = set("a an the of in on to with how do does dance dances dancing dancer steps step moves move movement "
              "description choreography style tutorial meme look looks like basic person man woman".split())
#: Какая доля слов двух запросов общая, чтобы движение было одно.
_SAME = 0.5
_LOOK = """На картинке — позы одного мультика по порядку: слева направо, потом следующий ряд. Кукла простая: голова,
туловище, руки и ноги, дальние от зрителя темнее. Мультик идёт по кругу. Задумано: {what}.
Сначала честно опиши, что видишь в каждой позе. Потом скажи, узнает ли человек задуманное, не зная о нём, и что мешает:
какая рука, нога или вещь не там, чего не хватает, что лишнее. Мелкие огрехи рисунка не в счёт — только движение,
предметы и наряд. Невидимое и воображаемое — конь под танцором, поводья, стена мима — и не должно быть видно: суди по
рукам и ногам. Ответь только JSON: {{"poses": ["…"], "wrong": ["…"]}}"""
#: Что делать с прежним листом: человек сказал, что в нём не так, — или только что не понравилось.
_MEND = "Исправь именно это, и заметно, а удачное оставь."
_ANEW = ("Что не так, он не сказал: движение не узнать. Поставь заново и заметно иначе: чем его узнают — ракурс, вещь, "
         "размах, порядок поз? Проверь по образцу и покажи это крупно.")
_FIX = """{order}

Твой лист:
{sheet}

Кукла его сыграла, и зритель, который знает просьбу, посмотрел на позы. Что ему мешает:
{wrong}

Исправь то, что он заметил верно: перерисуй вещь, переставь руки, поменяй порядок поз, добавь недостающее. Он бывает и
придирчив: эффектов, надписей и мелочей на экране 16×16 не будет. Верни лист целиком."""


class Staged(NamedTuple):
    """Поставлено: лист движения — его и запомнит картинка — и сам мультик."""

    act: dict
    film: station_film.Film


class _Seen(NamedTuple):
    """Что вышло из листа: мультик, позы крупно (PNG) и на что жалуется код."""

    film: station_film.Film
    strip: bytes
    faults: list


def _brief(order: dict) -> dict:
    """Кто, что и о чём спросить поиск — заказ без поз."""
    return {key: str(order[key]) for key in ("who", "does", "find") if order.get(key)}


def _marks(order: dict) -> set:
    """Приметы движения: слова запроса, которых нет у других."""
    return set(re.findall(r"[a-z]+", str(order.get("find") or "").lower())) - _COMMON


def _same_move(one: dict, two: dict) -> bool:
    """Одно и то же движение, кто бы его ни делал: по запросу к поиску, а он один на всех языках и во всех падежах."""
    ours, theirs = _marks(one), _marks(two)
    return bool(ours & theirs) and len(ours & theirs) >= _SAME * len(ours | theirs) or alike(
        words_of(str(one.get("does"))), words_of(str(two.get("does"))))


def _fits_hero(kept: str, asked: str) -> bool:
    """Поставленное годится и этому герою: всё, что о нём сказали, у того уже было. «Рыжая кошка» сойдёт за «кошку», а
    серая за «рыжую» — нет."""
    had = {stem(word) for word in words_of(kept)}
    return all(stem(word) in had for word in words_of(asked) if len(word) > 2)


def _same_act(kept: dict, order: dict) -> bool:
    return _same_move(kept, order) and _fits_hero(kept.get("who", ""), str(order.get("who") or ""))


def _sheet_in(said: str) -> dict:
    try:
        sheet = json.loads(said[said.find("{"):said.rfind("}") + 1])
    except ValueError:
        sheet = None
    if not isinstance(sheet, dict):
        raise station_film.SheetError("В ответе нет листа JSON.")
    return sheet


class Choreographer:
    """Ставит движения и помнит удачные. Ждёт облако, поэтому звать — из своего потока."""

    def __init__(self, base: Path, log: Callable[[str], None], write: Callable[[str], str],
                 look: Callable[[bytes, str], str], search: Callable[[str], list], *, run=subprocess.run) -> None:
        """``write`` — модель, которая пишет позы, ``look`` — зрячая: картинка и вопрос, ``search`` — страницы сети:
        словари с ``title`` и ``body``."""
        self._write, self._look, self._search, self._run = write, look, search, run
        self._path, self._log, self._lock = base / "lamp_moves.json", log, threading.Lock()

    def known(self, order: dict, screen: dict, now: Optional[dict] = None) -> Optional[Staged]:
        """То же движение того же героя, которое уже ставили: ``now`` — то, что на лампе. ``screen`` — каким снимать
        (:func:`station_film.shoot`)."""
        for kept in (*([{**_brief(now), "act": _poses(now)}] if now else ()), *self._moves()):
            if _same_act(kept, order):
                try:
                    return Staged({**_brief(order), **kept["act"]}, self._filmed(kept["act"], screen).film)
                except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                    self._log(f"💃 не вспомнил {quoted(kept.get('does', ''))}: {type(exc).__name__}: {exc}")
        return None

    def stage(self, order: dict, asked: str, screen: dict, before: Optional[dict] = None, said: str = "",
              draft: Callable[[Staged], object] = lambda first: None) -> Optional[Staged]:
        """Поставить движение. ``asked`` — чем просили картинку, ``before`` — прежний лист, если его просят поправить, и
        ``said`` — что о нём сказали. ``draft`` получит первый вариант: его видно, пока идут взгляд со стороны и
        поправка, а это половина ожидания. Не вышло — ``None``: сценка обойдётся набором."""
        try:
            question = self._question(order, asked, before, said)
            act, seen = self._written(question, screen)
            draft(Staged({**_brief(order), **act}, seen.film))
            act, seen = self._corrected(question, f"{asked}. {act.get('essence') or ''}", act, seen, screen)
        except Exception as exc:  # noqa: BLE001 — у провайдера модели их десяток: сеть, ключ, лимит
            self._log(f"💃 {quoted(str(order.get('does')))} не поставил: {type(exc).__name__}: {exc}")
            return None
        self._keep({**_brief(order), "act": act})
        return Staged({**_brief(order), **act}, seen.film)

    def forget(self, order: dict) -> None:
        """Не понравилось — второй раз таким не показывать."""
        with self._lock:
            kept = self._moves()
            left = [one for one in kept if not _same_act(one, order)]
            if len(left) != len(kept):
                keep_json(self._path, left)

    # ---------------------------------------------------------------- как

    def _question(self, order: dict, asked: str, before: Optional[dict], said: str) -> str:
        who = order.get("who") or "не сказано, решай по образцу"
        parts = [f"Просьба: «{asked}», сказана вслух. Кто: {who}. Что делает: {order.get('does')}."]
        if found := self._found(str(order.get("find") or "")):
            parts.append("Что об этом пишут в сети. Это вернее, чем твоя память: возьми отсюда, сколько их, во что "
                         f"одеты, что несут или держат и в каком порядке двигаются, остальное пропусти:\n{found}")
        like = next((kept for kept in self._moves() if _same_move(kept, order)), None)
        fix = order.get("fix") or said
        if before:
            parts.append(f"Сейчас на лампе твой лист:\n{json.dumps(_poses(before), ensure_ascii=False)}\n"
                         f"Человек сказал о нём: «{fix}». {_ANEW if complains(fix) else _MEND}")
        elif like:
            parts.append("Это движение ты уже ставил, и оно понравилось. Позы, ритм и вещи возьми отсюда, а наряд — "
                         f"нового героя:\n{json.dumps(like['act'], ensure_ascii=False)}")
        if order.get("fix") and not before:
            parts.append(f"Человек уточнил: «{fix}».")
        return "\n\n".join(parts)

    def _found(self, query: str) -> str:
        """Образец: что пишут о движении. Сеть молчит — модель вспомнит сама."""
        try:
            pages = self._search(query)[:_PAGES] if query else []
        except Exception as exc:  # noqa: BLE001 — поиск не обязан отвечать
            self._log(f"💃 образца не нашёл: {type(exc).__name__}: {exc}")
            return ""
        return "\n".join(f"- {page.get('title', '')}: {page.get('body', '')}" for page in pages)[:_PAGE_CHARS]

    def _written(self, question: str, screen: dict) -> tuple:
        """Лист, который кукла сыграла. Не сыграть — модель исправляет."""
        order, told = question, ""
        for _ in range(_TRIES):
            told = self._write(question)
            try:
                act = _sheet_in(told)
                return act, self._filmed(act, screen)
            except station_film.SheetError as exc:
                trouble = str(exc)
            self._log(f"💃 переделываю позы: {trouble}")
            question = f"{order}\n\nТвой прошлый лист:\n{told}\n\n{trouble} Исправь и верни лист целиком."
        raise station_film.SheetError(trouble)

    def _corrected(self, question: str, what: str, act: dict, seen: _Seen, screen: dict) -> tuple:
        """Взгляд со стороны и одна поправка. Не вышла — остаётся первый лист: он уже играет."""
        try:
            told = _sheet_in(self._look(seen.strip, _LOOK.format(what=what)))
            wrong = [str(one) for one in told.get("wrong") or []][:6] + seen.faults
            if not wrong:
                return act, seen
            self._log(f"💃 со стороны: {'; '.join(wrong)[:300]}")
            told = _FIX.format(order=question, sheet=json.dumps(act, ensure_ascii=False),
                               wrong="\n".join(f"- {one}" for one in wrong))
            return self._written(told, screen)
        except Exception as exc:  # noqa: BLE001 — и без поправки лучше, чем ничего
            self._log(f"💃 без поправки: {type(exc).__name__}: {exc}")
            return act, seen

    def _filmed(self, act: dict, screen: dict) -> _Seen:
        """Съёмка — отдельной программой: колонке и без того есть что считать."""
        order = json.dumps({"act": act, "screen": screen}).encode()
        done = self._run(["nice", "-n", "10", sys.executable, "-X", "utf8", station_film.__file__], input=order,
                         capture_output=True, timeout=_FILM_S)
        if done.returncode:
            raise ValueError(done.stderr.decode("utf-8", "replace").strip()[-160:])
        told = json.loads(done.stdout)
        if "trouble" in told:
            raise station_film.SheetError(told["trouble"])
        return _Seen(station_film.Film.told(told["film"]), base64.b64decode(told["strip"]), told["faults"])

    # ---------------------------------------------------------------- память

    def _moves(self) -> list:
        """Удачные движения, новые — первыми."""
        try:
            kept = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return [one for one in kept if isinstance(one, dict) and one.get("act")] if isinstance(kept, list) else []

    def _keep(self, move: dict) -> None:
        with self._lock:
            others = [one for one in self._moves() if not (_same_move(one, move) and one.get("who") == move.get("who"))]
            try:
                keep_json(self._path, [move, *others][:_KEPT])
            except OSError as exc:  # не записалось — в другой раз поставим заново
                self._log(f"💃 {self._path.name} не записан: {exc}")


def _poses(act: dict) -> dict:
    """Лист движения без заказа: хореографу его повторять незачем."""
    return {key: value for key, value in act.items() if key not in ("who", "does", "find", "fix")}


def _seeing(picture: bytes, question: str) -> str:
    """Спросить зрячую модель. ``coding_plan/vlm`` из той же подписки движения не видит: 2 подписи из 12, наугад."""
    shown = f"data:image/png;base64,{base64.b64encode(picture).decode()}"
    answer = station_artist.asked("chat/completions", {
        "model": station_deepseek.PLACES[0].model, "max_tokens": 1500, "thinking": {"type": "disabled"},
        "messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": shown}},
                                                  {"type": "text", "text": question}]}]}, _LOOK_S)
    return answer["choices"][0]["message"]["content"]


def choreographer_here(base: Path, log: Callable[[str], None],
                       search: Callable[[str], list]) -> Optional[Choreographer]:
    """Хореограф, если есть кому писать позы и на чём их учить."""
    try:
        rules = (base / "assets" / "lamp" / "choreographer.txt").read_text(encoding="utf-8")
    except OSError:
        return None
    write = station_deepseek.asker(rules, timeout=_WRITE_S, temperature=0.7, max_tokens=3000)
    return Choreographer(base, log, write, _seeing, search) if write else None
