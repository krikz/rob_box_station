"""Офлайн-фразы колонки: синтезируются заранее, пока сеть есть, и звучат, когда облака нет (Шифу 09.11).

Без них колонка при сбое сети, STT или модели просто молчала, и было непонятно, работает она или нет. Фразы
синтезирует тот же MiniMax тем же голосом, что говорит колонка, и кладёт в ``BASE/offline/<ключ>.ogg`` — Opus, девять
килобайт на фразу, а места на колонке восемь мегабайт; нет программы, которая его считает, — ``.ima``, втрое больше.
``index.json`` помнит текст и голос каждого файла — сменился голос или текст, фраза пересинтезируется в фоне, старая
звучит до замены. Каталог не в ``assets/``: его не трогает обновление. Ответы о машине (:meth:`OfflinePhrases.learn`)
лежат здесь же: их две сотни.

Тоны (:func:`tone`) считает код — они звучат даже на чистой колонке, где ни одной фразы ещё нет.
"""
from __future__ import annotations

import asyncio
import audioop  # в 3.12 ещё есть (удалён в 3.13), как и в station_host
import hashlib
import json
import math
import random
import re
import shutil
import struct
import threading
from pathlib import Path
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from station_keep import keep, keep_json

RATE = 24000
#: Звук для Opus, отсчётов в секунду; столько места должно остаться на флешке, чтобы озвучивать фразы сотнями, байт.
PACK_RATE, ROOM = 16000, 3 * 2 ** 20
#: Плотность готовых фраз, бит в секунду: вместо обычных 32 тысяч — места нужно вдвое меньше, а на слух почти то же (PESQ
#: 4,29 против 4,49 на двадцати записях, 2.01). Что лежит просторнее ``LOOSE``, пережимается: у 585 фраз на деле выходило
#: 23–34 тысячи, а теперь 13–18.
TIGHT, LOOSE = 16000, 20000
#: Указатель (``index.json``) — сотня килобайт, и на каждую из семисот фраз переписывать его целиком — зря тереть флешку:
#: озвученное дописываем пачками. Питание пропало — последнюю пачку озвучит заново.
BATCH = 25

