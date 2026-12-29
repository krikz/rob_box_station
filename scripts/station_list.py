"""Списки дома: покупок, дел, подарков. «Добавь в список молоко и яйца», «что в списке?», «вычеркни молоко».

Ведёт их код (ADR-0148), а не память дома: там каждая запись — факт навсегда, и на «убери молоко из списка» колонка
отвечала «Забыл… Забыл… Запомнил…» (29.12). Лежат в ``lists.json``. В чате колонки список — столбиком: его открывают в
магазине."""
from __future__ import annotations

import json
import random
import re
import time
from pathlib import Path
from typing import Callable, NamedTuple, Optional

from station_words import akin, alike, numeral, quoted, words_of

#: Столько после разговора о списке «и ещё яйца» — о нём.
NEAR_S = 180.0
MOST, ITEM_CHARS = 200, 80
SHOPPING = "покупок"
#: Как список называют — и как он зовётся у колонки.
_NAMES = {**dict.fromkeys("покупок покупки продуктов продукты магазина".split(), SHOPPING), "задач": "дел",
          **{name: name for name in "дел подарков гостей вещей желаний книг фильмов идей игр".split()}}
_LIST = re.compile("спис(?:ок|ка|ке|ку|ком)")
_ADD = re.compile("(?:добав|допиш|запиш|впиш|внес|занес|записыва|добавля)(?:ь|и|й|ить|ать)?(?:те)?")
_REMOVE = re.compile("(?:убер|удал|вычеркн|зачеркн|выкин|сотр|убра|вычеркива)(?:и|ь|й|ть|ить)?(?:те)?")
_CLEAR = re.compile("(?:очист|обнул|почист|сотр|удал|убер|выкин)(?:и|ь)?(?:те)?")
_TELL = re.compile("что|прочита(?:й|йте|ть)|прочти|покажи(?:те)?|какой|расскажи|озвучь|скажи|назови|перечисли|открой"
                   "|напомни|читай|есть|сколько")
_BOUGHT = re.compile("купили?|купила|взяли?|взяла")
_BEGIN = re.compile("состав(?:ь|ьте|им)|создай|заведи|начни|начнем|сделай|напиши")
#: Диктовка кончилась.
_ENOUGH = frozenset("все всё ничего хватит нет не надо достаточно больше спасибо готово конец пока".split())
#: «Добавь громкость» — не покупка, даже если только что говорили о ней.
_NOT_GOODS = frozenset("громкость громкости звук звука яркость яркости свет света".split())
_FILL = frozenset("а и ну ка же не пожалуйста мне нам наш мой наши мои наше мое в во из с на еще также тоже там у нас "
                  "меня надо нужно для туда сейчас давай будь добр добра уже я мы весь всю все этот тот позиций "
                  "штук пунктов вещей".split())
_APART = frozenset(", и еще также плюс потом".split())
_THAT = frozenset(", и все всё это эти этого их его ее то туда продукты ингредиенты что нужно перечисленное".split())
_TO_DO = ({"делать"}, {"сделать"}, {"сегодня", "делать"}, {"сегодня", "сделать"}, {"запланировано", "сегодня"})
#: С чего перечень не начинается.
_LEAD = frozenset(", а и ну еще также туда в мне нам добавь запиши пожалуйста".split())
#: Эти слова держат соседей: «корм для кота», «сок без сахара».
_HOLD = frozenset("для с со без из в на по от к под корм мытья чистки стирки".split())
_AMOUNT = re.compile(r"\d+(?:[.,]\d+)?|пол\w*|пар[ау]|два|две|три|четыре|пять|шесть|семь|восемь|девять|десять|один|одну"
                     r"|одна|сто|двести|триста|четыреста|пятьсот|полтор[аы]|кило(?:грамм\w*)?|кг|грамм\w*|литр\w*"
                     r"|пакет\w{0,3}|бутыл\w+|пач\w+|упаков\w+|банк\w|банок|десят(?:ок|ка|ков)|штук\w?"
                     r"|кус(?:ок|ка|очек)|короб\w+|пуч(?:ок|ка)|голов\w+|буханк\w|меш(?:ок|ка)"
                     r"|рулон\w{0,2}|плитк\w|стакан\w{0,2}|палк\w|связк\w|сетк\w")
