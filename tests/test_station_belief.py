"""«Верю — не верю»: колонка говорит удивительное, а верить ли — решают голосом, судит код."""
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_belief as sb  # noqa: E402
import station_book  # noqa: E402
import station_games as sg  # noqa: E402
import station_light  # noqa: E402
import station_phrases as sp  # noqa: E402
from station_offline import sentences  # noqa: E402

TRUE = "@ звери\nУ осьминога три сердца.\n= правда. Два гонят кровь через жабры, а третье — по всему телу."
LIE = "@ космос\nНа Луне слышно, как лает собака.\n= неправда. Там нет воздуха, и звуку не по чему бежать."
REAL = ROOT / "assets" / "facts.txt"


def _game(tmp_path, *facts):
    (tmp_path / "assets").mkdir(exist_ok=True)
    (tmp_path / "assets" / "facts.txt").write_text("\n\n".join(facts), encoding="utf-8")
    games = sg.Games(lambda line: None, facts=station_book.Book(tmp_path, "facts", pytest.fail))
    games.say = lambda text: games.answered(text) or games.asked(text)
    return games


@pytest.mark.parametrize("text", [
    "верю не верю", "давай играть в верю не верю", "поиграем в веришь не веришь", "сыграй с нами в «верю — не верю»",
    "правда или неправда", "давай в правду или ложь", "правда или выдумка", "игра верю не верю"])
def test_game_is_asked_for(tmp_path, text):
    reply = _game(tmp_path, TRUE).say(text)
    assert reply.say.startswith(f"{sb._BEGIN} У осьминога три сердца.") and reply.say.endswith("?") and reply.asks
    assert reply.show == "about У осьминога три сердца."


@pytest.mark.parametrize("text", ["я тебе не верю", "верю", "это правда", "правда, что завтра снег", "загадай число"])
def test_other_talk_does_not_start_it(text):
    assert not sb.asked(text)


@pytest.mark.parametrize("fact, answer, right", [
    *((TRUE, answer, True) for answer in ("верю", "да", "правда", "это правда", "нет, это правда", "конечно", "бывает",
                                          "я верю, что у осьминога три сердца")),
    *((TRUE, answer, False) for answer in ("не верю", "нет", "неправда", "да нет, неправда", "не может быть", "конечно нет")),
    *((LIE, answer, True) for answer in ("не верю", "нет", "это неправда", "врёшь", "не бывает", "ты выдумываешь")),
    *((LIE, answer, False) for answer in ("верю", "да", "правда", "ага"))])
def test_answer_is_judged_and_explained(tmp_path, fact, answer, right):
    games = _game(tmp_path, fact)
    games.say("верю не верю")
    reply = games.say(answer)
    why = sb._split(fact.partition("\n")[2])[2]
    assert (reply.say.partition(" ")[0] in sb._RIGHT) is right and why in reply.say
    assert right or reply.say.startswith(sb._WRONG[fact is TRUE])
    assert games.answered("хватит").say.endswith(f"Вопросов было один, угадано — {'один' if right else 'ноль'}.")


def test_claims_follow_one_another_until_enough(tmp_path):
    games = _game(tmp_path, TRUE, LIE)
    said = games.say("верю не верю").say
    for _turn in range(4):
        said = games.say("верю" if said.rfind("осьминога") > said.rfind("Луне") else "не верю").say
        assert said.partition(" ")[0] in sb._RIGHT and ("Слушай дальше." in said or "А такое?" in said)
    end = games.say("хватит")
    assert end.say.endswith("Вопросов было четыре, угадано — четыре.") and end.show == "won" and not games.on()
    assert end.brief.endswith(sb._BYE)


def test_not_known_is_told_and_goes_on(tmp_path):
    games = _game(tmp_path, TRUE)
    games.say("верю не верю")
    assert games.say("не знаю").say.startswith("Это правда. Два гонят кровь")
    assert games.say("повтори").say.startswith("У осьминога три сердца.")
    assert games.say("всё, хватит").show == ""


def test_stop_at_once_is_not_a_score(tmp_path):
    games = _game(tmp_path, LIE)
    games.say("верю не верю")
    assert games.say("хватит").say == "Это выдумка. Там нет воздуха, и звуку не по чему бежать. Хорошо, в другой раз."