#: Ключ → варианты. Короткие: звучат, когда что-то не так, и не должны мешать. Шифу 09.11: «делай вариации, чтоб
#: было несколько, а не однотипно каждый раз» — колонка берёт случайный вариант, не повторяя прошлый подряд. Новую
#: сперва дают послушать своему уху: в «Беру кисти» её голосом оно слышало имя (0,63), в «С добрым утром» и «Я снова
#: в сети» — «стоп».
#: Нулевой вариант — прежний текст: его файл ``<ключ>`` уже синтезирован и переиспользуется.
PHRASES: Dict[str, List[str]] = {
    "started": ["Игорёк на связи, слушаю.", "Я снова тут. Зовите, если что.", "Игорёк проснулся и готов помогать."],
    "heard": ["Слушаю.", "Да?", "Я весь внимание."],
    "not_heard": ["Не расслышал, повтори, пожалуйста.", "Прости, не разобрал. Ещё раз?",
                  "Что-то не уловил, скажи ещё раз."],
    # в игре трижды подряд что-то прозвучало, а слов не слышно (:meth:`station_games.Games.deafened`)
    "noisy": ["Тут шумно, ответа не разобрать. Повтори поближе ко мне.", "Шумно у нас, ответа не разобрал. Повтори поближе ко мне."],
    "no_net": ["Нет интернета. Проверь Wi-Fi, а я подожду.",
               "Пропал интернет, без него я не отвечу. Проверь Wi-Fi.",
               "Связи с интернетом нет — подожду, пока появится."],
    "no_internet": ["Вайфай есть, а интернета в нём нет. Попробую починить сам, дай мне пару минут.",
                    "К вайфаю я подключён, но интернета он не даёт. Уже чиню, спроси чуть позже.",
                    "Интернет пропал, хотя вайфай на месте. Без него не отвечу, но починить попробую."],
    # связь мигнула, а просьбу помнит (:mod:`station_pending`)
    "will_answer": ["Интернета нет. Вернётся — отвечу сам.", "Связи сейчас нет. Появится — отвечу сам."],
    "answers_now": ["Интернет вернулся, отвечаю.", "Связь есть, отвечаю."],
    # что понятно и без облака (:mod:`station_phrases`): машина на связи, а интернета в дороге нет
    "own_words": ["А загадки, анекдоты, сказки и всё про машину — это и без интернета: просто скажи.",
                  "Зато без интернета могу поиграть, рассказать анекдот или сказку и ответить про машину."],
    # слова игр ложатся впрок минут двадцать, а уехать можно и раньше (:meth:`station_games.Games.asked`)
    "not_learnt": ["Эту игру я ещё не разучил. Побуду с интернетом полчаса — и сыграем.",
                   "Слова этой игры ещё не озвучены. Дай мне полчаса побыть на связи."],
    # дело сделано, а ответ о нём без сети не озвучить (:data:`station_phrases.BRIEFLY`)
    "timer_set": ["Таймер поставил.", "Засёк."],
    "timer_off": ["Отменил.", "Хорошо, отменил."],
    "done": ["Готово.", "Сделал."],
    # звонок: звонит телефон, а имя без интернета не произнести (:func:`station_hfp.briefly`)
    "calling": ["Звоню.", "Набираю."],
    "who_to_call": ["Не разобрал имя. Кому позвонить?", "Кому позвонить? Повтори имя."],
    "nobody_to_call": ["Такого имени в телефоне не нашёл.", "В книге телефона никого похожего нет."],
    "several_to_call": ["Таких в телефоне несколько. Скажи имя вместе с фамилией.", "Их несколько. Назови и фамилию."],
    "not_called": ["Позвонить не вышло. Проверь, подключён ли ко мне телефон.", "Не дозваниваюсь. Телефон ко мне подключён?"],
    "stt_fail": ["Не могу разобрать речь: распознавание не отвечает. Попробуй ещё раз.",
                 "Распознавание речи молчит. Повтори чуть позже.",
                 "Не получилось распознать — сервис не отвечает. Ещё раз?"],
    "stt_limited": ["Распознавание перегружено, повтори через пару секунд.",
                    "Слишком много запросов к распознаванию. Подожди секунду и повтори."],
    "llm_fail": ["Не смог придумать ответ: модель не отвечает. Попробуй ещё раз.",
                 "Мозги в облаке не отвечают. Спроси ещё раз чуть позже.",
                 "Ответа от модели нет, попробуй повторить."],
    "tts_fail": ["Не получается говорить: синтез речи не отвечает.", "Голос пропал: синтез речи не отвечает."],
    # посреди сказки: в машине въехали в туннель
    "net_lost": ["Связь пропала. Вернётся — расскажу дальше.", "Потерял интернет. Подожди чуть-чуть, доскажу."],
    # передача, которую слушают в дороге: скачанное кончилось, эфир пропал, и всё снова на месте
    "ran_dry": ["Скачанное кончилось, а интернета нет. Появится — продолжу сам.",
                "Дальше скачать не успел: связи нет. Вернётся — продолжу сам."],
    "air_lost": ["Интернет пропал. Появится — продолжу сам.", "Связи нет. Вернётся — включу снова сам."],
    "goes_on": ["Интернет вернулся, продолжаю.", "Связь на месте, идём дальше."],
    # сервер молчит при живом интернете; звук идёт медленнее, чем играет
    "server_mute": ["Запись пока не загружается. Получится — продолжу сам.",
                    "Эту запись пока не отдают. Отдадут — продолжу сам."],
    "gathers": ["Связь слабая. Накоплю немного и продолжу.", "Звук не поспевает: коплю, сейчас продолжу."],
    # просили включить, а связь подвела: дальше пробует сама (:mod:`station_promise`)
    "keeps_trying": ["Связь плохая. Ищу дальше, найду — включу сам.", "Пока не отвечают. Попробую ещё и включу сам."],
    "keeps_waiting": ["Интернета нет. Появится — найду и включу сам.", "Связи сейчас нет. Вернётся — включу сам."],
    "next_part": ["Дальше — следующий выпуск.", "Слушаем следующий."],
    # тридцать первого включили без интернета (:mod:`station_midnight`): без розетки часы стоят
    "no_time": ["Проснулся без интернета и не знаю, который час. Чтобы встретить Новый год вовремя, дайте мне интернет "
                "хоть на минуту.",
                "Часы у меня сбились, а интернета нет. Дайте мне его хоть на минуту, иначе полночь пропущу."],
    # «обновись» в дороге (:mod:`station_update`): рассказывать облаку нечем, а докачает она сама
    "update_slow": ["Есть новая версия. Связь слабая: скачаю потихоньку и обновлюсь сам, когда замолчим.",
                    "Нашёл новую версию. Интернет медленный, качаю сам. Обновлюсь, когда не буду занят."],
    "update_cut": ["Связь оборвалась. Вернётся — докачаю и обновлюсь сам, повторять не нужно.",
                   "Не докачал: пропала связь. Появится — продолжу сам и обновлюсь, когда замолчим."],
    "update_go": ["Новая версия скачалась. Перезапускаюсь, через минуту вернусь.",
                  "Скачал новую версию. Сейчас обновлюсь, это минута."],
    # долго не было — и вот он (:mod:`station_back`)
    "net_back": ["Интернет появился.", "Снова есть интернет.", "Интернет снова есть, спрашивай."],
    # на медленной связи модель молчит третью секунду (:func:`station_host.mulling`): коротко, и своё ухо в них ничего не слышит
    "mulls": ["Так-так…", "Хм-м…", "Сейчас…", "Секундочку…", "Дай подумать…"],
    # слова ядра (``understand.progress``): модель молчит шестую секунду — синтеза после этого ждать уже незачем
    "thinking": ["Секунду, думаю.", "Сейчас, соображаю.", "Дай подумать.", "Минутку, обдумываю."],
    # три из них — слова ядра (``search.progress``): поиск в интернете не ответил за полсекунды
    "searching": ["Сейчас найду.", "Секунду, ищу.", "Уже ищу.", "Сейчас поищу.", "Сейчас посмотрю."],
    "sing": ["Сейчас спою.", "Распеваюсь, секунду.", "Прочищаю горло."],
    "sing_fail": ["Голос сел, спеть не вышло.", "Не поётся: горло подвело."],
    # 30.12 в машине: «горит красный светодиод, и он ни на что не реагирует» — дважды сам нажал эту кнопку
    "mic_off": ["Микрофон выключен, я тебя не слышу. Чтобы включить, нажми на мне кнопку с микрофоном.",
                "Ничего не слышу: микрофон выключен. Нажми на мне кнопку с микрофоном, и я снова слушаю."],
    "mic_on": ["Микрофон включён.", "Снова слушаю.", "Микрофон включён, я тут."],
    # «усни» (:mod:`station_nap`): просят тишины — поэтому коротко, а как разбудить, сказать всё-таки надо
    "nap": ["Сплю. Понадоблюсь — позови и скажи «проснись».",
            "Хорошо, сплю до утра. А понадоблюсь — позови и скажи «проснись»."],
    # «позови по имени» её голосом своему уху — само имя: 0,81
    "nap_hint": ["Я сплю. Чтобы разбудить, позови и скажи «проснись».",
                 "Сплю. Позови и скажи «проснись» — встану. Или нажми кнопку сверху."],
    "nap_over": ["Проснулся. Слушаю.", "А? Что? Всё, не сплю. Слушаю.", "Уже не сплю. Слушаю."],
    "quiet": ["Молчу. Позовёшь — отвечу.", "Всё, молчу. А чтобы совсем не слушать, на мне есть кнопка с микрофоном."],
    "restarting": ["Перезапускаюсь, через минуту вернусь.", "Сейчас перезагружусь, минутку.",
                   "Перезапускаюсь, не теряйте."],
    # смена сети: спрашивают с телефона, а интернета в эту минуту нет
    "wifi_joined": ["Подключился к вайфаю.", "Вайфай есть, я в сети."],
    "wifi_refused": ["В эту сеть меня не пустили. Проверь пароль и попробуй ещё раз.",
                     "Не подключился. Похоже, пароль не тот, попробуй ещё раз."],
    "wifi_later": ["Такой сети рядом нет. Я её запомнил: окажется рядом — подключусь сам.",
                   "Этой сети рядом не вижу. Запомнил, подключусь, когда она появится."],
    "bt_on": ["Телефон подключён.", "Телефон на связи.", "Есть контакт с телефоном.",
              "Подключились, можно включать музыку."],
    "bt_off": ["Телефон отключён.", "Телефон отключился.", "Связь с телефоном пропала."],
    # звонок, слова которого озвучить не успели: сети не было
    "rings_timer": ["Время вышло!", "Таймер! Время вышло."],
    "rings_alarm": ["Пора вставать!", "Подъём! Пора вставать."],
    "rings_reminder": ["Напоминаю, как договаривались.", "Пора! Ты просил напомнить."],
    # проснулся и остановил будильник: 29.12 в 7:30 синтеза ждали три секунды, и сказал это чужой голос
    "woken": ["Доброе утро!", "Утро доброе!", "Доброе утро! Хорошего дня."],
    # ответ на «стоп» и «ещё пять минут», когда просили замолкать только от кнопки
    "button_only": ["Замолчу только от кнопки.", "Не выйдет: ты просил только кнопкой.",
                    "Сначала кнопка, потом тишина."],
    "lamp_on": ["Лампа горит.", "Готово, горит.", "Да будет свет!"],
    "lamp_off": ["Лампа погасла.", "Готово, не горит."],
    "lamp_brighter": ["Стало ярче.", "Готово, ярче."],
    "lamp_dimmer": ["Стало темнее.", "Готово, темнее."],
    "lamp_draw": ["Рисую.", "Сейчас нарисую.", "Берусь за кисти."],
    "lamp_drawn": ["Готово, рисунок на лампе.", "Нарисовано.", "Рисунок уже на лампе."],
    "lamp_again": ["Понял, нарисую иначе.", "Сейчас переделаю.", "Рисую заново."],
    # «раз, два, три, ёлочка, гори!»
    "lamp_tree": ["Зажглась! С праздником!", "Ура, сияет наша ёлочка!", "И зажглась! Ура!"],
    "lamp_lost": ["Лампу в сети не вижу. Включи её и подключи к тому же вайфаю, что и меня.",
                  "Не нахожу лампу. Проверь, что она включена и что вайфай у нас с ней один."],
    "vacuum_ask": ["Запустить пылесос? Проверь, чтобы на полу не было проводов.",
                   "Провода и носки с пола убраны? Скажи «да», и я его запущу.",
                   "Могу запустить пылесос. На полу всё убрано?"],
    "vacuum_start": ["Поехал убирать.", "Пылесос за работой.", "Запустил, пусть чистит."],
    "vacuum_stop": ["Остановил.", "Пылесос встал."],
    "vacuum_home": ["Едет на базу.", "Отправил его на базу."],
    "tv_wakes": ["Стучусь к телевизору.", "Телевизор просыпается, секунду."],
    "car_meets": ["Знакомлюсь с машиной, это до полуминуты.", "Ищу машину, подожди полминуты."],
    # «Контакт» (:mod:`station_contact`): крикнули — считать сразу, а не через секунду синтеза
    "game_count": ["Раз, два, три!", "Раз! Два! Три!"],
    # данетки (:mod:`station_danetki`): между вопросом и ответом ждать нечего
    "game_yes": ["Да.", "Да, так и есть."],
    "game_no": ["Нет.", "Нет, не так."],
    "game_off": ["Неважно.", "Это неважно."],
    "vacuum_lost": ["Пылесос в сети не вижу. Проверь, что он включён и что вайфай у нас с ним один.",
                    "Не нахожу пылесос. Он заряжен? И вайфай у нас должен быть один."],
}