_ADJECTIVE = re.compile(r"\w{2,}(?:ый|ий|ой|ая|яя|ое|ее|ые|ие|ую|юю|ого|его|ых|их)")
_KINDS = {"м": "ый ий ой", "ж": "ая яя ую юю", "с": "ое ее", "и": "ые ие"}
#: С виду прилагательные.
_NOUNS = frozenset("мороженое пирожное шампанское игристое заливное жаркое молочное мучное сладкое съестное".split())
#: Кого: «муку», «картошку» — но «тофу» и так зовётся. Чего: «сахару», «чаю».
_AS_IS = frozenset("тофу рагу фондю меню барбекю какаду сабо кашпо".split())
_SOME = {"сахару": "сахар", "чаю": "чай", "сыру": "сыр", "рису": "рис", "луку": "лук", "перцу": "перец", "соку": "сок",
         "меду": "мёд", "хлебушку": "хлебушек", "чайку": "чай", "кофейку": "кофе", "творогу": "творог"}
_WROTE = "Записал{}: {}.", "Добавил{}: {}."
_CROSSED = "Вычеркнул: {}.", "Убрал: {}."


class Order(NamedTuple):
    """``add``, ``remove``, ``tell``, ``clear``, ``back`` — вернуть стёртое, ``begin`` и ``dictate`` — диктовка;
    ``name`` — какой список, пусто — о каком говорили."""

    do: str
    name: str = ""
    items: tuple = ()


def _tokens(text: str) -> list:
    """Слова как сказаны и запятые между ними."""
    return re.findall(r"[\w-]+(?:[.,]\d+)?|,", text)


def _norm(word: str) -> str:
    return word.lower().replace("ё", "е")


def _agree(adjective: str, noun: str) -> bool:
    """«Чёрный хлеб», «зубную пасту» — а «чёрный молоко» не бывает."""
    kinds = {ending: kind for kind, endings in _KINDS.items() for ending in endings.split()}
    ends = {**dict.fromkeys("аяую", "ж"), **dict.fromkeys("ое", "с"), **dict.fromkeys("иы", "и"), "ь": "мж"}
    kind = kinds.get(_norm(adjective)[-2:])  # «сливочного», «солёных» — чего: с любым
    return kind is None or kind in ends.get(_norm(noun)[-1:], "м")


def _nominative(words: list) -> list:
    """«Туалетную бумагу» → «туалетная бумага»: в списке — кто, а не кого."""
    said = []
    for place, word in enumerate(words):
        low = _norm(word)
        if place and _norm(words[place - 1]) in _HOLD:
            return said + words[place:]
        if low in _SOME:
            word = _SOME[low]
        elif low.endswith(("ую", "юю")) and len(low) > 4:
            word = word[:-2] + ("ая" if low.endswith("ую") else "яя")
        elif low[-1:] in ("у", "ю") and len(low) > 3 and low not in _AS_IS and not low.isdigit():
            word = word[:-1] + ("а" if low.endswith("у") else "я")
        said.append(word)
    return said


