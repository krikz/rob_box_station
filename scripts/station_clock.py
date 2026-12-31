"""Часы, которые не прыгают, — и время, которое колонке скажет интернет.

Батарейки у часов колонки нет: из розетки она просыпается с тем временем, на котором погасла. 30.12.2026 в машине она
включилась вчерашней, и через тринадцать минут ``chronyd`` перевёл часы на сутки вперёд — посреди сказки: сторож
глухоты решил, что звук висит 83 429 секунд, и оборвал её. Поэтому сроки считаем по :func:`steady`, а верное время
берём из первого же ответа интернета: ``chronyd`` по мобильной сети находит его не сразу, а новогодняя полночь ждать
не станет."""
from __future__ import annotations

import contextlib
import email.utils
import http.client
import time
from pathlib import Path
from typing import Callable, Iterable, Optional

_BEGAN = time.time() - time.monotonic()
#: Часы сверены после этого включения. Метка в памяти: перезапуск программы её не трогает, а розетка стирает — вместе со
#: временем.
MARK = Path("/tmp/clock.right")
#: Кто скажет время: заголовок ``Date`` есть у каждого, и шифр не нужен — с чужим временем он бы и не сошёлся.
HOSTS = ("ya.ru", "www.google.com", "mail.ru")
#: Столько ждём ответа; так часто спрашиваем, пока интернета нет; на столько часы и так верны.
WAIT_S, AGAIN_S, FINE_S = 4.0, 5.0, 2.0


def steady() -> float:
    """Секунды, как у ``time.time()`` при запуске, — но перевод часов их не сдвинет: для сроков, а не для календаря."""
    return _BEGAN + time.monotonic()


def right() -> bool:
    """Верить ли календарю: сверены ли часы с интернетом после этого включения. Без него колонка просыпается с тем
    временем, на котором погасла, — и «полночь» по нему наступила бы в пять утра."""
    return MARK.exists()


def _mark() -> None:
    with contextlib.suppress(OSError):
        MARK.touch()


def told(host: str) -> Optional[float]:
    """Который час, по словам этого сервера, — или ``None``. В дороге адрес и соединение ждут секундами, а время сервер
    скажет, только получив вопрос: от вопроса до ответа и считаем."""
    link = http.client.HTTPConnection(host, timeout=WAIT_S)
    try:
        link.connect()
        began = time.monotonic()
        link.request("HEAD", "/")
        said = email.utils.parsedate_to_datetime(link.getresponse().headers["Date"]).timestamp()
    except (OSError, http.client.HTTPException, TypeError, ValueError):  # молчит или без даты
        return None
    finally:
        link.close()
    took = time.monotonic() - began
    return said + 0.5 + took / 2 if took < WAIT_S / 2 else None  # секунды там целые, а половина пути — уже прошлое


def _put(moment: float) -> None:
    time.clock_settime(time.CLOCK_REALTIME, moment)


def keep_right(log: Callable[[str], None], ask: Callable[[str], Optional[float]] = told,
               put: Callable[[float], None] = _put, hosts: Iterable[str] = HOSTS,
               nap: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.time,
               mark: Callable[[], None] = _mark) -> None:
    """Дождаться интернета и, если часы ушли, поставить их; верны — отметить это (:func:`right`). Одному серверу не
    верим: нужны двое, кто сказал одно и то же. Для своего потока: дальше часы ведёт ``chronyd``."""
    heard: list = []
    while True:
        for host in hosts:
            said = ask(host)
            if said is None:
                continue
            ahead = said - clock()
            if any(abs(ahead - other) < FINE_S for other in heard):
                if abs(ahead) >= FINE_S:
                    try:
                        put(clock() + ahead)
                    except (OSError, AttributeError) as exc:  # не root или не Linux
                        log(f"⏱ часы не перевелись: {type(exc).__name__}")
                        return
                    log(f"⏱ часы поставила по интернету: было на {-ahead:+.0f} с")
                else:
                    log("⏱ часы сверила с интернетом: верны")
                mark()
                return
            heard.append(ahead)
        nap(AGAIN_S)