def tone(kind: str) -> bytes:
    """Тон кодом (s16le 24 кГц): ``error`` — два нисходящих, ``ok`` — два восходящих, ``tick`` — короткий,
    ``connect`` / ``disconnect`` — телефон подключился / отключился по Bluetooth."""
    seq = {"error": ((660, 0.12), (0, 0.04), (440, 0.18)), "ok": ((520, 0.09), (0, 0.03), (780, 0.12)),
           "tick": ((880, 0.05),),
           # подключение телефона: мажорное трезвучие вверх (до–ми–соль–до), отключение — две ноты вниз
           "connect": ((523, 0.09), (659, 0.09), (784, 0.09), (1047, 0.22)),
           "disconnect": ((784, 0.12), (0, 0.03), (523, 0.2))}.get(kind, ((880, 0.05),))
    out = bytearray()
    for freq, sec in seq:
        n = int(RATE * sec)
        for i in range(n):
            if not freq:
                out += b"\x00\x00"
                continue
            env = min(1.0, i / (RATE * 0.008), (n - i) / (RATE * 0.02))  # без щелчков на краях
            out += struct.pack("<h", int(9000 * env * math.sin(2 * math.pi * freq * i / RATE)))
    return bytes(out)


def _digest(text: str, voice: str) -> str:
    return hashlib.sha256(f"{voice}\n{text}".encode("utf-8")).hexdigest()[:16]