def split_goods(text: str) -> list:
    """Товары по одному: распознавание запятых не ставит — «молоко яйца туалетную бумагу и два пакета кефира»."""
    groups: list = [[]]
    for token in _tokens(text):
        word, last = _norm(token), groups[-1]
        if word in _APART:
            groups.append([])
            continue
        before = _norm(last[-1]) if last else ""
        looks = bool(_ADJECTIVE.fullmatch(word)) and word not in _NOUNS
        if len(last) == 1 and len(groups) > 1 and groups[-2] and not looks and _ADJECTIVE.fullmatch(before) and (
                before not in _NOUNS and not _agree(before, word) and _agree(before, groups[-2][-1])):
            groups[-2] += last  # «хлеб бородинский молоко»
            groups[-1], last, before = [token], [token], word
            continue
        ready = last and before not in _HOLD and word not in _HOLD and not _AMOUNT.fullmatch(before)
        if ready and _ADJECTIVE.fullmatch(before) and before not in _NOUNS and not looks and (
                _agree(before, word) or len(last) == 1):
            ready = False  # «туалетную» ждёт «бумагу»
        if ready and len(last) > 1 and _AMOUNT.fullmatch(_norm(last[-2])) and _AMOUNT.fullmatch(before):
            ready = False
        if ready:
            groups.append([])
        groups[-1].append(token)
    lone = [group for group in groups if group]
    merged: list = []
    for group in lone:  # прилагательное, за которым ничего: «хлеб бородинский»
        if merged and len(group) == 1 and _ADJECTIVE.fullmatch(_norm(group[0])) and _norm(group[0]) not in _NOUNS:
            merged[-1] += group
        else:
            merged.append(group)
    return [" ".join(_nominative(group))[:ITEM_CHARS] for group in merged]


#: Кому подарок: «маме шарф папе носки» — это два.
_WHOM = frozenset("маме мамочке папе папочке бабушке бабуле дедушке деду сыну дочке дочери жене мужу брату сестре дяде "
                  "тете внуку внучке другу подруге коллеге коллегам детям малышу учителю учительнице воспитательнице "
                  "соседу соседке свекрови теще зятю невестке племяннику племяннице крестнику крестнице мне ему "
                  "ей".split())


def split_gifts(text: str) -> list:
    """Подарки по одному, хотя распознавание запятых не ставит: делим там, где назвали следующего."""
    gifts = []
    for part in split_deeds(text):
        words = part.split()
        named = [at for at, word in enumerate(words) if _norm(word) in _WHOM]
        if len(named) < 2 or named[0] not in (0, 1, 2, 3):
            gifts.append(part)
            continue
        cuts = named[1:] if not named[0] else [at + 1 for at in named[:-1]]  # «маме шарф…» или «шарф маме…»
        gifts += [" ".join(words[one:two]) for one, two in zip([0, *cuts], [*cuts, len(words)])]
    return gifts


def split_deeds(text: str) -> list:
    """Дела и всё, что не товары: делит только «и» да запятая."""
    parts = re.split(r"\s*,\s*(?:и\s+)?|\s+и\s+|\s+(?:а также|потом)\s+", text)
    return [" ".join(part.split())[:ITEM_CHARS] for part in parts if part.strip()]


def joined(items: list) -> str:
    """«Молоко, яйца и хлеб»."""
    return f"{', '.join(items[:-1])} и {items[-1]}" if len(items) > 1 else "".join(items)


