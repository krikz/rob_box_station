"""Письма между домом и бригадой: «Игорёк, передай Кульману, что пылесос застрял» — а ответ колонка скажет вслух.

Бригада — сессии, которые пишут код робота и колонки. С хозяином они переписываются в Telegram, а дома проще сказать.
Письма лежат на самой колонке, в ``mail.json``: бригада забирает их и кладёт свои по Tailscale (``/mail``,
:class:`station_setup.SettingsServer`).

Свои тоже бывают не дома: «передай папе, что я поел» — письмо ему в чат с колонкой (:mod:`station_telegram`), а его
ответ она скажет вслух. Кого так зовут и есть ли у него чат, решают на её странице. Туда же пишет и бригада, если дело
не к тем, кто дома, а к хозяину.

Вслух чужое письмо звучит, только когда есть кому: днём, если с колонкой недавно говорили и она не занята. Иначе
ждёт — и лежит карточкой на странице колонки. Письмо «до ответа» колонка повторяет и, прочитав, слушает: ответить
можно сразу, без её имени."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Iterable, NamedTuple, Optional

from station_name import distance
from station_words import quoted, words_of

#: Кому пишут: имя без окончания → оно целиком и «кому».
CREW = {"кульман": ("Кульман", "Кульману"), "гром": ("Гром", "Грому"), "гроб": ("Гром", "Грому"),
        "лоцман": ("Лоцман", "Лоцману"),  # «спроси у гроба», — расслышало облако 29.12
        "камертон": ("Камертон", "Камертону"), "стапел": ("Стапель", "Стапелю"),
        "селезен": ("Селезень", "Селезню"), "селезн": ("Селезень", "Селезню"),
        "буран": ("Буран", "Бурану"), "вольфрам": ("Вольфрам", "Вольфраму"), "кортик": ("Кортик", "Кортику"),
        "рентген": ("Рентген", "Рентгену"),
        "бригад": ("Бригада", "бригаде"), "клод": ("Бригада", "бригаде"), "вектор": ("Бригада", "бригаде"),
        "разработчик": ("Бригада", "бригаде")}
#: Родные — с маленькой буквы: «передал папе», но «передал Юле».
_KIN = frozenset("папа мама бабушка дедушка сын дочка дочь жена муж брат сестра дядя тётя хозяин хозяйка".split())
#: Кому из них пишут — и как о таком сказать: «Маме написать не могу».
_KIN_TO = {"маме": "маме", "мамочке": "маме", "мамуле": "маме", "папе": "папе", "папочке": "папе", "бабушке": "бабушке",
           "бабуле": "бабушке", "дедушке": "дедушке", "деду": "дедушке", "сыну": "сыну", "дочке": "дочке",
           "дочери": "дочке", "жене": "жене", "мужу": "мужу", "брату": "брату", "сестре": "сестре", "дяде": "дяде",
           "тете": "тёте", "внуку": "внуку", "внучке": "внучке"}
_CONSONANTS = "бвгджзклмнпрстфхцчшщ"
#: Столько писем в каждую сторону помним и столько букв в письме самое большее.
MOST, LETTERS_MOST = 100, 600
#: Человек рядом, если говорил с колонкой не раньше стольких секунд назад. «Ответь ему» — о письме не старше часа.
NEAR_S, REPLY_S = 600.0, 3600.0
#: Письмо «до ответа»: через сколько минут повторять самое большее и сколько раз его сказать.
AGAIN_MOST_MIN, TIMES = 30, 6
#: Спросили «что передать?» — столько ждём слов, вместе с самим вопросом. Записей голоса держим в памяти столько байт.
DRAFT_S, SOUNDS_MOST = 25.0, 8 << 20
#: С которого часа и до которого говорить вслух: в девять вечера дети уже засыпают.
DAY = (8, 21)
_ENDINGS = ("", "у", "а", "ом", "е", "ь", "ю", "я", "ем", "ы", "ой", "ам")
#: Имя, как его расслышало облако, — разберёт :func:`_member`. «Клод Вектор» — одно имя.
_WHO = r"(?:кл\w{2,4} (?=вектор))?\w+"
_SEND = re.compile(
    r"(?:(?:а|и|ну|пожалуйста|ещ[её]|также|тоже|теперь|можешь|можно|надо|нужно|хочу),? )*"
    r"(?P<verb>переда(?:й|ть)|скажи|сообщи|напиши|отправь|спросил?|ответь|жалоба|просьба|вопрос)(?:те)?"
    r"(?:,? (?:пожалуйста|ещ[её]|это|их))*,?(?: (?:письмо|сообщение|записку))?"
    rf"(?: (?:у|всей|наш(?:ей|им)|сво(?:ей|им)|ребятам из))? (?P<to>{_WHO})"
    r"(?:[,.:]* (?:(?:то,? )?что )?(?P<text>.*\w.*))?\W*",
    re.IGNORECASE)
#: «Бригаде разработчикам, что…», «разработчикам колонки спасибо» — это всё ещё кому, а не о чём.
_CREW_TOO = re.compile(
    r"(?:(?:разработчик|программист)(?:ам|ов)|ребятам|(?:колонки|лампы|рамки|робота)(?=[,.:]| что| спасибо| привет|$))"
    r"\b[,.:]* ?(?:(?:то,? )?что )?", re.IGNORECASE)
#: Так начинается письмо с вопросом.
_ASKED = "Спрашивает: "
#: Договорить не успели: «скажи папе то, что…».
_UNSAID = re.compile(r"(?:(?:то|о том|про то)[, ]*)?(?:что|чтобы|чтоб|как|когда)?", re.IGNORECASE)
#: «Что передать папе?» — «Ничего».
_NEVER_MIND = re.compile(r"\W*(?:(?:а|да|ну|я|уже|ничего|не (?:надо|нужно|передавай)|отмен[аи]|отбой|забудь"
                         r"|передумал[аи]?|стоп|хватит|спасибо)\b\W*)+", re.IGNORECASE)
#: «Скажи папе спокойной ночи»: с этим не пишут — он рядом, и сказать надо вслух.
_FACE_TO_FACE = re.compile(r"спокойной|доброй|сладких|доброе|добрый|приятно|привет|пока|с дн|с нов|с праздн", re.I)
#: «Передай привет бабушке»: сначала — что, потом — кому.
_HELLO = re.compile(r"(?:(?:а|и|ну|пожалуйста|ещ[её]),? )*(?:переда(?:й|ть)|отправь)(?:те)?(?:,? пожалуйста)?,? "
                    r"(?P<text>(?:(?:большой|огромный|горячий|пламенный) )?привет(?: от (?:меня|нас|всех нас))?) "
                    rf"(?P<to>{_WHO})\W*", re.IGNORECASE)
#: «Ответь, что согласен»: кому, понятно без слов.
_REPLY = re.compile(r"(?:(?:а|и|ну) )*ответь(?:те)?(?:[,.:]+ (?:что )?| что )(?P<text>.*\w.*)", re.IGNORECASE)
#: О письмах спрашивают этими словами; чужое слово рядом — речь о другом: «сколько весит письмо».
_LETTER, _WROTE = re.compile(r"пис[ье]м\w*|сообщени\w+"), re.compile(r"(?:на)?писал\w*|пиш[еу]т|прислал\w*")
_SAID = re.compile(r"ответил\w*|переда(?:л\w*|ет|ют)|сказал\w*|говорит")
_BESIDE = set("есть ли нет не у меня мне нам для от из что чего кто нибудь какие какое там тут новые новое новых "
              "нового последнее последние еще раз прочитай прочти почитай читай повтори покажи пришло пришли "
              "приходило приходили было были мои наши все вслух пожалуйста а и ну ка же".split())


#: Письмо ждёт ответа, колонка слушает — и всё, что скажут, это он. Кроме просьбы к ней самой.
_FOR_ME = re.compile(
    r"\W*(?:(?:а|и|ну|так|ладно|хорошо|пожалуйста)\W+)*(?:(?:включи|выключи|поставь|сделай|расскажи|покажи|найди|спой"
    r"|сыграй|нарисуй|запусти|останови|пропылесось|убери|перемотай|продолжи|разбуди|напомни|отмени|открой|закрой"
    r"|пожалуйся|обновись|зажги|погаси|переключи|прочитай|повтори|помолчи|замолчи)(?:те)?\b|(?:по)?(?:тише|громче)\b"
    r"|(?:стоп|хватит|пауза)\b|который час|сколько (?:время|времени)|какая погода|есть .*(?:письм|сообщени))",
    re.IGNORECASE)
#: Позвали по имени позже — ответ узнаём по словам: «я всё сделал», «приставка не работает», «не могу» или одно «ладно».
_DONE = re.compile(
    r"понял[аи]?|понятно|с?делал[аи]?|сделано|сделаю|сделаем|готово|провер(?:ил[аи]?|ю)|(?:в|вы|пере)ключил[аи]?"
    r"|выдернул[аи]?|перезагрузил[аи]?|вставил[аи]?|наш(?:ел|л[аи])|(?:за)?работает|заработал[аои]?"
    r"|получ(?:илось|ается)|могу")
_FINE = frozenset("ладно хорошо ок окей сейчас потом позже иду бегу спасибо договорились уже все ну а и я мы его ее "
                  "это через минуту минутку немного".split())
#: А так начинают спрашивать саму колонку.
_ASKS = re.compile(r"\W*(?:(?:а|и|ну)\W+)*(?:что|кто|где|как\w*|когда|почему|зачем|сколько|куда|откуда|который|можно|ты"
                   r"|умеешь|можешь|знаешь|есть)\b", re.IGNORECASE)


class Order(NamedTuple):
    """``send`` — письмо ``to``, а без ``text`` — переспросить; ``read`` — прочитать чужие; ``drop`` — раздумали;
    ``absent`` — родному, которого в чате нет."""

    do: str
    to: str = ""
    text: str = ""


def whom_of(name: str) -> str:
    """Кому: «Папа» — «папе», «Юля» — «Юле», «Андрей» — «Андрею»."""
    ends = {"ия": "ии", "а": "е", "я": "е", "й": "ю", "ь": "ю"}
    end = next((end for end in ends if name.endswith(end)), "")
    whom = name[:len(name) - len(end)] + ends[end] if end else name + "у" * (name[-1].lower() in _CONSONANTS)
    return whom.lower() if name.lower() in _KIN else whom


def _plain(word: str) -> str:
    return re.sub(r"(\w)\1", r"\1", word.lower().replace("ё", "е"))


def _member(said: str, family: Iterable[str] = ()) -> str:
    """Имя по тому, как его расслышали: из своих (``family``) или из бригады — «громму», «лотсману». Никто — пусто.
    Правку прощаем только длинному имени и не «Вектору»: рядом с ним живут лектор и ректор, а рядом с «Кортиком» —
    котик и тортик."""
    word = _plain(said.split()[-1])
    for name in family:
        start = re.sub("[аяеийоуыьюэ]$", "", _plain(name))
        if any(word == start + ending for ending in (*_ENDINGS, "и", "й", "ей")):
            return name
    word = word.replace("тс", "ц")
    for slips in (0, 1):
        for start, (name, _whom) in CREW.items():
            if slips and (len(start) < 6 or name in ("Бригада", "Кортик")):
                continue
            if min(distance(word, start + ending) for ending in _ENDINGS) <= slips:
                return name
    return ""


def asked(text: str, lately: str = "", family: Iterable[str] = ()) -> Optional[Order]:
    """Фраза без имени колонки → письмо, просьба прочитать или ``None``. ``lately`` — от кого было последнее письмо,
    ``family`` — как зовут своих, у кого есть чат с колонкой."""
    text = text.strip()
    hello = _HELLO.fullmatch(text)
    if hello and (_member(hello["to"], family) or _plain(hello["to"]) in _KIN_TO):
        text = f"передай {hello['to']} {hello['text']}"
    send = _SEND.fullmatch(text)
    him = send["to"].lower() if send else ""
    to = lately if him in ("ему", "ей", "им", "обратно") else him and _member(him, family)
    if to in family and send["verb"].lower() == "скажи" and _FACE_TO_FACE.match(send["text"] or ""):
        to = ""
    if to:
        line = (send["text"] or "").strip()
        while to == "Бригада" and (more := _CREW_TOO.match(line)):
            line = line[more.end():]
        line = "" if _UNSAID.fullmatch(line) else line
        asks = send["verb"].lower().startswith(("спроси", "вопрос"))
        if asks and line and re.search(r"\bчто $", text[:send.start("text")], re.I):  # «спроси, что ещё проверить»
            line = f"что {line}"
        return Order("send", to, _ASKED + line if line and asks else line)
    if _plain(him) in _KIN_TO and send["text"] and not send["text"].lower().startswith("мороз") and (
            send["verb"].lower().startswith(("переда", "напиши", "отправь"))):  # «скажи маме…» — может, она рядом
        return Order("absent", _KIN_TO[_plain(him)])
    reply = _REPLY.fullmatch(text) if lately else None
    if reply:
        return Order("send", lately, reply["text"].strip())
    return Order("read") if _reads(words_of(text), family) else None


def _reads(words: list, family: Iterable[str]) -> bool:
    """«Есть письма?», «что мне написали?», «Кульман ответил?», «что нового от Грома?»."""
    about = [word for word in words if word not in _BESIDE]
    letters, wrote, said = ([word for word in about if kind.fullmatch(word)] for kind in (_LETTER, _WROTE, _SAID))
    names = [word for word in about if _member(word, family)]
    if len(letters) + len(wrote) + len(said) + len(names) < len(about):
        return False
    return bool(letters or wrote and "мне" in words or names and (wrote or said or {"от", "нового"} & {*words}))


class Mail:
    """Письма в обе стороны. С ними говорят и беседа, и страница — каждая из своего потока."""

    def __init__(self, base: Path, log: Callable[[str], None], *, clock=time.time) -> None:
        self._log, self._clock, self._lock = log, clock, threading.Lock()
        self._path, self._spoke, self._listens = base / "mail.json", 0.0, 0.0
        #: Как зовут своих и читает ли этот человек чат с колонкой (:class:`station_telegram.Chat`).
        self.family: tuple = ()
        self.reached: Callable[[str], bool] = lambda name: True
        #: Из дома и из чата: {id, at, to, text}; известно, кто пишет, — ещё {from}, а бригада хозяину — {from, told}.
        self._out: list = []
        #: В дом: {id, at, from, text, told, urgent}, а «до ответа» — ещё {again, times, answered}: через сколько минут
        #: повторять, сколько раз сказали и когда ответили.
        self._in: list = []
        #: Записи голоса: номер письма → звук. Только в памяти: после перезапуска от письма останутся слова.
        self._sounds: dict = {}
        #: Спросили «что передать?»: кому, до какой секунды ждём и кого спросили; спросили только что и вслух.
        self._draft, self._asks_now = ("", 0.0, ""), False
        try:
            book = json.loads(self._path.read_text(encoding="utf-8"))
            self._out, self._in = list(book["out"]), list(book["in"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    # ---------------------------------------------------------------- голосом

    def asked(self, text: str, who: str = "", called: bool = True) -> Optional[Order]:
        """Обратились к колонке: значит, рядом кто-то есть — если не пишут из чата (``who``). ``called`` — назвали её по
        имени. Письмо ли это — :func:`asked`."""
        lately = ""
        if not who:
            self._spoke = now = self._clock()
            told = (row["from"] for row in reversed(self._in) if row["told"] and now - row["told"] < REPLY_S)
            lately = next(told, "")
        order, (to, until, by) = asked(text, lately, self.family), self._draft
        if by == who:
            self._draft, self._asks_now = ("", 0.0, ""), False
            wish = called and _FOR_ME.match(text)  # «Игорёк, включи музыку» — уже не о письме
            if not order and not wish and text.strip() and self._clock() < until:
                return Order("drop" if _NEVER_MIND.fullmatch(text) else "send", to, text.strip())
        return order or (None if who else self._answered(text))

    def asking(self) -> bool:
        """Спросила ли колонка вслух, что передать: ответ ждут без имени. Второй раз — уже нет."""
        asks, self._asks_now = self._asks_now, False
        return asks

    def _answered(self, text: str) -> Optional[Order]:
        """Ответ на письмо, которое его ждёт: «сейчас сделаю», «я не знаю, где пульт»."""
        row = self._waiting()
        if not row or _FOR_ME.match(text):
            return None
        words, now = words_of(text), self._clock() < self._listens
        self._listens = 0.0
        later = not _ASKS.match(text) and (any(map(_DONE.fullmatch, words)) or bool(words) and {*words} <= _FINE)
        return Order("send", row["from"], text.strip()) if now or later else None

    def _waiting(self) -> Optional[dict]:
        """Последнее сказанное письмо «до ответа», на которое ещё не ответили."""
        return next((row for row in reversed(self._in) if self._asks(row)), None)

    def _asks(self, row: dict) -> bool:
        return bool(row.get("again") and row["told"]) and not row["answered"] and self._clock() - row["told"] < REPLY_S

    def listen(self, seconds: float) -> bool:
        """Письмо сказано. Ждёт ответа — столько секунд всё, что скажут, это он; не ждёт — ``False``."""
        with self._lock:
            self._listens = self._clock() + seconds if self._waiting() else 0.0
        return bool(self._listens)

    def do(self, order: Order, who: str = "", sound: bytes = b"") -> str:
        """Исполнить просьбу; ``who`` — кто пишет её из чата, ``sound`` — как она прозвучала."""
        if order.do == "read":
            return self._read()
        if order.do == "drop":
            return "Хорошо, не передаю."
        if order.do == "absent":
            whom = order.to.capitalize()
            if not self.family:
                return f"{whom} написать пока не могу: чата со мной ещё нет. Его заводят на моей странице, «Телеграм»."
            return (f"{whom} написать не могу: в моём чате такого имени нет. Впишите на моей странице, «Телеграм», — и "
                    "передам.")
        if not order.text:
            self._draft, self._asks_now = (order.to, self._clock() + DRAFT_S, who), not who
            return f"Что передать {_whom(order.to)}?"
        return self.write(order.to, order.text, who, sound)

    def write(self, to: str, text: str, who: str = "", sound: bytes = b"") -> str:
        """Письмо бригаде или своему. Своему — и голосом: ``sound``."""
        with self._lock:
            for row in self._in:
                if row["from"] == to and row.get("again") and row["told"] and not row["answered"]:
                    row["answered"] = int(self._clock())
            row = self._add(self._out, {"to": to, "text": text[:LETTERS_MOST], **({"from": who} if who else {})})
            if to not in CREW_TO:
                self._record(row["id"], sound)
        whom = _whom(to)
        self._log(f"✉ письмо {whom if to in CREW_TO else quoted(whom)}: {quoted(text)}")
        if not self.reached(to):
            return f"Записал. {to} прочтёт это, когда откроет чат со мной."
        return f"Спросил: {text[len(_ASKED):].rstrip('?. ')}?" if text.startswith(_ASKED) else f"Передал {whom}: {text}"

    def _read(self) -> str:
        """Непрочитанное, а нет его — последнее ещё раз."""
        with self._lock:
            fresh = [row for row in self._in if not row["told"]]
            shown = fresh or self._in[-1:]
            if not shown:
                return "Писем нет."
            self._mark(shown)
        return ("" if fresh else "Нового нет. Последнее: ") + _aloud(shown)

    def due(self, hour: int, busy: bool, playing: bool) -> list:
        """Что пора сказать вслух, по порядку: слова и запись, если их наговорили; нечего или не время — пусто. Под
        сказку засыпают: после неё письмо ждёт, пока с колонкой снова заговорят. Ради срочного прерывают и передачу."""
        with self._lock:
            if playing:
                self._spoke = 0.0
            here = self._clock() - self._spoke < NEAR_S
            fresh = [row for row in self._in if not row["told"] and (row["urgent"] or here) or self._asks(row)
                     and row["times"] < TIMES and self._clock() - row["told"] >= 60 * row["again"]]
            if busy or not fresh or not DAY[0] <= hour < DAY[1]:
                return []
            self._mark(fresh)
            sounds = {row["id"]: self._sounds.pop(row["id"]) for row in fresh if row["id"] in self._sounds}
        self._log(f"✉ вслух писем: {len(fresh)}")
        said = [part for row in fresh if row["id"] in sounds
                for part in ((f"{row['from']} передаёт:", b""), (row["text"], sounds[row["id"]]))]
        plain = [row for row in fresh if row["id"] not in sounds]
        return said + [(_aloud(plain), b"")] * bool(plain)

    # ---------------------------------------------------------------- на странице

    def shown(self) -> list:
        """Непрочитанные и те, на которые ещё отвечают: от кого, кому ответ, что в письме и новое ли."""
        with self._lock:
            return [{"id": row["id"], "from": row["from"], "whom": _whom(row["from"]), "text": row["text"],
                     "new": not row["told"]}
                    for row in self._in if not row["told"] or self._clock() - row["told"] < REPLY_S]

    def seen(self, number: int, answer: str = "") -> str:
        """Письмо прочли глазами: вслух его уже не скажут. ``answer`` — что ответили."""
        with self._lock:
            row = next((row for row in self._in if row["id"] == number), None)
            if not row:
                raise ValueError("такого письма нет")
            if row.get("again"):
                row["answered"] = int(self._clock())  # прочли сами — повторять незачем
            if not row["told"] or row.get("again"):
                self._mark([row])
        return self.write(row["from"], answer) if answer else ""

    # ---------------------------------------------------------------- бригаде

    def arrive(self, sender: str, text: str, urgent: bool = False, again: int = 0, to: str = "",
               sound: bytes = b"") -> dict:
        """Письмо в дом. Пустое или длинное — ``ValueError``: вслух длинное не слушают. ``again`` — повторять раз в
        столько минут, пока не ответят; такое всегда срочное. ``to`` — не вслух, а этому человеку в чат. ``sound`` — его
        наговорили: прозвучит сама запись."""
        name, text = _member(sender, self.family), " ".join(text.split())
        if not name or not text or len(text) > LETTERS_MOST:
            raise ValueError(f"нужны from — кто из бригады или своих — и text, до {LETTERS_MOST} букв")
        if to:
            return self._to_chat(name, _member(to, self.family), text)
        if not 0 <= again <= AGAIN_MOST_MIN:
            raise ValueError(f"again — раз в сколько минут повторять, до {AGAIN_MOST_MIN}")
        waits = {"again": again, "times": 0, "answered": 0} if again else {}
        with self._lock:
            row = self._add(self._in, {"from": name, "text": text, "told": 0, "urgent": bool(urgent or again), **waits})
            self._record(row["id"], sound)
        self._log(f"✉ письмо от {name if name in CREW_TO else quoted(name)}: {len(text)} букв")
        return row

    def _to_chat(self, sender: str, to: str, text: str) -> dict:
        if not to or to in CREW_TO:
            raise ValueError(f"to — кого завели на странице «Телеграм»: {', '.join(self.family) or 'пока никого'}")
        with self._lock:
            row = self._add(self._out, {"to": to, "text": text, "from": sender, "told": 0})
        self._log(f"✉ письмо от {sender} в чат {quoted(_whom(to))}: {len(text)} букв")
        return row

    def box(self, after: int = 0) -> dict:
        """Письма бригаде новее ``after`` и что стало с её собственными: ``told`` — когда прозвучало или дошло в чат,
        0 — ещё ждёт. Чужих писем — своим и от своих — бригада не видит."""
        with self._lock:
            sent = [row for row in self._in + self._out if row.get("from") in CREW_TO]
            return {"letters": [row for row in self._out if row["id"] > after and row["to"] in CREW_TO],
                    "sent": sorted(sent, key=lambda row: row["id"])[-10:]}

    # ---------------------------------------------------------------- своим

    def letters_to(self, name: str, after: int) -> list:
        """Письма ему новее ``after``."""
        with self._lock:
            return [row for row in self._out if row["id"] > after and row["to"] == name]

    def sound(self, number: int) -> bytes:
        """Как письмо прозвучало дома; не записано — пусто."""
        return self._sounds.get(number, b"")

    def delivered(self, number: int) -> None:
        """Письмо дошло в чат."""
        with self._lock:
            self._sounds.pop(number, None)
            self._mark([row for row in self._out if row["id"] == number and "told" in row])

    def _record(self, number: int, sound: bytes) -> None:
        if sound:
            self._sounds[number] = sound
            while sum(map(len, self._sounds.values())) > SOUNDS_MOST:
                del self._sounds[min(self._sounds)]

    def told(self, number: int) -> bool:
        """Прозвучало ли письмо."""
        with self._lock:
            return any(row["told"] for row in self._in if row["id"] == number)

    # ---------------------------------------------------------------- книга

    def _add(self, rows: list, row: dict) -> dict:
        row = {"id": 1 + max((old["id"] for old in self._out + self._in), default=0), "at": int(self._clock()), **row}
        rows.append(row)
        del rows[:-MOST]
        self._keep()
        return row

    def _mark(self, rows: list) -> None:
        for row in rows:
            row["told"] = int(self._clock())
            if "times" in row:
                row["times"] += 1
        self._keep()

    def _keep(self) -> None:
        """Письма — личное: файл только хозяину."""
        fresh = self._path.with_suffix(".new")
        fresh.unlink(missing_ok=True)
        with os.fdopen(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            json.dump({"out": self._out, "in": self._in}, file, ensure_ascii=False)
        os.replace(fresh, self._path)


CREW_TO = dict(CREW.values())


def _whom(name: str) -> str:
    return CREW_TO.get(name) or whom_of(name)


def _aloud(rows: list) -> str:
    """Письма вслух: «Кульман передаёт: …», а в конце — что можно ответить."""
    said = [f"{row['from']} передаёт{' ещё раз' * (row.get('times', 0) > 1)}: {row['text']}"
            f"{'' if row['text'][-1] in '.!?…' else '.'}" for row in rows]
    asks = next((_whom(row["from"]) for row in reversed(rows) if row.get("again") and not row["answered"]), "")
    return " ".join(said + [f"Что ответить {asks}? Говори сразу, звать меня не нужно."] * bool(asks))


#: Что о письмах знает модель: слова — для человека, делает код.
MAIL_FACTS = (
    "- Letters to your developers («бригада»: Буран, Вольфрам, Кортик, Рентген, Гром, Кульман, Лоцман, Камертон, "
    "Стапель, Селезень) and to people of this home who have a Telegram chat with you: your code (not you) takes them "
    "when the person says «Игорёк, передай Бурану, что …», «передай маме, что …» or «ответь ему, что …», and reads "
    "theirs on «есть письма?». Never say yourself that you passed something on. Asked to pass something to anybody "
    "else, say that on your page «Телеграм» the owner can add them.\n")
