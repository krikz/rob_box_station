"""Гости по телефону. «Позвони Деду Морозу» — гудки, и отвечает он сам: своим голосом и как живой собеседник.

До 29.12 на это колонка говорила ребёнку «Это Игорёк, а не Дед Мороз, дозвониться до него я не могу», а на «Дед Мороз
настоящий?» — что подарки под ёлку кладут те, кто любит. Говорит за гостя отдельная модель, роль у каждого своя; кого
зовут, кому отвечает человек, когда переспросить и когда положить трубку, решает код (ADR-0148)."""
from __future__ import annotations

import asyncio
import json
import math
import queue
import random
import re
import struct
import threading
import time
from datetime import date
from typing import Callable, NamedTuple, Optional, Union

import station_deepseek
import station_mood
from station_when import date_words
from station_words import numeral, plural, quoted, without_labels, words_of

#: Столько гость ждёт ответа, прежде чем переспросить; столько колонка слушает без имени; столько разговор помнится,
#: если за ним никто не следит, с.
WAIT_S, PATIENCE_S, LOST_S = 16.0, 30.0, 120.0
#: Реплик человека в одном разговоре: на последней гость прощается сам. Столько слов разговора видит модель.
TURNS, SEEN = 16, 24
#: Ждать модель, с, — а потом «метель на линии». Спрашиваем её сразу дважды: вопрос короткий, а каждое восьмое новое
#: соединение с облаком зависает. 2.01 один запрос отвечал за 1,7–6,2 с, а два раза из двадцати восьми не ответил вовсе.
THINK_S, TWICE = 12.0, 2
#: Молчит дольше, с, — гость тем временем хмыкнет: 1.01 его ответа трижды ждали по девять секунд в тишине.
HUM_S = 2.2
#: С чего начинаются ключи хмыканий в запасе озвученного (:mod:`station_offline`).
HUM = "hum-"
#: Список, в который попадает желание: взрослые спросят «что в списке желаний?».
WISHES = "желаний"
RATE = 24000


class Guest(NamedTuple):
    """Кому звонят. ``name`` — слова, по которым его узнают; ``voice`` — голос, темп и тон; ``sheet`` — он на лампе;
    ``asks`` — о чём спросить: без подсказки модель пять раз подряд узнавала, наряжена ли ёлка; ``hum`` — что мычит, пока
    думает: секунда-другая, и слова, в которых своё ухо не слышит «стоп» (в «слышу, слышу» — слышит)."""

    who: str
    whom: str
    name: str
    voice: dict
    sheet: dict
    role: str
    asks: tuple
    hello: tuple
    nudge: tuple
    muffled: tuple
    bye: tuple
    hum: tuple


MOROZ = Guest(
    "Дед Мороз", "Деда Мороза", r"дед\w* ?мороз\w*",
    {"voice": "Russian_AttractiveGuy", "speed": 0.85, "pitch": -4},
    {"name": "Дед Мороз", "who": "Дед Мороз", "does": "stand", "weather": "snow"},
    "Живёшь в Великом Устюге, в ледяном тереме, с внучкой Снегурочкой. Ездишь на тройке белых коней, с посохом и "
    "мешком подарков. Говоришь по-стариковски тепло и с хитринкой: «внучек», «дружок», а узнал имя — по имени. {now}",
    ("наряжена ли ёлка", "какой стишок или песенку приготовили", "кому помогали в этом году", "лепили ли снеговика",
     "что было самым весёлым за год", "есть ли дома кот или собака", "какая сказка любимая",
     "кого хочется поздравить первым", "умеют ли загадывать загадки", "любят ли мандарины"),
    ("Алло! Дедушка Мороз слушает. Ох, и метёт у нас нынче! Кто это мне звонит?",
     "Слушаю, слушаю! Дед Мороз у телефона. А с кем я говорю, как тебя зовут?",
     "Алло, алло! Великий Устюг, терем Деда Мороза. Кто это там, дружок?"),
    ("Алло! Ты ещё тут? Говори погромче, метель мешает.", "Что-то тихо в трубке. Ты меня слышишь, дружок?"),
    ("Ох, метель на линии, не расслышал! Повтори-ка ещё разок.",
     "Трещит в трубке, ничего не разобрать. Как ты сказал?"),
    ("Ну, беги, дружок, а мне пора: кони заждались. До встречи!",
     "До свидания! Слушайся маму с папой, а я поехал. Но-о, милые!"),
    ("Так-так…", "Ну-ка, ну-ка…", "Дай подумать…", "Сейчас, дружок…"))