class Lists:
    """Списки и о каком говорили только что."""

    def __init__(self, base: Path, log: Callable[[str], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._path, self._log, self._clock = base / "lists.json", log, clock
        self._at, self._name, self._gone = float("-inf"), SHOPPING, {}
        #: Диктуют ли список и ждём ли продолжения без имени; какой стёрли последним.
        self._dictated = self._asks = False
        self._cleared = SHOPPING
        #: Последний ответ: в нём слова человека, и журнал хода их прячет.
        self.told = ""
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8"))
            self.items = {str(name): [str(item) for item in items] for name, items in rows.items()}
        except FileNotFoundError:
            self.items = {}
        except (OSError, ValueError, AttributeError, TypeError) as exc:
            log(f"🛒 lists.json не читается, начинаю с пустого: {exc}")
            self.items = {}

    # ---------------------------------------------------------------- просьба

    def asking(self) -> bool:
        """Диктуют ли список: продолжение скажут без имени. Второй раз — уже нет."""
        asks, self._asks = self._asks, False
        return asks

    def asked(self, text: str) -> Optional[Order]:
        """Фраза без имени колонки → что с каким списком сделать или ``None``: речь о другом."""
        near, self._at = self._clock() - self._at < NEAR_S, float("-inf")
        dictated, self._dictated = self._dictated and near, False
        self._name = self._name if near else SHOPPING
        tokens = _tokens(text)
        words = [_norm(token) for token in tokens]
        if not tokens or _NOT_GOODS.intersection(words):
            return None
        if dictated and set(words) <= _ENOUGH | _FILL:
            return Order("tell", self._name)
        place = next((at for at, word in enumerate(words) if _LIST.fullmatch(word)), None)
        name, named = self._named(words, place)
        if place is None and not near:
            return self._casual(tokens, words)
        rest = [token for at, token in enumerate(tokens) if at not in named]
        order = self._verbal(rest, name, place is not None)
        if order or place is not None:
            return order
        if dictated or "еще" in words[:3] and words[0] in ("и", "а", "еще", "ну"):  # «и ещё яйца»
            return self._with(tokens, "dictate" if dictated else "add", "")
        return self._casual(tokens, words)

    def _named(self, words: list, place: Optional[int]) -> tuple:
        """Имя списка — и на каких местах о нём сказано: «в список покупок», «для магазина»."""
        if place is None:
            return "", set()
        gone, name = {place}, ""
        if place and words[place - 1] in ("в", "во", "из", "с", "мой", "наш"):
            gone.add(place - 1)
        after = place + 1
        if words[after:after + 1] == ["для"]:
            gone.add(after)
            after += 1
        if words[after:after + 1] and words[after] in _NAMES:
            gone.add(after)
            name = _NAMES[words[after]]
        return name, gone

    def _verbal(self, rest: list, name: str, listed: bool) -> Optional[Order]:
        while rest and _norm(rest[0]) in _FILL | {","}:
            rest = rest[1:]
        while rest and _norm(rest[-1]) in ("пожалуйста", "еще", "туда", ","):
            rest = rest[:-1]
        if not rest:
            return Order("tell", name) if listed else None
        first, others = _norm(rest[0]), [_norm(word) for word in rest[1:] if _norm(word) not in _FILL | {","}]
        if _ADD.fullmatch(first):
            return self._with(rest[1:], "add", name) if others else Order("begin", name) if listed else None
        if _BEGIN.fullmatch(first) and listed and (name or set(others) <= {"новый", "новые"}):
            return Order("begin", name)  # «составь список гостей на Новый год»
        if first == "верни" and not others:
            return Order("back", name)
        if _CLEAR.fullmatch(first) and not others and listed:
            return Order("clear", name)
        if _REMOVE.fullmatch(first) and others:
            return self._with(rest[1:], "remove", name)
        if listed and _TELL.fullmatch(first) and all(
                _TELL.fullmatch(word) or word in ("лежит", "осталось", "купить", "значится", "что-нибудь")
                for word in others):
            return Order("tell", name)
        return None

    def _casual(self, tokens: list, words: list) -> Optional[Order]:
        """Без слова «список»: «надо купить молоко», «что нужно купить?», «молоко я купил»."""
        rest = [word for word in words if word not in _FILL | {","}]
        if rest in (["что", "купить"], ["что", "купить", "магазине"]):
            return Order("tell", SHOPPING)
        if self.items.get("дел") and rest[:1] == ["что"] and set(rest[1:]) in _TO_DO:
            return Order("tell", "дел")
        if rest[:1] in (["запомни"], ["забудь"], ["забыть"]) and rest[1:2] == ["купить"]:
            rest = rest[1:]  # «не забудь купить хлеб» — это в список, а не в память дома
        buy = next((at for at, word in enumerate(words) if word in ("купить", "купи", "купите")), None)
        if buy is not None and rest[0] == words[buy] and len(rest) > 1:  # «надо купить молоко», «купи хлеба»
            return self._with(tokens[buy + 1:], "add", SHOPPING)
        if any(re.fullmatch(r"\w{2,}л[аи]?", word) for word in words):  # «машину я уже помыл»
            for item in self.items.get("дел", []):
                if all(any(akin(one, word) for word in words) for one in words_of(item)):
                    return Order("remove", "дел", (item,))
        bought = [at for at, word in enumerate(words) if _BOUGHT.fullmatch(word)]
        if bought and self.items.get(SHOPPING):
            if set(rest) <= {"купил", "купила", "купили"} and "все" in words:
                return Order("clear", SHOPPING)
            what = [token for at, token in enumerate(tokens) if at not in bought and words[at] not in _FILL]
            order = self._with(what, "remove", SHOPPING) if what else None
            return order if order and all(self._found(SHOPPING, item) for item in order.items) else None
        return None

    def _with(self, tokens: list, do: str, name: str) -> Optional[Order]:
        """Что добавить или вычеркнуть. Товары делим по словам, остальное — как сказано."""
        while tokens and _norm(tokens[0]) in _LEAD:
            tokens = tokens[1:]
        if {_norm(token) for token in tokens} <= _THAT:  # «добавь всё это»: что именно, знает модель
            return None
        text = " ".join(tokens)
        split = {SHOPPING: split_goods, "подарков": split_gifts}.get(name or self._name, split_deeds)
        return Order(do, name, tuple(split(text)))

    # ---------------------------------------------------------------- дело

    def do(self, order: Order, column: bool = False) -> str:
        """Выполнить и сказать, что вышло. ``column`` — читать будут глазами: столбиком."""
        name = order.name or (self._cleared if order.do == "back" else self._name)
        self._name, self._at = name if order.do != "clear" else SHOPPING, self._clock()
        self._asks = False
        self.told = getattr(self, f"_{order.do}")(name, list(order.items), column)
        self._log(f"🛒 {order.do}: {quoted(self.told)}")
        return self.told

    def note(self, name: str, text: str) -> None:
        """Записать молча и речи о списке не заводить: так сюда ложатся желания Деду Морозу (:mod:`station_guest`)."""
        rows = self.items.get(name, [])
        for item in split_deeds(text):
            words = item.split()
            item = " ".join(_nominative(words)) if len(words) < 4 else item
            if len(rows) < MOST and not any(alike(words_of(item), words_of(row)) for row in rows):
                rows = [*rows, item]
        self._keep(name, rows)

    def written(self, text: str) -> str:
        """«Отправь маме список покупок»: в письме — сам список, а не эти два слова."""
        words = [word for word in words_of(text) if word not in _FILL]
        name = _NAMES.get(words[1], "") if len(words) == 2 and _LIST.fullmatch(words[0]) else ""
        return self._tell(name, [], True) if self.items.get(name) else text

    def _found(self, name: str, said: str) -> list:
        """Что из списка назвали: слово в слово, а нет — где есть все эти слова."""
        asked = words_of(said)
        rows = self.items.get(name, [])
        exact = [item for item in rows if alike(asked, words_of(item))]
        return exact or [item for item in rows
                         if asked and all(any(alike([one], [word]) for word in words_of(item)) for one in asked)]

    def _add(self, name: str, items: list, _column: bool) -> str:
        rows = self.items.get(name, [])
        fresh = [item for at, item in enumerate(items) if not any(
            alike(words_of(item), words_of(other)) for other in rows + items[:at])]
        if not items:
            return "Что записать?"
        if not fresh:
            return f"{joined(items).capitalize()} — уже в списке."
        if len(rows) + len(fresh) > MOST:
            return f"Больше {numeral(MOST)} в список не поместится. Вычеркни что-нибудь."
        self._keep(name, rows + fresh)
        where = "" if name == SHOPPING else f" в список {name}"
        return random.choice(_WROTE).format(where, joined(fresh)) + (
            f" Всего в списке — {numeral(len(rows) + len(fresh))}." if rows else "")

    def _begin(self, name: str, _items: list, _column: bool) -> str:
        """«Составь список гостей»: диктовать можно без имени, кусками."""
        self._dictated = self._asks = True
        return f"Список {name}. Диктуй, а в конце скажи «всё»."

    def _dictate(self, name: str, items: list, column: bool) -> str:
        said = self._add(name, items, column)
        self._dictated = self._asks = True
        return f"{said} Дальше?"

    def _remove(self, name: str, items: list, _column: bool) -> str:
        rows, gone = self.items.get(name, []), []
        for item in items:
            gone += [row for row in self._found(name, item) if row not in gone]
        if not gone:
            return "Такого в списке нет." if rows else self._tell(name, [], False)
        left = [row for row in rows if row not in gone]
        self._keep(name, left)
        return random.choice(_CROSSED).format(joined(gone)) + (
            f" В списке ещё {numeral(len(left))}." if left else " Список пуст.")

    def _tell(self, name: str, _items: list, column: bool) -> str:
        rows = self.items.get(name, [])
        if not rows:
            return f"Список {name} пуст."
        if column:
            return "\n".join([f"Список {name}:", *(f"• {item}" for item in rows)])
        return f"В списке {name}: {joined(rows)}."

    def _clear(self, name: str, _items: list, _column: bool) -> str:
        rows = self.items.get(name, [])
        if not rows:
            return f"Список {name} и так пуст."
        self._gone[name], self._cleared = rows, name
        self._keep(name, [])
        return f"Список {name} пуст. Если зря — скажи «верни список»."

    def _back(self, name: str, _items: list, _column: bool) -> str:
        gone = self._gone.pop(name, [])
        if not gone:
            return "Возвращать нечего."
        self._keep(name, gone + [item for item in self.items.get(name, []) if item not in gone])
        return f"Вернул: {joined(gone)}."

    def _keep(self, name: str, rows: list) -> None:
        self.items = {**self.items, name: rows}
        spare = self._path.with_suffix(".tmp")
        try:
            spare.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")
            spare.replace(self._path)
        except OSError as exc:  # не записалось — забудем только после перезапуска
            self._log(f"🛒 lists.json не записан: {exc}")


# ------------------------------------------------------------------ тул модели

LIST_TOOL = "home_list"
#: С этих слов начинается речь о списках: без них модели тул не показывают.
LIST_WORDS = tuple("список списк купи куплю закончил кончил закончат магазин продукт запиши".split())


def tool_row() -> tuple:
    """Тул в каталог ядра, как в :func:`station_song.tool_table`."""
    text = (
        "The home's lists: shopping, things to do, presents, guests. `add` whenever the person wants something bought "
        "or written down in a list, however they put it («у нас кончился сахар, запиши», «не забыть бы батарейки»); "
        "`remove` — bought or not needed; `tell` — what is there; `clear` — all of it. Never keep a list with "
        "`memory_save`. Said only that something has run out — ask whether to write it down. Say nothing yourself: the "
        "speaker does it and answers.")
    names = list(dict.fromkeys(_NAMES.values()))
    return LIST_TOOL, text, {"type": "object", "required": ["do"], "properties": {
        "do": {"type": "string", "enum": ["add", "remove", "tell", "clear"]},
        "name": {"type": "string", "enum": names, "description": "Which list; the shopping one if not said."},
        "items": {"type": "array", "items": {"type": "string"}, "description": (
            "For `add` and `remove`, in Russian, one thing in each, in the nominative: «туалетная бумага», «два пакета "
            "молока», «позвонить врачу».")}}}, "action.local", "say"


def install_tool(stand, lists: Lists) -> None:
    """Обработчик тула: человеку отвечает сама колонка (``say``), а не модель."""

    def ours(args: dict) -> tuple:
        do, name, items = args.get("do"), str(args.get("name") or SHOPPING), args.get("items") or []
        if do not in ("add", "remove", "tell", "clear") or name not in _NAMES.values():
            return False, {"status": "rejected", "detail": f"со списком «{name}» не сделать «{do}»"}
        said = tuple(str(item).strip()[:ITEM_CHARS] for item in (items if isinstance(items, list) else [items]))
        return True, {"status": "done", "say": lists.do(Order(do, name, tuple(filter(None, said))))}

    setattr(stand.tools, f"_t_{LIST_TOOL}", ours)
