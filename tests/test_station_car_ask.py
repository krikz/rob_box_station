"""Вопрос о машине словами: что понимает код, а что оставляет модели."""

import car_kit  # noqa: F401  (путь к scripts)
import pytest
from station_car_ask import Order, asked


@pytest.mark.parametrize("phrase, do", [
    ("что с машиной", "check"), ("как там наша машина", "check"), ("проверь, пожалуйста, машину", "check"),
    ("с машиной всё в порядке?", "check"), ("машина себя нормально чувствует", "check"), ("что с двигателем", "check"),
    ("проведи диагностику машины", "check"), ("считай показания машины", "check"),
    ("есть ошибки в машине", "errors"), ("почему горит чек в машине", "errors"), ("что за ошибка у машины", "errors"),
    ("сбрось ошибки машины", "erase"), ("подключись к машине", "join"), ("найди адаптер", "join"),
    ("подключись к одиби 2", "join"), ("подключись к OBD2 модулю в машине", "join"), ("отключись от машины", "leave"),
    ("забудь адаптер", "forget"), ("какая температура двигателя", "engine"), ("машина прогрелась", "engine"),
    ("сколько бензина в машине", "fuel"), ("сколько жрёт машина", "burn"), ("что с расходом у машины", "burn"),
    ("сколько оборотов у двигателя", "rpm"), ("какое напряжение в машине", "battery"),
    ("какой пробег у машины", "mileage"),
])
def test_a_question_that_names_the_car(phrase, do):
    assert asked(phrase) == Order(do)


@pytest.mark.parametrize("phrase, do", [
    ("сколько у нас осталось бензина", "fuel"), ("сколько топлива в баке", "fuel"), ("какой расход", "burn"),
    ("что там с расходом топлива", "burn"), ("почему горит чек", "errors"), ("у меня чек загорелся", "errors"),
    ("с какой скоростью мы едем", "speed"), ("как аккумулятор", "battery"), ("генератор работает?", "battery"),
    ("какой уровень масла", "oil"), ("какая температура за бортом", "outside"), ("сделай диагностику", "check"),
])
def test_a_question_only_a_known_car_answers(phrase, do):
    assert asked(phrase) == Order(do, guess=True)


@pytest.mark.parametrize("phrase", [
    "что с машинкой", "расскажи про машину", "нарисуй машину", "покажи машину", "какая машина", "что за машина",
    "есть ли у меня машина", "включи песню про машину", "машина времени", "что со стиральной машиной",
    "сколько стоит бензин", "какая температура на улице", "сколько градусов", "какая скорость света",
    "проверь ошибки в диктанте", "забудь про машину", "подключи телефон", "заведи машину", "где машина",
    "сколько осталось", "погаси свет", "бензин", "ошибка", "сколько ест кот", "как дела", "проверь обновление",
    "какой заряд у пылесоса", "",
])
def test_the_rest_is_for_the_model(phrase):
    assert asked(phrase) is None


@pytest.mark.parametrize("phrase, do", [("а бензин?", "fuel"), ("а сколько градусов", "engine"), ("а ошибки", "errors"),
                                        ("обороты", "rpm"), ("расход", "burn")])
def test_one_word_is_enough_right_after_a_talk_about_the_car(phrase, do):
    assert asked(phrase, near=True) == Order(do) and asked(phrase) in (None, Order(do, guess=True))


@pytest.mark.parametrize("phrase, litres", [
    ("двигатель один и шесть", 1.6), ("двигатель один шесть", 1.6), ("объём двигателя 1,6", 1.6),
    ("у меня двигатель 1.6 литра", 1.6), ("мотор полтора литра", 1.5), ("двигатель два литра", 2.0),
    ("объем двигателя два и пять", 2.5),
])
def test_volume_of_the_engine(phrase, litres):
    assert asked(phrase) == Order("volume", litres=litres)


def test_not_every_number_near_an_engine_is_its_volume():
    assert asked("двигатель сто двадцать") is None and asked("у меня мотор сломался") is None