GUESTS = (MOROZ, Guest(
    "Снегурочка", "Снегурочку", r"снегур\w+",
    {"voice": "Russian_PessimisticGirl", "speed": 1.0, "pitch": 3, "emotion": "happy"},
    {"name": "Снегурочка", "who": "Снегурочка", "does": "dance", "weather": "snow"},
    "Внучка Деда Мороза, живёшь с ним в Великом Устюге: наряжаешь ёлки, укладываешь подарки, кормишь белок и зайцев, "
    "поёшь и водишь хороводы. Весёлая, ласковая, говоришь «дружок», любишь загадки. {now}",
    ("наряжена ли ёлка и какие на ней игрушки", "какую новогоднюю песенку знают", "хочется ли отгадать загадку",
     "катались ли с горки", "кем нарядятся на праздник", "какой зверь самый любимый", "что испекут к празднику",
     "с кем пойдут гулять в новогоднюю ночь", "умеют ли вырезать снежинки"),
    ("Алло, здравствуй! Это Снегурочка. Кто это мне звонит?",
     "Привет! Снегурочка слушает. Я как раз подарки укладываю! А как тебя зовут?"),
    ("Алло! Ты тут, дружок? Я тебя не слышу.", "Ой, что-то тихо. Ты ещё на проводе?"),
    ("Ой, вьюга шумит, не расслышала! Скажи ещё раз.", "Ничего не слышно, снег на проводах. Повтори, пожалуйста!"),
    ("Пока-пока! Побегу помогать дедушке. С наступающим!", "До свидания, дружок! Бегу, белки проголодались."),
    ("Так-так-так…", "Ой, сейчас скажу!", "Угу, слушаю.")), Guest(
    "Баба-Яга", "Бабу-Ягу", r"баб\w* ?(?:яг\w+|ежк\w+)",
    {"voice": "Russian_CrazyQueen", "speed": 0.95, "pitch": -3},
    {"name": "Баба-Яга", "who": "Баба-Яга", "does": "fly"},
    "Живёшь в избушке на курьих ножках посреди леса, летаешь в ступе с помелом, держишь кота и филина. Ворчливая, но "
    "добрая и смешная: детей давно не ешь, перешла на кашу и пирожки, жалуешься на избушку, кота и Кощея. Говоришь "
    "«касатик», «милок», «фу-фу».",
    ("боятся ли темноты", "чем кормят своего кота", "умеют ли варить кашу", "какие сказки про неё слыхали",
     "мыли ли сегодня уши", "не пробегал ли мимо серый волк", "ладят ли с соседями", "есть ли дома помело"),
    ("Алло! Избушка на курьих ножках, Баба-Яга у трубки. Кто это там звонит, чего тебе, касатик?",
     "Фу-фу, кому это не спится? Баба-Яга слушает! Ты кто таков будешь?"),
    ("Алло! Чего молчишь, касатик? Аль язык проглотил?", "Эй, милок, ты там не уснул?"),
    ("Чего-чего? Филин ухает, не слыхать! Повтори, касатик.", "Тьфу ты, помехи! Скажи-ка ещё раз."),
    ("Ну, бывай, касатик! Каша убегает.", "Всё, милок, полетела я: ступа греется. Не поминай лихом!"),
    ("Так-так, касатик…", "Хе-хе, погоди-ка.", "Дай-ка покумекаю.")))

