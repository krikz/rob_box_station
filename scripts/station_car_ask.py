"""Вопрос о машине словами: то, что понятно без модели (ADR-0148). Остальное решает модель — у неё есть тул."""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from station_when import MINUTE, Phrase, spans
from station_words import VALUES, words_of


class Order(NamedTuple):
    """Что узнать или сделать. ``guess`` — машину не назвали («сколько бензина?»): отвечать, только если колонка с ней
    уже знакома. ``litres`` — объём двигателя, если его и назвали, ``minutes`` — сколько записывать, ``now`` — расход
    спросили не за поездку, а сейчас."""

    do: str
    guess: bool = False
    litres: float = 0.0
    minutes: float = 0.0
    now: bool = False


#: Слово → его смысл. Незнакомое слово, кроме :data:`_FILLERS`, — вопрос не отсюда: «сколько стоит бензин». «Машинки»
#: здесь нет: она игрушечная или стиральная.
_SENSE = re.compile("|".join(f"(?P<{sense}>{words})" for sense, words in {
    "car": "машин[аыуе]|машиной|автомобил(?:ь|я|ю|е|ем)|авто|тачк[аиуе]|тачкой|ласточк[аиуе]|ласточкой",
    "engine": "двигател(?:ь|я|ю|е|ем)|мотор(?:а|у|е|ом)?|движ(?:ок|ка|ку|ке|ком)",
    "adapter": r"адаптер(?:а|у|е|ом)?|обд2?|одиби2?|обиди2?|о[бд]иби|би|ди|obd\w*|odb\w*|elm\w*|бортов\w+",
    "computer": "компьютер(?:а|у|ом)?",
    "error": r"ошибк\w*|ошибок|чек(?:а|у|ом)?|неисправност\w+|поломк\w+",
    "light": r"горит|горел[аи]?|загорел(?:ся|ась|ось|ись)|мигает|замигал\w*|моргает|ругается|сигналит|сигнализирует"
             r"|лампочк\w+|лампа|значок|панел\w+|приборк\w+",
    "sensor": "датчик(?:а|у|и|ом|ов)?",
    "check": "проверь(?:те)?|проверить|посмотри(?:те)?|посмотреть|глянь|погляди|узнай|опроси|считай|прочитай|прочти",
    "exam": "диагностик(?:а|и|у|е|ой)|(?:само)?проверк[ау]|самопровер(?:ки|ок|ках)|продиагностируй|диагноз",
    "trouble": r"проблем\w*|неполадк\w+|болит|барахлит|здоров(?:а|ый)?",
    "whole": r"полн(?:ая|ую|ой|ый|остью)|капитальн\w+|целиком|подробн\w+|глубок\w+|тщательн\w+|досконально"
             r"|всю|весь|хорош(?:ая|ую|ей)",
    "yearly": "техосмотр",
    "look": "осмотр(?:а|ом)?",
    "cat": "катализатор(?:а|у|ом|е)?",
    "miss": r"пропуск(?:и|ов|ами|ах|ает|ают)?|тро(?:ит|ить|ил|ила|ение)",
    "spark": "зажигани(?:е|я|ю|ем|и)",
    "cylinder": r"цилиндр\w*",
    "tell": "расскажи(?:те)?|скажи(?:те)?|покажи(?:те)?|доложи",
    "how": "что|че|чо|как|чего|почему|отчего|зачем",
    "is": "есть|нет|нету|какие|какая|какой|каков[аы]?|какое|какую|сколько|много|мало",
    "za": "за",
    "not": "не",
    "state": r"состояни\w+|дела|самочувствие|чувствует|порядке?|норме|нормально|жив(?:а|ы|ой|ая)?|случилось|происходит"
             r"|творится|показывает|показал[аи]?|говорит|работает|исправн\w+",
    "data": r"показани\w+|данны[ех]",
    "temp": r"температур\w+|градус(?:ов|а)?|прогрел(?:ся|ась|ось)?|нагрел(?:ся|ась)|перегрел(?:ся|ась)|греется"
            r"|перегревается|прогрет\w?|горяч\w+|холодн\w+|теплы[йе]|теплая|остыл[аи]?",
    "fuel": r"бензин(?:а|у|ом|е)?|топлив[аоу]|топливом|солярк[аиу]|горюч\w+|бак(?:е|а)?",
    "left": "осталось|остался|полный|полон|хватит|хватает",
    "burn": "расход(?:а|у|ом|е)?",
    "eats": "жр(?:ет|ем)|ест|едим|куша(?:ет|ем)|расходу(?:ет|ем)|трат(?:ит|им)",
    "litres": "литр(?:а|ов|ы)?",
    "per": r"сто|сотн\w+|100",
    "km": r"километр\w*|км",
    "save": r"совет\w*|посоветуй|порекомендуй|рекомендаци\w+|уменьшить|снизить|сократить|экономи\w+|сэкономить",
    "rpm": "оборот(?:ы|ов|ах|ами|ам)",
    "speed": "скорост(?:ь|и|ью)|быстро",
    "go": "едем|едет|летим|движемся|едешь",
    "ride": "ехать",
    "trip": r"проехали|поездк\w+|пути|статистик\w+",
    "battery": "аккумулятор(?:а|у|е|ом)?|ак+ум(?:а|у|е|ом)?|напряжени(?:е|я|ю|ем)|вольт(?:аж)?"
               "|генератор(?:а|у|е|ом)?",
    "charges": "заряжен|заряжается|заряжает|заряда?|зарядк[аи]",
    "oil": "масл[ао]|маслом",
    "press": "давлени(?:е|я|ю|ем)",
    "oilcan": "масленк(?:а|и|у|ой)",
    "level": "уровень|уровня",
    "board": "бортом?|борту",
    "mileage": "пробег(?:а|е|ом)?|накатал[аи]?|намотал[аи]?",
    "join": "(?:пере)?подключи(?:те|сь|тесь|ть|ться)?|подключайся|соединись|соединиться|найди|настрой|привяжи"
            "|познакомься|свяжись",
    "joined": "подключил(?:ся|ась|ись)|подключен[аы]?|соединил(?:ся|ась)|связи",
    "leave": "отключи(?:те|сь|тесь|ть|ться)?|отключайся|отсоединись|отцепись",
    "forget": "забудь|отвяжи",
    "erase": "сбрось|сбросить|сотри|стереть|удали|удалить|убери|погаси|потуши|очисти",
    "write": "запиши(?:те)?|записать|записывай(?:те)?|записывать|пиши(?:те)?|писать|сними|снимай",
    "record": "запись|записи",
    "begin": "начни(?:те)?|начинай|веди|включи",
    "stop": "останови(?:те)?|закончи(?:те)?|заканчивай|прекрати(?:те)?|заверши|выключи|стоп|достаточно",
    "send": "пришли(?:те)?|прислать|отправь(?:те)?|отправить|отправляй|скинь(?:те)?|вышли|перешли",
    "chart": r"график(?:и|ов|ами)?|таблиц(?:а|у|ы)|отчет(?:ы|ом)?|диаграмм\w+|csv|цсв",
    "there": r"телег(?:а|у|е)|телеграм\w*|тг",
    "where": "где|когда|будут|будет|придут|обещал(?:а|и)?",
    "hint": r"подсказывай(?:те)?|подсказывать|подскажи(?:те)?|подсказк\w+|напоминай(?:те)?|предупреждай(?:те)?",
    "say": "говори(?:те)?|говорить",
    "gear": r"передач\w*|коробк\w+",
    "shift": r"переключ\w+",
    "enough": "перестань(?:те)?|хорош",
    "noise": r"шум(?:ит|ел[аио]?|ы|а|у|ом)?|звук(?:и|а|ов|ом|у|ами)?|стук(?:и|а|ом)?|стуч(?:ит|ало?|ат)|гул(?:а|ом)?"
             r"|гуд(?:ит|ел[аио]?|ят)|грем(?:ит|ел[аио]?)|грохо(?:чет|т|та|том)|скрип(?:ит|а|ом|ел[аио]?|ят)?|свист(?:а|ом)?"
             r"|свист(?:ит|ел[аио]?)|во(?:ет|й|ем)|дребезж(?:ит|ало?|ание|ат)|трещ(?:ит|ало?|ат)|треск(?:а|ом)?"
             r"|пищ(?:ит|ало?|ат)|писк(?:а|ом)?|скрежещет|скрежет(?:а|ом)?|шурш(?:ит|ало?)|шипит|шипело?|шипение"
             r"|жужжит|жужжало?|жужжание|бряка(?:ет|ло?)|бренч(?:ит|ало?)|тарахт(?:ит|ело?)|цока(?:ет|ло?)"
             r"|щелка(?:ет|ло?)|щелчки?|хруст(?:ит|а)?",
    "listen": "послушай(?:те)?|послушать|прислушайся|слышишь|определи(?:те)?|разберись|выясни",
    "odd": r"странн\w+|непонятн\w+|посторонн\w+|лишн\w+",
    "part": r"капот\w*|колес\w*|подвеск\w*|багажник\w*",
    "spot": r"салон\w*|впереди|сзади|спереди|справа|слева|снизу|сверху|ходу",
    "under": "под|откуда",
}.items()))
_FILLERS = set("а и ну ка же да ли то на в во по у к ко с со от из до о об про мне нам меня тебя мой моя моей мою "
               "моего моему моем нас наш наша нашей нашу нашего нашему себя там тут он она его ее ей ему ты сейчас "
               "теперь давай дай можешь можно нужно надо уже еще раз опять снова тогда пожалуйста все это этот эта мы "
               "вот сделай проведи попробуй быстренько слушай средний блютуз блютус блютузу блютуза bluetooth модуль "
               "модулю 2 два ту текущий мгновенный через говорю заново был такой большой высокий значит означает этим "
               "дальше".split())
