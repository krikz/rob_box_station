"""Чужой разговор остаётся дома: фраза, в которой своё ухо не слышало имени, в облако не идёт (#7270 в rob_box_project).

До v0.13 колонка отдавала облаку всё, что услышала, и только по тексту решала, звали ли её: 26.12 за полтора часа туда
ушло тридцать девять фраз соседнего робота. Это и чужая речь в чужих руках, и деньги: Яндекс берёт за каждый запрос,
даже пустой. Замер 27–28.12 на колонке хозяина, 156 фраз: у всех 112 обращений имя слышно не слабее 0,29, а фраз без
имени слабее 0,15 — тридцать две, и ни одна не была просьбой к колонке.

Имени не слышно, а говорят, может быть, всё-таки ей:

* зовут второй раз подряд: обе фразы короткие, как «Игорёк!», и одна сразу за другой — вторая идёт в облако
  (:meth:`Apart.keeps`). Из тех тридцати двух под это подошли две;
* «который час… Игорёк!» — просьба прозвучала до имени: её распознают, когда прозвучит имя (:meth:`Apart.recall`).

А слышно оно вполсилы — решает второе мнение, буквы (:func:`station_phrases.called`): ясно звучит другое — фраза тоже
остаётся дома. Раньше облаку доставались и такие, по два десятка в день.

Ушей нет или колонку зовут не Игорьком — всё как раньше. Выключить — ``RBX_EAR_GATE=0``."""

from __future__ import annotations

import collections
import os
from typing import Callable, Iterable, NamedTuple

import station_name
import station_net

#: Слабее этого имя в фразе не звучало. А на медленной связи чужая фраза занимает и дорогу, и колонку: 30.12 в машине
#: четыре таких (имя в них — 0,16–0,24) колонка распознавала по пятнадцать секунд и не слышала ничего. Выше — теряем
#: своих: в поездке связь звалась медленной сто шестьдесят раз за четыре дня, и при 0,35 дома остались пять фраз с именем
#: 0,26–0,35 («не слышит», 1.01 в 10:12), а на быстрой связи четыре обращения из 169 были такой же силы.
FAINT, FAINT_SLOW = 0.15, 0.25
#: А короткая фраза, в которой имя хоть мелькнуло, — скорее всего, зовут: «Игорёк!» вполголоса ухо слышит на 0,10–0,14. За
#: четыре дня таких было тридцать, и за пятью следом звали снова. Лишних семь запросов в день — не цена.
HINT = 0.08
#: Зовут снова: обе фразы не длиннее (голое имя — 1,2–2,5 с), и вторая начата не позже стольких секунд после первой.
CALL_S, AGAIN_S = 2.5, 6.0


class Said(NamedTuple):
    """Фраза, которая осталась дома: когда кончилась, сколько длилась и сам звук."""

    ended: float
    seconds: float
    pcm: bytes


class Apart:
    """Последние фразы, сказанные не колонке. Дальше её памяти они не уходят, и помнит она их секунды."""

    def __init__(self, log: Callable[[str], None]) -> None:
        self._log = log
        self._on = os.environ.get("RBX_EAR_GATE", "1").strip() != "0"
        self._said: collections.deque = collections.deque(maxlen=3)
        self._called = float("-inf")  # когда кончилась прошлая короткая фраза без имени

    def keeps(self, own: dict, wake_words: Iterable[str], said: Said, other: bool = False) -> bool:
        """Оставить ли фразу дома. ``own`` — что слышало в ней своё ухо; ушей нет — имя могло и прозвучать. ``other`` —
        буквами ясно слышно другое: тогда и половинной силы имени мало."""
        short, name = said.seconds <= CALL_S, own.get(station_name.NAME, 1.0)
        faint = FAINT_SLOW if station_net.PACE.slow else HINT if short else FAINT
        doubted = other and not short and faint <= name < station_name.MAYBE
        if not (self._on and station_name.learnt(wake_words)) or name >= faint and not doubted:
            return False
        again = short and said.ended - said.seconds - self._called <= AGAIN_S
        self._called = said.ended if short and not again else float("-inf")
        if again:
            return False
        self._said.append(said)
        self._log(f"🔇 {said.seconds:.1f} с: имени {'нет среди букв' if doubted else 'не слышно'} ({station_name.loudest(own)}) — "
                  "остаётся дома")
        return True

    def recall(self, since: float) -> list:
        """Что сказали не раньше ``since``: прозвучало имя, и одна из этих фраз — может быть, просьба."""
        late = [said for said in self._said if said.ended >= since]
        self._said.clear()
        return late
