"""Что в передаче: ленты у всех на своих серверах, и в дороге молчит то один, то другой.

30.12 в машине «подкаст про китайский язык» просили трижды, и трижды колонка молча ждала ленту первой из найденных, а
девять других не спросила. Теперь молчит лента — о тех же выпусках спрошен Apple, а потом и следующая передача: какая
откроется раньше, та и зазвучит. Сервер, который промолчал, час стоит в конце очереди.
"""
from __future__ import annotations

import concurrent.futures as cf
import itertools
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

import station_media as media
import station_net
from station_media import Gone, Offline, Show

#: Молчит столько секунд — спросить и следующего, на медленной связи — столько.
NEXT_S, NEXT_SLOW_S = 3.0, 4.0
#: Столько передач пробуем и столько секунд ждём хоть одну. Дальше колонка скажет, что связь плохая, и продолжит сама.
MOST, WITHIN_S = 5, 24.0
#: Сервер промолчал — столько секунд он последний.
SILENT_S = 3600.0
#: Столько выпусков от начала смотрим в поисках недослушанного, а если нужны все и лента молчит — столько знает Apple.
LOOK, MANY = 12, 50


class Feeds:
    """Чья лента откроется первой. Помнит серверы, которые молчат: и лент, и самих записей."""

    def __init__(self, log: Callable[[str], None], catalogue=media,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._log, self._catalogue, self._clock = log, catalogue, clock
        self._mute: dict = {}  # сервер → когда промолчал

    def mute(self, url: str) -> bool:
        """Молчал ли этот сервер недавно."""
        return self._clock() - self._mute.get(urlsplit(url).netloc, float("-inf")) < SILENT_S

    def silent(self, url: str) -> None:
        """Этот сервер промолчал."""
        self._mute[urlsplit(url).netloc] = self._clock()

    def first(self, shows: list) -> tuple:
        """``(передача, её первые выпуски)``. Не открылась ни одна — :class:`Offline`."""
        shows = sorted(shows, key=lambda show: self.mute(show.link) and not show.apple)[:MOST]
        return self._race([way for show in shows for way in self._ways(show, LOOK)])

    def whole(self, show: Show) -> list:
        """Все выпуски передачи, а молчит лента — последние."""
        return self._race(self._ways(show, None))[1]

    def _ways(self, show: Show, most: Optional[int]) -> list:
        """Откуда узнать её выпуски: ``(передача, откуда, сколько)``. Лента недавно молчала — сперва у Apple."""
        ways = [(show, self._feed, most), *([(show, self._latest, most)] if show.apple else [])]
        return ways[::-1] if self.mute(show.link) else ways

    def _race(self, line: list) -> tuple:
        """Спросить первого, а молчит — и следующего, пока кто-то не ответит."""
        asked, late, spare, until = {}, set(), None, self._clock() + WITHIN_S
        trouble: BaseException = Offline("лент нет")
        pool = cf.ThreadPoolExecutor(max(1, len(line)), thread_name_prefix="feed")
        try:
            while line or any(show != (spare and spare[0]) for show, _ in asked.values()):
                if line:
                    show, way, most = line.pop(0)
                    asked[pool.submit(way, show, most)] = show, way
                left, soon = until - self._clock(), NEXT_SLOW_S if station_net.PACE.slow else NEXT_S
                done = cf.wait(asked, max(0.0, min(soon, left) if line else left), cf.FIRST_COMPLETED).done
                if not done and left <= soon:
                    trouble = Offline("ленты молчат")
                    break
                late.update(() if done else asked)
                for job in [job for job in asked if job in done]:
                    show, way = asked.pop(job)
                    if job.exception():
                        trouble = job.exception()
                        self._log(f"📻 «{show.title}»: {trouble}")
                        if way == self._feed and not isinstance(trouble, Gone):
                            self.silent(show.link)
                        continue
                    for slow in late & set(asked):  # спрошены раньше и всё ещё молчат
                        if asked[slow][1] == self._feed:
                            self.silent(asked[slow][0].link)
                    if job.result() and not self.mute(job.result()[0].url):
                        return show, job.result()
                    # играть нечего или сервер записей молчит: годится, только если других передач нет
                    spare = spare if spare and spare[1] else (show, job.result())
                    line = [one for one in line if one[0] != show]
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        if spare is None:
            raise trouble if isinstance(trouble, Offline) else Offline(str(trouble))
        return spare

    def _feed(self, show: Show, most: Optional[int]) -> list:
        """Выпуски из ленты. Оборвалась на полпути — хватит и того, что дошло."""
        items: list = []
        try:
            for item in itertools.islice(self._catalogue.items(show), most):
                items.append(item)
        except Offline as exc:
            if not items:
                raise
            self._log(f"📻 «{show.title}»: {exc} — хватит и того, что дошло: {len(items)}")
        return items

    def _latest(self, show: Show, most: Optional[int]) -> list:
        return self._catalogue.latest(show, most or MANY)