#: «Какой сейчас расход» — не за поездку, а за последнюю минуту.
_NOW = {"сейчас", "текущий", "мгновенный"}
_ASKS = "how is za check tell"
_BESIDE = "car engine adapter data trip write record begin send chart there tell"
#: Смыслы, без которых это не вопрос; те, что рядом ничего не меняют; что узнать. Порядок важен: первое совпадение.
_RULES = [(set(needed.split()), set(f"{needed} {beside}".split()), do) for needed, beside, do in (
    # «проверь машину полностью», «полная диагностика», «капитальная проверка двигателя» — всё, что машина о себе знает
    *((f"whole {what}", f"{_ASKS} car engine state begin sensor", "inspect")
      for what in ("exam", "look", "check car", "check engine")),
    ("yearly", f"{_ASKS} car engine", "inspect"), ("look car", f"{_ASKS} engine", "inspect"),
    ("check sensor car", "engine state", "inspect"), ("check sensor engine", "state", "inspect"),
    ("erase error", "car engine light", "erase"),
    ("forget adapter", "car", "forget"),
    ("leave car", "adapter", "leave"), ("leave adapter", "car", "leave"),
    ("join car", "adapter exam computer", "join"), ("join adapter", "car computer exam", "join"),
    ("join exam", "car", "join"),
    ("joined car", "adapter how is", "check"), ("joined adapter", "how is computer", "check"),
    ("oil", f"{_ASKS} temp level car engine state", "oil"),
    *((lamp, f"{_ASKS} oil light press sensor error car engine state not", "oil_lamp")
      for lamp in ("oil light", "oil press", "oilcan light", "oilcan how")),
    ("burn", f"{_ASKS} fuel car engine go save trip litres per km", "burn"),
    ("eats car", f"{_ASKS} fuel litres per km", "burn"), ("eats fuel", f"{_ASKS} engine litres per km", "burn"),
    ("save fuel", f"{_ASKS} car engine go", "burn"), ("litres per is", "car go eats km", "burn"),
    ("board temp", f"{_ASKS} car", "outside"),
    ("engine temp", f"{_ASKS} car state not", "engine"), ("car temp", f"{_ASKS} engine not", "engine"),
    ("fuel", f"{_ASKS} left whole level car", "fuel"),
    ("rpm", f"{_ASKS} engine car", "rpm"),
    ("speed", f"{_ASKS} go car", "speed"),
    ("trip", f"{_ASKS} go car state km", "trip"), ("go is", "", "trip"),
    ("battery", f"{_ASKS} charges state car engine", "battery"), ("charges car", _ASKS, "battery"),
    ("mileage", f"{_ASKS} car", "mileage"),
    ("error", f"{_ASKS} light state data car engine", "errors"), ("cat", f"{_ASKS} car state error not", "catalyst"),
    *((f"miss {what}", f"{_ASKS} spark cylinder engine car not", "misfire")
      for what in ("spark", "cylinder", "engine", "car")),
    ("cylinder", f"{_ASKS} engine car state not", "misfire"),
    ("exam", f"{_ASKS} car engine state", "doctor"), ("trouble car", f"{_ASKS} engine not", "doctor"),
    ("trouble engine", f"{_ASKS} not", "doctor"),
    ("car how", "tell state check", "check"), ("car check", "state", "check"), ("car state", "tell is", "check"),
    ("car data", _ASKS, "check"),
    ("engine how", "tell state check", "check"), ("engine check", "state", "check"),
    ("engine state", "tell is", "check"),
    ("adapter how", "state check car", "check"), ("adapter check", "car", "check"),
    # «послушай, что шумит», «что это за стук под капотом», «послушай машину»
    *((what, f"{_ASKS} car engine part noise listen odd spot under not", "noise")
      for what in ("noise listen", "noise write", "noise car", "noise engine", "noise part", "noise how", "noise za",
                   "noise under", "listen car", "listen engine")),
    # чёрный ящик: «запиши показания», «сделай запись поездки», «хватит записывать», «пришли графики в телегу»
    *(("write " + what, _BESIDE, "record") for what in ("data", "trip")),
    *((f"{enough} {what}", _BESIDE, "enough") for enough in ("stop", "left") for what in ("write", "record")),
    *((f"send {what}", _BESIDE, "charts") for what in ("chart", "record", "data", "trip")),
    ("chart tell", _BESIDE, "charts"), ("chart car", _BESIDE, "charts"), ("chart trip", _BESIDE, "charts"),
    ("chart where", f"{_BESIDE} how is", "charts"), ("chart how", _BESIDE, "charts"),  # «ну че где графики» (31.12)
    ("record data", _BESIDE, "record"), ("record car", _BESIDE, "record"), ("record trip", _BESIDE, "record"),
    # «подсказывай передачи», «говори, когда переключаться» — и «хватит подсказывать»
    *((f"{enough} hint", "gear shift where car", "hush") for enough in ("not", "stop", "left", "enough")),
    *((f"{hint} {what}", "gear shift where car", "coach")
      for hint, what in (("hint", "gear"), ("hint", "shift"), ("say", "shift where"), ("tell", "shift where"))),
)]
#: То же одним словом — сразу после разговора о машине: «а бензин?», «а сколько градусов?».
_NEAR = [(set(needed.split()), set(f"{needed} {beside}".split()), do) for needed, beside, do in (
    ("temp", _ASKS, "engine"), ("car", _ASKS, "check"), ("data", _ASKS, "check"), ("trouble", _ASKS, "doctor"),
    ("eats", f"{_ASKS} litres per km", "burn"), ("litres", f"{_ASKS} per km", "burn"), ("ride", "", "errors"),
    ("join", "", "join"), ("chart", _BESIDE, "charts"), ("record", "begin", "record"), ("miss", _ASKS, "misfire"),
)]
#: «Попробуй ещё раз» — сразу после ответа о машине: спросить её снова.
_AGAIN = set("а и ну ка давай попробуй проверь спроси скажи посмотри еще раз разок снова опять заново повтори".split())
#: «Двигатель один и шесть», «объём двигателя 1,6», «мотор полтора литра». Десятые называют и без «и».
_VOLUME = re.compile(r"(?:(?:у меня|об[ъь]?ем|в машине|стоит|машина|машины|двигател[ья]|мотора?) ?)+"
                     r"(?P<whole>\w+)(?: (?:и )?(?P<tenth>\w+))?(?: литр\w*)?")