_RULES = """Ты — {who}. {role}
Сегодня {day}. Тебе позвонили из дома, где живёт говорящая колонка: она вас и соединила. Скорее всего, звонит ребёнок —
говори ласково и просто; слышно, что взрослый, — шути как со взрослым. Верни только JSON:
{{"say": "что скажешь вслух", "wish": "", "bye": false, "aside": false}}
say — одна-три короткие живые фразы, всего до тридцати слов, без ремарок, скобок и смайликов, числа словами. Отвечай
прежде всего на то, что сказали сейчас. Вопрос — не больше одного и не в каждой реплике: к слову или тот, что подсказан.
Начинай каждый раз по-новому: два «ох» подряд или имя в каждой фразе — скучно.
wish — подарок, который попросили в этой реплике, в именительном падеже: «велосипед», а имя уже назвали — «Ваня:
велосипед». Не просили — пусто. Попросили — порадуйся и скажи, что записал в большую книгу; обещать нельзя: какой
подарок приедет, секрет, а о желании пусть расскажут и маме с папой.
bye — true, если с тобой прощаются или разговор кончен: тогда в say попрощайся и ничего не спрашивай.
aside — true, если последнее сказано не тебе: обрывок лекции, новостей, фильма или разговора взрослых о своём.
Странное, но к тебе — это тебе.
Строчка из стишка или песни — это его уже рассказывают: скажи только «Так, так, слушаю!» или «Дальше, дальше!», без
вопросов. Кончились строчки или сказали «всё» — похвали от души. Попросили спеть или рассказать самого — сочини четыре
строчки в рифму, чужих песен не пой.
Ты настоящий. Не говори, что ты программа, колонка или артист и что подарки кладёт кто-то другой. Не стыди, не пугай, не
грози остаться без подарка. Не спрашивай фамилию, телефон, школу и где живут. Плачут, боятся или рассказывают о плохом
— пожалей и посоветуй сразу сказать взрослому рядом. Музыку, свет, телевизор и будильник включает не ты, а колонка:
пусть позовут её по имени.
Слышно плохо: слова прошли через распознавание, в них бывают ослышки. Совсем непонятно — переспроси."""
_LAST = " Разговор затянулся: это твоя последняя реплика — тепло простись, bye — true."
_ASK = " Если это не строчка стишка, можешь спросить, {}."

_FILL = frozenset("а и ну ка же мне нам меня нас с со к по номер телефон телефону пожалуйста хочу хотим хочет можно "
                  "дай дайте давай давайте можешь могу мы я ты бы сейчас скорее скорей быстрее быстро самому еще раз "
                  "снова опять теперь тогда чтобы тебя прямо домой срочно лично".split())
_DIAL = frozenset("позвони позвоните позвоним позвонить звони звоним звонить звонок набери наберите наберем набрать "
                  "набирай дозвонись дозвонимся дозвониться соедини соедините соединить свяжи свяжись связаться вызови "
                  "вызвать".split())
#: Посреди разговора с ним же — не звонок: «алло, Дедушка Мороз!».
_TALK = frozenset("позови позовите позвать поговорить поговорим поговорю поболтать поболтаем пообщаться алло "
                  "але".split())
#: «Игорёк, всё, выключай Деда Мороза» 29.12 он принял за разговор о морозе, а «Игорёк, сбрось трубку Деда Мороза» 1.01
#: — за телефон: «подключи его к колонке по блютузу».
_BYE = frozenset("пока покеда свидания прощай прощайте встречи скорого счастливо положи положите клади кладите трубку "
                 "повесь повесьте вешай бросай брось сбрось сбросьте сбрасывай сбрасывайте сбросить закончи заканчивай "
                 "заверши завершай завершите отклони прекрати разговор хватит стоп конец отбой ночи выключи выключите "
                 "выключай выключайте отключи отключите отключай отключайте отключись вырубай выруби убери уберите "
                 "достаточно довольно замолчи".split())
_BESIDE_BYE = _FILL | frozenset("до все спасибо большое спокойной доброй дедушка деда дедушку дед мороз мороза "
                                "снегурочка снегурочку снегурочки бабушка бабушки баба бабу бабы яга ягу яги ладно ага "
                                "тебе вам наступающим новым годом его ее этого эту уже звонок вызов связь".split())
