"""Просьбы, понятные без облака: «расход», «скорость», «ошибки», «диагностика», «продолжай», «следующий».

Речь в слова переводит облако, а в дороге его нет по полчаса. Имя колонка слышит сама — и на любую просьбу отвечала «нет
интернета», хотя ответ был при ней: показания машины, скачанный подкаст. Шифу 30.12: базовые вопросы — без облака.

Теперь фразу, в которой её позвали, слушают ещё две свои модели. Одна узнаёт просьбу целиком, из полутора тысяч
(:mod:`station_phrases`), вторая — шестнадцать слов где угодно в ней, для той же программы, что слышит имя
(:mod:`station_ear`; обучение — ``training/kws/words.py``): в гуле дороги отдельное слово ещё слышно, когда вся фраза уже
нет. Услышанное становится просьбой, какой её записало бы облако, и дальше идёт обычным путём —
``station_host.code_command``. Спрашивают модели, только когда колонку назвали, а облака нет или оно долго молчит: в чужом
разговоре они просьб не ищут."""
from __future__ import annotations

import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import station_ear
import station_phrases

MODEL = "assets/kws/words.bin"
#: Слово модели → просьба: возьмётся код за первую из них — вторая не нужна. Порядок слов — от важного к общему: «расход
#: бензина» — это расход, «ошибки у машины» — ошибки.
MEANT = {
    "podklyuchis": ("подключись к машине",),
    "obnovis": ("обновись",),
    "diagnostika": ("проведи диагностику",),
    "rashod": ("какой расход",),
    "oshibki": ("какие ошибки у машины",),
    "temperatura": ("какая температура двигателя",),
    "akkumulyator": ("как аккумулятор",),
    "skorost": ("какая скорость",),
    "oboroty": ("какие обороты",),
    "benzin": ("сколько бензина",),
    "toplivo": ("сколько бензина",),
    "dvigatel": ("что с двигателем",),
    "mashina": ("что с машиной",),
    "avtomobil": ("что с машиной",),
    # сказку, на которой прервали, передачу на паузе, музыку с телефона — а нет их, то, что слушали в прошлый раз
    "prodolzhai": ("продолжай", "продолжай слушать"),
    "sleduyushchii": ("следующий",),
}
#: Это о машине. Пока облако ещё думает, отвечать о ней стоит только в ней самой: дома «температура» — и на улице, и в
#: духовке.
CAR = frozenset(MEANT) - {"obnovis", "prodolzhai", "sleduyushchii"}
#: Эти слышит модель имени — она уже послушала эту фразу.
ALSO = {"stop": ("стоп",), "louder": ("громче",), "quieter": ("тише",)}
#: Слышно не ниже — сказано. Облака нет — ошибиться не страшно, а не расслышать — это «интернета нет» в ответ: порог ниже,
#: чем у имени. Облако ещё думает — оно ответит и само, и порог выше (замер — ``training/kws/README.md``). «Продолжай»
#: слышится и в чужих словах, но само звучит ясно; а «обновись» — это минута тишины.
SURE, HASTY, SURER = 0.6, 0.7, {"prodolzhai": 0.85, "obnovis": 0.85}
#: Просьба коротка. Говорят дольше — рассказывают, и слово в рассказе — не просьба, с.
LONG_S = 8.0
#: Судить через раз: так вдвое быстрее. Столько ждём ответа, с; колонке на него хватает секунды.
EVERY, ANSWER_S = 2, 5.0
#: Обе модели слушают разом: ядер у колонки четыре.
_BESIDE = ThreadPoolExecutor(2, "own-words")


def asked(base: Path, pcm: bytes, own: dict, log: Callable[[str], None], skip: frozenset = frozenset(),
          hasty: bool = False, drowned: bool = False) -> tuple:
    """О чём просят во фразе — словами для ``code_command``; не разобрать — пусто. ``own`` — что в ней услышала модель
    имени, ``skip`` — слова, которым сейчас не верим, ``hasty`` — облако ещё может ответить, ``drowned`` — имя слышно
    еле-еле, а буквами нет вовсе: фразу разбирать незачем, в гуле слышны только отдельные слова."""
    if len(pcm) > LONG_S * 2 * station_ear.WINDOW:
        return ()
    words = _BESIDE.submit(_listen, base, pcm, log)
    whole = () if drowned else station_phrases.asked(base, pcm, log, bool(skip), hasty)
    if whole and whole != station_phrases.ALONE:
        return whole
    heard = words.result()  # буквами слышно одно имя — может, слово разберёт эта модель: в гуле ей проще
    if heard:
        two = sorted(heard, key=heard.get, reverse=True)[:2]
        log("👂 своё ухо: " + ", ".join(f"{word} {heard[word]:.2f}" for word in two))
    sure = HASTY if hasty else SURE
    return next((wish for wishes, told in ((MEANT, heard), (ALSO, own)) for word, wish in wishes.items()
                 if word not in skip and told.get(word, 0.0) >= SURER.get(word, sure)), whole)


def _listen(base: Path, pcm: bytes, log: Callable[[str], None]) -> dict:
    """Насколько слышно каждое слово в лучшем его месте. Вокруг фразы — по секунде тишины: модель судит о последней
    секунде, и так в неё целиком попадут и первое слово, и последнее."""
    program, model = base / station_ear.PROGRAM, base / MODEL
    if not (program.is_file() and model.is_file()):
        return {}
    around, best = bytes(2 * station_ear.WINDOW), {}
    try:
        told = subprocess.run([str(program), str(model), str(EVERY)], input=around + pcm + around,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=ANSWER_S, check=True).stdout
        for line in told.decode("ascii").splitlines():
            words = line.split()
            for word, sure in zip(words[::2], map(float, words[1::2])):
                best[word] = max(sure, best.get(word, 0.0))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"⚠ своё ухо, слова: {type(exc).__name__}: {str(exc)[:120]}")
        return {}
    return best