#: Машину назвали — или то, что бывает только у неё.
_NAMED = {"car", "engine", "adapter", "part"}


def asked(text: str, near: bool = False, volumes: bool = False) -> Optional[Order]:
    """Фраза без имени колонки → вопрос или ``None``: решит модель. ``near`` — о машине только что говорили,
    ``volumes`` — колонка спросила об объёме двигателя, и ответ — просто «два литра»."""
    line = " ".join(words_of(text))
    if " не так" in line:  # «что с машиной не так»
        return asked(re.sub(r"\bне так\b", "проблемы", line), near)
    volume = _volume(line) or volumes and _volume(f"двигатель {line}")
    if volume:
        return Order("volume", litres=volume)
    whole = Phrase(text)
    long = next(spans(whole.line), None)
    if long:  # «запиши показания на десять минут», «сделай запись на десять минут и пришли графики»
        order = asked(whole.cut(long.start, long.end).spoken(), near) if long.link != "через" else None
        wrote = order and (order.do == "record" or order.do == "charts" and "запис" in whole.line)
        return order._replace(do="record", minutes=long.seconds / MINUTE) if wrote else None
    found = [_SENSE.fullmatch(word) for word in words_of(text) if word not in _FILLERS]
    if not found or not all(found):
        return None
    senses = {match.lastgroup for match in found}
    if len(senses) == 1 and not near and not senses <= {"exam", "yearly"}:
        return None  # «бензин» или «ошибка» сами по себе — ещё не вопрос
    do = next((do for needed, allowed, do in _RULES + _NEAR * near if needed <= senses <= allowed), "")
    now = do == "burn" and bool(_NOW & set(words_of(text)))
    named = senses & _NAMED and (do != "noise" or senses & {"listen", "write"})  # «что стучит под капотом» — и за чаем
    return Order(do, guess=not near and not named, now=now) if do else None


def again(text: str) -> bool:
    """«Попробуй ещё раз», «проверь снова»: о чём — понятно из прошлого вопроса."""
    words = set(words_of(text))
    return words <= _AGAIN and bool(words & {"раз", "разок", "снова", "опять", "заново", "повтори"})


def _volume(line: str) -> float:
    """Объём двигателя в литрах; не про него или таких не бывает — 0."""
    match = _VOLUME.fullmatch(line) if re.search("двигател|мотор", line) else None
    if not match:
        return 0.0
    if match["whole"] == "полтора":
        return 1.5
    told = [match["whole"], "0" if (match["tenth"] or "литр").startswith("литр") else match["tenth"]]
    whole, tenth = (int(word) if word.isdigit() else VALUES.get(word, -1) for word in told)
    volume = whole + tenth / 10 if 0 <= tenth < 10 else -1.0
    return volume if 0.6 <= volume <= 8.0 else 0.0