#: Дважды подряд говорят не с ним: в трубке телевизор. 29.12 Дед Мороз пять минут беседовал с лекцией о квантах.
_CROWD = ("У вас там, слышу, свои разговоры. Звоните, как освободитесь!",
          "Шумно у вас, не слыхать ничего! Перезвоните, как стихнет.")
#: «Громче» посреди разговора — просьба к колонке, а не к гостю.
_LOUD = frozenset("громче тише погромче потише".split())
_BESIDE_LOUD = _FILL | frozenset("сделай говори звук чуть немного".split())
_DOUBT = frozenset("существует существуешь настоящий настоящая бывает живой выдумка выдумали придумали ненастоящий нет "
                   "веришь верить сказка взаправду правда вправду папа родители мама переодетый переодетые взрослые "
                   "есть".split())
_BESIDE_DOUBT = _FILL | frozenset("это ли что не на самом деле или просто он она они в где то говорят сказали".split())
_WHO_GIVES = re.compile(r"(?:(?:а|и|ну|скажи) )*кто (?:же )?(?:на самом деле )?(?:кладет|приносит|дарит|положит"
                        r"|принесет|положил|принес|подарил|подкладывает)(?: \w+){0,3} подар(?:ки|ок|ков)(?: \w+){0,4}")
#: «Передай Деду Морозу, что…», «напиши Деду Морозу письмо» — и дальше само письмо, если его уже сказали.
_LETTER = re.compile(r"(?:(?:а|и|ну|давай|давайте|хочу|хотим|можно|можешь|пожалуйста|я|мы|ты)[\s,]+)*"
                     r"(?:переда(?:й|йте|ть|м)|скажи(?:те)?|напи(?:ши|шите|шем|сать)|отправ(?:ь|ьте|им|ить)|попроси)"
                     r"(?:\s+(?:пожалуйста|от|меня|нас|у|мо[её]|наше|письмо|привет))*\s+дед\w*\s*мороз\w*"
                     r"(?P<text>.*)", re.IGNORECASE | re.DOTALL)
_BEFORE_TEXT = re.compile(r"[\s,.:—-]*(?:(?:письмо|о\s+том|что|про)\b[\s,.:—-]*)*", re.IGNORECASE)

#: Пожелание, а не «передай привет»: его и записываем.
_WISH = re.compile(r"\b(?:хо(?:чу|тим|чет|тел)|прин(?:ес|ос)|подар|мечта|чтоб|нуж(?:ен|на|но|ны)|прос|получи)",
                   re.IGNORECASE)
_I_WANT = re.compile(r"(?:(?:я|мы|мне|нам|очень|бы)\s+)*(?:хочу|хотим|хотела?|хотели|нужен|нужна|нужно|нужны)"
                     r"(?:\s+(?:бы|очень|получить|попросить))*\s+", re.IGNORECASE)
#: С этого письма не начинают: пока ждали диктовки, заговорили о другом.
_OTHER = frozenset("какая какой какое какие сколько что кто где когда почему зачем как включи выключи поставь расскажи "
                   "спой хватит стоп отмена не нет ничего потом сделай покажи останови".split())

DIALS = ("Набираю {whom}! Слышишь гудки?", "Секунду, соединяю. {who} сейчас ответит.", "Есть номер! Набираю {whom}.")
_REAL = ("Конечно, настоящий! Живёт в Великом Устюге, а в новогоднюю ночь успевает ко всем. Хочешь, позвоним ему?",
         "Самый что ни на есть настоящий. Я с ним по телефону говорил! Хочешь, наберу?")
_GIVES = ("Дед Мороз, кто же ещё! Пока все спят, тихонько кладёт их под ёлку. Хочешь, позвоним ему?",
          "Подарки — это к Деду Морозу: он за ночь весь мир объезжает. Хочешь, наберу его?")
