"""Когда колонка начинает слушать фразу и когда та кончилась: на громкий голос — вместе с началом слова, на имя — и
вполголоса, и с другого конца комнаты.

26.12, записи ``10.1.1.13``: голос хозяина — 150–300 RMS при пороге 150. Из 47 его обращений, сказанных на пятую часть
тише, порог не заметил бы 13, а у четырёх из семи, которые облако не разобрало, начало записи срезано: «Чек», «Кошелёк».
"""
import array
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_hearing  # noqa: E402
import station_host as sh  # noqa: E402

ROOM, QUIET, LOUD = 25, 110, 300  # комната, голос вполголоса (порог — 150) и обычный


class _Over(Exception):
    """Запись кончилась, а фразы не было: настоящий микрофон ждал бы дальше."""


class _Tape:
    """Микрофон и ухо с одной ленты: куски ровной громкости; в куске «имя» ухо его слышит, как только оно сказано."""

    levels = station_hearing.RAW

    def __init__(self, *parts, before: tuple = (ROOM, 4.0)) -> None:
        self.frames, self.said, self.at = [], [], 0
        for level, seconds, *name in (before, *parts):  # порог опускается к шуму комнаты за секунды
            self.frames += [level] * round(seconds / sh.FRAME_S)
            self.said += [len(self.frames)] if name else []

    def frame(self) -> bytes:
        if self.at == len(self.frames):
            raise _Over
        self.at += 1
        return array.array("h", [self.frames[self.at - 1]] * (sh.FRAME_IN // 2)).tobytes()

    def hear(self, frame: bytes) -> dict:
        return {"igorek": 0.97 if any(0 <= self.at - end < 10 for end in self.said) else 0.01}


def _phrase(tape: _Tape, ear: bool = True, **more) -> tuple:
    """Фраза и громкость её кадров; хвост тишины — тоже фраза."""
    vad = sh.Vad(tape if ear else None, lambda heard: heard.get("igorek", 0.0), **more)
    phrase = vad.utterance(tape)
    sound = array.array("h", phrase.pcm)
    return phrase, list(sound[::sh.FRAME_IN // 2])  # громкость ровная — хватит одного отсчёта на кадр


def test_quiet_name_starts_a_phrase():
    tape = _Tape((QUIET, 0.6, "имя"), (QUIET, 1.5), (ROOM, 2.0))
    phrase, levels = _phrase(tape)
    assert levels.count(QUIET) == 70  # всё сказанное: и имя, и просьба
    assert phrase.named and phrase.heard["igorek"] == 0.97
    assert levels[-1] == ROOM and levels.count(ROOM) < 60  # кончилась тишиной, а не лентой


def test_quiet_talk_without_the_name_is_not_a_phrase():
    with pytest.raises(_Over):
        _phrase(_Tape((QUIET, 3.0), (ROOM, 2.0)))


def test_quiet_answer_is_heard_when_the_station_waits_for_it():
    """«Игорёк!» — «слушаю» — «Который час?», и то и другое вполголоса; так же «стоп» спросонья, пока звонит."""
    phrase, levels = _phrase(_Tape((QUIET, 1.2), (ROOM, 2.0)), expects=lambda: True)
    assert levels.count(QUIET) == 40 and not phrase.named
    assert phrase.seconds == pytest.approx(1.2 + 0.8, abs=0.25)


def test_station_without_an_ear_waits_for_a_loud_voice():
    with pytest.raises(_Over):
        _phrase(_Tape((QUIET, 0.6, "имя"), (QUIET, 1.5), (ROOM, 2.0)), ear=False)


@pytest.mark.parametrize("ear", [True, False], ids=["с ухом", "без уха"])
def test_quiet_beginning_of_a_word_is_not_lost(ear):
    """Слово начато негромко: порог сработал на середине, а в записи оно целиком."""
    phrase, levels = _phrase(_Tape((QUIET, 0.45), (LOUD, 1.0), (ROOM, 2.0)), ear)
    assert levels.count(QUIET) == 15 and levels.count(LOUD) == 33
    assert not phrase.named and phrase.seconds == pytest.approx(0.15 + 0.15 + 1.0 + 0.8, abs=0.2)  # запас — не её длина


def test_person_sees_at_once_that_the_name_was_heard():
    """Кольцо отвечает на имя, пока человек договаривает просьбу, и один раз за фразу."""
    heard_at: list = []
    tape = _Tape((LOUD, 0.6, "имя"), (LOUD, 2.0), (ROOM, 2.0))
    phrase, _ = _phrase(tape, on_name=lambda: heard_at.append(tape.at))
    assert heard_at == tape.said and phrase.named  # сразу, как сказано, — просьбе ещё две секунды


def _with_pauses(*parts, **more) -> tuple:
    """Фраза и сколько кадров речи было в каждом вопросе облаку, заданном в паузе."""
    asked: list = []

    def on_pause(pcm: bytes, seconds: float) -> int:
        asked.append(sum(level > ROOM for level in array.array("h", pcm)[::sh.FRAME_IN // 2]))
        return len(asked)

    return _phrase(_Tape(*parts), on_pause=on_pause, **more)[0], asked


def test_cloud_is_asked_while_the_phrase_is_still_ending():
    """Договорил — облако спрошено сразу, со всей речью, а не через 0,8 с тишины."""
    phrase, asked = _with_pauses((LOUD, 0.6, "имя"), (LOUD, 1.5), (ROOM, 2.0))
    assert asked == [70] and phrase.ahead == 1
    phrase, asked = _with_pauses((LOUD, 1.5), (ROOM, 2.0), expects=lambda: True)  # имени не было, но ответа ждут
    assert asked == [50] and phrase.ahead == 1


def test_person_who_only_took_a_breath_is_heard_to_the_end():
    phrase, asked = _with_pauses((LOUD, 0.6, "имя"), (ROOM, 0.5), (LOUD, 1.5), (ROOM, 2.0))
    assert asked == [20, 70] and phrase.ahead == 2  # начатое в первой паузе выброшено


def test_last_word_said_quietly_is_not_lost():
    """Конец фразы тише порога: вопрос, заданный до него, не годится — фразу спросят целиком."""
    phrase, asked = _with_pauses((LOUD, 0.6, "имя"), (ROOM, 0.35), (QUIET, 0.3), (ROOM, 2.0))
    assert asked == [20] and phrase.ahead is None


def test_talk_in_the_room_is_not_asked_about_twice():
    phrase, asked = _with_pauses((LOUD, 1.5), (ROOM, 2.0))
    assert asked == [] and phrase.ahead is None


def test_name_in_the_middle_of_a_talk_starts_the_phrase_anew():
    """Телевизор говорит шестую секунду — и тут звучит имя: просьба — то, что с имени, а не всё подряд."""
    talk = [(LOUD, 0.45), (60, 0.15)] * 10
    phrase, levels = _phrase(_Tape(*talk, (LOUD, 0.6, "имя"), (LOUD, 1.5), (ROOM, 2.0)))
    assert phrase.named and (levels.count(LOUD) + levels.count(60)) * sh.FRAME_S == pytest.approx(1.2 + 1.5, abs=0.1)


def test_name_at_the_end_of_a_request_keeps_the_request():
    """«Который час, Игорёк?» — просьба сказана до имени."""
    phrase, levels = _phrase(_Tape((LOUD, 1.5), (LOUD, 0.6, "имя"), (ROOM, 2.0)))
    assert phrase.named and levels.count(LOUD) == 70


def test_one_name_is_one_phrase():
    """Голое «Игорёк» кончилось тишиной, а ухо ещё помнит его хвост: второй фразы из него не выходит."""
    tape = _Tape((LOUD, 0.6, "имя"), (ROOM, 3.0))
    tape.hear = lambda frame: {"igorek": 0.97 if any(0 <= tape.at - end < 36 for end in tape.said) else 0.01}
    vad = sh.Vad(tape, lambda heard: heard.get("igorek", 0.0))
    assert vad.utterance(tape).named
    with pytest.raises(_Over):
        vad.utterance(tape)


def test_name_after_the_beginning_does_not_vouch_for_the_first_word():
    """Имя нашлось далеко от начала — первое слово фразы им не было: исправлять в тексте нечего."""
    phrase, _ = _phrase(_Tape((LOUD, 3.0), (LOUD, 0.6, "имя"), (ROOM, 2.0)))
    assert phrase.named and phrase.heard["igorek"] == 0.01


@pytest.mark.parametrize("parts, talking", [
    ([(ROOM, 1.0)], False), ([(ROOM, 0.5), (QUIET, 0.3)], True), ([(LOUD, 0.03), (ROOM, 1.0)], False), ([], False)],
    ids=["тишина", "вполголоса", "щелчок", "ничего"])
def test_station_knows_that_someone_is_talking_on(parts, talking):
    vad = sh.Vad()
    vad.noise = ROOM
    frames = [array.array("h", [level] * (sh.FRAME_IN // 2)).tobytes()
              for level, seconds in parts for _ in range(round(seconds / sh.FRAME_S))]
    assert vad.talking(frames) is talking


def _far_away(*parts) -> _Tape:
    """Тот же микрофон после заводской обработки: комната — 3, голос издалека — 10–50."""
    tape = _Tape(*parts, before=(3, 15.0))
    tape.levels = station_hearing.CLEAN
    return tape


def test_weak_voice_is_heard_to_the_end():
    """26.12: из девяти просьб с другого конца комнаты пять обрывались через 0,8 с после имени, вполголоса — все."""
    phrase, levels = _phrase(_far_away((30, 0.6, "имя"), (4, 0.5), (50, 0.3), (14, 1.2), (30, 0.6), (3, 3.0)))
    assert phrase.named and [levels.count(level) for level in (30, 50, 14)] == [40, 10, 40]
    assert phrase.seconds == pytest.approx(3.2 + 0.8, abs=0.5)  # и кончилась, как только замолчали


def test_weak_answer_is_heard_when_the_station_waits_for_it():
    phrase, levels = _phrase(_far_away((25, 1.2), (3, 3.0)), expects=lambda: True)
    assert levels.count(25) == 40


class _Ride(_Tape):
    """Салон на ходу: гул в 60 Гц, а поверх — голос; куски — (громкость голоса, секунды, насколько слышно имя в конце)."""

    HUM = 1200

    def __init__(self, *parts) -> None:
        super().__init__(*(part[:2] for part in parts), before=(0, 8.0))
        self.name = {round((8.0 + sum(part[1] for part in parts[:number + 1])) / sh.FRAME_S): part[2]
                     for number, part in enumerate(parts) if len(part) > 2}

    def frame(self) -> bytes:
        if self.at == len(self.frames):
            raise _Over
        voice, begin = self.frames[self.at], self.at * sh.FRAME_IN // 2
        self.at += 1
        return array.array("h", [round(2 ** 0.5 * (self.HUM * math.sin(at * 2 * math.pi * 60 / sh.RATE)
                                                   + voice * math.sin(at * 2 * math.pi * 1000 / sh.RATE)))
                                 for at in range(begin, begin + sh.FRAME_IN // 2)]).tobytes()

    def hear(self, frame: bytes) -> dict:
        return {"igorek": max((name for end, name in self.name.items() if 0 <= self.at - end < 10), default=0.01)}


@pytest.mark.parametrize("ear", [True, False], ids=["с ухом", "без уха"])
def test_voice_is_heard_over_the_hum_of_the_road(ear):
    """Голос тише гула — порога «вчетверо громче шума» ему не взять. Но гул весь внизу, а голос выше (#311)."""
    phrase, _ = _phrase(_Ride((1000, 2.0), (0, 3.0)), ear)
    assert phrase.seconds == pytest.approx(2.0 + 0.8, abs=0.25) and not phrase.named


def test_hum_itself_is_not_a_phrase():
    with pytest.raises(_Over):
        _phrase(_Ride((0, 10.0)))


@pytest.mark.parametrize("levels, quiet, noise", [(station_hearing.RAW, ROOM, 600), (station_hearing.CLEAN, 3, 120)])
def test_new_noise_is_a_phrase_only_once(levels, quiet, noise):
    """Машина тронулась, включили вытяжку: шум вырос вчетверо. Прежде он так и оставался «фразой» — по двенадцать секунд
    подряд, пока не кончится, и просьбу в нём колонка дослушивала столько же."""
    tape = _Tape((noise, 60.0), (quiet, 2.0), before=(quiet, 15.0))
    tape.levels = levels
    vad = sh.Vad()
    assert vad.utterance(tape).seconds < 5
    with pytest.raises(_Over):
        vad.utterance(tape)


def test_long_speech_is_not_noise():
    """В речи паузы есть всегда: рассказ на десять секунд — одна фраза, а не три."""
    phrase, levels = _phrase(_Tape(*[(LOUD, 0.45), (60, 0.15)] * 16, (ROOM, 2.0)))
    assert phrase.seconds == pytest.approx(9.6 + 0.8, abs=0.3)


@pytest.mark.parametrize("name, heard", [(0.4, True), (0.2, False)])
def test_weak_name_in_the_hum_starts_a_phrase(name, heard):
    """Голоса не слышно и без низов, а имя — еле-еле: фразу не упускаем, звали ли — решат буквы."""
    ride = _Ride((110, 0.9, name), (110, 1.5), (0, 3.0))
    if not heard:
        with pytest.raises(_Over):
            _phrase(ride)
        return
    phrase, _ = _phrase(ride)
    assert not phrase.named and phrase.heard["igorek"] == name


def test_talk_behind_the_wall_does_not_prolong_a_request():
    phrase, _ = _phrase(_Tape((LOUD, 0.6, "имя"), (LOUD, 1.5), (60, 6.0)))
    assert phrase.seconds == pytest.approx(2.1 + 0.8, abs=0.5)