def _variant_id(key: str, i: int) -> str:
    """Имя варианта: нулевой — сам ключ (как звался файл прежней версии), дальше ``<ключ>.<i>``."""
    return key if i == 0 else f"{key}.{i}"


def sentences(text: str) -> List[str]:
    """Фраза по предложениям: «Мимо! Это жираф?» — два."""
    return re.findall(r"[^\s.!?…][^.!?…]*[.!?…]+[»)]*", text)


def ahead(start: str, texts: Iterable[str]) -> Dict[str, str]:
    """Что озвучить впрок, по предложениям: ключ, который начинается на ``start``, → текст. Повторы — один раз."""
    return {f"{start}{hashlib.sha1(one.encode('utf-8')).hexdigest()[:8]}": one for text in texts for one in sentences(text)}


def packed(pcm: bytes) -> bytes:
    """Речь вчетверо меньше: четыре бита на отсчёт. Шум на 29–34 дБ тише голоса (замер 26.12 на фразах MiniMax)."""
    return audioop.lin2adpcm(pcm[:len(pcm) // 4 * 4], 2, None)[0]


class OfflinePhrases:
    """Кэш заранее синтезированных фраз с вариантами: ``pick`` — какой сказать, ``pcm`` — звук или ``None``,
    ``refresh`` — досинтезировать недостающее."""

    def __init__(self, folder: Path, log: Callable[[str], None], phrases: Optional[Dict[str, object]] = None, *,
                 opus=None) -> None:
        self.folder, self.log = Path(folder), log
        #: Программа, которая сжимает (:class:`station_opus.Opus`), и ключи фраз, которых сотни.
        self._opus, self._many = opus, set()
        #: Чей голос у фразы, если не голос колонки: герои сказок.
        self._whose: Dict[str, str] = {}
        #: Озвучка оборвалась: пропала сеть — или кончилось место.
        self.cut = self.tight = False
        #: Озвучено, но в указателе на флешке этого ещё нет.
        self._unsaved: Dict[str, dict] = {}
        self._lock = threading.Lock()
        source = PHRASES if phrases is None else phrases
        #: ключ → список вариантов (строка — один вариант)
        self.phrases: Dict[str, List[str]] = {k: ([v] if isinstance(v, str) else list(v)) for k, v in source.items()}
        #: ключ → id варианта, сказанного прошлым; хранится в ``last.json`` — переживает перезапуск хоста
        #: (09.11 приветствие «Я снова тут…» прозвучало два старта подряд: память жила только в процессе)
        self._last: Dict[str, str] = self._load_last()

    # ------------------------------------------------------------------ варианты

    def variants(self) -> Dict[str, str]:
        """id варианта → текст (все ключи)."""
        return {_variant_id(k, i): t for k, texts in self.phrases.items() for i, t in enumerate(texts)}

    def _ids(self, key: str) -> List[str]:
        return [_variant_id(key, i) for i in range(len(self.phrases.get(key, [])))]

    def pick(self, key: str) -> Tuple[str, str]:
        """(id варианта, текст): случайный из синтезированных, не тот же, что прошлый раз; синтезированных нет —
        любой (тогда прозвучит синтезом или тоном)."""
        ids = self._ids(key)
        if not ids:
            return "", ""
        ready = [v for v in ids if self._sound(v)] or ids
        choices = [v for v in ready if v != self._last.get(key)] or ready
        vid = random.choice(choices)
        self._last[key] = vid
        self._save_last()
        return vid, self.variants()[vid]

    def _load_last(self) -> Dict[str, str]:
        try:
            data = json.loads((self.folder / "last.json").read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_last(self) -> None:
        try:
            if self.folder.is_dir():
                keep_json(self.folder / "last.json", self._last)
        except OSError:
            pass  # не записалось — повтор варианта не беда

    def text(self, key: str) -> str:
        """Первый вариант ключа — для лога."""
        return (self.phrases.get(key) or [""])[0]

    def key_for(self, text: str, whose: str = "") -> str:
        """id варианта по тексту (фраза кода совпала с офлайн-фразой) или пусто. Одно и то же говорят двое — тот, что голосом
        ``whose``; лежит оно под двумя именами — то, что уже озвучено."""
        norm = " ".join((text or "").split())
        same = [vid for vid, t in self.variants().items() if t == norm]
        same = [vid for vid in same if whose and self._whose.get(vid) == whose] or same
        if len(same) > 1:
            return next(filter(self.voiced, same), same[0])
        return same[0] if same else ""

    def learn(self, phrases: Dict[str, str], instead: str = "", whose: Optional[Dict[str, str]] = None) -> bool:
        """Ещё фразы, ключ → текст: их просят озвучить заранее. Есть новые — ``True``. ``instead`` — начало ключа: прежние
        с ним больше не нужны, и звук их уходит. ``whose`` — чьим голосом, ключ → кто: у героев сказки он свой."""
        self._whose.update(whose or {})
        if instead:
            for key in [key for key in self.phrases if key.startswith(instead) and key not in phrases]:
                del self.phrases[key]
                self._whose.pop(key, None)
            self._drop([vid for vid in self._index() if vid.startswith(instead) and vid not in phrases])
        fresh = {key: [" ".join(text.split())] for key, text in phrases.items() if key not in self.phrases}
        self.phrases.update(fresh)
        self._many |= set(fresh)
        return bool(fresh)

    def ready(self, text: str) -> bool:
        """Прозвучит ли эта фраза без сети."""
        vid = self.key_for(text)
        return bool(vid) and self.voiced(vid)

    def pieces(self, text: str) -> List[str]:
        """Фраза по предложениям, если озвучено каждое: слов у игры сотни, а сочетаний — тысячи. Нет — пусто."""
        parts = sentences(text)
        return parts if len(parts) > 1 and all(map(self.ready, parts)) else []

    def laid(self, kind: str) -> Tuple[set, set]:
        """Что этого рода — с таким началом ключа — озвучено и что должно быть. Каталог читаем один раз: фраз семьсот."""
        try:
            there = {path.stem for path in self.folder.iterdir() if path.suffix in (".ogg", ".ima", ".raw")}
        except OSError:
            there = set()
        wanted = {vid for vid in self.variants() if vid.startswith(kind)}
        return wanted & there, wanted

    def voiced(self, vid: str) -> bool:
        """Озвучен ли этот вариант."""
        return self._sound(vid) is not None

    # ------------------------------------------------------------------ файлы

    def _file(self, vid: str) -> Path:
        return self.folder / f"{vid}.ima"

    def _sound(self, vid: str) -> Optional[Path]:
        """Где лежит звук варианта. В IMA и несжатый — от прежних версий, пока до него не дошёл :meth:`_shrink`."""
        return next((path for path in (self.folder / f"{vid}.ogg", self._file(vid), self.folder / f"{vid}.raw")
                     if path.exists()), None)

    def _shrink(self) -> None:
        """Сжать то, что озвучили прежние версии: синтезировать заново незачем. 30.12 полторы сотни фраз в IMA занимали
        четыре мегабайта из семи свободных."""
        freed = 0
        for path in [*self.folder.glob("*.raw"), *(self.folder.glob("*.ima") if self._opus else ())]:
            data = path.read_bytes()
            small = self._put(path.stem, data if path.suffix == ".raw" else audioop.adpcm2lin(data, 2, None)[0])
            if small.suffix == path.suffix:  # программы нет: лежать этому как лежало
                break
            path.unlink()
            freed += len(data) - small.stat().st_size
        if freed:
            self.log(f"📦 офлайн-фразы сжаты, свободного места больше на {freed / 2 ** 20:.1f} МБ")

    def _put(self, vid: str, pcm: bytes) -> Path:
        """Записать звук: в Opus, а нет программы — в IMA."""
        small = self._squeezed(pcm) if self._opus else b""
        path = self.folder / f"{vid}.ogg" if small else self._file(vid)
        keep(path, small or packed(pcm))
        return path

    def _squeezed(self, pcm: bytes) -> bytes:
        return self._opus.pack(audioop.ratecv(pcm, 2, 1, RATE, PACK_RATE, None)[0], TIGHT)

    def _tighten(self) -> int:
        """Пережать следующую пачку того, что прежние версии сжали вдвое просторнее, — синтезировать заново незачем. Сколько
        просмотрено: ноль — просторных больше нет."""
        index = self._index() if self._opus else {}
        loose = [vid for vid, row in index.items() if not row.get("bits") and (self.folder / f"{vid}.ogg").exists()][:2 * BATCH]
        for vid in loose:
            path = self.folder / f"{vid}.ogg"
            try:
                data = path.read_bytes()
            except OSError:  # только что убрали — или с этого места флешка не читается
                data = b""
            pcm = self._opus.open(data)
            # пережато, а указатель записать не успели: в машине питание рвётся
            small = self._squeezed(pcm) if len(data) * 8 * 2 * RATE > LOOSE * len(pcm) > 0 else b""
            with self._lock:
                if not path.exists():  # анекдот рассказан, и место его уже свободно
                    continue
                if 0 < len(small) < len(data):
                    keep(path, small)
                self._unsaved[vid] = {**index[vid], "bytes": path.stat().st_size, "bits": TIGHT}
        self._settle()
        return len(loose)

    def _store(self, vid: str, pcm: bytes, text: str, voice: str) -> None:
        """Записать звук фразы — и что это за фраза."""
        path = self._put(vid, pcm)
        if path.suffix == ".ogg":
            self._file(vid).unlink(missing_ok=True)  # прежний голос, если был
        row = {"sha": _digest(text, voice), "voice": voice, "text": text, "bytes": path.stat().st_size}
        row |= {"bits": TIGHT} if path.suffix == ".ogg" else {}
        with self._lock:
            self._unsaved[vid] = row
            full = len(self._unsaved) >= BATCH
        if full:
            self._settle()

    def _settle(self) -> None:
        """Дописать озвученное в указатель."""
        with self._lock:
            if self._unsaved:
                self._save_index(self._index())

    def _roomy(self) -> bool:
        """Хватит ли места на сотни фраз: на полной флешке колонка не запишет ни будильник, ни письмо."""
        return shutil.disk_usage(self.folder).free > ROOM

    def _index(self) -> dict:
        try:
            saved = json.loads((self.folder / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
        return {**saved, **dict(self._unsaved)}

    def _save_index(self, index: dict) -> None:
        keep(self.folder / "index.json", json.dumps(index, ensure_ascii=False, indent=1))
        self._unsaved = {}

    def pcm(self, key_or_vid: str) -> Optional[bytes]:
        """Звук варианта (``started.2``) или случайного готового варианта ключа (``started``); старый голос лучше
        тишины. Нет ни одного файла — ``None``."""
        if key_or_vid in self.phrases:  # ключ — любой готовый вариант
            ready = [v for v in self._ids(key_or_vid) if self._sound(v)]
            if not ready:
                return None
            key_or_vid = random.choice(ready)
        path = self._sound(key_or_vid)
        try:
            data = path.read_bytes() if path else b""
        except OSError:
            return None
        if data and path.suffix == ".ogg":
            data = self._opus.open(data) if self._opus else b""
        return (audioop.adpcm2lin(data, 2, None)[0] if data and path.suffix == ".ima" else data) or None

    def fresh(self, vid: str, voice: str) -> bool:
        entry = self._index().get(vid) or {}
        whose = self._whose.get(vid, voice)
        return entry.get("sha") == _digest(self.variants().get(vid, ""), whose) and self._sound(vid) is not None

    def missing(self, voice: str) -> list:
        index = self._index()  # один раз: фраз бывает и триста
        return [vid for vid, text in self.variants().items()
                if (index.get(vid) or {}).get("sha") != _digest(text, self._whose.get(vid, voice)) or self._sound(vid) is None]

    def prune(self) -> None:
        """Убрать звук фраз, которых больше нет."""
        known = self.variants()
        self._drop([vid for vid in self._index() if vid not in known])

    def _drop(self, stale: list) -> None:
        if stale:
            with self._lock:
                index = self._index()
                for vid in stale:
                    while path := self._sound(vid):
                        path.unlink()
                    index.pop(vid, None)
                self._save_index(index)

    async def _made_room(self) -> bool:
        """Хватит ли места: тесно — сперва пережать то, что лежит просторно."""
        try:
            while not self._roomy():
                if not await asyncio.to_thread(self._tighten):
                    return False
        except OSError:
            return False
        return True

    async def refresh(self, synth: Callable[[str, str], Awaitable[bytes]], voice: str,
                      aside: Optional[Callable[[], Awaitable[None]]] = None) -> int:
        """Досинтезировать варианты, которых нет или которые другим голосом/текстом, а потом пережать лежащее просторно:
        между пачками — ``aside``, подождать, пока с колонкой говорят. Возвращает, сколько сделано.

        Сбой синтеза (сети нет) — не ошибка: останется старый файл, а ``cut`` скажет, что стоит попробовать ещё раз.
        """
        self.cut = self.tight = False
        try:
            await asyncio.to_thread(self._shrink)
        except OSError as exc:  # места нет — прежние файлы звучат и несжатыми
            self.log(f"📦 офлайн-фразы не сжаты: {exc}")
        todo = await asyncio.to_thread(self.missing, voice)
        done = await self._voiced_ahead(todo, synth, voice) if todo else 0
        try:
            while await asyncio.to_thread(self._tighten):
                if aside:
                    await aside()
        except OSError as exc:
            self.log(f"📦 офлайн-фразы не пережаты: {exc}")
        return done

    async def _voiced_ahead(self, todo: list, synth: Callable[[str, str], Awaitable[bytes]], voice: str) -> int:
        """Озвучить и записать, чего нет."""
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.log(f"📦 офлайн-фразы: нет каталога {self.folder}: {exc}")
            return 0
        texts, done = self.variants(), 0
        for vid in todo:
            if vid in self._many and not await self._made_room():
                self.tight = True
                self.log("📦 офлайн-фразы: на флешке тесно, остальные озвучу, когда понадобятся")
                break
            text, whose = texts[vid], self._whose.get(vid, voice)
            try:
                pcm = await synth(text, whose)
            except Exception as exc:  # noqa: BLE001 — сети нет, ключа нет: просто позже
                self.log(f"📦 офлайн-фраза «{vid}» не синтезирована: {type(exc).__name__}")
                self.cut = True
                break
            if not pcm:
                continue
            try:
                await asyncio.to_thread(self._store, vid, pcm, text, whose)  # доли секунды, а хост говорит и слушает
                done += 1
            except OSError as exc:
                self.log(f"📦 офлайн-фраза «{vid}» не записана: {exc}")
                break
        try:
            await asyncio.to_thread(self._settle)
        except OSError as exc:
            self.log(f"📦 офлайн-фразы: указатель не записан: {exc}")
        self.log(f"📦 офлайн-фразы: синтезировано {done} из {len(todo)} (голос {voice or 'по умолчанию'})")
        return done