_SENT = ("Записал и отправил Деду Морозу: {}.", "Готово, письмо улетело в Великий Устюг: {}.")
_TOLD = ("Передал Деду Морозу: {}.", "Готово, Дед Мороз услышит: {}.")
_DICTATE = ("Диктуй: что написать Деду Морозу?", "Слушаю и записываю. Что передать Деду Морозу?")
NOT_HERE = ("Отсюда не соединю: скажи это вслух рядом со мной, и я наберу.",
            "По переписке не дозвониться. Позови меня голосом — соединю.")
#: Модели: детская вера дороже точности, а просьбы о звонке, которые код не узнал, пусть подскажет словами.
FACTS = (
    "- Small children may be listening. In this home Ded Moroz and Snegurochka are real, and it is Ded Moroz who "
    "brings the presents: never say or hint that adults do it or that he is made up. Your code connects a call to "
    "them: «позвони Деду Морозу», «позвони Снегурочке», «позвони Бабе-Яге»; a wish is sent with «передай Деду Морозу, "
    "что …» — suggest these exact words when it fits.\n")


#: Что-то сказать — его голосом: этот ответ. Звонок — другое: там он сам.
_SAY = frozenset("скажи скажите расскажи расскажите прочитай прочти поздравь поздравьте пожелай поздоровайся загадай "
                 "попрощайся произнеси повтори ответь позови пригласи придумай объяви похвали".split())
#: «Голосом Деда Мороза», «от имени Снегурочки», а в конце просьбы — и «как Баба-Яга».
_AS = {who: re.compile(rf"[\s,]*\b(?:(?:голосом|голоском|от имени|от лица)\s+(?:{whose})"
                       rf"|как\s+(?:{as_who})(?=[\s.!?]*$))", re.IGNORECASE)
       for who, whose, as_who in (
           ("Дед Мороз", r"дед(?:а|ушки)\s+мороза", r"дед(?:ушка)?\s+мороз"),
           ("Снегурочка", r"снегур(?:оч)?ки", r"снегур(?:оч)?ка"),
           ("Баба-Яга", r"баб(?:ы|ки|ушки)[\s-]+(?:яги|[её]жки)", r"баб(?:а|ка|ушка)[\s-]+(?:яга|[её]жка)"))}


def borrowed(text: str) -> tuple:
    """«Поздравь нас голосом Деда Мороза» → чей голос и просьба без этих слов. Просят не о том — пусто и она же."""
    if _SAY & set(words_of(text)):
        for who, rule in _AS.items():
            bare, found = rule.subn("", text)
            if found:
                return who, bare.strip(" ,")
    return "", text


def speaks_as(who: str) -> str:
    """Модели: этим голосом прозвучит весь ответ — и слова пусть будут его."""
    role = next(guest.role for guest in GUESTS if guest.who == who).format(now="").strip()
    return f"{who}: your whole answer will sound in this voice, so say it as {who}, without roles. {role}"


def manner(voice: Optional[str]) -> Optional[dict]:
    """Голос, темп и тон гостя по его имени; говорит не гость — ``None``."""
    return next((dict(guest.voice) for guest in GUESTS if guest.who == voice), None)


def hums() -> tuple:
    """Хмыканья гостей — озвучить впрок: ключ → слова и ключ → чьим голосом."""
    lines = {f"{HUM}{place}-{number}": (line, guest.who) for place, guest in enumerate(GUESTS)
             for number, line in enumerate(guest.hum)}
    return {key: line for key, (line, _who) in lines.items()}, {key: who for key, (_line, who) in lines.items()}


def season(today: date) -> str:
    """Чем гость занят: 31 декабря тройка уже запряжена, а в июле до праздника далеко."""
    left = (date(today.year, 12, 31) - today).days
    if today.month == 1 and today.day < 15:
        return "Новый год только что наступил, подарки развезли этой ночью; спроси, как встретили и что было под ёлкой."
    if not left:
        return "Сегодня тридцать первое декабря: тройка запряжена, мешок полон, выезжаете этой ночью."
    if left < 45:
        days = f"{numeral(left)} {plural(left, 'день', 'дня', 'дней')}"
        return f"До Нового года — {days}: собираете подарки, читаете письма."
    return "До Нового года ещё далеко: отдыхаете и читаете письма ребят."