@pytest.mark.parametrize("text", ["включи музыку", "какая завтра погода", "расскажи сказку", "поставь таймер на пять минут", ""])
def test_other_requests_are_not_an_answer(tmp_path, text):
    games = _game(tmp_path, TRUE)
    games.say("верю не верю")
    assert games.answered(text) is None and games.answered("верю").asks


def test_every_expected_answer_is_understood(tmp_path):
    """Что своё ухо ждёт, то игра и понимает, — и так же, как ухо."""
    for meaning, phrase in sb._ON_CLAIM:
        games = _game(tmp_path, TRUE)
        games.say("верю не верю")
        reply = games.answered(phrase)
        first = reply.say.partition(" ")[0]
        assert {"yes": first in sb._RIGHT, "no": reply.say.startswith(sb._WRONG[True]), "give": reply.say.startswith("Это правда."),
                "again": reply.say.startswith("У осьминога"), "stop": not games.on()}[meaning], phrase


def test_only_what_is_voiced_is_told_without_the_net(tmp_path):
    games = _game(tmp_path, *(f"@ всё\nУтверждение {number}.\n= правда. Справка {number}." for number in range(9)))
    voiced = {*sb.spoken().values(), *(f"{word} {number}." for word in ("Утверждение", "Справка") for number in (2, 4, 6, 8))}
    games.ready = lambda text: bool(text) and set(sentences(text)) <= voiced
    reply, told = games.say("верю не верю"), []
    while reply.asks:
        assert games.ready(reply.say)
        told.append(next(one for one in reversed(sentences(reply.say)) if one.startswith("Утверждение")))
        reply = games.say("верю" if len(told) < 12 else "хватит")
    assert {*told} <= voiced and len({*told}) == 4 and games.ready(reply.brief)
    games.ready = lambda text: False
    assert games.say("верю не верю").say in sg.PHRASES["not_learnt"] and not games.on()


def test_told_claim_gives_way_to_another(tmp_path):
    games, asked = _game(tmp_path, *(f"@ всё\nУтверждение {number}.\n= правда. Справка {number}." for number in range(60))), []
    games.claimed = lambda: asked.append(set(games.claims().values()))
    before = set(games.claims().values())
    said = games.say("верю не верю").say
    claim = next(one for one in sentences(said) if one.startswith("Утверждение"))
    assert len(before) == len(sb.spoken()) + 2 * sb.STOCK and claim in asked[0]


def test_lamp_shows_who_it_is_about(monkeypatch):
    light, seen = station_light.Light.__new__(station_light.Light), []
    light._figures, light._flags = ROOT / "assets" / "lamp" / "figures.txt", ROOT / "assets" / "lamp" / "flags.txt"
    monkeypatch.setattr(light, "_visitor", lambda what, wake, stage, seconds: stage(None))
    monkeypatch.setattr(light, "_put_up", lambda job, picture: seen.append(picture["source"]))
    light.glimpse("about У осьминога три сердца.", True)
    assert len(seen) == 1 and 'effect "Осьминог"' in seen[0]
    light.glimpse("about Вода бывает сухой.", True)
    assert len(seen) == 1, "никого не назвали — лампа горит, как горела"


# ------------------------------------------------------------------ сама книжка


@pytest.mark.skipif(not REAL.exists(), reason="книжки ещё нет")
def test_book_is_fit_to_be_read_aloud():
    """По предложению на утверждение и на справку: без интернета звук лежит по предложениям. Числа — словами."""
    entries = station_book.load(REAL)
    truths = [sb._split(entry.text)[1] for entry in entries]
    assert len(entries) >= 60 and len({entry.text for entry in entries}) == len(entries)
    assert 0.35 < sum(truths) / len(truths) < 0.65
    for entry in entries:
        claim, _true, why = sb._split(entry.text)
        assert entry.text.count("\n") == 1 and entry.text.partition("\n= ")[2].startswith(("правда. ", "неправда. ")), entry.text
        for line in (claim, why):
            assert sentences(line) == [line] and len(line) <= 110 and not any(one.isdigit() for one in line), line
        assert not {"не", "ни", "нет"} & set(sb.words_of(claim)), claim


def test_ways_to_ask_are_known_to_the_own_ear(tmp_path):
    games = _game(tmp_path, TRUE)
    asks = [phrase for do, phrase in sp.ROWS if do == "veryu"]
    assert asks and all(games.asked(phrase).say.startswith(sb._BEGIN) for phrase in asks)
