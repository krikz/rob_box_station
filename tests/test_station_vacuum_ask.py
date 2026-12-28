"""Просьба к пылесосу словами: что понимает код, а что отдаёт модели."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_vacuum_ask import Order, answered, asked, asked_there  # noqa: E402


@pytest.mark.parametrize("do, phrases", {
    "start": ["Пропылесось", "пропылесось, пожалуйста", "запусти пылесос", "включи пылесос", "пропылесось на кухне",
              "уберись в комнате", "начни уборку", "сделай уборку в квартире", "пусть пылесос уберётся", "про пылесос",
              "пылесос, уберись", "пора пропылесосить", "пылесос", "попылесось", "попылесось, говорю",
              "попылесуй на кухне", "запусти всю уборку"],
    "stop": ["останови пылесос", "пылесос, стоп", "хватит пылесосить", "выключи пылесос", "прекрати уборку"],
    "home": ["пылесос, на базу", "верни пылесос на базу", "отправь пылесос домой", "пусть пылесос едет заряжаться",
             "отправь робот-пылесос на зарядку"],
    "where": ["где пылесос", "где стоит пылесос", "куда едет пылесос"],
    "find": ["найди пылесос", "пылесос, отзовись", "пусть пылесос подаст голос"],
    "status": ["сколько зарядки у пылесоса", "что делает пылесос", "как там пылесос", "пылесос закончил?",
               "как там уборка", "уборка закончилась?", "пылесос на базе?", "пылесос заряжен?"],
    "wear": ["что с щётками у пылесоса", "когда менять фильтр у пылесоса"],
    "resume": ["продолжи уборку", "пылесос, продолжай"],
    "join": ["подключи пылесос", "как подключить пылесос"],
}.items())
def test_plain_request_needs_no_model(do, phrases):
    assert {phrase: getattr(asked(phrase), "do", None) for phrase in phrases} == dict.fromkeys(phrases, do)


@pytest.mark.parametrize("phrase, level", [
    ("сделай пылесос потише", "0"), ("тихий режим пылесоса", "0"), ("верни пылесосу обычный режим", "1"),
    ("пылесось сильнее", "2"), ("пылесос на максимум", "3"), ("включи пылесосу турбо режим", "3")])
def test_power_has_four_levels(phrase, level):
    assert asked(phrase) == Order("power", level)


@pytest.mark.parametrize("phrase", [
    "пропылесось через час", "включи лампу", "включи джаз", "расскажи про пылесос", "какой пылесос лучше купить",
    "сколько стоит пылесос", "не пылесось", "не запускай пылесос", "выключи пылесосу голос", "что такое пылесос",
    "кто придумал пылесос", "стоп", "хватит", "домой", "как дела", "где ты", "продолжи", "сделай потише", "убери звук",
    "поставь будильник", ""])
def test_the_rest_is_for_the_model(phrase):
    """«Не запускай» — тоже: спутать его с «запускай» хуже, чем переспросить модель."""
    assert asked(phrase) is None


@pytest.mark.parametrize("phrase", ["уберись", "начни уборку", "хватит убираться", "как там уборка"])
def test_unnamed_vacuum_is_only_a_guess(phrase):
    """«Уберись» в доме без пылесоса — не к нему."""
    assert asked(phrase).guess and not asked("пропылесось").guess


@pytest.mark.parametrize("phrase, do", [
    ("хватит", "stop"), ("стоп", "stop"), ("на базу", "home"), ("домой", "home"), ("верни его", "home"),
    ("где он", "where"), ("сколько зарядки", "status"), ("он закончил?", "status"), ("продолжай", "resume"),
    ("на максимум", "power"), ("подай голос", "find")])
def test_near_the_talk_its_name_is_not_needed(phrase, do):
    assert asked(phrase, near=True).do == do and asked(phrase) is None


@pytest.mark.parametrize("phrase, order", [
    ("пропылесось на кухне", Order("start", "кухне")), ("пропылесось в детской комнате", Order("start", "детской")),
    ("пропылесось в комнате", Order("start")), ("пропылесось квартиру", Order("start")),
    ("пылесос, поезжай на кухню", Order("goto", "кухню")), ("пылесос, поезжай", Order("home")),
    ("пылесос убрал кухню?", Order("status"))])
def test_a_room_is_a_place_even_before_it_is_on_the_plan(phrase, order):
    """Кухню просят отдельно — убирать всю квартиру нельзя: пусть колонка скажет, что такого места не знает."""
    assert asked(phrase) == order


@pytest.mark.parametrize("phrase, near, do", [
    ("пропылесось", False, "start"), ("уберись", False, "start"), ("убери", False, "start"), ("помой", False, "start"),
    ("убири", False, "start"),  # так «убери» слышит MiniMax
    ("пылесос, подъедь", False, "goto"), ("пылесос, поезжай", False, "goto"), ("подъезжай", True, "goto"),
    ("поезжай", False, None), ("включи", False, None), ("включи радио", False, None), ("убери звук", False, None),
    ("пылесос, стоп", False, None), ("", False, None)])
def test_a_named_place_makes_it_clean_there_or_go_there(phrase, near, do):
    """Название места из просьбы уже вынуто: «включи радио на кухне» — не пылесосу."""
    order = asked_there(phrase, near)
    assert (order and order.do) == do


@pytest.mark.parametrize("phrase", ["включи лампу", "сделай потише", "громче", "который час"])
def test_near_the_talk_foreign_requests_stay_foreign(phrase):
    """«Сделай потише» — это громкость колонки, даже если только что говорили о пылесосе."""
    assert asked(phrase, near=True) is None


@pytest.mark.parametrize("phrases, meant", [
    (["да", "Да, давай!", "запускай", "хорошо", "да, уже убрал", "всё убрано", "да запускай его"], True),
    (["нет", "не надо", "не сейчас", "подожди", "ну нет", "сначала уберу", "не запускай", "потом"], False),
    (["который час", "нет, включи лампу", "нет, давай", "расскажи сказку", ""], None)])
def test_answer_is_yes_no_or_not_an_answer(phrases, meant):
    """Непонятно, да или нет, — не запускаем: пусть решает разговор."""
    assert {phrase: answered(phrase) for phrase in phrases} == dict.fromkeys(phrases, meant)