def _tone(*beats: tuple) -> bytes:
    """Гудок телефона, 425 Гц: пары «звучит, молчит» в секундах."""
    out = bytearray()
    for sounds, rests in beats:
        count = int(RATE * sounds)
        for at in range(count):
            edge = min(1.0, at / 240, (count - at) / 240)  # без щелчков на краях
            out += struct.pack("<h", int(4200 * edge * math.sin(2 * math.pi * 425 * at / RATE)))
        out += bytes(2 * int(RATE * rests))
    return bytes(out)


def ringing() -> bytes:
    """Два длинных гудка: на втором берут трубку."""
    return _tone((1.0, 1.8), (0.9, 0.4))


def beeps() -> bytes:
    """Короткие гудки: трубку положили."""
    return _tone((0.35, 0.35), (0.35, 0.35), (0.35, 0.1))


def _answer(told: str) -> dict:
    """Лист модели. Не лист — :class:`ValueError`: читать вслух скобки незачем."""
    sheet = json.loads(told[told.find("{"):told.rfind("}") + 1])
    say = re.sub(r"\*[^*]*\*|\([^()]*\)", " ", without_labels(str(sheet["say"])))
    say = " ".join(say.split()).strip("«»\" ")
    if not say:
        raise ValueError("сказать нечего")
    return {"say": say, "wish": " ".join(str(sheet.get("wish") or "").split()), "bye": sheet.get("bye") is True,
            "aside": sheet.get("aside") is True}


def _farewell(words: set) -> bool:
    """Прощаются — или велят его выключить."""
    return bool(words & _BYE) and words <= _BYE | _BESIDE_BYE


