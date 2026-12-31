"""Чья машина и какой в ней двигатель — по первым восьми знакам номера кузова.

Дальше в номере — сама машина: это личное, и колонка их не берёт (:meth:`station_elm.Elm.number`)."""
from __future__ import annotations

#: Кто собрал — первые три знака.
_MAKERS = {mark: name for name, marks in {
    "Lada": "XTA", "УАЗ": "XTT", "ГАЗ": "X96 XTH", "Renault": "X7L VF1", "Hyundai": "Z94 X7M KMH TMA NLH",
    "Kia": "XWE KNA KNB KNC KND KNE U5Y", "Volkswagen": "WVW WV1 WV2 XW8", "Skoda": "TMB", "Audi": "WAU TRU WUA",
    "BMW": "WBA WBS WBY X4X", "Mercedes-Benz": "WDB WDD WDC W1K W1N", "Opel": "W0L XUF", "Ford": "WF0 X9F Z6F 1FA 1FM",
    "Porsche": "WP0 WP1", "Peugeot": "VF3", "Citroen": "VF7", "Fiat": "ZFA", "Volvo": "YV1", "Land Rover": "SAL",
    "Toyota": "JTD JTE JTM JTN JTM SB1 NMT XW7 VNK", "Lexus": "JTH JTJ", "Honda": "JHM SHH SHS",
    "Nissan": "JN1 JN8 SJN Z8N", "Mazda": "JMZ JM1", "Mitsubishi": "JMB JA4", "Subaru": "JF1 JF2",
    "Suzuki": "JSA TSM", "Chevrolet": "KL1 XUU X9L 1G1 KLA", "Chery": "LVV LVT", "Haval": "LGW XZG", "Geely": "L6T LB3",
    "Changan": "LS4 LS5", "BYD": "LGX LC0",
}.items() for mark in marks.split()}
#: Калужский завод: под одним знаком — три марки. Мицубиси узнаём по модели, знаки 6–7: «Аутлендер» и «Паджеро Спорт».
_KALUGA, _KALUGA_MITSUBISHI = "Z8T", ("CW", "GF", "GG", "KH", "KS")
#: Пежо и Ситроен пишут в номере двигатель: первые два знака его кода → литры. Дизелей здесь нет: их расход не посчитать.
_FRENCH = {"KF": 1.4, "8F": 1.4, "NF": 1.6, "N6": 1.6, "5F": 1.6, "RF": 2.0}


def known(number: str) -> tuple:
    """(марка, литры): чего по номеру не видно, того и нет — пусто и ноль."""
    who, model = number[:3], number[5:7]
    if who == _KALUGA:
        maker = "Mitsubishi" if model in _KALUGA_MITSUBISHI else "Peugeot или Citroen"
    else:
        maker = _MAKERS.get(who, "")
    return maker, _FRENCH.get(model, 0.0) if who in (_KALUGA, "VF3", "VF7") else 0.0