class Call:
    """Кто на проводе и о чём говорили. Ждёт облако только :meth:`reply` — его звать из своего потока."""

    def __init__(self, log: Callable[[str], None], *, wish: Callable[[str], None] = lambda what: None,
                 offer: Callable = lambda phrase, asks: None, ask: Callable = station_deepseek.asker,
                 clock: Callable[[], float] = time.monotonic, today: Callable[[], date] = date.today) -> None:
        """``wish`` — записать желание, ``offer`` — предложить позвонить, ``ask`` — модель по её роли."""
        self._log, self._wish, self._offer, self._ask = log, wish, offer, ask
        self._clock, self._today = clock, today
        self.guest: Optional[Guest] = None
        self.leaving = False
        self._model: Optional[Callable[[str], str]] = None
        self._lines: list = []
        self._asks_left: list = []
        self._at, self._turns, self._nudged = 0.0, 0, False
        self._asides = 0  # столько реплик подряд сказаны не ему
        self._hummed = ""  # чем хмыкнул в прошлый раз
        #: Когда попросили диктовать письмо и ждём ли его без имени колонки.
        self._letter_at, self._asks = float("-inf"), False

    # ---------------------------------------------------------------- просьба

    def asked(self, text: str) -> Union[Guest, str, None]:
        """Фраза без имени колонки → кому позвонить, что ответить самой или ``None``: речь о другом."""
        words = words_of(text)
        line = " ".join(words)
        dictated, self._letter_at = self._clock() - self._letter_at < LOST_S, float("-inf")
        for guest in GUESTS:
            named = re.search(rf"\b{guest.name}", line)
            rest = set((line[:named.start()] + line[named.end():]).split()) if named else set()
            if rest & (_DIAL if guest is self.guest else _DIAL | _TALK) and rest <= _DIAL | _TALK | _FILL:
                return guest
            if guest is MOROZ and named and not self.on and rest & _DOUBT and rest <= _DOUBT | _BESIDE_DOUBT:
                self._offer("позвони Деду Морозу", asks=True)
                return random.choice(_REAL)
        if self.on:
            return None
        if _WHO_GIVES.fullmatch(line):
            self._offer("позвони Деду Морозу", asks=True)
            return random.choice(_GIVES)
        letter = _LETTER.fullmatch(text.strip())
        told = _BEFORE_TEXT.sub("", letter["text"], count=1) if letter else ""
        if dictated and not letter and words and words[0] not in _OTHER:
            told = text
        told = told.strip(" .,!?")
        if told:
            wish = "попроси" in words or _WISH.search(told)
            if wish:
                self._wish(_I_WANT.sub("", told, count=1))
            return random.choice(_SENT if wish else _TOLD).format(told)
        if not letter:
            return None
        self._letter_at, self._asks = self._clock(), True
        return random.choice(_DICTATE)

    def asking(self) -> bool:
        """Ждём ли слов без имени колонки: гостю отвечают просто так, а письмо диктуют."""
        asks, self._asks = self._asks, False
        return self.on or asks

    def takes(self, text: str, named: bool = False) -> bool:
        """Сказано ли гостю. Назвали колонку (``named``) — сначала поищет просьбу код: «Игорёк, выключи свет»."""
        words = set(words_of(text))
        return self.on and (_farewell(words) or not named and not (words & _LOUD and words <= _LOUD | _BESIDE_LOUD))

    # ---------------------------------------------------------------- разговор

    @property
    def on(self) -> bool:
        return self.guest is not None and self._clock() - self._at <= LOST_S

    @property
    def voice(self) -> str:
        return self.guest.who if self.guest else ""

    def dial(self, guest: Guest) -> str:
        """Соединить: с чего гость начнёт."""
        today = self._today()
        role = _RULES.format(who=guest.who, role=guest.role.format(now=season(today)), day=date_words(today))
        self.guest, self.leaving, self._turns, self._nudged, self._asides = guest, False, 0, False, 0
        self._model = self._ask(role, timeout=THINK_S, max_tokens=400, temperature=0.9)
        self._lines = [f"{guest.who}: {random.choice(guest.hello)}"]
        self._asks_left = random.sample(guest.asks, len(guest.asks))
        self.mark()
        self._log(f"📞 {guest.who} на проводе")
        return self._lines[0].split(": ", 1)[1]

    def mark(self) -> None:
        """Договорили: отсюда гость ждёт ответа."""
        self._at = self._clock()

    def hang_up(self) -> None:
        if self.guest:
            self._log(f"📞 {self.guest.who}: трубку положили, реплик {self._turns}")
        self.guest, self.leaving, self._model, self._lines = None, False, None, []

    def reply(self, text: str) -> str:
        """Что гость ответит. Не расслышал — попросит повторить, а не вышло и во второй раз — простится."""
        guest = self.guest
        if not guest:
            return ""
        self._turns, self._nudged = self._turns + 1, False
        if _farewell(set(words_of(text))):
            return self._leave(guest)
        self._lines.append(f"Человек: {text}")
        try:
            hint = _LAST if self._turns >= TURNS else _ASK.format(self._asks_left.pop()) if self._asks_left else ""
            sheet = self._sheet("Разговор:\n" + "\n".join(self._lines[-SEEN:]) + f"\n\nОтветь за {guest.whom}.{hint}")
        except Exception as exc:  # noqa: BLE001 — то же
            self._log(f"📞 {guest.who} не расслышал: {type(exc).__name__}: {str(exc)[:120]}")
            self._lines.pop()
            lost = self._lines[-1].startswith("(")
            self._lines.append("(связь плохая)")
            return self._leave(guest) if lost else random.choice(guest.muffled)
        self._asides = self._asides + 1 if sheet["aside"] else 0
        if self._asides > 1:
            self.leaving = True
            return random.choice(_CROWD)
        if sheet["wish"]:
            self._log(f"📞 желание записал: {quoted(sheet['wish'])}")
            self._wish(sheet["wish"])
        self.leaving = sheet["bye"] or self._turns >= TURNS
        self._lines.append(f"{guest.who}: {sheet['say']}")
        return sheet["say"]

    def hum(self, ready: Callable[[str], bool]) -> str:
        """Ключ хмыканья, которое уже озвучено (``ready`` от ключа), — не того же, что в прошлый раз. Нет такого — пусто."""
        place = GUESTS.index(self.guest) if self.guest else -1
        known = [key for key in hums()[0] if key.startswith(f"{HUM}{place}-") and key != self._hummed and ready(key)]
        self._hummed = random.choice(known) if known else ""
        return self._hummed

    def _sheet(self, question: str) -> dict:
        """Лист модели — от того запроса, что ответит первым. Не вышло — исключение."""
        model, answers, error = self._model, queue.Queue(), None
        until = time.monotonic() + THINK_S

        def ask() -> None:
            try:
                answers.put(_answer(model(question)))
            except Exception as exc:  # noqa: BLE001 — сеть, лимит, не тот ответ: у провайдера их десяток
                answers.put(exc)

        for _ in range(TWICE):
            threading.Thread(target=ask, daemon=True).start()
        for _ in range(TWICE):
            try:
                got = answers.get(timeout=max(0.01, until - time.monotonic()))
            except queue.Empty:
                break
            if isinstance(got, dict):
                return got
            error = got
        raise error or TimeoutError("модель молчит")

    def _leave(self, guest: Guest) -> str:
        self.leaving = True
        return random.choice(guest.bye)

    def silent(self) -> str:
        """Гостю не отвечают: сперва он переспросит, потом простится. Пусто — ждём ещё."""
        if not self.on or self._clock() - self._at < WAIT_S:
            return ""
        self.mark()
        if self._nudged:
            return self._leave(self.guest)
        self._nudged = True
        return random.choice(self.guest.nudge)


# ------------------------------------------------------------------ вслух


async def greet(live, asked: str, guest: Union[Guest, str]) -> None:
    """Позвонить: колонка говорит, кого набирает, гудки — и гость у трубки, а на лампе он сам. ``guest`` — слова, а не
    гость: просто ответить ими."""
    call, light, player = live.call, getattr(live, "light", None), getattr(live, "player", None)
    if isinstance(guest, str) or live.wordless():
        live.answer(asked, guest if isinstance(guest, str) else random.choice(NOT_HERE))
        await live.drain()
        return
    if player and player.playing:
        player.pause()  # передача перекричала бы гостя
    live.answer(asked, random.choice(DIALS).format(who=guest.who, whom=guest.whom))
    live.sound(ringing(), "гудки", whole=True)
    live.speak_as(call.dial(guest), guest.who)
    if light and light.known():
        threading.Thread(target=light.guest, daemon=True,
                         args=(guest.sheet, station_mood.awake(), lambda: call.guest is guest)).start()
    await live.drain()
    call.mark()


async def answer(live, text: str) -> None:
    """Сказанное человеком — гостю, а что он ответил — вслух. Думает долго — пока хмыкнет."""
    if live._ring:  # noqa: SLF001
        live._ring.set("think")  # noqa: SLF001
    reply = asyncio.ensure_future(asyncio.to_thread(live.call.reply, text))
    await asyncio.wait({reply}, timeout=HUM_S)
    hum = "" if reply.done() else live.call.hum(live.offline.voiced)
    if hum:
        live.say_offline(hum)
    await _say(live, await reply)


async def _say(live, line: str) -> None:
    """Слова гостя его голосом. Простился — короткие гудки, и колонка снова сама. Нажали кнопку — его уже нет."""
    call, guest = live.call, live.call.guest
    if not guest or not line:
        return
    leaving = call.leaving
    live.speak_as(line, guest.who)
    if leaving:
        live.sound(beeps(), "гудки", whole=True)
    await live.drain()
    call.mark()
    if leaving and call.guest is guest:
        call.hang_up()


async def wait_for_words(live, expect: Callable[[], None], talking: Callable[[], bool], every: float = 1.0) -> None:
    """Сторож разговора: гостю не отвечают — он переспросит, потом простится. ``expect`` — снова слушать без имени."""
    while live.call:
        await asyncio.sleep(every)
        line = live.call.silent() if live.waiting and not live.busy() and not talking() else ""
        if line:
            await _say(live, line)
            if live.call.on:
                expect()
