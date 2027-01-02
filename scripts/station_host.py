#!/usr/bin/env python3
"""Хост колонки (ADR-0160 §8 К2, #4247): микрофон → VAD → STT → ход v2 → TTS → динамик, ядро на самой колонке.

Кому сказано и что ответить, решает ядро диалога; беседа с ним — ``station_stand``. Ядро грузится один раз, дальше
процесс слушает.

Звук — штатные ``arecord``/``aplay`` колонки, громкость — ``amixer sset Master`` при старте. Пока колонка звучит,
фраз она не слушает, только своё имя и «стоп» (``station_over``): свой звук из микрофона вычтен (``station_hearing``).

    python3.12 -X utf8 station_host.py                 # слушать и отвечать
    python3.12 -X utf8 station_host.py --say "текст"   # только синтез в динамик (проверка TTS)
    python3.12 -X utf8 station_host.py --selftest      # колонка говорит фразу и сама её распознаёт
    python3.12 -X utf8 station_host.py --turn "Игорёк, который час?"  # один ход без микрофона, звук живой
"""
from __future__ import annotations

import argparse
import asyncio
import audioop  # в 3.12 ещё есть (удалён в 3.13); numpy на колонке нет
import contextlib
import collections
import concurrent.futures
import functools
import io
import itertools
import json
import os
import queue
import random
import re
import subprocess
import sys
import threading
import time
import wave
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

BASE = Path(os.environ.get("RBX_BASE", "/data/opt/rbx"))
CORE = BASE / "core"
#: Ключи облаков. Лежат внутри ядра с тех пор, когда с ним ехала консоль; обновление переносит их в новое.
KEYS = CORE / "scripts/dialogue/.env"
#: Настройки со страницы (``station_setup``): ``RBX_*`` по умолчанию, окружение процесса важнее.
SETTINGS = BASE / "settings.json"
try:
    for _k, _v in json.loads(SETTINGS.read_text(encoding="utf-8")).items():
        os.environ.setdefault(str(_k), str(_v))
except (OSError, ValueError):
    pass
#: Часовой пояс колонки (``RBX_TZ``, страница настроек). Базы поясов на ней нет, поэтому строка POSIX: ``MSK-3`` —
#: Москва, как у робота; минус здесь значит «восточнее Гринвича».
TIMEZONE_DEFAULT = "MSK-3"


def set_timezone() -> str:
    """Поставить процессу пояс из ``RBX_TZ``: по нему идут «который час», дата и журнал.

    ``TZ`` из окружения не смотрим: init-скрипт колонок, поставленных до 23.12, запускает хост с ``TZ=CET-1``, а
    обновление по воздуху init-скрипт не меняет. В 14:47 по Москве такая колонка отвечала «двенадцать сорок семь»."""
    zone = os.environ.get("RBX_TZ") or TIMEZONE_DEFAULT
    os.environ["RBX_TZ"] = os.environ["TZ"] = zone  # RBX_TZ читает и форма страницы: видно то, что в силе
    if hasattr(time, "tzset"):  # на Windows его нет (тесты на компьютере)
        time.tzset()
    return zone


set_timezone()
sys.path.insert(0, str(BASE / "site"))
for pkg in ("rob_box_core", "rob_box_dialog", "rob_box_dialog_host", "rob_box_harness", "rob_box_llm",
            "rob_box_mcp_tools"):
    sys.path.insert(0, str(CORE / "src" / pkg))

import station_alarm  # noqa: E402  (таймеры, будильники и напоминания)
import station_apart  # noqa: E402  (чужой разговор остаётся дома)
import station_artist  # noqa: E402  (рисует тех, кого нет в наборе лампы, и картины для рамки)
import station_back  # noqa: E402  (интернет появился — сказать об этом)
import station_belief  # noqa: E402  («верю — не верю»)
import station_bell  # noqa: E402  (как они звонят)
import station_book  # noqa: E402  (книжки анекдотов, загадок и сказок)
import station_car  # noqa: E402  (машина через адаптер OBD2)
import station_chimera  # noqa: E402  (крики зверей)
import station_choice  # noqa: E402  (подкаст или радио на выбор)
import station_cities  # noqa: E402  (игра в города)
import station_cry_game  # noqa: E402  (угадай, кто кричит)
import station_clock  # noqa: E402  (время — у интернета, сроки — по часам, которые не прыгают)
import station_contact  # noqa: E402  (игра «Контакт»)
import station_danetki  # noqa: E402  (данетки)
import station_diary  # noqa: E402  («что ты тут делал без меня?»)
import station_door  # noqa: E402  (порт отладки — не для соседей по вайфаю)
import station_duck  # noqa: E402  (сводки из DuckSidian: голосом и в личный чат)
import station_ear  # noqa: E402  (своё ухо: имя и «стоп» без облака)
import station_early  # noqa: E402  (начать рассказ, пока модель его дописывает)
import station_face  # noqa: E402  (лицо в рамке: сценки и жизнь вместе с колонкой)
import station_first  # noqa: E402  (первый день: чего не хватает и куда зайти)
import station_follow  # noqa: E402  (лампа под то, что играет)
import station_frame  # noqa: E402  (настенная рамка Игортрет)
import station_games  # noqa: E402  (угадай число, кубик, камень-ножницы-бумага)
import station_guest  # noqa: E402  (Дед Мороз и другие гости по телефону)
import station_hearing  # noqa: E402  (обработка микрофонов: эхо, шум, направление; заводские слова)
import station_heap  # noqa: E402  (память: что не нужно — отдать системе)
import station_hours  # noqa: E402  (который час и какое число — без интернета)
import station_jokes  # noqa: E402  (анекдоты из книжки)
import station_keep  # noqa: E402  (запись, которая переживает обрыв питания)
import station_kws  # noqa: E402  (записи обращений — учить свою модель)
import station_lamp_ask  # noqa: E402  (просьбы к ней словами)
import station_light  # noqa: E402  (лампа mylamp в домашней сети)
import station_list  # noqa: E402  (списки покупок и дел)
import station_loud  # noqa: E402  (громкость: «давай до 80»)
import station_media  # noqa: E402  (адреса подкастов и радио — и вся загрузка из сети)
import station_media_ask  # noqa: E402  (просьба к проигрывателю)
import station_name  # noqa: E402  (звали ли колонку: имя в тексте и в звуке)
import station_net  # noqa: E402  (соединения с облаками — заранее и надолго)
import station_netwatch  # noqa: E402  (интернет пропал — починить связь самой)
import station_mail  # noqa: E402  (письма бригаде и от неё)
import station_melody_game  # noqa: E402  (угадай мелодию)
import station_memory  # noqa: E402  (что просили запомнить: показать и забыть)
import station_midnight  # noqa: E402  (новогодняя полночь вслух)
import station_mood  # noqa: E402  (радость и беда: картинка к словам)
import station_moves  # noqa: E402  (ставит лампе танцы и трюки, которых нет в наборе)
import station_mp3  # noqa: E402  (речь из облака — сжатой)
import station_nap  # noqa: E402  (сон: «усни» — и до утра её не слышно)
import station_offer  # noqa: E402  («поискать на телевизоре?» — «давай»)
import station_offline  # noqa: E402  (фразы заранее — звучат без сети)
import station_opus  # noqa: E402  (голосовые сообщения)
import station_over  # noqa: E402  (имя поверх своего голоса)
import station_own_words  # noqa: E402  (просьбы, понятные без облака)
import station_page  # noqa: E402  (страница колонки: пульт и письма)
import station_pending  # noqa: E402  (просьба, которую не застала связь)
import station_phrases  # noqa: E402  (просьбы без облака: какие они бывают)
import station_picture_game  # noqa: E402  (угадай картинку на лампе)
import station_place  # noqa: E402  («мы приехали в Казань»: город и часы)
import station_player  # noqa: E402  (подкасты, радио, книги и сказки)
import station_pulse  # noqa: E402  (замерло всё — запустить заново)
import station_ready  # noqa: E402  («ты готов в дорогу?»: что озвучено на жизнь без интернета)
import station_routine  # noqa: E402  (сценарии: «спокойной ночи» — и всё погасло)
import station_song  # noqa: E402  (пение CHIMERA — тоже без сети)
import station_spent  # noqa: E402  (сколько ушло на Яндекс)
import station_stand  # noqa: E402  (разговор на ядре: память, тулы, речь)
import station_story  # noqa: E402  (сказка, где выбирает ребёнок)
import station_stt  # noqa: E402  (STT: MiniMax → Яндекс, хедж)
import station_tales  # noqa: E402  (сказки впрок — для дороги без интернета)
import station_telegram  # noqa: E402  (чат с колонкой для тех, кто не дома)
import station_telegram_page  # noqa: E402  (страница, на которой его заводят)
import station_to_me  # noqa: E402  (ей ли сказали: судья, пока молча)
import station_tts  # noqa: E402  (голос: MiniMax, а молчит — Яндекс)
import station_unsaid  # noqa: E402  (прервали на полуслове — досказать)
import station_tv  # noqa: E402  (телевизор с приставкой на Android)
import station_tv_page  # noqa: E402  (страница, на которой её подключают)
import station_vacuum  # noqa: E402  (робот-пылесос в домашней сети)
import station_vacuum_page  # noqa: E402  (страница, на которой его подключают)
import station_whisper  # noqa: E402  (шёпот)
import station_world  # noqa: E402  (который час в Токио и где уже Новый год)
import station_riddles  # noqa: E402  (загадки)
import station_zoo  # noqa: E402  (угадай животное)
from station_clock import steady  # noqa: E402
from station_words import quoted, without_labels, words_of  # noqa: E402

RATE = 16000
FRAME_S = 0.03
FRAME_IN = int(RATE * FRAME_S) * 2  # байт кадра 30 мс, 16 кГц моно
MIC_DEVICE = os.environ.get("RBX_MIC", "plughw:0,1")
VOLUME = os.environ.get("RBX_VOLUME", "230")
#: Вейк колонки — свой, чтобы не отзываться вместе с роботом (Шифу 07.11: «пусть будет Игорёк»).
#: Порядок важен: длинные формы первыми (матчинг по словам, как в wake_words.yaml робота).
#: «Егорёк» — частое искажение STT (догадка, не замер).
#: Вейк по умолчанию: формы имени и искажения STT из логов колонки 07.11 («Легарёк», «Игорёв»). «Игорь» и «Егорка» —
#: нет: обычные имена, будут ложные срабатывания. Шифу 07.11: «игоряна побольше вариаций».
WAKE_DEFAULT = ["игорёчек", "игоречек", "игорёша", "игореша", "игорюша", "игорёха", "игореха", "игорян", "игорёк",
                "игорек", "игарёк", "игарек", "егорёк", "егорек", "легарёк", "легарек", "игорёв", "игорев"]
WAKE_WORDS = [w.strip() for w in os.environ.get(
    "RBX_WAKE", ",".join(WAKE_DEFAULT)).split(",") if w.strip()]
START_FRAMES, END_SILENCE_S, MIN_S, MAX_S = 5, 0.8, 0.7, 12.0
#: Запас звука до фразы. Слово начинается раньше, чем наберутся пять громких кадров, а имя вполголоса ухо узнаёт, когда
#: оно уже сказано. С запасом в 0,3 с у четырёх из семи обращений, которые облако не разобрало 25.12, начало срезано.
LEAD_FRAMES = round(1.2 / FRAME_S)
#: Имя — в последней секунде: столько слушает своё ухо.
NAME_FRAMES = round(1.0 / FRAME_S)
#: Столько звук держится ровно, без единой паузы, — это не речь, а новый шум: машина тронулась, включили вытяжку.
STEADY_S = 3.0
#: В гуле фразу начинает и такое имя: порог громкости там не берёт и голос, а звали ли, решат буквы целой фразы. Просьбы
#: MiniMax в ровном гуле громкостью с голос: понято двадцать из тридцати, а было девять (#311).
HUM_NAME = 0.35
#: Столько после фразы ухо ещё слышит её конец. Фраза могла кончиться именем — второй раз на него не откликаемся.
TAIL_FRAMES = round(0.36 / FRAME_S)
#: Говорят дольше этого, а имени не было — это не просьба, а разговор или телевизор: прозвучало имя — фраза с него и
#: начинается. Короче — «который час, Игорёк?»: имя бывает и в конце.
TALK_S = 4.0
#: Столько тишины — и облако уже спрошено: чаще всего человек договорил, а до конца фразы ещё почти полсекунды. Если
#: он только перевёл дух, ответ выбрасывается, и целую фразу спрашивают заново.
PAUSE_S = 0.3
TTS_FORMAT, TTS_RATE = "pcm_24000", 24000
#: Потоковый синтез (SSE MiniMax): звук играет с первого куска, а не после всей фразы. 0 — целым куском (сравнение).
TTS_STREAM = os.environ.get("RBX_TTS_STREAM", "1") != "0"
#: Столько следующих фраз озвучиваем, пока звучит эта: на туннель — секунд двадцать запаса. 0 — каждую в свой черёд.
AHEAD = int(os.environ.get("RBX_AHEAD", "3"))
#: Сеть пропала посреди рассказа — столько ждём, что вернётся, и столько раз начинаем фразу заново.
LOST_S, TRIES = 60.0, 3
#: Офлайн-фразы не доозвучены: сеть пропала — ещё раз через столько, а дальше всё реже. Занята — подождать столько.
AGAIN_S, ASIDE_S = 300.0, 1.0
#: Запас звука перед стартом ``aplay`` в потоке: куски приходят неровно, без запаса речь рвётся. Первый у MiniMax —
#: 0,35 с, второй (ещё 0,8 с) обычно через 0,08 с, но раз в десяток фраз — через секунду (замер 26.12).
PREBUF_S = float(os.environ.get("RBX_PREBUF_S", "1.0"))
#: Earcon «услышал»: ``sound_pack/button_click.mp3`` робота → s16le 24 кГц моно (ffmpeg на ПК, mp3 колонка не играет).
HEARD_PCM = BASE / "assets" / "heard.raw"
#: Кнопки колонки (замер 07.11, нажатия Шифу): event0 — «микрофон выкл», event1 (сенсорные) — громкость и кнопка Алисы.
KEY_MUTE, KEY_VOL_DOWN, KEY_VOL_UP, KEY_ACTION = 113, 114, 115, 582
#: Сенсорные кнопки срабатывают парой (Алиса + громкость минус в одну метку времени): второе нажатие в окне — шум.
KEY_GUARD_S = 0.15
VOL_MIN, VOL_MAX, VOL_STEP = 60, 255, 25


def volume_percent(value: int) -> int:
    """Громкость ``amixer`` в процентах по шкале кнопок и ``set_volume``: человеку называем то же, что он просит."""
    return round(100 * (value - VOL_MIN) / (VOL_MAX - VOL_MIN))


def volume_at(percent: int) -> int:
    """Проценты → ``amixer``: обратно к :func:`volume_percent`."""
    return VOL_MIN + percent * (VOL_MAX - VOL_MIN) // 100


def set_volume(value: int, keep: bool = True) -> int:
    """Громкость у колонки одна — на голос, передачи и песни; какую поставили, такая и после перезапуска. ``keep=False`` —
    на полпути к ней: каждый шаг плавного подъёма в память не пишем."""
    value = max(VOL_MIN, min(VOL_MAX, value))
    subprocess.run(["amixer", "-q", "sset", "Master", str(value)], check=False)
    STATION_STATE["volume"] = value
    if keep:
        with contextlib.suppress(OSError):  # не записалось — забудется только после перезапуска
            save_setting("RBX_VOLUME_NOW", str(value))
    return value


#: Кнопка Алисы без речи: следующая фраза в это окно адресована колонке без вейка.
ARM_S = 8.0
#: Колонка спросила сама («на какое время?») — ответа без имени ждём дольше: человеку надо подумать.
ANSWER_S = 12.0
LED_BRIGHT = int(os.environ.get("RBX_LED", "255"))  # из 255; 255 — яркость анимаций Алисы
#: Свой ``arecord`` умер сам — открыть заново через столько секунд × номер попытки, но не реже раза в
#: ``MIC_RETRY_MAX_S`` секунд.
MIC_RETRY_S, MIC_RETRY_MAX_S = 1.0, 30.0
#: Мимо обработки микрофон открывается не с первого раза: его ещё держит прежняя запись.
RAW_TRIES = 8


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def wav_bytes(pcm: bytes, rate: int = RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


#: Микрофон выключен кнопкой: файл в ОЗУ живёт столько же, сколько это помнит сама кнопка, — до розетки.
MIC_CUT = Path("/tmp/rbx_mic_cut")
#: Живой микрофон шумит и в пустой комнате, ±20. Размах не больше ``FLAT_MOST`` столько секунд подряд — он без питания.
FLAT_S, FLAT_MOST = 3.0, 2


class Mic:
    """Кадры 30 мс, 16 кГц моно, канал 0 ``multi_capture``. Читает отдельный поток в очередь: пока ход ждёт STT или LLM,
    ``arecord`` не переполняется (overrun). ``muted`` — кадры выбрасываются (полудуплекс).

    ``released`` — микрофон отпущен (#5027): свой ``arecord`` получает SIGTERM и fd устройства закрыт, кадры не
    читаются. Включается только явным ``RBX_MIC_FIFO`` (по умолчанию выключено — живой хост не меняется).

    Поток качалки переживает конец ``arecord``. Умер сам (драйвер, чужой ``killall``, занятое устройство на старте) —
    открывается заново (:meth:`_revive`); отпущен нарочно — качалка ждёт возврата. До 07.12 исключение чтения
    убивало поток молча: процесс хоста жил, init-цикл его не перезапускал, колонка была глуха до ручного рестарта
    (и после ``released`` → обратно — тоже, issue #41)."""

    #: Программы между микрофонами и хостом (``station_hearing.fronts``), первая — рабочая. Пусто — их нет или с ними
    #: микрофон не открылся.
    fronts: list = []
    #: Что делать с кадрами, пока колонка звучит (``station_over.Over``); ``None`` — выбросить.
    over = None
    #: Колонку позвали, пока она звучала: очередь держит просьбу, чистить её нельзя (:meth:`catch`).
    caught = False
    #: Играет подкаст, радио или книга (``station_player``): заглушён, как и на время своей речи.
    _media = False
    #: Лицо в рамке (``station_face.Together``): пока оно говорит, ему нужна громкость своего голоса в каждом кадре.
    face = None
    #: Светомузыка (``station_fields.Fields.overhear``): молчит колонка — лампа танцует под то, что играет рядом.
    room = None
    #: Выключен кнопкой (:attr:`cut`); не слушать велели со страницы; сколько кадров подряд с микрофона ни звука.
    _cut, hushed, _flat = False, False, 0

    def __init__(self) -> None:
        # plughw:0,1 — PDM-микрофоны; ALSA сама отдаёт 16 кГц моно (канал 0). Резать 6 каналов и ресемплить на Питоне
        # нельзя: на A53 поток микрофона под GIL растягивал ход консоли с 3,6 до 22 с (замер 07.11).
        self.fronts = station_hearing.fronts(BASE)
        self._lock = threading.Lock()  # жизнь arecord: открыть заново, отпустить, закрыть — по одному
        self._closed = False  # хост уходит (перезапуск, выход): качалка завершается, arecord больше не поднимаем
        self.proc = self._open()
        self.state = None
        self._muted, self.muted_since = False, 0.0
        self._cut = MIC_CUT.exists()
        #: Звонок по телефону: кадры уходят собеседнику, а не в VAD (вейк в разговоре не слушаем).
        self.tap = None
        self._released = False  # микрофон отпущен: arecord остановлен, fd устройства закрыт (#5027)
        #: Кадры с временем записи, 30 с запаса.
        self.q: "queue.Queue[tuple[float, bytes]]" = queue.Queue(maxsize=int(30 / FRAME_S))
        #: Когда записан последний отданный кадр. Это не «сейчас»: сказанное, пока колонка думала, лежит в очереди,
        #: и VAD читает её быстрее, чем идёт время.
        self.heard_at = 0.0
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _open(self) -> "subprocess.Popen":
        """Свой ``arecord`` — через обработку, если она есть: на входе у неё микрофоны и то, что играет динамик."""
        if not self.fronts:
            return self._arecord(MIC_DEVICE, RATE, 1)
        raw = self._arecord("multi_capture", 48000, 6)
        with raw.stdout:  # её конец трубы — у обработки: не станет её, кончится и arecord
            return subprocess.Popen([self.fronts[0].program], stdin=raw.stdout, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, bufsize=0)

    @staticmethod
    def _arecord(device: str, rate: int, channels: int) -> "subprocess.Popen":
        return subprocess.Popen(["arecord", "-q", "-D", device, "-f", "S16_LE", "-r", str(rate), "-c", str(channels),
                                 "-t", "raw"], stdout=subprocess.PIPE, bufsize=0)

    def _channels(self) -> int:
        return self.fronts[0].channels if self.fronts else 1

    @property
    def cut(self) -> bool:
        """Выключен кнопкой на колонке. У Станций она сама рвёт микрофонам питание и сама зажигает красный: процессору
        включить их нечем (Яндекс, habr.com/ru/companies/yandex/articles/799737), нам приходит лишь нажатие. Вернёт
        их она же или розетка — поэтому и помним об этом в ОЗУ: наш перезапуск его не включает."""
        return self._cut

    @cut.setter
    def cut(self, value: bool) -> None:
        self._cut = bool(value)
        try:
            MIC_CUT.touch() if value else MIC_CUT.unlink(missing_ok=True)
        except OSError as exc:
            log(f"⚠ выключен ли микрофон, после перезапуска не вспомню: {exc}")

    @property
    def user_muted(self) -> bool:
        """Слушать не велели: выключен кнопкой или со страницы (``hushed``) — кадры дальше не идут."""
        return self._cut or self.hushed

    @property
    def flat(self) -> bool:
        """С микрофона ни звука, даже шума: питания у него нет."""
        return self._flat * FRAME_S >= FLAT_S

    @property
    def levels(self) -> station_hearing.Levels:
        return self.fronts[0].levels if self.fronts else station_hearing.RAW

    @property
    def muted(self) -> bool:
        """Микрофон заглушён на время своей речи или передачи (полудуплекс); ``muted_since`` — с какого момента речи."""
        return self._muted or self._media

    @muted.setter
    def muted(self, value: bool) -> None:
        if value and not self._muted:
            self.muted_since = steady()
            self._sounds()
        self._muted = bool(value)

    @property
    def media(self) -> bool:
        return self._media

    @media.setter
    def media(self, value: bool) -> None:
        if value and not self._media:
            self._sounds()
            if self.over:
                self.over.deaf = False  # своё имя говорит колонка, а не передача
        self._media = bool(value)

    def _sounds(self) -> None:
        """Колонка зазвучала: прежняя просьба — уже не просьба, и ухо начинает слушать заново."""
        self.caught = False
        if self.over:
            self.over.fresh = True

    def _read(self) -> bytes:
        proc = self.proc  # своя ссылка: пока читаем, поле могут обнулить (отпустили) или сменить (открыли заново)
        if proc is None:
            raise RuntimeError("arecord не запущен")
        raw, size = b"", FRAME_IN * self._channels()
        while len(raw) < size:
            chunk = proc.stdout.read(size - len(raw))
            if not chunk:
                raise RuntimeError(f"arecord закрылся, код {proc.poll()}")
            raw += chunk
        return raw

    def _pump(self) -> None:
        failures = 0
        while not self._closed:
            if self._released:  # микрофон отпущен: своего arecord нет, читать нечего (#5027)
                time.sleep(FRAME_S)
                continue
            try:
                fr = self._read()
            except (RuntimeError, ValueError, OSError) as exc:  # конец трубы, закрытый файл, сбой чтения
                if self._closed or self._released:
                    continue  # отпустили или уходим — чтение оборвали мы сами, это не сбой
                failures += 1
                self._revive(exc, failures)
                continue
            if failures:
                log(f"🎤 микрофон снова читается (попыток открыть: {failures})")
                failures = 0
            self._take(fr, steady())

    def _take(self, block: bytes, at: float) -> None:
        """Кадр — куда ему сейчас: собеседнику по телефону, уху поверх своего голоса или в очередь."""
        channels, tap = self._channels(), self.tap
        raw = station_hearing.channel(block, channels - 1, channels)  # последний: из других свой голос вычтен
        low, high = audioop.minmax(raw, 2)
        self._flat = self._flat + 1 if high - low <= FLAT_MOST else 0
        if self.face and self.face.speaks:
            self.face.voice(audioop.rms(raw, 2))
        if self.room and tap is None and not self.user_muted:
            self.room(raw)
        frame = station_hearing.channel(block, 0, channels)
        if tap is not None:
            tap(frame)
        elif self._released or self.user_muted:
            pass  # повторная проверка: флаг мог подняться, пока кадр читался
        elif not self.muted or self.caught:
            self._put(at, frame)
        elif self.over and channels > 1:
            self.over([frame, station_hearing.channel(block, 1, channels)], at, block)
        elif self.over and self.fronts:
            self.over([frame], at)

    def _put(self, at: float, frame: bytes) -> None:
        try:
            self.q.put_nowait((at, frame))
        except queue.Full:
            try:
                self.q.get_nowait()
            except queue.Empty:
                pass
            self.q.put_nowait((at, frame))

    def catch(self, frames: list) -> None:
        """Колонку позвали, пока она звучала. Эти кадры — (когда, звук) — и всё, что скажут дальше, — просьба, хотя
        своя речь ещё обрывается: пока фраза не кончится, её не глушить и не чистить (``caught``)."""
        self.flush()
        self.caught = True
        for stamped in frames:
            self._put(*stamped)

    def _revive(self, exc: BaseException, failures: int) -> None:
        """Свой ``arecord`` умер сам — открыть заново после паузы (растёт до ``MIC_RETRY_MAX_S``).

        Пауза — мелкими шагами: ``released`` и ``close`` замечаются сразу. Открытие — под замком и с повторной
        проверкой флагов: иначе качалка подняла бы ``arecord`` уже после того, как микрофон отпустили или хост
        ушёл на перезапуск (осиротевший процесс держал бы устройство)."""
        if self.fronts and failures % 3 == 0:  # без обработки колонка слышит по-старому, без микрофона — никак
            name = Path(self.fronts.pop(0).program).name
            log(f"⚠ микрофон через {name} не читается — слушаю " + (
                f"через {Path(self.fronts[0].program).name}" if self.fronts else
                "без обработки, перебить меня можно только кнопкой"))
        pause = min(MIC_RETRY_MAX_S, MIC_RETRY_S * failures)
        if failures == 1 or failures % 10 == 0:  # не строка на каждую попытку: при занятом устройстве их сотни
            log(f"⚠ микрофон: {exc} ({type(exc).__name__}) — открываю arecord заново через {pause:.0f} с, "
                f"попытка {failures}")
        deadline = steady() + pause
        while steady() < deadline:
            if self._closed or self._released:
                return
            time.sleep(min(0.1, pause))
        with self._lock:
            if self._closed or self._released:
                return
            dead, self.proc = self.proc, None
            if dead is not None:
                # добить, закрыть трубу и снять запись о процессе: иначе каждый повтор оставлял бы fd и зомби
                for step in (dead.kill, dead.stdout.close, lambda: dead.wait(timeout=1)):
                    try:
                        step()
                    except (OSError, ValueError, subprocess.TimeoutExpired):
                        pass
            try:
                self.proc = self._open()
            except OSError as open_exc:  # arecord не запустился вовсе — следующая попытка через паузу
                if failures == 1 or failures % 10 == 0:
                    log(f"⚠ микрофон: arecord не запустился: {open_exc}")

    def flush(self) -> None:
        while not self.caught and not self.q.empty():
            self.q.get_nowait()

    def frame(self) -> bytes:
        self.heard_at, fr = self.q.get()
        return fr

    def waiting(self) -> list:
        """Кадры, которых ещё не слушали."""
        with self.q.mutex:
            return [frame for _, frame in self.q.queue]

    @property
    def released(self) -> bool:
        """Микрофон отпущен: свой ``arecord`` остановлен, устройство свободно (#5027)."""
        return self._released

    @released.setter
    def released(self, value: bool) -> None:
        """Отпустить или вернуть микрофон. Без ``RBX_MIC_FIFO`` — отказ: живой хост так не трогаем."""
        if not mic_fifo_path():
            raise RuntimeError("отпустить микрофон можно только с явным RBX_MIC_FIFO")
        want = bool(value)
        with self._lock:
            if want == self._released:
                return
            if want:
                self._released = True  # до остановки: чтение сейчас оборвётся, и качалка должна знать, что нарочно
                self._stop()
                self.flush()
            else:
                self.proc = self._open()  # тот же Popen, что в __init__
                self._released = False

    def raw(self, seconds: float, enough: Callable[[], bool] = lambda: False) -> tuple:
        """Звук прямо с микрофона, мимо обработки: ровный гул она вычитает, а «что шумит» спрашивают как раз о нём. Пока
        пишется, колонка глуха. Ответ — когда началось (:func:`steady`) и сам звук, 16 кГц; не вышло — пусто."""
        with self._lock:
            if self._closed or self._released or self.user_muted:
                return 0.0, b""
            self._released = True  # качалка ждёт, пока её микрофон вернут
            self._stop()
        began, sound = 0.0, b""
        try:
            for _ in range(RAW_TRIES):  # прежняя цепочка отпускает микрофон не сразу
                began, sound = self._record(seconds, enough)
                if sound or enough():
                    break
                time.sleep(0.3)
        except OSError as exc:
            log(f"⚠ микрофон мимо обработки: {type(exc).__name__}: {exc}")
        finally:
            with self._lock:
                self._released = False
                if not self._closed:
                    self.flush()
                    self.proc = self._open()
        return began, sound

    def _record(self, seconds: float, enough: Callable[[], bool]) -> tuple:
        proc = self._arecord(MIC_DEVICE, RATE, 1)
        need, sound, began = int(seconds * RATE) * 2, bytearray(), 0.0
        try:
            while len(sound) < need and not enough():
                piece = proc.stdout.read(min(4 * FRAME_IN, need - len(sound)))
                if not piece:
                    break
                began = began or steady() - len(piece) / 2 / RATE
                sound += piece
        finally:
            proc.kill()
            proc.wait(timeout=2)
            proc.stdout.close()
        return began, bytes(sound)

    def close(self) -> None:
        """Хост уходит (перезапуск, выход, конец самопроверки): качалка завершается, свой ``arecord`` убит.
        Отпущенный микрофон (``proc is None``) — тоже годится: до 07.12 ``restart_self`` падал на нём с
        ``AttributeError``, и перезапуска после смены ключей, промпта или сети не было."""
        with self._lock:
            self._closed = True
            proc, self.proc = self.proc, None
        if proc is not None:
            proc.kill()

    def _stop(self) -> None:
        """SIGTERM своего ``arecord`` и закрытие его stdout: fd устройства отпускается."""
        proc = self.proc
        if proc is None:
            return
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
        if proc.stdout is not None:
            proc.stdout.close()
        self.proc = None


class Phrase(NamedTuple):
    """Фраза с микрофона: звук с запасом до начала; сколько она звучала сама; насколько слышны слова в её начале; звучало
    ли имя хоть где-то; распознавание, начатое ещё в паузе, — его дал ``on_pause``."""

    pcm: bytes
    seconds: float
    heard: dict
    named: bool
    ahead: object = None


class Vad:
    """Фраза с микрофона. Начинает её громкий голос — 5 кадров из 10 выше порога — или имя, которое услышало своё ухо:
    вполголоса и с другого конца комнаты порога не достать. Кончают 0,8 с тишины.

    Порог громкого голоса — шум × 4, голоса вообще — шум × 2: он и начинает фразу, если колонка её ждёт. Не ниже порогов
    того, кто слушает (``station_hearing.Levels``).

    Гул — машины, вытяжки, стиральной машины — вчетверо не перекричать. Но он весь внизу, а голос выше: в разности соседних
    отсчётов салон машины тише на 29 дБ, голос — на 13. Поэтому в гуле слушаем и её, с теми же порогами от её шума."""

    def __init__(self, ear=None, name=lambda heard: 0.0, on_name=lambda: None, expects=lambda: False,
                 on_pause=lambda pcm, seconds: None) -> None:
        """``ear`` — своё ухо (``station_ear.Ear``), ``name`` — насколько имя слышно в его ответе, ``on_name`` — имя
        прозвучало, человек ещё договаривает, ``expects`` — колонку уже позвали, или она спросила сама, или звонит,
        ``on_pause`` — говорили колонке и замолчали: что он вернёт, придёт с фразой, если больше ничего не сказали."""
        self.noise, self.levels = 300.0, station_hearing.RAW
        self.hiss, self.last = 300.0, bytes(2)  # шум без низов; последний отсчёт прошлого кадра
        #: Жду, пока заговорят. Нет — человек говорит или его фразу ещё разбирают.
        self.idle = False
        self.ear, self.name, self.on_name, self.expects, self.on_pause = ear, name, on_name, expects, on_pause
        self.dbg = os.environ.get("RBX_DEBUG") == "1"
        self.n, self.peak, self.t = 0, 0, steady()

    def _debug(self, rms: int, thr: float, inside: bool) -> None:
        if not self.dbg:
            return
        self.n, self.peak = self.n + 1, max(self.peak, rms)
        if steady() - self.t >= 3:
            log(f"vad: кадров {self.n}, пик {self.peak}, шум {self.noise:.0f}, порог {thr:.0f}, в реплике {inside}")
            self.n, self.peak, self.t = 0, 0, steady()

    def _bounds(self) -> tuple:
        """Громче чего — громкий голос и громче чего — голос вообще."""
        return max(self.levels.loud, self.noise * 4), max(self.levels.low, self.noise * 2)

    @staticmethod
    def _hush(spoken: list, noise: float) -> float:
        """Тише чего во фразе молчат. ``spoken`` — громкость её кадров. Порог вчетверо громче комнаты, но от четверти до
        половины громкости самой фразы: слабый голос её не обрывает, разговор за стеной — не продолжает."""
        voice = sorted(spoken)[len(spoken) * 4 // 5]
        return max(noise * 2, min(voice / 2, max(voice / 4, noise * 4)))

    @staticmethod
    def _settled(levels: list, noise: float) -> float:
        """Каким стал шум, если звук давно держится ровно. Новый шум приняли за фразу, а оценка его растёт только между
        фразами: до #311 колонка так и писала по двенадцать секунд подряд, пока он не кончится. Самое тихое место за три
        секунды у речи впятеро тише её самой (150 длинных фраз Golos: не громче трети), у салона машины — вдвое."""
        last = levels[-round(STEADY_S / FRAME_S):]
        lull, order = min(sum(last[at:at + 5]) / 5 for at in range(len(last) - 4)), sorted(last)
        return max(noise, order[len(last) // 2]) if lull > order[len(last) * 4 // 5] / 3 else noise

    def _without_lows(self, frame: bytes) -> int:
        """Громкость кадра без низов."""
        before, self.last = self.last + frame[:-2], frame[-2:]
        return audioop.rms(audioop.add(frame, audioop.mul(before, 2, -0.97), 2), 2)

    def talking(self, frames: list) -> bool:
        """Есть ли в этих кадрах речь, хоть вполголоса."""
        loud = [audioop.rms(frame, 2) > self._bounds()[1] for frame in frames]
        return any(sum(loud[at:at + 10]) >= START_FRAMES for at in range(len(loud)))

    def utterance(self, mic: Mic) -> Phrase:
        frames: list = []  # запас до фразы, а с её начала — и она сама
        told: list = []  # ответы своего уха: (сколько тогда было кадров, слова)
        levels: list = []  # громкость этих кадров
        highs: list = []  # и без низов
        start, loud, named = 0, False, False  # start — кадр, с которого фраза звучит; 0 — пока молчат
        silent = still = 0.0  # сколько уже молчат; сколько не слышно и шёпота
        ahead = None  # что начато в этой паузе
        self.levels, self.idle = mic.levels, True
        for passed in itertools.count():
            fr = mic.frame()
            rms, high = audioop.rms(fr, 2), self._without_lows(fr)
            thr, low = self._bounds()
            hum = self.noise * 4 > self.levels.loud  # тише этого шума голос и не слышен
            self._debug(rms, thr, bool(start))
            if not start and rms < thr:
                self.noise = 0.98 * self.noise + 0.02 * rms
            if not start and high < self.hiss * 4:
                self.hiss = 0.98 * self.hiss + 0.02 * high
            frames.append(fr)
            levels.append(rms)
            highs.append(high)
            # речь рваная: 5 кадров из 10
            loud = loud or START_FRAMES <= max(sum(level > thr for level in levels[-10:]),
                                               hum and sum(level > self.hiss * 4 for level in highs[-10:]))
            awaited = not start and self.expects() and START_FRAMES <= max(
                sum(level > low for level in levels[-10:]), hum and sum(level > self.hiss * 2 for level in highs[-10:]))
            words = self.ear.hear(fr) if self.ear else {}
            if passed < TAIL_FRAMES:
                words = {}
            if words:
                told.append((len(frames), words))
            begin = min(10, len(frames)) if awaited or (loud and not start) else 0
            if hum and not start and self.name(words) >= HUM_NAME:  # не упустить, а звали ли — решат по целой фразе
                begin = NAME_FRAMES
            if not named and self.name(words) >= station_name.HEARD:
                named = True
                self.on_name()
                if not start or (len(frames) - start) * FRAME_S > TALK_S:
                    begin = NAME_FRAMES
                if not start:  # пока говорили вполголоса, это считалось шумом
                    self.noise = min(self.noise, float(sorted(levels)[len(levels) // 5]))
                    self.hiss = min(self.hiss, float(sorted(highs)[len(highs) // 5]))
            if begin or not start:
                cut = max(0, len(frames) - LEAD_FRAMES)
                frames, levels, highs = frames[cut:], levels[cut:], highs[cut:]
                told = [(at - cut, heard) for at, heard in told if at > cut]
            if begin:
                start, silent, still, ahead, self.idle = max(1, len(frames) - begin), 0.0, 0.0, None, False
                continue
            if not start:
                continue
            if (len(frames) - start) * FRAME_S >= STEADY_S and not passed % 10:
                self.noise = self._settled(levels[start:], self.noise)
                self.hiss = self._settled(highs[start:], self.hiss)
            hush = self._hush(levels[start:], self.noise)
            heard = hum and highs[-1] > self._hush(highs[start:], self.hiss)  # в гуле голос слышен только без низов
            silent = silent + FRAME_S if rms <= hush and not heard else 0.0
            still = still + FRAME_S if rms <= min(low, hush) and not heard else 0.0  # последнее слово бывает и вполголоса
            seconds = (len(frames) - start) * FRAME_S
            if not still:
                ahead = None
            elif still >= PAUSE_S and ahead is None and (named or self.expects()):
                ahead = self.on_pause(b"".join(frames), seconds)
            if (silent >= END_SILENCE_S and seconds >= MIN_S) or seconds >= MAX_S:
                head = [heard for at, heard in told if at * FRAME_S <= station_name.HEAD_S]
                best = {word: max(heard[word] for heard in head) for word in (head[0] if head else ())}
                return Phrase(b"".join(frames), seconds, best, named, ahead)


def aplay_cmd(rate: int = TTS_RATE) -> list[str]:
    return ["aplay", "-q", "-D", "default", "-f", "S16_LE", "-r", str(rate), "-c", "1", "-t", "raw"]


#: Когда звучал свой щелчок («услышал», отклик кнопки): начало и конец по :func:`steady`.
_CLICK = [0.0, 0.0]


def play_click() -> None:
    """Проиграть щелчок и запомнить, когда он звучал: микрофон его слышит (:func:`own_click`)."""
    with open(HEARD_PCM, "rb") as pcm:
        subprocess.Popen(aplay_cmd(TTS_RATE), stdin=pcm)
    now = steady()
    _CLICK[:] = [now, now + os.path.getsize(HEARD_PCM) / 2 / TTS_RATE]


def own_click(started: float, seconds: float, clicked=None) -> bool:
    """Фраза с микрофона — это свой щелчок и тишина после него, а не человек.

    07.12 на ``10.1.1.13``: после голого «Игорёк» колонка щёлкает «услышал», а отвечать ей нечем — микрофон открыт.
    Щелчок попадал в него отдельной фразой в 1,1 с (четыре раза из четырёх), уходил в распознавание и возвращался
    пустым: лишний запрос к облаку, секунда-две до следующей фразы человека и лишняя «попытка» в счёте
    «вейк с N-й попытки». В обычном ходе этого нет: пока колонка говорит, микрофон заглушён, после — очищен.

    Замер 23.12 живым микрофоном, 12 щелчков: фраза всегда ровно 1,11 с (короче VAD не отдаёт) и начинается от
    −0,09 до +0,07 с от начала щелчка — кадры до порога минус запуск ``aplay``. Рамка — это и небольшой запас.
    Шире нельзя: с рамкой в полсекунды и фразой до 1,48 с щелчком считались короткие просьбы — «включи музыку»
    (1,26 с) и «какая у тебя версия» (1,47 с), начатые за 0,34 с до щелчка, пропадали без следа. Лишний щелчок в
    распознавании стоит секунду, выброшенная просьба — ответа.

    Заговорил человек — фраза длиннее, и она идёт в распознавание целиком, вместе со щелчком. Разобрать слова он
    мешает мало (23.12, 8 просьб, щелчок на речи, вплотную и за 0,4 с до неё: Yandex верно 23 из 24, MiniMax 17 из
    24, из прочих семи три — отказ по лимиту, их берёт Yandex)."""
    begin, end = _CLICK if clicked is None else clicked
    if not end:
        return False
    return begin - 0.15 <= started <= end + 0.1 and seconds <= (end - begin) + END_SILENCE_S + 0.15


def play(pcm: bytes, rate: int = TTS_RATE) -> None:
    subprocess.run(aplay_cmd(rate), input=pcm, check=False)


def stop_player(proc: "subprocess.Popen | None", why: str = "") -> None:
    """Остановить ``aplay`` МЯГКО: SIGTERM — он сам закрывает устройство ALSA.

    09.11 корень глухоты колонки: ``proc.kill()`` (SIGKILL) посреди фразы оставлял общий микшер ``dmix``
    (``/etc/asound.conf``, ``ipc_key 1024``) в состоянии «запущено», и СЛЕДУЮЩИЙ ``aplay`` навсегда висел на
    подготовленном, но не запущенном устройстве (``tdm prepare`` без ``playback enable`` в ``dmesg``); хост ждал
    его, микрофон оставался заглушён «на время речи» — 35 мин глухоты. Повторено руками: SIGKILL → следующий
    ``aplay`` висит; SIGTERM — 3 из 3 без зависания. SIGKILL — только если ``aplay`` не вышел за секунду.

    31.12 он не вышел: сеть медленная, фраза ещё не вся здесь, и ``aplay`` ждал звука из трубы — а из этого ожидания
    SIGTERM его не выводит (проверено: жив и через две секунды). Выводит конец трубы — поэтому её закрываем. В своём
    потоке: запись, которая ещё висит, держит замок трубы, пока ``aplay`` не выйдет.
    """
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    if proc.stdin:
        threading.Thread(target=close_pipe, args=(proc,), daemon=True).start()
    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        log(f"⚠ aplay не вышел по SIGTERM за 1 с{' (' + why + ')' if why else ''} — SIGKILL, звук может сломаться")
        proc.kill()


def close_pipe(proc: "subprocess.Popen") -> None:
    """Конец звука для ``aplay``. Ждёт, пока допишут начатый кусок: звать только из потока."""
    with contextlib.suppress(OSError, ValueError):  # aplay уже вышел — или трубу закрыли до нас
        proc.stdin.close()


#: Проигрывание дольше длины звука на столько секунд — зависло (сломанный микшер, драйвер): обрываем и слушаем.
PLAY_SLACK_S = 5.0
#: Потоковая фраза целиком — не дольше этого.
STREAM_MAX_S = 90.0


async def wait_player(proc: "subprocess.Popen", pcm: bytes | None, deadline: float, what: str) -> None:
    """Отдать ``pcm`` в ``aplay`` и дождаться конца, но не дольше ``deadline`` секунд."""
    try:
        await asyncio.wait_for(asyncio.to_thread(proc.communicate, pcm), deadline)
    except ValueError:  # трубу закрыл stop_player: замолчать попросили раньше, чем звук начался
        pass
    except asyncio.TimeoutError:
        log(f"⚠ {what}: звук не доиграл за {deadline:.0f} с — aplay завис, обрываю")
        await asyncio.to_thread(stop_player, proc, what)


async def feed(proc: "subprocess.Popen", data: bytes, rate: int) -> None:
    """Кусок звука — в трубу ``aplay``. Не берёт дольше, чем кусок звучит, — завис: снять, фразу начнут снова."""
    try:
        await asyncio.wait_for(asyncio.to_thread(proc.stdin.write, data), len(data) / (2 * rate) + PLAY_SLACK_S)
    except asyncio.TimeoutError:
        log("⚠ aplay не берёт звук — завис, обрываю")
        await asyncio.to_thread(stop_player, proc, "не берёт звук")
        raise


class _NoAudioYet(Exception):
    """Поток TTS упал до первого куска звука — можно повторить целым синтезом, слушатель ничего не услышал."""


class Voice:
    """STT — цепочка провайдеров (``station_stt``: MiniMax → Яндекс), TTS — MiniMax, запасной голос — Яндекс
    (``station_tts``). Ключи — ``scripts/dialogue/.env``."""

    #: Песня или речь CHIMERA, которая считается или звучит: глушит её та же кнопка, что и речь.
    render: "station_song.Render | None" = None
    #: Этот ответ просили шёпотом («расскажи сказку шёпотом»).
    hushed = False
    #: Последняя фраза оборвалась на полуслове: связь пропала, пока её озвучивали.
    torn = False
    #: Чем разбирать сжатую речь; без него она идёт несжатой.
    mp3: "station_mp3.Mp3 | None" = None
    #: Ответят сразу, как она договорит: после «раз, два, три!» кричат вплотную.
    hot = False

    def __init__(self) -> None:
        from rob_box_llm.providers.minimax_tts import MiniMaxTTSProvider  # noqa: PLC0415

        self.tts = MiniMaxTTSProvider(
            client=station_net.steady("AsyncClient", MiniMaxTTSProvider.DEFAULT_TIMEOUT),
            default_voice=station_tts.HOME_VOICE, cache_size=0)  # сказанное он держал бы в памяти, 128 фраз — до сорока мегабайт
        self.spent = station_spent.Spent(BASE, log)
        self.mp3 = station_mp3.Mp3(BASE, log)
        self.spare = station_tts.Yandex.maybe_from_env(self.spent.said, self.mp3)
        self.voices = station_tts.Voices(log)
        self.stt = station_stt.SttChain.from_env(spent=self.spent.heard, pack=station_opus.Opus(BASE, log).pack)
        if not self.stt.providers:
            raise SystemExit("нет ключа STT (MINIMAX_API_KEY или YANDEX_API_KEY)")
        log(f"STT: {' → '.join(self.stt.names())}, хедж {self.stt.hedge_s:.1f} с"
            + (f", тихую фразу усиливаю до ×{self.stt.gain_max:g}" if self.stt.gain_max > 1 else "")
            + (f", фразу до {self.stt.short_s:g} с — запасному сразу" if self.stt.short_s > 0 else ""))
        self.limited = False
        self.proc: subprocess.Popen | None = None  # текущий aplay речи — его глушит кнопка
        self.cut = False

    def lines(self) -> list:
        """Клиенты и адреса распознавания и голоса — открыть соединения заранее (``station_net.Ready``)."""
        return [*self.stt.lines(), (self.tts._client, f"{self.tts._base_url}/v1/t2a_v2")]  # noqa: SLF001

    def whispers(self) -> bool:
        return self.hushed or station_whisper.on()

    def manner(self, voice: str | None) -> dict:
        """Чьим голосом и как звучит ответ: темп и тон — как просили («говори медленнее»), а шёпотом — ещё и голосом,
        который это умеет."""
        manner = station_guest.manner(voice) or station_tales.manner(voice) or {
            "voice": voice, "speed": station_tts.SPEED.now(), "pitch": int(station_tts.PITCH.now())}
        if not self.whispers():
            return manner
        from rob_box_dialog_host import tts_voice_registry as voices  # noqa: PLC0415

        provider = voices.ROBOT_DEFAULT_PROVIDER
        whose = voices.gender_of(provider, manner["voice"] or voices.default_voice_for(provider))
        return {**manner, **station_whisper.manner(whose)}

    def softly(self, pcm: bytes) -> bytes:
        """Готовая фраза — вслух, а пока колонка шепчет, тише."""
        return audioop.mul(pcm, 2, station_whisper.HUSHED_GAIN) if self.whispers() else pcm

    async def synth_pcm(self, text: str, voice: str | None = None) -> bytes:
        """Синтез целиком в PCM 24 кГц (офлайн-фразы заранее, обычным темпом: просьба о нём — ненадолго)."""
        manner = station_guest.manner(voice) or station_tales.manner(voice) or {"voice": voice or None}
        return await self.tts.synthesize_bytes(text, manner.pop("voice"), format=TTS_FORMAT, **manner)

    async def play_pcm(self, pcm: bytes, mic: Mic | None = None, on_sound=None) -> None:
        """Готовый звук (офлайн-фраза, крик зверя, тон) в динамик, микрофон заглушён на время — свой звук не уходит в
        STT."""
        self.cut = False
        if mic:
            mic.muted = True
        try:
            if on_sound:
                on_sound()
            self.proc = subprocess.Popen(aplay_cmd(), stdin=subprocess.PIPE)
            await wait_player(self.proc, pcm, len(pcm) / (2 * TTS_RATE) + PLAY_SLACK_S, "готовый звук")
        finally:
            await self._listen_again(mic)

    async def _listen_again(self, mic: Mic | None) -> None:
        """Договорила — слушать. Обычно через 0,3 с: пока не стихло эхо комнаты. ``hot`` — сразу, и ждущих фразу не
        чистить: эхо своего «три» рядом с ответом распознаванию не мешает, а без начала ответа слова не узнать."""
        hot, self.hot = self.hot, False
        if mic is None:
            return
        if hot:
            mic.caught = True
        else:
            await asyncio.sleep(0.3)
            mic.flush()
        mic.muted = False

    async def play_render(self, render: "station_song.Render", mic: Mic | None = None, on_sound=None) -> None:
        """Песня CHIMERA: первый кусок звука значит, что остальное поспеет, — дальше прямо из программы в ``aplay``."""
        self.cut, self.render = False, render
        self.proc = None
        try:
            data = await asyncio.wait_for(asyncio.to_thread(render.read), render.patience)
            if not data and not self.cut:
                raise RuntimeError(render.report)
            if self.cut:
                return
            if mic:
                mic.muted = True
            self.proc = subprocess.Popen(aplay_cmd(station_song.RATE), stdin=subprocess.PIPE)
            if on_sound:
                on_sound()
            while data and not self.cut:
                await feed(self.proc, data, station_song.RATE)
                if mic:
                    mic.muted_since = steady()  # песня длиннее терпения сторожа глухоты, но она идёт
                data = await asyncio.wait_for(asyncio.to_thread(render.read), PLAY_SLACK_S * 2)
        except (BrokenPipeError, ValueError):
            if not self.cut:  # кнопка снимает aplay и закрывает трубу прямо посреди записи
                raise
        finally:
            await asyncio.to_thread(render.stop)
            if self.proc is not None:
                await self._play_out(self.proc, "песня")
            self.render = None
            if mic:
                await asyncio.sleep(0.3)
                mic.flush()
                mic.muted = False

    async def _play_out(self, proc: subprocess.Popen, what: str) -> None:
        """Звук кончился — закрыть вход ``aplay`` и дать доиграть: осталось не больше запаса, секунды. Дольше — завис.
        Закрывает поток, а не цикл событий: 31.12 запись, повисшая рядом, держала замок трубы, цикл ждал его
        одиннадцать минут, и с ним стояло всё — слух, кнопки, страница и сторож глухоты."""
        def finish() -> None:
            close_pipe(proc)
            proc.wait()

        try:
            await asyncio.wait_for(asyncio.to_thread(finish), PLAY_SLACK_S * 3)
        except asyncio.TimeoutError:
            log(f"⚠ {what}: aplay не доиграл хвост — завис, обрываю")
            await asyncio.to_thread(stop_player, proc, f"хвост: {what}")

    def stop(self) -> None:
        """Кнопка: оборвать текущую реплику (aplay убить, поток синтеза и песню бросить)."""
        self.cut = True
        if self.render is not None:
            self.render.stop()
        stop_player(self.proc, "стоп")

    def _speakers(self, text: str, voice: str | None) -> list:
        """Кто скажет фразу: MiniMax, а молчит — Яндекс."""
        from rob_box_llm.tts import TTSFormat, TTSSettings  # noqa: PLC0415

        manner = self.manner(voice)

        def usual():
            if not (self.mp3 and self.mp3.able):
                settings = TTSSettings(format=TTSFormat.PCM, sample_rate=TTS_RATE, **manner)
                return self.tts.stream(text, settings=settings)
            settings = TTSSettings(format=TTSFormat.MP3, sample_rate=TTS_RATE, bitrate=self.mp3.bits, **manner)
            return self.mp3.sound(self.tts.stream(text, settings=settings))

        gain = station_whisper.HUSHED_GAIN if self.whispers() else 1.0
        return [("MiniMax", usual),
                *([("Яндекс", lambda: self.spare.stream(text, gain))] if self.spare else [])]

    def ahead(self, text: str, voice: str | None = None) -> "station_tts.Ahead":
        """Озвучить фразу, до которой очередь ещё не дошла. Время есть: у MiniMax просим дважды, голос сказки не
        сменится посередине."""
        main, *spare = self._speakers(text, voice)
        return station_tts.Ahead(self.voices.speech([main, main, *spare], station_tts.AHEAD_S))

    async def say(self, text: str, mic: Mic | None = None, on_sound=None, voice: str | None = None,
                  ahead: "station_tts.Ahead | None" = None, fetched=None) -> float:
        """Синтез и проигрывание; возвращает время до первого звука от начала синтеза. ``ahead`` — фраза уже озвучена
        заранее, ``fetched`` — позвать, когда вся она здесь: сеть свободна для следующей."""
        self.cut = self.torn = False
        if mic:
            mic.muted = True
        try:
            if TTS_STREAM:
                try:
                    return await self._say_stream(text, on_sound, voice, ahead, fetched)
                except _NoAudioYet as exc:
                    if self.spare:  # не ответили оба голоса — сети нет, и ещё три попытки ничего не дадут
                        raise
                    log(f"поток TTS не дал звука ({exc.__cause__!r}) — синтез целым куском")
            return await self._say_whole(text, on_sound, voice)
        finally:
            await self._listen_again(mic)

    async def _say_whole(self, text: str, on_sound, voice: str | None = None) -> float:
        t0 = steady()
        manner = self.manner(voice)
        pcm = await self.tts.synthesize_bytes(text, manner.pop("voice"), format=TTS_FORMAT, **manner)
        synth = steady() - t0
        if self.cut:
            return synth
        if on_sound:
            on_sound()  # звук пошёл: отсюда считается задержка, не от конца проигрывания
        self.proc = subprocess.Popen(aplay_cmd(), stdin=subprocess.PIPE)
        await wait_player(self.proc, pcm, len(pcm) / (2 * TTS_RATE) + PLAY_SLACK_S, "синтез целиком")
        return synth

    async def _say_stream(self, text: str, on_sound, voice: str | None = None,
                          ahead: "station_tts.Ahead | None" = None, fetched=None) -> float:
        """Куски SSE пишутся в stdin ``aplay`` по мере прихода, после запаса ``PREBUF_S`` звука (07.11 без запаса
        был провал ``underrun 450 мс`` посреди фразы). Ошибка до начала звука — ``_NoAudioYet``."""
        t0 = steady()
        first = 0.0
        proc: subprocess.Popen | None = None
        pending = b""
        if ahead is None or ahead.failed:
            ahead = station_tts.Ahead(self.voices.speech(self._speakers(text, voice)))
        if fetched:
            ahead.then(lambda: ahead.failed or fetched())

        def start(rate: int) -> subprocess.Popen:
            nonlocal first
            first = steady() - t0
            started = self.proc = subprocess.Popen(aplay_cmd(rate), stdin=subprocess.PIPE)
            if on_sound:
                on_sound()
            return started

        rate = TTS_RATE
        try:
            async for chunk in ahead:
                if chunk.finish_reason == "error":
                    self.torn = True
                    log("поток TTS оборвался посреди фразы")
                    break
                if self.cut:
                    break
                if not chunk.samples:
                    continue
                rate = chunk.sample_rate or TTS_RATE
                if proc is None:
                    pending += chunk.samples
                    if len(pending) < int(PREBUF_S * rate) * 2:
                        continue
                    proc, data, pending = start(rate), pending, b""
                else:
                    data = chunk.samples
                await feed(proc, data, rate)
                if steady() - t0 > STREAM_MAX_S:
                    log(f"⚠ поток TTS дольше {STREAM_MAX_S:.0f} с — обрываю фразу")
                    break
            if proc is None and pending and not (self.cut or self.torn):  # фраза короче запаса
                proc = start(rate)
                await feed(proc, pending, rate)
        except Exception as exc:  # noqa: BLE001
            if proc is None:
                raise _NoAudioYet() from exc
            if not self.cut:
                self.torn = True
                log(f"поток TTS: {type(exc).__name__} посреди фразы")
        finally:
            ahead.drop()
            if proc is not None:
                await self._play_out(proc, "поток TTS")
        return first

    def stt_limited(self) -> bool:
        """Последний отказ STT — лимит всех провайдеров (429): без паузы шум съест квоту."""
        return self.limited

    def hear(self, pcm: bytes, rush: bool = False) -> "station_stt.Heard":
        """Распознать фразу цепочкой; отказ — ``Heard.error`` (а не пустой текст: тишина и сбой — разные вещи).
        ``rush`` — колонку звали: оба облака спрошены сразу, берутся первые слова."""
        heard = self.stt.hear(pcm, rush)
        self.limited = heard.error == "limited"
        for note in heard.notes:
            log(f"STT {note}")
        return heard


def load_env() -> None:
    log(f"ключи: {KEYS} (взято {station_stand.read_keys(KEYS)})")


async def selftest(voice: Voice, phrase: str) -> None:
    """Колонка говорит фразу в динамик и одновременно пишет её своим микрофоном; затем распознаёт запись."""
    mic = Mic()
    frames: list = []
    stop = threading.Event()

    def grab() -> None:
        while not stop.is_set():
            frames.append(mic.frame())

    th = threading.Thread(target=grab, daemon=True)
    th.start()
    await asyncio.sleep(0.5)
    synth = await voice.say(phrase)
    await asyncio.sleep(0.5)
    stop.set()
    th.join(2)
    mic.close()
    pcm = b"".join(frames)
    log(f"синтез {synth:.2f} с; записано {len(pcm) / 2 / RATE:.1f} с, RMS {audioop.rms(pcm, 2)}")
    t0 = steady()
    heard = voice.hear(pcm)
    log(f"STT {heard.provider or heard.error} за {steady() - t0:.2f} с: «{heard.text}»")


#: Живое состояние колонки для инструментов статуса (кнопки и хост его обновляют).
STATION_STATE = {"volume": int(os.environ.get("RBX_VOLUME_NOW") or VOLUME), "mic_muted": False,
                 "started": steady()}

#: Последние реплики человека, ушедшие модели (время, текст): по ним тул звонка сверяет номер — ``number_was_said``.
#: Только в памяти процесса: двадцать реплик, не старше ``HEARD_KEEP_S``.
HEARD: "collections.deque" = collections.deque(maxlen=20)
HEARD_KEEP_S = 600.0


def remember_heard(text: str) -> None:
    """Запомнить реплику человека перед ходом модели."""
    HEARD.append((time.monotonic(), text))


def recently_heard(keep_s: float = HEARD_KEEP_S) -> list:
    """Реплики человека за последние ``keep_s`` секунд, от старых к новым."""
    edge = time.monotonic() - keep_s
    return [text for at, text in HEARD if at >= edge]


#: Живые примеры для модели ключевых слов (``training/kws``): ``pos`` / ``neg`` / ``miss`` — ``station_kws``.
#: Каталог на ``/data`` (``/tmp`` — в ОЗУ).
KWS_DIR = Path(os.environ.get("RBX_KWS_DIR", str(BASE / "kws_real")))
#: Офлайн-фразы (``station_offline``): не в ``assets/`` — их не трогает обновление.
OFFLINE_DIR = BASE / "offline"
#: Сводку «что нового» по версии, прочитанную на «проверь», «обновись» в это окно не повторяет.
UPDATE_TOLD_S = 1800.0
#: Поставлена версия, о которой ничего не рассказали. Столько секунд с колонкой не говорят, чтобы ей самой
#: перезапуститься ради новой.
UNTOLD, UPDATE_HUSH_S = BASE / "news_untold", 60.0
#: Регистрация Improv в BlueZ дольше этого — без Improv: колонка не должна ждать Bluetooth, чтобы слушать.
IMPROV_START_S = 10.0
#: Ход дольше этого — сбой (модель или сеть повисли): колонка говорит, что не смогла, а не молчит.
TURN_TIMEOUT_S = float(os.environ.get("RBX_TURN_TIMEOUT_S", "45"))


#: Назвали по имени и замолчали: столько ждём, не скажут ли просьбу, прежде чем искать её в сказанном до имени, с.
NAME_PAUSE_S = 1.5
#: Просьба, сказанная до имени («который час… Игорёк!»), — не старше этого, с. У ядра — до трёх минут, но за три минуты
#: дома рядом с колонкой говорят о многом и не ей.
BEFORE_NAME_S = 20.0
#: Имя слышно — кольцо «думаю» сразу после фразы, а не через 1–3 с облака: человек видит, что его услышали. И запасной
#: STT — наперегонки с первым: зовут, а не шумят.
NAME_EARLY = 0.6
#: Слышно слабее, но слышно — второе мнение, буквы: в гуле на 6 дБ тише голоса уверенно слышны 64 обращения из ста, а с ними
#: 92. В 3400 чужих фразах буквы имени не услышали ни разу. Слабее этого имени точно нет.
NAME_MUTTERED = 0.05
#: Имя без слов облака — это «Игорёк» и всё, 1–2 с; фраза длиннее — шум или телевизор.
NAME_ALONE_S = 3.0
#: Имя послышалось поверх своего голоса, а за ним столько секунд никто не говорит — никто и не звал.
DOUBT_S = 3.0
#: Просили на странице — что выяснится в это время, рассказать там, а не вслух, с. Рисунок с раздумьем — до минуты.
PAGED_S = 120.0
#: Ночью о том, что выяснилось позже, — вслух, только если с колонкой говорили не раньше стольких секунд назад.
AWAKE_S = 600.0
#: «Секунду, думаю» — вслух, чтобы не молчать; в письме это лишнее.
STALLING = station_stand.STALLING
#: Облака нет, а будильник звонит: «стоп» и имя слышит своя модель.
BELL_HEARD = 0.8
#: О том, какие слова понятны и без облака, напоминать не чаще, с.
HINT_S = 3600.0
#: Микрофон выключили в машине — через столько напомнить об этом, один раз: дома его выключают нарочно, а за рулём на
#: красное кольцо не смотрят. О том, что он выключен, только что сказано — столько не повторять, с.
REMIND_S, JUST_TOLD_S = 60.0, 20.0


#: Фраза, сказанная колонке, до облака не дошла: столько секунд посылать её снова самой, а не просить повторить.
INSIST_S = 20.0
#: Облако молчит дольше — спросить своё ухо, не разобрало ли оно просьбу само: 30.12 в машине «расход покажи» шёл до
#: облака пятнадцать секунд. На хорошей связи слова приходят за 0,3–1,4 с, а на медленной своё ухо спрашивают сразу.
OWN_S = 1.5


async def insisted(voice: "Voice", live: "LiveOut", pcm: bytes, heard: "station_stt.Heard",
                   lost: Callable[[], bool]) -> tuple:
    """Фраза у колонки есть — повторять её должна она, а не человек. 30.12 в машине каждая вторая просьба пропадала по
    дороге, и на каждую звучало «не получилось распознать, ещё раз?». Ответ — распознанное и чего нет (:func:`net_trouble`):
    без Wi-Fi и без интернета повторять незачем."""
    until, tries, trouble = steady() + INSIST_S, 0, ""
    while heard.error == "offline" and not lost() and steady() < until:
        trouble = await asyncio.to_thread(net_trouble)
        if trouble:
            break
        if not tries:
            live.say_offline("thinking")  # первая попытка — это уже секунд десять тишины
        tries += 1
        heard = await asyncio.to_thread(voice.hear, pcm, True)
    return heard, trouble


def net_trouble() -> str:
    """Чего нет: Wi-Fi (``no_net``) или интернета в нём (``no_internet``); пусто — всё есть. Зовётся только при
    сбое: ждёт до двух секунд, а на медленной связи — до шести."""
    if not wifi_now()["ip"]:
        return "no_net"
    return "" if not station_net.PACE.lost and station_net.online() else "no_internet"


def why_deaf(heard: "station_stt.Heard", trouble: str) -> str:
    """Почему облако не разобрало речь — ключом офлайн-фразы. ``trouble`` — чего нет, если это уже известно."""
    return trouble or ("stt_limited" if heard.error == "limited" else net_trouble() or "stt_fail")


def save_setting(name: str, value: str, personal: bool = False) -> None:
    """Записать одну настройку в ``settings.json`` (как страница) и в окружение процесса. ``personal`` — личное: в журнал
    только в кавычках, их содержимое из жалобы вырезают."""
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data[name] = value
    station_keep.keep(SETTINGS, json.dumps(data, ensure_ascii=False, indent=1))
    os.environ[name] = value
    log(f"⚙ {name} = {quoted(value) if personal else repr(value)} сохранено")


def settle_in(place: str, zone: str, light=None) -> None:
    """Колонка теперь здесь: город — погоде, пояс — часам, своим и на лампе."""
    save_setting("RBX_PLACE", place, personal=True)
    if zone != os.environ.get("RBX_TZ"):
        save_setting("RBX_TZ", zone)
        set_timezone()
        if light:
            light.new_timezone()


#: Дольше карту не ждём: большие города колонка знает и без неё.
MAP_S = 12.0


def on_the_map(said: str) -> "station_place.Spot | None":
    """Место на карте Open-Meteo, по которой колонка узнаёт и погоду. Молчит — исключение."""
    until = time.monotonic() + MAP_S

    def fetch(url: str) -> dict:
        left = until - time.monotonic()
        if left <= 0:
            raise TimeoutError(f"за {MAP_S:.0f} с не ответила")
        with station_media.fetch(url, timeout=min(left, station_media.WAIT_S), patience=left) as answer:
            return json.load(answer)

    return station_place.look(said, fetch)


def wifi_now() -> dict:
    """Сеть и адрес колонки сейчас (``wpa_cli status``); нет утилиты или сети — пустые поля."""
    import station_setup  # noqa: PLC0415

    try:
        out = subprocess.run(["wpa_cli", "-i", "wlan0", "status"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {"ssid": "", "ip": ""}
    status = station_setup.wpa_status(out)
    return {"ssid": status["ssid"], "ip": status.get("ip_address", "")}


#: Облако берёт трубку дольше — интернет медленный.
SLOW_NET_S = 1.0


def internet_now() -> str:
    """Есть ли сейчас интернет — словами."""
    began = time.monotonic()
    works = station_net.online()
    slow = station_net.PACE.slow or time.monotonic() - began > SLOW_NET_S
    return "нет" if not works else "есть, но медленный" if slow else "есть"


#: 30.12 в машине на «проверь интернет» модель дважды ответила, что сети нет: в фактах лежало то, что было при запуске.
_NET_ASK = re.compile(
    r"(?:(?:а|ну|и|эй|слушай|давай|пожалуйста|еще|раз) )*(?:проверь|посмотри|есть|как|что с|работает|ловит|подключен"
    r"|ты подключен|ты в|у тебя есть|у тебя работает)(?: (?:ка|ли|там|у|тебя|к|сейчас|в|свой|свое|еще|раз|пожалуйста))* "
    r"(?:интернет\w*|сет[ьи]|соединени\w+|связ[ьи]|вай ?фа\w+|подключени\w+)"
    r"(?: (?:с|к|интернетом|интернету|сети|вайфаю|есть|работает|сейчас|там|у|тебя|пожалуйста|или|нет))*")


def asks_for_net(text: str) -> bool:
    """«Проверь интернет», «ты подключён к сети?» — и ни о чём больше."""
    return bool(_NET_ASK.fullmatch(" ".join(words_of(text))))


def net_told() -> str:
    """Что с сетью прямо сейчас."""
    network, internet = wifi_now()["ssid"], internet_now()
    if internet == "нет":
        return "Вайфай есть, а интернета в нём нет." if network else "Сети нет: ни вайфая, ни интернета."
    return f"Интернет {internet}." + (f" Вайфай — «{network}»." if network else "")


#: Агент ядра, которым говорит колонка: «Личность» (голос в динамик), а не оператор и не чат.
STATION_AGENT = "personality"


def offered_tools(owners) -> frozenset:
    """Тулы, которые ядро отдаст модели колонки при владельцах её профиля (``agents.tools_for``).

    Нужны фактам устройства. 07.12 в запросе модели на живой колонке было 7 тулов без ``report_issue`` и
    ``phone_call``: срез по владельцам (ADR-0167 Ш1в) отрезает тулы, которые хост дописал в каталог, — у них нет
    владельца. Факты при этом велели ими пользоваться («never say you cannot»). Узнать срез не вышло (другое ядро,
    другие имена) — пусто: обещать тул, которого у модели нет, хуже, чем промолчать о том, который есть.
    """
    try:
        from rob_box_dialog import agents  # noqa: PLC0415

        return frozenset(agents.tools_for(agents.agent_spec(STATION_AGENT), tuple(owners)))
    except Exception as exc:  # noqa: BLE001 — справка для промпта не должна ронять старт хоста
        log(f"🧰 срез тулов у ядра не узнать ({type(exc).__name__}: {exc}) — в фактах устройства тулов хоста нет")
        return frozenset()


def device_facts(offered=()) -> str:
    """Факты устройства в промпт (ADR-0148: факт строит код, модель произносит). 07.11 модель на «какой у тебя адрес»
    отвечала «не знаю», не вызывая ``get_robot_status``. Адрес меняется со сменой Wi-Fi — тогда хост перезапускается.

    ``offered`` — тулы, которые модель на самом деле получит (:func:`offered_tools`). Про жалобу и звонок факты
    говорят «вызови тул», только если тул ей виден; иначе — честно: это делает код по таким-то словам, скажи их
    человеку и не говори, что сделал сам."""
    net = wifi_now()
    port = os.environ.get("RBX_HTTP_PORT", "8080")
    page = f"http://{net['ip']}:{port}/" if net["ip"] else "нет (нет сети)"
    if REPORT_TOOL in offered:
        report = ("- Complaints and bug reports for your developers: you CAN file them yourself with the "
                  "`report_issue` tool (a public GitHub issue with your log). Use it when the person asks to complain "
                  "or report a bug — never say you cannot. Never use it on your own initiative.\n")
    else:
        report = ("- Complaints and bug reports for your developers: your code (not you) files a public GitHub issue "
                  "with your log when the person says «Игорёк, пожалуйся, что …» or «Игорёк, заведи баг, …». You have "
                  "no tool for it: if asked, tell the person these exact words, and never say that you filed, saved or "
                  "passed a complaint yourself.\n")
    if PHONE_TOOL in offered:
        phone = ("- Phone calls go through the person's phone by Bluetooth: use the `phone_call` tool (dial / answer "
                 "/ hangup). Never say «звоню» or «набираю» without calling it — 09.11 you said «Звоню Киру» and "
                 "nothing was dialled. The code announces who it dials; you add nothing after the tool.\n")
    else:
        phone = ("- Phone calls go through the person's phone by Bluetooth, and your code (not you) makes them: "
                 "«Игорёк, позвони маме», «Игорёк, набери <номер>», «Игорёк, прими», «Игорёк, сбрось». You have no "
                 "tool for it: if asked to call, tell the person these exact words, and never say «звоню» or "
                 "«набираю» — 09.11 you said «Звоню Киру» and nothing was dialled.\n")
    state = STATE_FACT if STATUS_TOOL in offered else ""
    singing = station_song.SINGING_FACTS if station_song.SING_TOOL in offered else ""
    lamp = station_light.LAMP_FACTS + station_games.LAMP_FACTS if station_light.LAMP_TOOL in offered else ""
    sweeps = station_vacuum.VACUUM_TOOL in offered
    vacuum = station_vacuum.VACUUM_FACTS if sweeps else station_vacuum.NO_VACUUM_FACTS
    drives = station_car.CAR_FACTS if station_car.CAR_TOOL in offered else ""
    shows = station_tv.TV_TOOL in offered
    alarms = station_alarm.ALARM_FACTS if station_alarm.ALARM_TOOL in offered else ""
    listening = station_player.PLAYER_FACTS if station_player.PLAY_TOOL in offered else ""
    known = station_memory.MEMORY_FACTS if station_memory.FORGET_TOOL in offered else ""
    known += station_routine.ROUTINE_FACTS if station_routine.ROUTINE_TOOL in offered else ""
    not_here = NO_SONGS if listening else NOT_HERE
    screens = ["the wall frame"] if station_frame.FRAME_TOOL in offered else []
    ours = " and ".join(["the lamp"] * bool(lamp) + ["the vacuum cleaner"] * sweeps + ["the TV"] * shows + screens)
    not_here = not_here.replace(OTHER_DEVICES, f"home devices other than {ours}") if ours else not_here
    not_here = not_here.replace(ALARMS, "") if alarms else not_here
    hears = station_name.in_sound({station_name.NAME: 1.0}, WAKE_WORDS) and station_hearing.fronts(BASE)
    now = "" if state else f"- Wi-Fi network: {net['ssid'] or 'none'}; IP address: {net['ip'] or 'none'}.\n"
    page = "its address is in the same tool" if state else page
    return (HEARD_FACT + SEARCH_FACT * (SEARCH_TOOL in offered) + SPEECH_FACT + home_fact() + now + state +
            f"- Settings page (keys, prompt, Wi-Fi, voice): {page}. Saving needs the Alice button press first.\n"
            "- Say an IP address by its number groups, as people read it aloud (10.1.1.13 → «десять, один, один, "
            "тринадцать»).\n"
            "- Your code (not you) handles these phrases; if asked, tell the person the exact words: «Игорёк, проверь "
            "обновление» (tells what is new), «Игорёк, обновись» (installs it), «Игорёк, перезагрузись» (restarts "
            "you), «Игорёк, чему ты научился?» (your version and its news), «Игорёк, включи блютуз» (music from a "
            "phone), «Игорёк, говори шёпотом» (you really whisper, until morning or «говори нормально»), «расскажи "
            "сказку шёпотом» (this answer only), «Игорёк, что ты делал без меня?» (your deeds of the day: pictures, "
            "songs, games).\n"
            + (HUSH_FACT if hears else BUTTON_FACT) + NAP_FACT + known + report + station_mail.MAIL_FACTS + phone + not_here
            + alarms + station_midnight.facts(time.time(), bool(lamp)) + lamp + vacuum + drives
            + station_tv.TV_FACTS * shows + listening + singing + station_games.GAME_FACTS + station_guest.FACTS
            + JOKE_RULES)


def doing_now(player, light, car=None) -> dict:
    """Что колонка делает сама, пока с ней говорят, — в каждый ход модели (раздел ``robot_tasks``). 30.12 лампа рисовала
    под радио, хозяин объяснял это гостю, а колонка поправила: «лампу я сам под музыку не перерисовываю»."""
    about, new_year = player.about() if player else {}, os.environ.get(station_midnight.SETTING, "")
    told = {"plays": f"{about['show']}: {about['title']}" if about.get("playing") else "",
            "lamp": light.doing() if light else "", "car": car.doing() if car else "",
            "new_year": station_midnight.arranged(new_year, time.time(), bool(light and light.known()))}
    return {name: line for name, line in told.items() if line}


#: 29.12 в поздравлении бабушке прозвучало «warmth в доме».
SPEECH_FACT = (
    "- Speak pure Russian: not a single English word or Latin letter inside a Russian sentence, unless it is a name or "
    "the person learns that language.\n")


def home_fact() -> str:
    """Где стоит колонка: 29.12 погоду «на улице» модель назвала московскую, а на «будет ли снег на Новый год»
    спросила, в каком городе. И что она слышит: на «ты подслушиваешь?» отвечать надо как есть."""
    own_ear = station_name.learnt(WAKE_WORDS) and os.environ.get("RBX_EAR_GATE", "1").strip() != "0"
    return PLACE_FACT + TRIP_FACT + EARS_FACT * bool(own_ear)


#: Сам город — в каждом ходе (``station_place.Place.position``): его меняют на ходу.
PLACE_FACT = (
    "- `city` in <position> is where you are now. Weather, sunset, traffic, «у нас», «на улице» without a city are "
    "about it: never ask which city.\n")
#: 30.12 семья звала колонку с собой на праздники, а она дважды отказала: «меня не перевезти, останусь здесь».
TRIP_FACT = (
    "- People take you along: to relatives, to a cottage, on a holiday. All you need there is a socket and Wi-Fi (they "
    "give it from a phone: improv-wifi.com), and everything you remember comes with you. Invited — be glad to go, never "
    "say you must stay at home. There they tell you «Игорёк, мы приехали в Казань», and your weather, clock and New "
    "Year follow; back again — «Игорёк, мы снова дома».\n")


#: Как она слушает (README, «Имя»). Своего уха нет или оно не решает — слышит облако, и обещать нечего.
EARS_FACT = (
    "- Asked whether you eavesdrop, answer honestly: your own ear, inside the speaker, waits for your name, and talk "
    "without it stays here and is not recorded. What is said to you goes to the cloud to be recognised and answered; a "
    "couple of seconds with your name may be kept inside the speaker to train that ear. The microphone button on top "
    "makes you deaf.\n")


#: Слова человека — это то, что расслышало облако. Робот знает, насколько оно уверено, и ядро об ошибках слуха больше
#: не говорит (с v0.7.32); у колонки такой оценки нет.
HEARD_FACT = (
    "- The person's words reach you through speech recognition: similar-sounding, run-together or missing words "
    "happen. Understand by the sense and the talk before, act on the best guess, and ask again («Я услышал «…» — ты "
    "про …?») only when the guess decides something costly or irreversible. Do not invent a meaning for a word that "
    "makes none.\n")
#: 1.01 на «расскажи про R36 Max» модель дважды переспросила и решила, что это вертолёт, а искать её попросили словами.
#: С этой строкой ищет сразу шесть раз из шести, без неё — три; о Пушкине и голубом небе по-прежнему отвечает сама.
SEARCH_TOOL = "search_web"
SEARCH_FACT = (
    "- Asked about a thing, a model, a game, a place or a word you do not know («расскажи про эр тридцать шесть макс»), "
    f"call `{SEARCH_TOOL}` with what you heard, however odd it sounds, and answer from what it finds. Never say «не "
    "знаю», «данных нет» or ask what is meant before you have searched. A first name alone («дядя Витя») is somebody of "
    "this family, not of the web: ask who it is.\n")


#: Состояние колонки по просьбе: в каталоге ядра тул описан как «батарея и датчики робота», о громкости там ни слова.
STATUS_TOOL = "get_robot_status"
STATE_FACT = (
    "- Your voice volume (percent, the same scale as `set_volume`), microphone, uptime, Wi-Fi network, IP address and "
    f"whether the internet works right now are in the `{STATUS_TOOL}` tool: asked about them, call it and say what it "
    "returned; never answer from memory and never say you cannot know them.\n")


#: Как её остановить, пока она звучит. Своё ухо знает одного «Игорька»: зовут колонку иначе — слышит только кнопку.
HUSH_FACT = (
    "- You can be interrupted while you speak, sing or ring: your name alone stops you and you listen, «Игорёк, "
    "хватит» stops you too, and so does the button on top.\n")
BUTTON_FACT = "- While you speak or sing you hear nobody: only the button on top stops you.\n"
#: 31.12 на «усни» модель ответила «уснуть я не могу, но слушать буду тихо» — обещала то, чего никто не делал.
NAP_FACT = (
    "- «Игорёк, усни» puts you to sleep — your code, not you: nothing plays, you neither answer to your name nor speak "
    "first until morning («усни на час», «усни до семи» — until then). «Игорёк, проснись», the button on top and an "
    "alarm wake you. Asked in other words to sleep or to stop listening, give these exact words and promise nothing "
    "yourself.\n")


#: Чего нет ни у модели, ни у кода колонки. 23.12 на «включи музыку» модель в двух ходах из четырёх говорила
#: «Включаю», на «включи радио» обещала «музыку из библиотеки» и выдумывала слова «Игорёк, включи радио».
OTHER_DEVICES, ALARMS = "lights or other devices", "timers, alarms, "
NOT_HERE = (
    f"- What this speaker does NOT have, neither you nor your code: a music player or library, radio, {ALARMS}"
    f"control of {OTHER_DEVICES}. Asked for any of these, say plainly that you cannot; never say «включаю», "
    "«ставлю» or «запускаю» — 23.12 you said «Включаю» to a request for music and nothing played. Music comes only "
    "from the person's phone: tell them to say «Игорёк, включи блютуз» and start the song on the phone. Quote only "
    "the phrases written in these facts, never make up another one for your code.\n")
#: То же, когда проигрыватель есть: радио и подкасты — его, а песни по названию — нет.
NO_SONGS = (
    f"- What this speaker does NOT have, neither you nor your code: a whole song on demand, {ALARMS}"
    f"control of {OTHER_DEVICES}. Asked for any of these, say plainly that you cannot; never say «включаю» or "
    "«ставлю» without calling a tool. Half a minute of a song you do have; the whole of it comes from the person's "
    "phone: tell them to say «Игорёк, включи блютуз» and start it on the phone. Quote only the phrases written in "
    "these facts, never make up another one for your code.\n")


#: Анекдоты (Шифу 09.11: «Игорёк рассказывает не смешные анекдоты»). Живут в коде, а не в промпте колонки: промпт
#: Шифу правит на странице, а это правило должно доехать обновлением. Характер зануды из дополнения тянул
#: «уточню формулировку» сразу после концовки — шутка умирала.
JOKE_RULES = (
    "- JOKES («расскажи анекдот», «пошути»): tell ONE real, well-known Russian anekdot that people actually laugh at "
    "(Штирлиц, Вовочка, Петька и Василий Иванович, Рабинович, программисты, работа, семья, врачи) — not a pun you "
    "invent on the spot and not a children's riddle. Keep it short: setup in 1–3 sentences, dialogue with dashes, "
    "«…» right before the punchline, and the punchline is the LAST words you say. Never explain the joke, never "
    "add a moral, a clarification or your character's remark after the punchline (one short line before the joke "
    "is fine). «Ещё» — a different joke on a different theme; never repeat one told in this conversation. A topic "
    "named — a joke on that topic. No jokes about nationality, disability or illness of real people; adult jokes "
    "only when asked. Never change the punchline of a known joke and never make up a new «Штирлиц…» ending: if you "
    "do not remember a joke word for word, tell one you do. The level to aim for (folk classics — tell these or "
    "others just as famous; 09.11 «tell other ones» made the model invent unfunny endings, so these are allowed):\n"
    "  «Штирлиц выстрелил в упор. Упор упал.»\n"
    "  «Штирлиц долго смотрел в одну точку. Потом в другую. «Двоеточие!» — догадался Штирлиц.»\n"
    "  «— Вовочка, назови два местоимения. — Кто, я? — Правильно.»\n"
    "  «— Петька, приборы! — Двести! — Что «двести»? — А что «приборы»?»\n"
    "  «Программист ставит на ночь у кровати два стакана: с водой — если захочет пить, и пустой — если не "
    "захочет.»\n"
    "  «— Доктор, меня все игнорируют. — Следующий!»\n"
    "  «— Доктор, у меня всё болит: куда ни нажму — везде больно. — У вас, батенька, палец сломан.»\n"
    "  «Кошка сидит у норки и лает. Мышь думает: собака, значит, кошки нет, — и вылезла. Кошка её хвать: "
    "«Вот что значит знать иностранные языки!»»\n"
    "  «— Алло, это прачечная? — Хреначечная! Это Министерство культуры!»\n"
    "  «— Василий Иванович, а ты армией командовать можешь? — Могу, Петька. — А фронтом? — Могу. — А всем "
    "миром? — Нет, Петька, языков не знаю.»")


#: Настройки для поиска: ключ и город могут смениться, а сам он один — помнит, что источники ответили.
_SEARCH_ENV: dict = {}


@functools.lru_cache(maxsize=1)
def _searcher():
    from rob_box_core.web_search import WebSearch  # noqa: PLC0415

    return WebSearch(SimpleNamespace(info=log, warning=log, error=log), environ=_SEARCH_ENV)


def _tell_the_home() -> None:
    """Город и ключ поиску называет колонка: на странице их меняют на ходу."""
    import station_setup as setup  # noqa: PLC0415

    _SEARCH_ENV.update(os.environ, HOME_PLACE=setup.home_place(os.environ))


def keep_forecast(sleep=time.sleep) -> None:
    """Прогноз дома всегда под рукой: «какая погода» не ждёт сети. Свой поток, на всё время работы."""
    def pause(seconds: float) -> None:
        sleep(seconds)
        _tell_the_home()

    _tell_the_home()
    _searcher().keep_home_forecast(pause)


#: Поиск споткнулся о мигнувшую сеть — столько ждать её с начала поиска, с, и спросить ещё раз. Дольше не ждёт и модель.
SEARCH_WAIT_S = 6.0


def net_until(when: float, pause: float = 0.5) -> bool:
    """Дождаться интернета, но не дольше: есть ли он."""
    while steady() < when:
        if station_net.online():
            return True
        time.sleep(pause)
    return False


def web_search(args: dict) -> tuple:
    """Поиск в интернете — общий с роботом (``rob_box_core.web_search``): погода — из прогноза, новости — из ленты, курсы —
    от банка, остальное — поиск из подписки MiniMax, а молчит она — DeepSeek."""
    _tell_the_home()
    query, most, began = str(args.get("query") or ""), int(args.get("max_results") or 3), steady()
    found = _searcher().find(query, most)
    if not found.success and found.data.get("reason") == "search_unavailable" and net_until(began + SEARCH_WAIT_S):
        found = _searcher().find(query, most)
    return found.success, {**found.data, **({"note": found.note} if found.note else {})}


def station_pages(query: str) -> list:
    """Страницы, где может быть поток станции, которой нет в каталоге: по ним её ищет ``station_radio``."""
    done, found = web_search({"query": query, "max_results": 6})
    return found.get("results", []) if done else []


def install_station_tools(stand) -> None:
    """Тулы о самой колонке: где она в сети, громкость, темп и тон речи, питание; и поиск — в своём потоке: пока он
    ждёт сети, колонка говорит и слушает."""
    tools = stand.tools

    def status(args: dict) -> tuple:
        net = wifi_now()
        port = os.environ.get("RBX_HTTP_PORT", "8080")
        return True, {
            "device": "колонка (Яндекс Станция Лайт), не робот: не ездит, камеры и батареи нет",
            "name": os.environ.get("RBX_NAME", "Игорёк"),
            "network": {"wifi_ssid": net["ssid"] or None, "ip_address": net["ip"] or None, "internet": internet_now(),
                        "settings_page": f"http://{net['ip']}:{port}/" if net["ip"] else None},
            "volume": f"{volume_percent(STATION_STATE['volume'])} %", "microphone": "выключен кнопкой"
            if STATION_STATE["mic_muted"] else "включён", **({"asleep_until": station_nap.clock()} if station_nap.on() else {}),
            "power": "от сети, батареи нет", "uptime_min": round((steady() - STATION_STATE["started"]) / 60),
        }

    def battery(args: dict) -> tuple:
        return True, {"status": "no_battery", "battery_level": None, "power": "колонка работает от сети, батареи нет"}

    def volume(args: dict) -> tuple:
        """Громкость голоса — настоящая (``amixer``), как кнопки; проценты — по шкале кнопок."""
        old = STATION_STATE["volume"]
        action = str(args.get("action") or "")
        if action == "set" and str(args.get("level", "")).lstrip("-").isdigit():
            new = volume_at(int(args["level"]))
        else:
            new = {"louder": old + VOL_STEP, "quieter": old - VOL_STEP, "max": VOL_MAX, "normal": int(VOLUME)}.get(
                action, old)
        new = set_volume(new)
        log(f"🔈 громкость голосом: {old} → {new}")
        return True, {"status": "done", "old_volume": volume_percent(old), "new_volume": volume_percent(new)}

    def manner(which: station_tts.Manner, ways: dict):
        """«Говори медленнее», «пониже», «как обычно»: так и говорит, пока не попросят иначе."""
        def handler(args: dict) -> tuple:
            action = str(args.get("action") or "")
            if action not in ways:
                return False, {"status": "rejected", "reason": "bad_action"}
            old, new = which.now(), which.moved(ways[action])
            if new != old:
                save_setting(which.name, f"{new:g}")
            if action == "normal" and station_whisper.on():  # «говори нормально» — и не шёпотом
                save_setting(station_whisper.SETTING, "")
            edge = {"reason": "at_limit"} if new == old and ways[action] else {}
            return True, {"status": "done", "action": action, "old": old, "new": new, **edge}
        return handler

    tools._t_get_robot_status = lambda args: asyncio.to_thread(status, args)  # спрашивает и сеть
    tools._t_get_battery_level = battery
    tools._t_set_volume = tools._t_set_music_volume = volume  # «музыку потише» — громкость у колонки одна
    tools._t_set_speed = manner(station_tts.SPEED, {"faster": 1, "slower": -1, "normal": 0})
    tools._t_set_pitch = manner(station_tts.PITCH, {"higher": 1, "lower": -1, "normal": 0})
    tools._t_search_web = lambda args: asyncio.to_thread(web_search, args)


REPORT_TOOL = "report_issue"
REPORT_TOOL_DESCRIPTION = (
    "File a complaint or bug report about this speaker as a GitHub issue for its developers; the speaker's version, "
    "settings and recent log are attached automatically. Call it ONLY when the person explicitly asks to complain "
    "or report a bug («пожалуйся», «заведи баг»): anybody can read it, so never what people here tell each other. "
    "After the result, say its `say` field (or tell the issue number) in your own words, briefly.")
#: С этих слов начинают просьбу пожаловаться: без них тула у модели нет. 27.12 она собралась пожаловаться сама — на свой
#: же прошлый ответ, когда её спросили о калориях, — а жалоба с журналом уходит в открытый GitHub.
REPORT_WORDS = tuple(
    "пожалуйся пожалуйтесь пожалова пожалуюсь жалоб жалу баг ошибк поломк слома гитхаб github ишью issue тикет почин "
    "исправ".split())
REPORT_TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "complaint": {"type": "string", "description": "The person's complaint in their own words, verbatim "
                      "(Russian), without the wake word and without «пожалуйся»."},
        "title": {"type": "string", "description": "Short issue title in Russian, up to 70 characters."},
        "details": {"type": "string", "description": "What happened, from this conversation: what the person "
                    "asked, what you answered or failed to do. Facts only, 1-4 sentences, Russian. No guesses "
                    "about the cause."},
        "with_log": {"type": "boolean", "description": "Attach recent log lines (default true; false if the "
                     "person said «без лога»)."},
    },
    "required": ["complaint"],
}


#: Владелец тулов, которые даёт сам хост колонки (жалоба, звонок): порта с таким именем в таблице ядра нет.
HOST_OWNER = "station"


def adopt_host_tools(tools, owner: str = HOST_OWNER, hidden=()) -> bool:
    """Дать тулам хоста владельца в таблицах ядра: без владельца срез тулов (ADR-0167 Ш1в) не отдаёт их модели.

    07.12 на живой колонке модель получала 7 тулов без ``report_issue`` и ``phone_call``, хотя хост дописал их в
    каталог: ядро отдаёт модели только тулы владельцев профиля (``agents.tools_for`` → ``owners.owned_tools``), а у
    дописанных владельца не было. Решение Шифу 09.11 «дать инструмент модели» перестало исполняться.

    Таблицы ядра неизменяемые, поэтому — как и каталог в :func:`register_tool` — подменяются целиком: порт ``owner``
    в ``owners.TOOL_OWNERS`` / ``OWNERS`` / ``_OWNER_OF`` и сброс кэша ``_owned``. Удалось — ``True``, и владельца
    можно называть ядру. ``hidden`` — тулы ядра, которых модели видеть незачем: владельца у них не остаётся.
    Ядро другое и подмена не легла — таблицы возвращаются как были и ``False``: хост живёт как до правки, тулов у
    модели нет, факты устройства говорят «это делает код, скажи человеку слова». На настоящем ядре это проверяет
    ``tests/test_core_contract.py``.
    TODO: место этому — ядро: способ объявить тул продукта с владельцем (ADR-0167 §2.4).
    """
    from types import MappingProxyType  # noqa: PLC0415

    ow, swapped = None, []
    try:
        from rob_box_dialog import owners as ow  # noqa: PLC0415

        table = {port: tuple(tool for tool in owned if tool not in hidden) for port, owned in ow.TOOL_OWNERS.items()}
        table[owner] = tuple(dict.fromkeys(tuple(table.get(owner, ())) + tuple(tools)))
        owner_of = {tool: port for port, owned in table.items() for tool in owned}
        for name, value in (("TOOL_OWNERS", MappingProxyType(table)), ("OWNERS", tuple(table)),
                            ("_OWNER_OF", MappingProxyType(owner_of))):
            swapped.append((name, getattr(ow, name)))  # нет такого имени — ядро другое, см. except
            setattr(ow, name, value)
        ow._owned.cache_clear()  # noqa: SLF001
        if not set(tools) <= set(ow.owned_tools((owner,))) or any(ow.owner_of(tool) != owner for tool in tools):
            raise RuntimeError("таблицы ядра подмену не приняли")
        return True
    except Exception as exc:  # noqa: BLE001 — без тулов модели колонка работает, без старта — нет
        for name, value in reversed(swapped):
            setattr(ow, name, value)
        forget = getattr(getattr(ow, "_owned", None), "cache_clear", None)
        if forget:
            forget()  # срез не должен запомнить порт, которого уже нет
        log(f"🧰 владелец «{owner}» тулам хоста не дан ({type(exc).__name__}: {exc}) — модель их не увидит")
        return False


def number_was_said(number: str, heard) -> bool:
    """Номер, который модель просит набрать, человек называл сам: ``heard`` — его реплики (или одна строкой).

    Сверка по цифрам, от длинных номеров — последние десять, чтобы «8 916…» и «+7 916…» совпали. Решает код
    (ADR-0148): номер из выдачи поиска или из чужого текста колонка набирать не должна. Номер, который распознавание
    отдало словами («восемь девятьсот…»), не сверить — отказ: кодовая команда «набери …» такой тоже не набирает."""
    digits = "".join(ch for ch in number if ch.isdigit())
    tail = digits[-10:] if len(digits) >= 10 else digits
    said = [heard] if isinstance(heard, str) else list(heard)
    return bool(tail) and any(tail in "".join(ch for ch in phrase if ch.isdigit()) for phrase in said)


def register_tool(name: str, description: str, parameters: dict, cls: str = "query", whole: str = "") -> bool:
    """Дописать тул модели в каталог ядра при старте (каталог неизменяемый — ``MappingProxyType``): запись, класс и
    «виден всегда». Повторный вызов — ничего не делает.

    ``query`` — данные возвращаются модели, и отвечает она вторым кругом. Действие (``action.…``) кругом кончается:
    человеку звучит поле ``whole`` исхода, а без него удачное действие молчит — его и так слышно."""
    from types import MappingProxyType  # noqa: PLC0415

    try:
        from rob_box_core import tool_catalog as tc  # noqa: PLC0415
        from rob_box_dialog import knowledge as kn  # noqa: PLC0415
    except ImportError as exc:
        log(f"🧰 тул {name} не поставлен: {exc}")
        return False
    if name not in tc._BY_NAME:  # noqa: SLF001
        entry = tc.ToolCatalogEntry(name=name, description=description, parameters=MappingProxyType(dict(parameters)),
                                    read_only=False, destructive=False, idempotent=False, skill=(tc.CORE_SKILL,))
        tc.TOOL_CATALOG = tc.TOOL_CATALOG + (entry,)
        tc._BY_NAME = MappingProxyType({**tc._BY_NAME, name: entry})  # noqa: SLF001
        kn.TOOL_CLASSES = MappingProxyType({**kn.TOOL_CLASSES, name: cls})
        kn.TOOLS_ALWAYS = tuple(kn.TOOLS_ALWAYS) + (name,)
        kn.TOOLS_VISIBLE_MAX += 1  # тулов за ход ядро показывает не больше дюжины: свои не должны теснить его тулы
        if whole:
            kn.OUTCOME_OWNER_TEXT = MappingProxyType({**kn.OUTCOME_OWNER_TEXT, name: kn.OwnerText(whole=whole)})
        elif cls.startswith("action."):
            heard_anyway(name)
    return True


def heard_anyway(name: str) -> None:
    """Удачу этого тула слышно и так: слов о ней ядро не скажет."""
    from rob_box_dialog import knowledge as kn  # noqa: PLC0415

    kn.SILENT_DONE_TOOLS = tuple(kn.SILENT_DONE_TOOLS) + (name,)


def beside_speech(name: str) -> None:
    """Рядом с этим тулом слова модели звучат: сам он молчит. У прочих действий ядро их отбирает."""
    from rob_box_dialog import knowledge as kn  # noqa: PLC0415

    kn.QUIET_WITH_SPEECH_TOOLS = tuple(kn.QUIET_WITH_SPEECH_TOOLS) + (name,)


def only_when_named(tool: str, words: tuple) -> None:
    """Этот тул модель видит, только когда о нём сказали слово, начинающееся с одного из ``words``, — как группы тулов у
    ядра. Решает код: правило «только по просьбе» в описании тула модель, бывает, нарушает, а так тул не сработает
    вместо ответа и не занимает места в каждом вопросе. Слова ядра его больше не открывают: они — о роботе."""
    from types import MappingProxyType  # noqa: PLC0415

    from rob_box_dialog import knowledge as kn  # noqa: PLC0415

    kn.TOOLS_ALWAYS = tuple(name for name in kn.TOOLS_ALWAYS if name != tool)
    others = {name: replace(group, tools=tuple(other for other in group.tools if other != tool))
              for name, group in kn.TOOL_GROUPS.items()}
    kn.TOOL_GROUPS = MappingProxyType({tool: kn.ToolGroup(tuple(words), (tool,)), **others})


def reword_tool(name: str, description: str, parameters: "dict | None" = None) -> None:
    """Описать модели тул ядра словами колонки: в каталоге он описан для робота."""
    from types import MappingProxyType  # noqa: PLC0415

    from rob_box_core import tool_catalog as tc  # noqa: PLC0415

    known = tc._BY_NAME[name]  # noqa: SLF001
    entry = replace(known, description=description, parameters=MappingProxyType(parameters or known.parameters))
    tc.TOOL_CATALOG = tuple(entry if tool.name == name else tool for tool in tc.TOOL_CATALOG)
    tc._BY_NAME = MappingProxyType({**tc._BY_NAME, name: entry})  # noqa: SLF001


PHONE_TOOL = "phone_call"
PHONE_TOOL_DESCRIPTION = (
    "Place, answer or end a phone call through the person's phone connected to you by Bluetooth. Call it whenever "
    "the person asks to call someone («позвони Киру», «набери маму», a number), to answer («прими») or to hang up "
    "(«сбрось»). NEVER say you are calling without calling this tool. Your code finds the contact and announces "
    "the result itself (who it dials, or that it found several) — after the tool say nothing or one short word.")
PHONE_TOOL_PARAMETERS = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["dial", "answer", "hangup"]},
        "who": {"type": "string", "description": "Contact name as the person said it (Russian), or a phone number. "
                "Only for dial."},
    },
    "required": ["action"],
}
PHONE_WORDS = tuple(
    "позвон звон дозвон перезвон набер набир трубк сброс прими принять ответь вызов соедин свяж телефон".split())


def install_phone_tool(stand, hfp, live: "LiveOut") -> None:
    """Обработчик ``phone_call``: AT-команды идут в фоне (тул синхронный), фразу итога говорит код."""
    def call(args: dict) -> tuple:
        action = str(args.get("action") or "")
        who = str(args.get("who") or "").strip()
        if hfp is None:
            return False, {"status": "rejected", "reason": "unavailable",
                           "detail": "связь с телефоном не поднята (звонки выключены RBX_HFP=0 или хост без микрофона)"}
        phrase = {"dial": f"набери {who}", "answer": "прими", "hangup": "сбрось"}.get(action, "")
        if not phrase or (action == "dial" and not who):
            return False, {"status": "rejected", "reason": "bad_args", "detail": "кому звонить?"}
        # Имя идёт в книгу контактов телефона — набрать можно только того, кто там есть. Голый номер модель могла
        # взять откуда угодно (выдача поиска, чужой текст), поэтому он должен был прозвучать от человека.
        import station_hfp  # noqa: PLC0415

        number = station_hfp.number_to_dial(phrase) if action == "dial" else ""
        if number and not number_was_said(number, recently_heard()):
            log(f"📞 тул {PHONE_TOOL}: номер человек не называл — не набираю")
            return False, {"status": "rejected", "reason": "number_not_said",
                           "detail": "набрать можно номер, который человек сам назвал цифрами, или имя из контактов"}
        # сам номер в лог не идёт: хвост лога прикладывается к жалобам
        log(f"📞 тул {PHONE_TOOL}: {action} «{'номер' if number else who}»")

        async def run() -> None:
            reply = await hfp.handle(phrase)
            if reply:
                live.speak(reply)

        asyncio.ensure_future(run())
        return True, {"status": "done", "note": "колонка набирает и сама скажет, кому звонит"}

    stand.tools._t_phone_call = call


def register_report_tool() -> bool:
    """Тул модели ``report_issue`` (Шифу 09.11: «код не всегда подхватывает, а модель тупит и говорит, что не может
    жалобу создать — надо дать инструмент модели»).

    Каталог тулов ядра неизменяемый (``MappingProxyType``), поэтому хост дописывает запись при старте: каталог,
    класс ``query`` (данные — обратно модели, фразу строит она; ждут 15 с — второго вызова LLM нет) и «виден всегда»
    (``TOOLS_ALWAYS``). Таблицы читаются через модуль (``kn.X``, ``tc._BY_NAME``) — подмена атрибута доходит.
    Разбор фразы кодом («пожалуйся, что…») остаётся первым: он быстрее и не зависит от модели.
    TODO: место тулу — ядро колонки (ADR-0167), когда ядро станет пакетом.
    """
    return register_tool(REPORT_TOOL, REPORT_TOOL_DESCRIPTION, REPORT_TOOL_PARAMETERS)


def install_report_tool(stand, reporter) -> bool:
    """Обработчик ``report_issue`` в исполнителе стенда (каталог — :func:`register_report_tool`, до сборки стенда)."""
    if not register_report_tool():
        return False

    def report(args: dict) -> tuple:
        complaint = str(args.get("complaint") or "").strip()
        log(f"📮 тул {REPORT_TOOL}: «{complaint}»")
        live = getattr(stand, "rbx_live", None)
        if live is not None:
            live.earcon()  # ход ждёт GitHub пару секунд — щелчок, что дело пошло
        if os.environ.get("RBX_REPORT_DRY") == "1":  # проверка без записи в GitHub
            return True, {"status": "done", "issue_number": 0, "say": "Проверка: issue не заведён (RBX_REPORT_DRY)."}
        data = reporter.file_by_model(complaint, str(args.get("title") or ""), str(args.get("details") or ""),
                                      args.get("with_log") is not False)
        return data["status"] == "done", data

    stand.tools._t_report_issue = report
    log(f"📮 тул модели {REPORT_TOOL} поставлен")
    return True


#: Окно прошлых ходов для модели, токенов. В ядре — 3000 (``TURN_WINDOW_MAX_TOKENS``), и ход, что не влезает, выпадает
#: ЦЕЛИКОМ: 09.11 «что пишут про Макрона» (поиск, ~4100 токенов в окне) → «а ты что думаешь по этому поводу» —
#: модель уже не видела новостей и спросила «а повод какой?» (то же — в жалобе #13).
WINDOW_TOKENS = int(os.environ.get("RBX_WINDOW_TOKENS", "8000"))


def drop_face() -> None:
    """Лица у колонки нет, а модель описывала его в каждом ответе: глаза, рот, взгляд — треть всего, что она пишет.
    Поле уходит из схемы команды, какой её видит модель, и из её же прошлых вызовов в цикле тулов.

    Напишет его по привычке — ход не сорвётся: разбор команды (``rob_box_dialog.command``) прочёл полную схему, когда
    импортировался, и лишним поле не считает. О лице говорят ещё основа промпта и персона — это убирает
    ``station_setup.Prompts.system_patch``."""
    import functools  # noqa: PLC0415

    from rob_box_dialog import knowledge  # noqa: PLC0415
    from rob_box_dialog_host import command_bridge  # noqa: PLC0415  (с ним импортируется и разбор — до подмены)

    full, spoken = knowledge.command_schema, command_bridge.to_args

    @functools.wraps(full)
    def faceless(mode: str = "json"):
        schema = full(mode)
        fields = (schema if mode == "json" else schema["function"]["parameters"])["properties"]
        fields.pop("expression", None)
        fields.get("perform", {}).get("properties", {}).pop("expression_per_segment", None)
        return schema

    @functools.wraps(spoken)
    def plainly(command):
        return {name: value for name, value in spoken(command).items() if name != "expression"}

    knowledge.command_schema, command_bridge.to_args = faceless, plainly


def llm_chain() -> list:
    """Цепочка мозгов колонки: DeepSeek из подписки MiniMax, он же со своего счёта (:mod:`station_deepseek`), и сама
    MiniMax.

    Шифу 20.11: «дипсик и минимакс чтоб чтото из них работало». Один провайдер ядро цепочкой не считает —
    фолбек строится только из двух и больше (``assembly.build_llm_chain``). Окружение и ``settings.json``
    важнее дефолта: заданное там приходит сюда как есть.
    """
    chain = os.environ.get("ROBBOX_LLM_PROVIDERS", "deepseek-minimax,deepseek,minimax")
    return [item.strip() for item in chain.split(",") if item.strip()]


def said_in_log(stand, said) -> str:
    """Ответ хода для журнала. О чём напомнить, что запомнено и что за сценарии — слова человека, а журнал уходит с
    жалобой в открытый GitHub: такой ответ — в кавычках, их содержимое оттуда вырезают."""
    told = [book.told for name in ("rbx_alarms", "rbx_routines", "rbx_lists", "rbx_place")
            if (book := getattr(stand, name, None)) and book.told]
    memory = getattr(stand, "rbx_memory", None)
    his = any(words in line for words in told for line in said)
    return quoted(" ".join(said)) if his or memory and memory.tells(said) else str(said)


def remember_answer(stand, asked: str, said: str) -> None:
    """Вопрос, на который ответил код, — в окно прошлых ходов: следом спросят «а в Лондоне?», и модели надо знать, о чём
    речь. Только вопросы: о сделанном окно помнит действием, а «Лампа горит.» без действия научило бы модель обещать."""
    turn = f"code-{time.monotonic_ns()}"
    stand.engine.log.begin(turn, stand.session.snapshot.epoch, asked)
    stand.engine.log.said(turn, turn, said, delivered=True)


def remember_deed(stand, asked: str, tool: str, args: dict, said: str, refused: str = "") -> None:
    """Просьба, которую исполнил код, — в то же окно и тем же следом, что оставил бы тул модели: сделанное и ответ. До
    27.12 рисунки, которые код узнавал сам, модели были не видны, и «перерисуй» она понимала о том, что рисовали три
    просьбы назад. ``refused`` — почему не исполнил: иначе модель примет отказ за сделанное."""
    from rob_box_dialog.respond import ActionResult  # noqa: PLC0415

    turn, epoch = f"code-{time.monotonic_ns()}", stand.session.snapshot.epoch
    stand.engine.log.begin(turn, epoch, asked)
    status = ("rejected", refused) if refused else ("done", None)
    stand.engine.log.result(turn, ActionResult(f"{turn}/1", epoch, "", tool, "action.local", *status,
                                               {key: value for key, value in args.items() if value}))
    stand.engine.log.said(turn, turn, said, delivered=True)


def watch_questions(stand) -> None:
    """Замечать, что модель задала человеку вопрос: ``stand.rbx_asked`` после хода.

    Она говорит об этом полем ``ask`` команды («поставь будильник» — «на какое время?»), но до хода оно не доходит:
    мост ядра (``command_bridge.for_turn``) отдаёт вопрос простой речью. Поэтому смотрим в мост.
    TODO: место этому — ядро, ``pending_ask`` сессии; там сказано, что включают его отдельной карточкой."""
    import functools  # noqa: PLC0415

    stand.rbx_asked = False
    try:
        from rob_box_dialog_host import command_bridge  # noqa: PLC0415

        plain = command_bridge.for_turn
    except (ImportError, AttributeError) as exc:
        log(f"🎤 вопросы модели не видны ({type(exc).__name__}: {exc}) — ответа без имени не жду")
        return

    @functools.wraps(plain)
    def watched(result):
        stand.rbx_asked = bool(getattr(result, "ask", None)) and not getattr(result, "actions", ())
        return plain(result)

    command_bridge.for_turn = watched


def make_stand(args: argparse.Namespace) -> "station_stand.Stand":
    import station_setup as setup  # noqa: PLC0415

    prompts = station_prompts(setup)
    # Тулы хоста — в каталог ядра и под своего владельца: до сборки беседы, чтобы срез тулов не успел закэшироваться
    # без них.
    host_tools = [REPORT_TOOL] if register_report_tool() else []
    if os.environ.get("RBX_HFP", "1").strip().lower() not in ("0", "off", "false", "no"):
        if register_tool(PHONE_TOOL, PHONE_TOOL_DESCRIPTION, PHONE_TOOL_PARAMETERS):
            host_tools.append(PHONE_TOOL)
    singer, cries = station_song.open_singer(BASE, log), station_chimera.load_cries(BASE)
    artist = station_artist.artist_here(BASE, log)
    dances = station_moves.choreographer_here(BASE, log, station_pages)
    light = station_light.open_light(BASE, log, lambda: wifi_now()["ip"], artist, dances)
    frame = station_frame.Frame(BASE, log, lambda: wifi_now()["ip"], artist, light and light.director, dances)
    vacuum = station_vacuum.Vacuum(BASE, log, lambda: wifi_now()["ip"])
    car = station_car.Car(BASE, log)
    tv = station_tv.Tv(BASE, log, lambda: wifi_now()["ip"])
    player = station_player.open_player(BASE, log, aplay_cmd(station_player.RATE), station_pages)
    rows = [station_alarm.tool_row(), station_memory.tool_row(), station_routine.tool_row(), station_list.tool_row(),
            station_place.tool_row(), station_car.tool_row(), station_mail.tool_row(),
            *(station_song.tool_table(singer.songs, singer.library) if singer else ())]
    rows += [station_light.tool_row(light)] if light else []
    rows += [station_frame.tool_row()] if frame.known() else []
    rows += [station_mood.tool_row()] if frame.known() or light and light.known() else []
    rows += [station_vacuum.tool_row()] if vacuum.known() else []  # не подключён — и предлагать его модели незачем
    rows += [station_tv.tool_row()] if tv.known() else []
    rows += [station_player.tool_row()] if player else []
    for name, *tool in rows:
        if register_tool(name, *tool):
            host_tools.append(name)
    beside_speech(station_mood.MOOD_TOOL)
    if cries:
        host_tools.append(station_chimera.CRY_TOOL)
        heard_anyway(station_chimera.CRY_TOOL)
    for tool, words in ((REPORT_TOOL, REPORT_WORDS), (PHONE_TOOL, PHONE_WORDS),
                        (station_song.SAY_TOOL, station_song.SAY_WORDS),
                        (station_routine.ROUTINE_TOOL, station_routine.ROUTINE_WORDS),
                        (station_list.LIST_TOOL, station_list.LIST_WORDS),
                        (station_place.PLACE_TOOL, station_place.PLACE_WORDS),
                        (station_mood.MOOD_TOOL, station_mood.MOOD_WORDS),
                        (station_frame.FRAME_TOOL, station_frame.FRAME_WORDS),
                        (station_car.CAR_TOOL, station_car.CAR_WORDS),
                        (station_mail.LETTER_TOOL, station_mail.LETTER_WORDS),
                        (station_chimera.CRY_TOOL, station_chimera.CRY_WORDS)):
        only_when_named(tool, words)
    reword_tool(station_chimera.CRY_TOOL, station_chimera.CRY_TOOL_DESCRIPTION)
    reword_tool(*station_stand.voice_tool())
    reword_tool("memory_save", station_memory.SAVE_TOOL_DESCRIPTION)
    adopted = adopt_host_tools(host_tools, hidden=(*station_memory.HIDDEN_TOOLS, *station_stand.NO_SUCH_TOOLS))
    owners = tuple(setup.PROFILE_OWNERS) + ((HOST_OWNER,) if adopted else ())
    if (BASE / "prompts" / "master_prompt_compact.txt").exists():
        log("⚠ prompts/master_prompt_compact.txt ядром не читается — перенеси персону в persona.txt (страница)")
    log(f"промпт: персона {'своя' if prompts.is_own() else 'заводская колонки'}"
        f"{', дополнение ' + str(len(prompts.extra().strip())) + ' знаков' if prompts.extra().strip() else ''}")
    t0 = steady()
    drop_face()
    # что из тулов хоста модель реально увидит: по этому факты устройства и говорят «вызови тул» или «скажи слова»
    offered = offered_tools(owners)
    own = sorted({REPORT_TOOL, PHONE_TOOL, station_alarm.ALARM_TOOL, station_light.LAMP_TOOL, station_mood.MOOD_TOOL,
                  station_memory.FORGET_TOOL, station_player.PLAY_TOOL, station_chimera.CRY_TOOL, station_tv.TV_TOOL,
                  station_vacuum.VACUUM_TOOL, station_routine.ROUTINE_TOOL, station_frame.FRAME_TOOL,
                  station_list.LIST_TOOL, station_place.PLACE_TOOL, station_car.CAR_TOOL, station_mail.LETTER_TOOL,
                  *station_song.TOOLS} & offered)
    log(f"🧰 тулы хоста у модели: {', '.join(own) if own else 'нет — жалобу и звонок делает код по словам'}")
    providers, lines = llm_chain(), station_net.steady_brains()
    memory = Path(args.db or f"{args.workdir}/memory.db").expanduser().resolve()
    returned = station_stand.keep_facts(memory)
    if returned:
        log(f"🧠 память дома: снова помню записанное раньше — {returned}")
    try:
        stand = station_stand.Stand(providers, prompts.persona(), owners, WAKE_WORDS, memory, WINDOW_TOKENS,
                                    prompts.system_patch(device_facts(offered)))
    except ValueError as exc:  # персона не из двух блоков
        raise SystemExit(str(exc)) from exc
    except RuntimeError as exc:
        raise SystemExit(f"{exc}\nПроверь ключи в {KEYS}.") from exc
    stand.rbx_lines = lines
    watch_questions(stand)
    install_station_tools(stand)
    stand.rbx_memory = station_memory.Memory(stand.memory, log)
    station_memory.install_tool(stand, stand.rbx_memory)
    import station_report  # noqa: PLC0415  (жалоба в GitHub: «пожалуйся» → issue с логом)

    stand.rbx_reporter = station_report.Reporter(BASE, lambda: os.environ.get("GH_ISSUE_TOKEN", ""), log,
                                                 format_with=station_report.deepseek_formatter(log))
    install_report_tool(stand, stand.rbx_reporter)
    if PHONE_TOOL in host_tools:
        install_phone_tool(stand, None, None)  # у показанного модели тула всегда есть обработчик; телефон даёт serve
    stand.rbx_singer = singer
    if singer:
        station_song.install_tools(stand, singer, log)
    station_chimera.install_tool(stand, cries, log)
    station_chimera.install_tales(stand, cries, log)
    stand.rbx_frame = frame
    if station_frame.FRAME_TOOL in host_tools:
        station_frame.install_tool(stand, frame)
    stand.rbx_light = light
    if light:
        station_light.install_tool(stand, light)
    station_mood.install_tool(stand, light, frame)
    stand.rbx_mail = station_mail.Mail(BASE, log)
    stand.rbx_mail.by_hand = stand.rbx_reporter.by_hand
    stand.rbx_reporter.letter = lambda text, link: stand.rbx_mail.write("Бригада", text, link=link)
    station_mail.install_tool(stand, stand.rbx_mail, lambda: getattr(getattr(stand, "rbx_live", None), "writer", ""))
    station_mail.post_old_wishes(stand.rbx_memory, stand.rbx_mail)
    name = "игорёк" if "игорёк" in WAKE_WORDS else WAKE_WORDS[0]
    stand.rbx_chat = station_telegram.Chat(BASE, log, stand.rbx_mail, name=name.capitalize())
    stand.rbx_duck = station_duck.Duck(BASE, log)
    stand.rbx_vacuum = vacuum
    station_vacuum.install_tool(stand, vacuum)
    stand.rbx_car = car
    station_car.install_tool(stand, car)
    stand.rbx_tv = tv
    station_tv.install_tool(stand, tv)
    stand.rbx_player = player
    stand.doing = lambda: doing_now(player, light, car)
    if player:
        station_player.install_tool(stand, player, lambda: (recently_heard() or [""])[-1])
        player.screen = tv.here
        if singer:
            singer.plays = True
    stand.rbx_jokes, stand.rbx_tales = station_jokes.Jokes(BASE, log), station_tales.Tales(BASE, log)
    stand.rbx_games = station_games.Games(log, riddles=station_book.Book(BASE, "riddles", log),
                                          cities=BASE / "assets" / "cities.txt",
                                          contact=BASE / "assets" / "contact.txt",
                                          guess=station_contact.guesser(),
                                          danetki=station_book.Book(BASE, "danetki", log),
                                          judge=station_danetki.judge(),
                                          flags=BASE / "assets" / "lamp" / "flags.txt",
                                          pictures=BASE / "assets" / "pictures.txt",
                                          facts=station_book.Book(BASE, "facts", log),
                                          calls=BASE / "assets" / "cries.txt", cries=cries,
                                          lamp=lambda: bool(light and light.known()),
                                          story=station_story.teller(stand.roles),
                                          melodies=station_melody_game.maker(BASE, log),
                                          zoo=station_zoo.Zoo(BASE, log))
    stand.rbx_diary = station_diary.Diary(BASE, log)
    stand.rbx_games.played = lambda name: stand.rbx_diary.note("game", name)
    if light:
        light.shown = lambda name: stand.rbx_diary.note("lamp", name)
        light.chatty = lambda: any(one["open"] for one in stand.rbx_chat.people)
    if player:
        player.began = lambda what: stand.rbx_diary.note("played", what)
    stand.rbx_lists = station_list.Lists(BASE, log)
    station_list.install_tool(stand, stand.rbx_lists)
    stand.rbx_routines = station_routine.Routines(BASE, log)
    station_routine.install_tool(stand, stand.rbx_routines, lambda words: without_wake(words) or words)
    devices = [device for device in (light, vacuum, tv, player, stand.rbx_routines) if device]
    stand.rbx_alarms = station_alarm.Alarms(
        BASE, log, lamp=light.known if light else lambda: False, singer=singer,
        can=lambda deed, whole: any(device.can(deed, whole) for device in devices))
    if light:  # песочные часы: лампа знает о таймере, а таймер — как себя показать
        light.fields.timer, stand.rbx_alarms.show = stand.rbx_alarms.timer, light.show_timer
    station_alarm.install_tool(stand, stand.rbx_alarms)
    stand.rbx_place = station_place.Place(
        BASE, log, look=on_the_map, accept=lambda place, zone: settle_in(place, zone, light),
        guess=lambda zone: setup.home_place({"RBX_TZ": zone}),
        bells=lambda: any(alarm.at for alarm in stand.rbx_alarms.items))
    stand.where = stand.rbx_place.position
    station_place.install_tool(stand, stand.rbx_place,
                               lambda: getattr(getattr(stand, "rbx_live", None), "writer", ""))
    log(f"ядро готово за {steady() - t0:.1f} с (вейк: {', '.join(WAKE_WORDS)})")
    return stand


async def take_turn(stand, text: str, ended: float = 0.0, seconds: float = 0.0, **writer) -> "station_stand.Turn":
    """Ход ядра над фразой, которая кончилась в ``ended`` и звучала ``seconds``; без них — только что пришла текстом.
    ``writer`` — кто написал её в чат (``who``) и ответить ли ему вслух (``aloud``)."""
    ended = ended or steady()
    calls = getattr(getattr(stand, "tools", None), "calls", ())
    text = station_chimera.another(station_routine.bare(text), calls)
    if early := getattr(getattr(stand, "rbx_live", None), "early", None):
        early.begin()
    return await stand.hear(text, ended - seconds, ended, **writer)


async def turn_failed(stand, live: "LiveOut", text: str) -> None:
    """Модель не ответила: сказать, почему, и закрыть просьбу в памяти разговора. 30.12 она осталась там без ответа, и
    через четверть часа на вопрос о термодинамике модель включила радио, о котором просили раньше. Дело в связи — на
    ``text`` ответит, когда та вернётся; пусто — писали на странице, там видно и так."""
    key = await asyncio.to_thread(net_trouble) or "llm_fail"
    past = stand.engine.log
    turn = next(reversed(past._turns), "")  # noqa: SLF001  (номер хода знает только ядро)
    past.said(turn, f"{turn}-failed", live.offline.text(key), delivered=True)
    await unanswered(live, key, station_pending.Wish(text=text))


async def unanswered(live: "LiveOut", key: str, wish: "station_pending.Wish") -> None:
    """Просьба осталась без ответа: сказать, почему. Дело в связи — запомнить её: вернётся — ответит сама. Запнулась
    модель — попробовать ещё раз тут же, и только потом сдаться."""
    if wish.pcm or wish.text:
        if key in station_pending.NET:
            live.pending.keep(wish)
            key = "will_answer" if live.ready("will_answer") else key
        elif key == "llm_fail" and not live.pending.asked(wish.text):
            live.pending.keep(wish._replace(lost=False))
            live.say_offline("thinking")
            return
        else:
            live.pending.drop()
    await live.trouble(key)


#: Так ядро закрывает ход, на который модель не ответила (``phrases/ru.yaml``: understand.timeout, .ceiling,
#: .provider_failed). Повторять просьбу должен не человек.
GAVE_UP = re.compile(r"(?:Что-то я долго думаю|\S+ (?:так и )?не ответил) — (?:я перестал ждать\. )?[Пп]овтори, пожалуйста\.")


async def gave_up(live: "LiveOut", text: str) -> bool:
    """Модель не ответила, и ядро закрыло ход словами «deepseek не ответил — повтори» (:data:`GAVE_UP`): их никто не
    услышал. ``text`` — просьба, пусто — писали на странице."""
    if not live.gave_up:
        return False
    live.gave_up = False
    await unanswered(live, await asyncio.to_thread(net_trouble) or "llm_fail", station_pending.Wish(text=text))
    return True


async def answer_pending(live: "LiveOut", voice: "Voice", guard: "station_netwatch.Guard",
                         letters: "station_page.Letters", quiet: Callable[[], bool], pause=asyncio.sleep) -> None:
    """Связь вернулась — ответить на просьбу, которая её не застала (:mod:`station_pending`). ``quiet`` — никто не
    говорит, и колонка молчит: может, просят о том же сами."""
    while True:
        await pause(station_pending.LOOK_S)
        wish = live.pending.wish
        if not wish or guard.lost or not quiet():
            continue
        if wish.line:  # ответ уже есть, не хватило голоса
            live.say_offline("answers_now")
            live.speak_as(wish.line, wish.voice)
            await pause(station_pending.AGAIN_S)
            continue
        text = wish.text
        if not text:
            heard = await asyncio.to_thread(voice.hear, wish.pcm, True)
            if live.pending.wish is not wish:  # тем временем попросили о другом
                continue
            if heard.error:
                await pause(station_pending.AGAIN_S)
                continue
            text = station_name.called(heard.text, WAKE_WORDS, wish.name, log, wish.awaited) if heard.text else ""
            named = station_name.in_text(text, WAKE_WORDS) != "none"
            if not text or station_name.alone(text, WAKE_WORDS) or not (named or wish.awaited):
                log(f"🕓 просьбы в той фразе не было: {quoted(text)}")
                live.pending.drop()
                continue
            text = text if named else f"{WAKE_WORDS[0]}, {text}"
            live.pending.heard(text)
            if not quiet():
                continue
        if wish.lost:
            live.say_offline("answers_now")
        with contextlib.suppress(asyncio.TimeoutError):
            await letters.ask(text, True, again=True)
        await pause(station_pending.AGAIN_S)  # снова не вышло — не тут же


async def say_again(stand, voice: Voice, before: list) -> None:
    """«Который час… Игорёк!»: просьба прозвучала до имени и осталась дома. Имя услышано — распознать её и отдать ядру
    как сказанную раньше: дальше решает оно."""
    for said, heard in zip(before, await asyncio.gather(
            *(asyncio.to_thread(voice.hear, said.pcm, True) for said in before))):
        if heard.text:
            log(f"🎤 {said.seconds:.1f} с до имени → STT {heard.provider}: «{heard.text}»")
            await take_turn(stand, heard.text, said.ended, said.seconds)


async def name_alone(stand, mic: Mic, vad: Vad, ring: "Ring", now: float, aside: float) -> bool:
    """Сказали одно имя. Просьба или уже прозвучала — «который час… Игорёк!», или сейчас прозвучит — «Игорёк… который
    час?». Ответ — прозвучала ли.

    Первую ядро возьмёт само: ход пойдёт над тем, что сказали без имени. Этим оно отбирало вторую (26.12): «Игорёк…
    включи подкаст» — модель отвечала на обрывок чужого разговора, а просьба, сказанная, пока она думала, пропала.
    Поэтому сначала слушаем, не скажут ли дальше. ``aside`` — когда рядом говорили не колонке: было давно — не о ней
    и речь."""
    before = now - aside <= BEFORE_NAME_S
    if before:
        ring.set("listen")
        until = time.monotonic() + NAME_PAUSE_S
        while before and time.monotonic() < until:
            await asyncio.sleep(0.1)
            before = not vad.talking(mic.waiting())
    stand.backlog.note_addressed(now - BEFORE_NAME_S if before else now)
    return before


async def overheard(voice: Voice, pcm: bytes, own: dict, name: float, lost: bool) -> str:
    """Что сказали спящей, словами. Сперва слушает своё ухо: «проснись» оно знает, а облаку ни к чему слышать, о чём
    говорят рядом со спящей. Слов не разобрать — одно имя."""
    wishes = await asyncio.to_thread(station_own_words.asked, BASE, pcm, own, log)
    alone = wishes == station_phrases.ALONE
    told = f"{WAKE_WORDS[0]}, {wishes[0]}" if wishes and not alone else WAKE_WORDS[0]
    if lost or alone or wishes and station_nap.roused(wishes[0]) is not None:
        return told
    heard = await asyncio.to_thread(voice.hear, pcm, True)
    log(f"😴 сквозь сон: {quoted(heard.text or heard.error)}")
    return told if heard.error else heard.text and station_name.called(heard.text, WAKE_WORDS, name, log)


async def one_turn(voice: Voice, args: argparse.Namespace) -> None:
    """Один ход по тексту без микрофона, выходы живые (earcon, реплики по ходу) — проверка без голоса человека."""
    stand = make_stand(args)
    live = LiveOut(stand, voice, None)
    try:
        t1 = steady()
        live.begin(t1)
        remember_heard(args.turn)
        result = await take_turn(stand, args.turn)
        log(f"ход {steady() - t1:.2f} с, адресовано={result.addressed} ({result.reason}): {said_in_log(stand, result.said)}")
        await live.drain()
    finally:
        live.close()
        stand.close()


def without_wake(text: str) -> "str | None":
    """Фраза без имени колонки, если имя в ней есть (в начале, в конце или в середине); нет имени — ``None``.

    09.11: «Набери Кир, Игорёк» (имя в конце) ушло модели, и та ответила «Звоню Киру», ничего не набрав.
    """
    words = text.split()
    keep = [w for w in words if w.lower().strip(",.!?;:«»") not in WAKE_WORDS]
    if len(keep) == len(words):
        return None
    return " ".join(keep).strip(" ,.!?;:")


#: Сказано до имени — и просьба после него значит другое: «не надо, Игорёк, включать», «хватит, Игорёк, петь».
DENIED = frozenset("не нет хватит перестань прекрати довольно зачем почему если когда пока".split())


def called_late(text: str) -> str:
    """«Студия, ты что… Игорёк, выключи радио» (1.01, дома): до имени говорили не ей. Просьба — то, что после него, с именем
    впереди. Имя первым или последним — пусто."""
    words = text.split()
    last = max((place for place, word in enumerate(words) if word.lower().strip(",.!?;:«»") in WAKE_WORDS), default=0)
    before, after = without_wake(" ".join(words[:last + 1])), " ".join(words[last + 1:])
    return f"{WAKE_WORDS[0]}, {after}" if before and after and DENIED.isdisjoint(words_of(before)) else ""


#: «Какая у тебя громкость», «насколько громко ты говоришь»: слова вопроса и всё, что может стоять рядом. Любое другое
#: слово — вопрос уже не о громкости колонки («какая громкость вредна для слуха»), на него отвечает модель.
VOLUME_ASK = frozenset("какая какой какова каков сколько насколько скажи назови".split())
VOLUME_REST = frozenset("а ну и мне у тебя твоя твой ты сейчас стоит на громко громкость громкости уровень звука голоса "
                        "говоришь работаешь в процентах процентов колонки".split())


def volume_question(text: str) -> bool:
    """Спрашивают громкость самой колонки — число знает код (ADR-0148).

    23.12 модель на этот вопрос три раза из трёх ответила «сообщить не могу», а с подсказкой о туле в фактах
    (``STATE_FACT``) называла число в одном ответе из трёх."""
    words = set(re.findall(r"\w+", text.lower().replace("ё", "е")))
    about_volume = bool(words & {"громко", "громкость", "громкости"})
    return about_volume and bool(words & VOLUME_ASK) and words <= VOLUME_ASK | VOLUME_REST


async def sing_now(live: "LiveOut", order: tuple, asked: str) -> None:
    """Песня по прямой просьбе ``asked``. Пока колонка говорит, что сейчас споёт, программа уже считает."""
    live.earcon()
    try:
        title, render = await asyncio.to_thread(live.singer.sing, *order)
    except (OSError, ValueError) as exc:
        log(f"🎵 не возьмусь: {exc}")
        live.say_offline("sing_fail")
    else:
        live.hold(title, render)
        live.say_offline("sing")
        live.did(asked, station_song.SING_TOOL, {"piece": title}, f"Пою {title}.")
    await live.drain()


#: Флаг показать не на чем.
NO_FLAGS = ("Флаги я показываю на лампе, а она сейчас не отвечает.", "Во флаги играем с лампой, а её в сети не видно.")


async def play_move(live: "LiveOut", asked: str, move: "station_games.Reply") -> bool:
    """Ход игры: слова — сразу, а кубик, монетка или салют — на лампу, если она есть. Флаг и картинка — только на ней:
    не отвечает лампа — нет и игры. Ход без слов — люди играют между собой: ни щелчка, ни ответа, слушаем дальше."""
    if move.scene:
        return await tell_scene(live, asked, move.scene)
    if move.later:
        if live._ring:  # noqa: SLF001
            live._ring.set("think")  # noqa: SLF001
        move = await asyncio.to_thread(move.later)
    if not move.say:
        live.silent = True
        return True
    if move.plays:
        return await play_piece(live, asked, move)
    if move.hot:
        live.closely()
    live.earcon()
    light, only = getattr(live, "light", None), move.show.startswith(("flag ", "picture "))
    if only and not (light and await asyncio.to_thread(light.near)):
        live.games.drop()
        live.answer(asked, random.choice(NO_FLAGS if move.show.startswith("flag ") else station_picture_game.NO_LAMP))
        await live.drain()
        return True
    short = move.brief and getattr(live, "only_ready", False) and not live.sayable(move.say)
    live.answer(asked, move.brief if short else move.say)
    show_move(live, move.show, only)
    await live.drain()
    return True


def show_move(live: "LiveOut", show: str, wake: bool = False) -> None:
    """Картинка к ходу — на лампу, если она есть. ``wake`` — и ночью на погашенную: без картинки играть не во что."""
    light = getattr(live, "light", None)
    if show and light and light.known():
        threading.Thread(target=light.glimpse, args=(show, wake or station_mood.awake()), daemon=True).start()


#: Песни не качаются: играть не во что.
NO_PIECE = ("Песни сейчас не качаются: связь слабая. Сыграем позже.",
            "Не могу скачать песню, связь подводит. Давай в другую игру!")


async def play_piece(live: "LiveOut", asked: str, move: "station_games.Reply") -> bool:
    """«Угадай мелодию» и «угадай, кто кричит»: слова, кусок песни или крик и вопрос — в одной очереди, и имя колонки
    обрывает всё сразу."""
    live.earcon()
    job = asyncio.ensure_future(asyncio.to_thread(move.plays))
    live.answer(asked, move.say)
    show_move(live, move.show)
    hushes = live.hushes
    try:
        piece = await job
    except station_media.Offline as exc:
        log(f"🎵 угадай мелодию: {exc}")
        live.games.drop()
        live.speak(random.choice(NO_PIECE))
    else:
        if live.hushes == hushes:  # пока качалась, не велели ли замолчать
            live.sound(piece, "мелодия")
            live.speak(move.then)
    await live.drain()
    return True


#: Ищется дольше — сказать, что ищем: тишина похожа на «не расслышал».
SEARCH_S = 1.5
#: Продолжения сказки нет: модель не ответила. Сказка ждёт на том же месте.
NO_SCENE = ("Дальше пока не придумалось. Скажи ещё раз, что выбираешь.", "Связь подвела, сказка запнулась. Повтори, что "
            "выбираешь, — и пойдём дальше.")


async def tell_scene(live: "LiveOut", asked: str, scene) -> bool:
    """Сцена сказки с выбором: герои говорят своими голосами, звери подают свои, на лампе — картинка к ней. Ещё не дописана —
    кольцо «думаю»."""
    live.earcon()
    if live._ring:  # noqa: SLF001
        live._ring.set("think")  # noqa: SLF001
    job = asyncio.ensure_future(asyncio.to_thread(scene))
    if not (await asyncio.wait({job}, timeout=SEARCH_S))[0]:
        live.say_offline("thinking")
    try:
        told = await job
    except station_story.Lost as exc:
        log(f"📖 продолжения нет: {exc}")
        live.speak(random.choice(NO_SCENE))
        await live.drain()
        return True
    stand, lines = live._stand, [line for line, _voice in told.told]  # noqa: SLF001
    log(f"📖 сцена {told.number}, на лампе: {quoted(told.picture)}")
    remember_answer(stand, asked, " ".join(lines))
    stand.told_at = time.monotonic()
    cries = stand.ports.beasts(SimpleNamespace(kind="tale", segments=lines))
    for number, (line, voice) in enumerate(told.told):
        live.speak_as(line, voice) if voice else live.speak(line)
        if number in cries:
            stand.ports.cry(cries[number])
    light = getattr(live, "light", None)
    if told.picture and light and light.known() and live.at_home():
        threading.Thread(target=light.moment, args=(told.picture, station_mood.awake()), daemon=True).start()
    await live.drain()
    return True


async def ask_lamp(live: "LiveOut", asked: str, wish: "station_lamp_ask.Order") -> bool:
    """Просьба к лампе ``wish``, которую код понял в словах ``asked``."""
    said = await reply_of(live, live.light.do, wish)
    live.did(asked, station_light.LAMP_TOOL, {"do": wish.do, "what": wish.what}, said)
    return True


async def reply_of(live: "LiveOut", work, *args, busy: str = "") -> str:
    """Дело, которое ждёт сети: кольцо «думаю», ``work`` в своём потоке, его ответ — в динамик. ``busy`` — офлайн-фраза,
    если дело затянулось."""
    live.earcon()
    if live._ring:  # noqa: SLF001
        live._ring.set("think")  # noqa: SLF001
    job = asyncio.ensure_future(asyncio.to_thread(work, *args))
    if busy and not (await asyncio.wait({job}, timeout=SEARCH_S))[0]:
        live.say_offline(busy)
    said = await job
    for line in said.splitlines():  # варианты — по одному: первый звучит, пока озвучиваются остальные
        live.speak(line)
    await live.drain()
    return said


#: Столько после своего рассказа «продолжи эту сказку» — о нём.
OWN_TALE_S = 900.0
_OWN_TALE = re.compile(r"\b(?:сказ[ко]|истори|рассказ|страшил|байк)")


def tells_of_own_tale(live: "LiveOut", rest: str, player) -> bool:
    """«Продолжи эту сказку» — ту, что колонка только что рассказала сама: передача замолчала раньше."""
    told = getattr(getattr(live, "_stand", None), "told_at", float("-inf"))
    return bool(_OWN_TALE.search(rest.lower())) and not player.playing and (
        told > player.left_at and time.monotonic() - told < OWN_TALE_S)


async def tale_from_stock(live: "LiveOut", rest: str) -> bool:
    """«Расскажи сказку», а сети нет или она еле дышит: из озвученных впрок — по ролям, и звери в ней подают голос. На хорошей
    связи новую придумает модель."""
    tales = getattr(live, "tales", None)
    told = tales.asked(rest, live.offline.voiced) if tales and (live.only_ready or station_net.PACE.slow) else []
    if not told:
        return False
    live.earcon()
    stand, words = live._stand, [line.text for line in told]  # noqa: SLF001
    cries = stand.ports.beasts(SimpleNamespace(kind="tale", segments=words))
    remember_answer(stand, rest, " ".join(words))
    stand.told_at = time.monotonic()
    if live.diary:
        live.diary.note("tale", station_tales.title(told))
    log(f"📖 сказка из запаса: {station_tales.title(told)}, абзацев {len(told)}")
    for number, line in enumerate(told):
        live.speak(line.text, who=line.who)
        if number in cries:
            stand.ports.cry(cries[number])
    await live.drain()
    live.learn_tales()  # на место рассказанной — следующая
    return True


async def listening_order(live: "LiveOut", rest: str, lamp_too: bool, bt):
    """Просьба о подкасте, радио или книге. Пульт без слова «подкаст» — ``None``, если просьба подходит и лампе, а
    передача стоит на паузе; «включи музыку» — тоже, если подключён телефон: это его пульт."""
    from station_bt import MUSIC  # noqa: PLC0415

    player = getattr(live, "player", None)
    order = player.asked(rest) if player else None
    if order and lamp_too and not player.playing and order.do != "start":
        return None
    if order and order.do == "resume" and (not player.can_resume(order) or tells_of_own_tale(live, rest, player)):
        return None  # что было дальше в сказке, которую рассказала она сама, знает модель
    if order and order.do == "start" and MUSIC.search(rest.lower()):
        try:
            return None if await bt.player() else order
        except Exception as exc:  # noqa: BLE001 — BlueZ не ответил: телефона нет
            log(f"🎵 Bluetooth: {type(exc).__name__}: {exc}")
    return order


def goes_on(live: "LiveOut", rest: str, lamp_too: bool) -> bool:
    """Просят досказать то, на чём колонку прервали. Передача играет или замолчала позже — «продолжай» о ней."""
    unsaid, player = getattr(live, "unsaid", None), getattr(live, "player", None)
    if not unsaid or not unsaid.fresh() or player and (player.playing or player.left_at > unsaid.at):
        return False
    return station_unsaid.told_to_go_on(rest, clear=not lamp_too)


async def follow(deeds: tuple, live: "LiveOut", updater, reporter, bt, mic: Mic, hfp) -> None:
    """Сценарий: дела по порядку, не дожидаясь, пока прозвучит ответ на прошлое. Каждое — как просьба вслух, только
    пылесос не переспрашивает: договорились заранее."""
    live.routines.running = True
    try:
        for deed in deeds:
            sweep = live.vacuum.asked(deed) if live.vacuum else None
            if sweep:
                live.speak(await asyncio.to_thread(live.vacuum.now, sweep))
            else:
                await typed_phrase(station_page.addressed(deed, WAKE_WORDS), live, updater, reporter, bt, mic, hfp,
                                   live._stand)  # noqa: SLF001
    finally:
        live.routines.running = False


def rouse() -> bool:
    """Разбудить. Спала ли."""
    asleep = station_nap.on()
    if asleep:
        save_setting(station_nap.SETTING, "")
    return asleep


async def fall_asleep(live: "LiveOut", asked: str, order: "station_nap.Order", bt, before=None) -> None:
    """Заснуть: что звучит и что обещано — прекратить. Час назвали — сказать, каким его поняли. ``before`` — что просили
    сделать сперва: «расскажи сказку и усни», «включи шум дождя и усни». После этого — ни слова: под это и засыпают."""
    live.stop()
    live.earcon()
    live.pending.drop()
    if getattr(live, "player", None):
        live.player.pause()
    with contextlib.suppress(Exception):  # телефона с музыкой может и не быть
        await bt.give_way(True)
    if before:
        await before()
        await live.drain()  # сказка досказана
    save_setting(station_nap.SETTING, station_nap.lie_down(order.until))
    log(f"😴 сплю до {station_nap.clock()}")
    if order.told and not before:
        live.answer(asked, f"Хорошо, сплю. Проснусь {order.told}. Раньше — позови и скажи «проснись».")
    elif not before:
        live.say_offline("nap")
    await live.drain()


#: Одно слово вместо просьбы — «Игорёк, музыку!» — и просьба, которую код уже понимает. «Анекдот», «сказку», «загадку» он и
#: так узнаёт.
ONE_WORD = {word: ask for words, ask in (
    ("музыку музыка", "включи музыку"), ("подкаст подкасты", "включи подкаст"), ("книгу аудиокнигу", "включи книгу"),
    ("песню песенку песня", "спой песню"), ("игру игры игра", "давай поиграем"), ("города", "давай играть в города")
) for word in words.split()}


async def code_command(text: str, live: "LiveOut", updater, reporter, bt, mic: Mic, hfp=None) -> bool:
    """Команды, которые решает код (ADR-0148), — после вейка: сценарий, будильник, лампа, время, громкость,
    обновление, песня, жалоба, звонок, Bluetooth. Выполнил — ``True``."""
    import station_report  # noqa: PLC0415
    import station_update  # noqa: PLC0415

    rest = without_wake(text)
    if rest is None:
        return False
    more = station_nap.roused(rest)  # «проснись и включи радио» — радио; просто «проснись» — только проснуться
    if more is not None and rouse():
        log("😴 разбудили")
        if not more:
            live.earcon()
            live.say_offline("nap_over")
            await live.drain()
            return True
    rest = more or rest
    light = getattr(live, "light", None)
    if light and station_lamp_ask.pictured(rest):  # картинка из чата: дальше — что на ней, и других просьб здесь нет
        return await ask_lamp(live, rest, light.asked(rest))
    if station_whisper.asked(rest) in ("on", "off"):
        live.earcon()
        live.whisper(station_whisper.asked(rest) == "on")
        await live.drain()
        return True
    routines, alarms = getattr(live, "routines", None), getattr(live, "alarms", None)
    call = None if getattr(alarms, "ringing", ()) else getattr(live, "call", None)
    guest, diary = call.asked(rest) if call else None, getattr(live, "diary", None)
    if guest:  # «позвони Деду Морозу», «передай Деду Морозу, что…», «Дед Мороз настоящий?»
        live.earcon()
        if diary and not isinstance(guest, str):
            diary.note("guest", guest.who)
        await station_guest.greet(live, rest, guest)
        return True
    if call and call.takes(rest, live.called) and not live.wordless():  # он на проводе — слова ему
        await station_guest.answer(live, rest)
        return True
    games = getattr(live, "games", None)
    move = None if not games or getattr(alarms, "ringing", ()) else games.answered(rest, getattr(live, "called", True))
    if not (move or getattr(alarms, "ringing", ()) or getattr(live, "only_ready", False)) and games:
        move = games.tale(rest)  # «сказку про пиратов с выбором» — не сказка с полки плеера
    if move:  # «пятьдесят», «меньше», «камень» — ход в игре: ни лампе, ни громкости они сейчас не о том
        return await play_move(live, rest, move)
    choice = getattr(getattr(live, "player", None), "choice", None)
    pick = choice.asked(rest) if choice and not getattr(alarms, "ringing", ()) else None
    if pick:  # «найди подкаст про Китай», «что послушать?», а на «какой включить?» — «второй», «ещё», «любой»
        said = await reply_of(live, choice.do, pick, busy="searching")
        live.did(rest, station_player.PLAY_TOOL, {"do": "suggest", "kind": pick.kind, "what": pick.what}, said)
        return True
    routine = routines.asked(rest) if routines else None
    if routine:  # «спокойной ночи» — и всё, что на эти слова назначено; а «забудь сценарий…» — забыть
        if alarms:
            alarms.heard()
        live.earcon()
        if routine.do == "run":
            await follow(routines.meant(routine.words).deeds, live, updater, reporter, bt, mic, hfp)
        else:
            live.answer(rest, routines.do(routine))
        await live.drain()
        return True
    first, sleep = ("", None) if getattr(alarms, "ringing", ()) else station_nap.parted(rest, datetime.now())
    if sleep:
        deed = functools.partial(follow, (first,), live, updater, reporter, bt, mic, hfp) if first else None
        await fall_asleep(live, rest, sleep, bt, deed)
        return True
    mail = getattr(live, "mail", None)
    writer = getattr(live, "writer", "")
    letter = mail.asked(rest, writer, getattr(live, "called", True)) if mail else None
    lists = getattr(live, "lists", None)
    if letter:  # «передай Кульману, что лампа погасла»: и лампа, и пылесос в нём — чужие слова
        live.earcon()
        letter = letter._replace(text=lists.written(letter.text)) if lists else letter  # «отправь маме список покупок»
        live.answer(rest, mail.do(letter, writer, getattr(live, "phrase", b"")))
        await live.drain()
        return True
    will = getattr(live, "will", None)
    midnight = will.asked(rest, os.environ.get(station_midnight.SETTING, "")) if will else ""
    if midnight:  # «на Новый год поздравь нас громко»: раньше будильника — «в полночь» у него сегодня
        live.earcon()
        save_setting(station_midnight.SETTING, midnight)
        live.answer(rest, station_midnight.agreed(midnight, bool(light and light.known())))
        await live.drain()
        return True
    party = getattr(live, "party", None)
    if party and getattr(live, "only_ready", False) and station_midnight.cheered(rest) and party.at_once():
        return True  # «с Новым годом!», а облака нет: гости уже досчитали
    place = None if getattr(alarms, "ringing", ()) else getattr(live, "place", None)
    asks = "?" * text.rstrip().endswith("?")  # «мы уже в Казани?» — вопрос, а не новость
    where = place.asked(rest + asks, getattr(live, "called", True), writer) if place else None
    if where:  # «мы приехали в Казань, какая тут погода?»: город и часы — здешние, а потом — остальное
        said = await reply_of(live, place.do, where, busy="searching")
        live.did(rest, station_place.PLACE_TOOL, {"do": where.do, "town": where.where}, said)
        if where.rest and not place.puzzled:
            await follow((where.rest,), live, updater, reporter, bt, mic, hfp)
        return True
    frame, for_frame = getattr(live, "frame", None), station_frame.addressed(rest)
    wall = frame.asked(rest) if frame else None
    if wall:  # «напиши на рамке „разбуди меня в 7“» — это надпись, а не будильник; «надень корону» — тоже ей
        if alarms:
            alarms.heard()
        if light:
            light.asked("")  # просьба к другому экрану: «ярче» после неё — уже не лампе
        live.earcon()
        if live._ring:  # noqa: SLF001
            live._ring.set("think")  # noqa: SLF001
        result = await asyncio.to_thread(frame.do, wall)
        live.speak(result.say)
        live.did(rest, station_frame.FRAME_TOOL, {"do": wall.do, "what": wall.what}, result.say,
                 "" if result.status == "done" else result.status)
        await live.drain()
        return True
    bell = alarms.asked(rest) if alarms else None
    # Назвали рамку, а просьба непонятна («нарисуй на рамке»), — решит модель, а не лампа.
    wish = light.asked("" if for_frame else rest) if light else None
    vacuum, player = getattr(live, "vacuum", None), getattr(live, "player", None)
    sweep = vacuum.asked(rest, aside=bool(player and player.playing)) if vacuum else None  # пылесос — тоже всё
    tv = getattr(live, "tv", None)
    telly = tv.asked(rest, aside=bool(player and player.playing)) if tv else None  # и телевизор
    memory = getattr(live, "memory", None)
    records = memory.asked(rest) if memory else ""  # и память: «да» — её, пока о ней и спросили
    if (sweep or records) and bell and bell.do == "undo":
        bell = None  # «не надо» — ответ на вопрос пылесоса, а не о таймере, который поставили до него
    if bell:  # «разбуди меня в семь», «сколько осталось», а пока звонит — «стоп» и «ещё пять минут»
        live.earcon()
        said = alarms.do(bell)
        if said:
            live.speak(said)
        await live.drain()
        return True
    if alarms:
        alarms.heard()  # заговорили о другом — звонок услышан
    if records:  # «сотри всё, что ты обо мне знаешь», а на «стереть?» — «да, сотри всё»
        live.earcon()
        if records == "wipe":
            live.forget_talk()
        live.answer(rest, memory.do(records))
        await live.drain()
        return True
    entry = lists.asked(rest) if lists and not sweep and not telly else None
    if entry:  # «добавь в список молоко», «и ещё яйца», «что в списке?» — раньше лампы: «добавь снега» — это ей
        live.earcon()
        said = lists.do(entry, column=getattr(live, "wordless", bool)())
        live.speak(said)  # сделанное модель должна видеть делом: по одним словам решит, что ничего не записано
        live.did(rest, station_list.LIST_TOOL, {"do": entry.do, "name": entry.name, "items": ", ".join(entry.items)},
                 said)
        await live.drain()
        return True
    if sweep:  # «пропылесось», «пылесос, на базу», а на «запустить?» — «да»
        said = await reply_of(live, vacuum.do, sweep)
        live.did(rest, station_vacuum.VACUUM_TOOL, station_vacuum.deed(sweep), said,
                 "" if vacuum.known() else "not_joined")
        return True
    if telly:  # «включи на телевизоре мультики», «телевизор, пауза», а следом просто «громче»
        if telly.do in station_tv.LOUD and player and player.playing:  # вдвоём они друг друга перекричат
            await asyncio.to_thread(player.do, station_media_ask.Order("pause"))
        said = await reply_of(live, tv.do, telly, busy="tv_wakes")
        live.did(rest, station_tv.TV_TOOL, telly._asdict(), said, "" if tv.known() else "not_joined")
        return True
    car = getattr(live, "car", None)
    ride = car.asked(rest) if car else None
    if ride:  # «что с машиной?», «какой расход», следом «а бензин?»
        await station_car.answer(live, rest, ride)
        return True
    loud = getattr(live, "loud", None)
    louder = loud.asked(rest, aside=bool(wish)) if loud else None
    if louder:  # «поставь 80», «плавно прибавляй, за минуту», следом «давай на всю»: модель обещала и не делала
        live.earcon()
        said = loud.do(louder)
        live.speak(said)
        live.did(rest, station_loud.VOLUME_TOOL, louder._asdict(), said)
        await live.drain()
        return True
    if goes_on(live, rest, bool(wish)):  # «продолжай» — сказку, на которой прервали, а не вчерашний подкаст
        live.earcon()
        live.go_on()
        await live.drain()
        return True
    rest = ONE_WORD.get(" ".join(words_of(rest)), rest)  # раньше — нельзя: «что добавить в список?» — «книгу»
    order = await listening_order(live, rest, bool(wish), bt)
    if order:  # «включи подкаст про космос», «радио джаз», а когда играет — «дальше», «перемотай назад»
        await reply_of(live, live.player.do, order, busy="searching" if order.do in ("start", "other") else "")
        return True
    if wish:  # «включи лампу», «нарисуй на лампе кота», следом «а ярче» — модель не нужна
        return await ask_lamp(live, rest, wish)
    countdown, speaker = getattr(live, "countdown", None), getattr(live, "speaker", None)
    known = countdown.asked(rest) or live.world.asked(rest, countdown.near) if countdown else ""
    known = known or (speaker.asked(rest) if speaker and not writer else "")  # «меня зовут Маша» — «как меня зовут?»
    known = known or (f"Громкость {volume_percent(STATION_STATE['volume'])} из ста." if volume_question(rest) else (
        live.spent.told() if getattr(live, "spent", None) and station_spent.asked(rest) else ""))
    if known:  # «сколько до Нового года», «который час в Токио», «какая громкость»: числа модель выдумала бы
        live.earcon()
        live.answer(rest, known)
        await live.drain()
        return True
    if asks_for_net(rest):
        remember_answer(live._stand, rest, await reply_of(live, net_told))  # noqa: SLF001
        return True
    duck = getattr(live, "duck", None)
    if duck and duck.asks(rest):  # «сколько мы потратили в прошлом месяце»: ответ — когда там его разрешат
        live.earcon()
        if live._ring:  # noqa: SLF001
            live._ring.set("think")  # noqa: SLF001
        said = await asyncio.to_thread(duck.question, rest, writer)
        if said:  # не понял — пусть отвечает модель
            live.answer(rest, said)
            await live.drain()
            return True
    if station_update.asks_news(rest):  # «чему ты научился?», «какая у тебя версия?»
        remember_answer(live._stand, rest, await reply_of(live, updater.news, busy="searching"))  # noqa: SLF001
        return True
    if getattr(updater, "owed", "") and station_update.told_not_to(rest):  # а собиралась докачать сама
        updater.owe("")
        live.earcon()
        live.speak("Хорошо, обновляться не буду.")
        await live.drain()
        return True
    command = station_update.update_command(rest)
    if command:  # обновление: «проверь» — только рассказать, «обновись» — поставить
        live.earcon()
        if live._ring:  # noqa: SLF001
            live._ring.set("think")  # noqa: SLF001  (GitHub отвечает секунды — видно, что колонка занята)
        tag, phrase = await asyncio.to_thread(updater.latest)
        if command == "install" and not tag and not getattr(updater, "reached", True):  # какая новая, узнает сама
            updater.owe(station_update.NEWEST)
            live.say_offline("update_cut")
            await live.drain()
            return True
        # Сводку «что нового» по одной версии — один раз (Шифу 09.11: «проверь» зачитал, «обновись» — то же самое
        # ещё раз, «это очень бесит»). «Проверь» — читает всегда и запоминает; «обновись» без проверки — сначала
        # расскажет, что ставит; «обновись» после проверки этой же версии — ставит молча.
        # Катить или нет решает latest(): совпавшая версия — tag None, install не зовётся.
        told = getattr(updater, "rbx_told", ("", 0.0))
        heard_already = bool(tag) and told[0] == tag and steady() - told[1] < UPDATE_TOLD_S
        put = command == "install" and station_update.newer_than(tag or "", updater.current())
        slow = put and station_net.PACE.slow
        if slow:  # рассказу и файлам по одной медленной связи не разойтись: 1.01 он шёл две минуты, а файлы встали
            live.say_offline("update_slow")
            updater.owe(tag)  # качать — минуты: пусть в стороне, а с колонкой тем временем говорят
        elif command == "check" or not tag or not heard_already:
            live.speak(phrase + station_update.offer_suffix(tag, command))
            if tag:
                updater.rbx_told = (tag, steady())
        if put and not slow:
            await put_update(updater, live, mic, tag)
        await live.drain()
        return True
    done = diary.answer(rest) if diary else ""
    if done:  # «что ты тут делал без меня?»: модель помнит только разговор
        live.earcon()
        live.answer(rest, done)
        await live.drain()
        return True
    if station_phrases.here(rest):  # «ты здесь?» — «слушаю», и дальше уже без имени
        live.earcon()
        live.say_offline("heard")
        live.hailed = not getattr(live, "wordless", bool)()
        await live.drain()
        return True
    clock = station_hours.asked(rest) if station_net.PACE.slow and station_clock.right() else ""
    if clock:  # «который час?» — на медленной связи ответ готовым, а не через семь секунд
        live.earcon()
        keys, words = station_hours.told(clock, datetime.now()), station_hours.pieces()
        for key in keys:
            live.say_offline(key)
        live.did(rest, "get_current_time", {}, " ".join(words[key] for key in keys))
        await live.drain()
        return True
    if station_ready.asked(rest) and getattr(live, "games", None):  # «ты готов в дорогу?» — что звучит без интернета
        live.earcon()
        live.answer(rest, await asyncio.to_thread(station_ready.told, live.offline.laid, live.games.lost(), live.offline.tight))
        await live.drain()
        return True
    jokes = getattr(live, "jokes", None)
    joke = jokes.asked(rest, live.offline.ready if live.only_ready else bool) if jokes else ""
    if joke:  # «расскажи анекдот», «ещё один»: у модели их десяток, а выдуманные не смешны
        live.earcon()
        if diary:
            diary.note("joke", joke[:40])
        live.answer(rest, joke)
        await live.drain()
        live.learn(jokes.stock(), station_jokes.AHEAD)  # на место рассказанного — следующий
        return True
    if await tale_from_stock(live, rest):
        return True
    move = games.asked(rest) if games else None
    if move:  # «загадай число», «брось кубик», «давай поиграем»
        return await play_move(live, rest, move)
    singer = getattr(live, "singer", None)
    ordered = singer.asked(rest) if singer else None
    if ordered:  # «спой ёлочку», «что-нибудь новогоднее», «ещё одну» — ни модель, ни сеть не нужны
        await sing_now(live, ordered, rest)
        return True
    action, complaint = station_report.report_command(rest)
    if action:  # жалоба по фразе: быстрее и надёжнее модели; иначе — тул модели report_issue
        await reply_of(live, reporter.file, complaint, action == "file")
        return True
    if hfp is not None:
        reply = await hfp.handle(rest)
        if reply is not None:  # звонок: «набери Кира», «прими», «сбрось» — AT-команды телефону
            live.earcon()
            if reply:
                live.speak(reply)
                if getattr(live, "unvoiced", False):
                    from station_hfp import briefly  # noqa: PLC0415

                    live.say_offline(briefly(reply))
            await live.drain()
            return True
    reply = await bt.handle(rest)
    if reply:  # Bluetooth-музыка: ход модели не нужен
        live.earcon()
        live.speak(reply)
        await live.drain()
        return True
    if station_over.told_to_restart(rest):
        live.earcon()
        await live.drain()
        restart_self(mic, "просили перезапуститься")
        return True
    off = station_over.told_to_turn_off(rest)
    if off or station_over.told_to_hush(rest):
        # замолчала она, ещё когда услышала имя. Ядру не отдаём: у робота «замолчи» — десять минут не отвечать никому
        live.stop()
        if getattr(live, "player", None):
            live.player.pause()
        live.earcon()
        if off:
            live.say_offline("quiet")
        await live.drain()
        return True
    if call and call.takes(rest) and not live.wordless():  # «Игорёк, я Маша» — тоже ему: дела для кода в этом нет
        await station_guest.answer(live, rest)
        return True
    return False


def answer_to_bell(live: "LiveOut", text: str) -> str:
    """Пока звонит будильник, «стоп» и «ещё пять минут» говорят без имени колонки: его подставляет код."""
    alarms = getattr(live, "alarms", None)
    named = without_wake(text) is not None
    return f"{WAKE_WORDS[0]}, {text}" if alarms and not named and alarms.answered(text) else text


def agreed(live: "LiveOut", text: str) -> str:
    """«Поискать на телевизоре?» — «давай»: просьбу целиком договаривает код (:mod:`station_offer`)."""
    offer, rest = getattr(live, "offer", None), without_wake(text)
    wish = offer.taken(rest) if offer and rest is not None else ""
    if wish:
        log(f"🎤 согласились на предложенное: {quoted(wish)}")
    return f"{WAKE_WORDS[0]}, {wish}" if wish else text


async def safe_code_command(text: str, live: "LiveOut", updater, reporter, bt, mic: Mic, hfp=None) -> bool:
    """:func:`code_command`, но сбой команды не роняет хост: строка в лог, тон ошибки, слушаем дальше.

    До 07.12 вызов в цикле ``serve`` стоял вне ``try``: исключение в команде кода (обновление, песня, жалоба) завершало
    процесс, и колонка молчала, пока её не поднимет init-цикл."""
    try:
        if await code_command(text, live, updater, reporter, bt, mic, hfp):
            return True
        late = called_late(text)
        return bool(late) and await code_command(late, live, updater, reporter, bt, mic, hfp)
    except Exception as exc:  # noqa: BLE001
        log(f"команда кода упала: {type(exc).__name__}: {str(exc)[:200]}")
        live.tone("error")
        await live.drain()
        return True


async def own_deed(wishes: tuple, mute: bool, live: "LiveOut", buttons: "Buttons", updater, reporter, bt, mic: Mic,
                   hfp=None) -> bool:
    """Исполнить просьбу, которую разобрало своё ухо (:func:`station_own_words.asked`): как её сказали, а не вышло — как
    код поймёт наверняка. ``mute`` — интернета нет и у голоса: сказать можно только озвученное заранее."""
    armed, buttons.armed_until = buttons.armed_until, 0.0
    if wishes == station_phrases.ALONE:  # «Игорёк!» — просьба вот-вот прозвучит: говорить поверх неё нечего
        live.earcon()
        buttons.arm(live._ring)  # noqa: SLF001
        return True
    if wishes[-1] in (station_hearing.LOUDER, station_hearing.QUIETER):
        buttons.louder(VOL_STEP if wishes[-1] == station_hearing.LOUDER else -VOL_STEP)
        return True
    if wishes[-1] == station_phrases.FIRST["spasibo"]:  # «не надо», «молодец»: дела в этом нет
        live.earcon()
        return True
    asks = {station_phrases.FIRST["zdes"]: "heard", station_phrases.WHO: "who_to_call"}.get(wishes[-1])
    if asks or wishes[-1] == station_phrases.NOBODY:
        live.say_offline(asks or "nobody_to_call")
        await live.drain()
        if asks:  # «ты здесь?», «кому позвонить?» — и ждать, что скажут
            buttons.arm(live._ring)  # noqa: SLF001
        return True
    told = {station_phrases.FIRST["chas"]: station_hours.time_told, station_phrases.FIRST["den"]: station_hours.day_told
            }.get(wishes[-1])
    if told:
        words = told(datetime.now()) if station_clock.right() else ["no_time"]  # без розетки часы стояли
        if not all(map(live.ready, words)):
            return False
        for word in words:
            live.say_offline(word)
        await live.drain()
        return True
    beast = station_phrases.CRIES.get(wishes[-1])
    if beast:  # «изобрази волка»: крик лежит на колонке, а просьбу о нём узнаёт ядро — до него без облака не дойдёт
        live._stand.tools._t_chimera_perform({"creature": beast, "text": wishes[0]})  # noqa: SLF001
        await live.drain()
        return True
    live.called, live.only_ready, live.unvoiced = True, mute, False
    try:
        for wish in wishes:
            log(f"👂 без облака: «{wish}»")
            if await safe_code_command(f"{WAKE_WORDS[0]}, {wish}", live, updater, reporter, bt, mic, hfp):
                briefly = station_phrases.BRIEFLY.get(wishes[-1])
                if live.unvoiced and briefly:  # «Таймер на двадцать минут поставил» не прозвучит, а «Таймер поставил» — да
                    live.say_offline(briefly)
                    await live.drain()
                live.pending.drop()
                if live.asking():  # «угадай животное» началась — ответа ждём без имени
                    expect_answer(buttons, live._ring, live.patience())  # noqa: SLF001
                return True
    finally:
        live.only_ready = False
    buttons.armed_until = armed  # не вышло: просьбу могут повторить и без имени, как раньше
    return False


#: Столько на медленной связи ждать первого слова модели, прежде чем хмыкнуть, с.
MULL_S = 2.5


@contextlib.contextmanager
def mulling(live: "LiveOut"):
    """Пока модель думает. В дороге ответа ждали шесть секунд (1–2.01), и тишина после щелчка похожа на поломку: «Так-так…» —
    её слышно, а ответ за это время озвучивается. Дома модель обычно успевает раньше, и хмыкать незачем."""
    later = None
    if station_net.PACE.slow and live.ready("mulls"):
        later = asyncio.get_running_loop().call_later(MULL_S, live.mull)
    try:
        yield
    finally:
        if later:
            later.cancel()


async def late_answer(live: "LiveOut", pcm: bytes) -> "station_phrases.Heard | None":
    """Думали дольше, чем колонка ждала ответа без имени, а отгадали верно: «Снеговик!» Решает своё ухо: рядом говорят и о
    другом, и это остаётся дома — ни в облако не идёт, ни в журнал."""
    awaited = live.games.late() if live.games else ()
    if not awaited:
        return None
    heard = await asyncio.to_thread(station_phrases.picked, BASE, pcm, live.games.expects(), lambda line: None, True)
    if not heard or heard.do not in {meant for meant, _phrase in awaited}:
        return None
    # слово загадки случайно не скажут, а числа в разговоре — на каждом шагу
    if not station_phrases.sure(heard, station_phrases.SURE if heard.do == station_phrases.RIGHT else station_phrases.HASTY):
        return None
    log(f"👂 отгадка без имени: «{heard.phrase}» {heard.worth:.2f}, отрыв {heard.lead:.2f}")
    return heard


async def asked_again(live: "LiveOut", buttons: "Buttons", heard: "station_phrases.Heard | None" = None) -> None:
    """Игра идёт без интернета, а ответа своё ухо не разобрало: ``heard`` — на что он похож. Ясно сказали чужое слово — в
    загадке это мимо. Нет — переспросить, на один вопрос один раз, и слушать дальше: обещать «вернётся связь — отвечу»
    здесь не о чем."""
    move = live.games.unknown(heard.do) if station_phrases.clear(heard) else None
    if not move and live.games.puzzled():
        live.say_offline("not_heard")
    elif move := move or live.games.stumped():
        live.speak(move.say if live.sayable(move.say) else move.brief)
    await live.drain()
    expect_answer(buttons, live._ring, live.patience())  # noqa: SLF001


#: Лог хоста лежит в ``/tmp`` — это ОЗУ, и между перезапусками он только растёт: в шумной комнате около мегабайта в
#: сутки, а памяти у колонки 244 МБ. Перерос столько мегабайт — прошлое уходит в ``.1``, файл начинается заново.
LOG_MAX_MB = float(os.environ.get("RBX_LOG_MAX_MB", "8"))
LOG_CHECK_S = 600.0


def trim_log(path: Path, limit_bytes: int, fd: int = 1) -> bool:
    """Обрезать свой лог, если он перерос предел: копия в ``<лог>.1`` (её читают страница и жалобы), файл — в ноль.

    Только когда ``fd`` (stdout хоста) — этот самый файл и открыт на дозапись, как его открывает init-скрипт
    (``>> "$LOG"``): тогда следующая строка ляжет в начало обрезанного файла. При запуске руками через ``>`` запись
    шла бы с прежнего смещения и оставила бы дыру — такой лог не трогаем. Обрезал — ``True``."""
    try:
        import fcntl  # noqa: PLC0415  (на ПК разработчика его нет — там и лога колонки нет)
        import stat  # noqa: PLC0415

        mine = os.fstat(fd)
        if limit_bytes <= 0 or mine.st_size <= limit_bytes or not stat.S_ISREG(mine.st_mode):
            return False
        if not fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_APPEND:
            return False
        target = os.stat(path)
        if (target.st_dev, target.st_ino) != (mine.st_dev, mine.st_ino):
            return False
        import shutil  # noqa: PLC0415

        shutil.copyfile(path, path.with_name(path.name + ".1"))
        os.ftruncate(fd, 0)
        return True
    except (ImportError, OSError):
        return False


async def put_update(updater, live: "LiveOut", mic: Mic, tag: str, untold: bool = False) -> None:
    """Поставить выпуск и перезапуститься. Не скачался — он за колонкой: докачает :func:`finish_update`. ``untold`` — что
    в нём нового, не рассказали: после перезапуска предложит спросить."""
    import station_update  # noqa: PLC0415

    installed = await asyncio.to_thread(updater.install, tag)
    if not installed:
        updater.owe(tag)
        live.say_offline("update_cut")  # озвучена заранее: связи сейчас нет
    elif untold and station_update.should_restart(installed) and live.ready("update_go"):
        live.say_offline("update_go")
    else:
        live.speak(installed)
    await live.drain()
    if station_update.should_restart(installed):
        if untold:
            UNTOLD.touch()
        updater.arm_watchdog()  # окно сторожа начинается здесь: озвучка уже позади (08.11: откат)
        restart_self(mic, "обновление", announce=False)


async def finish_update(updater, live: "LiveOut", guard: "station_netwatch.Guard", mic: Mic, idle: Callable,
                        pause=asyncio.sleep) -> None:
    """«Обновись» сказали в дороге: связь слабая или оборвалась. Скачать самой, сколько бы раз она ни пропадала, а
    поставить, когда никто не слушает и не говорит (``idle``): перезапуск посреди сказки хуже старой версии."""
    import station_update  # noqa: PLC0415

    rest = station_update.SOON_S
    while True:
        await pause(rest)
        came = updater.come
        if not updater.owed or guard.lost:
            rest = station_update.SOON_S
        elif not await asyncio.to_thread(updater.bring):
            rest = station_update.SOON_S if updater.come > came else min(2 * rest, station_update.RARELY_S)
        else:
            rest = station_update.SOON_S
            if updater.owed and await idle():
                await put_update(updater, live, mic, updater.owed, untold=True)


async def settle_in_peace(updater, live: "LiveOut", pause=asyncio.sleep) -> None:
    """Версия прижилась — убрать прежнее и озвучить, на что не хватало места: 1.01 после v0.23.0 на тесной флешке без
    голоса остались двести фраз, а звучат они как раз без интернета."""
    import station_update  # noqa: PLC0415

    await pause(station_update.SETTLED_S)
    await asyncio.to_thread(updater.settle)
    live.refresh_offline()


async def heap_keeper(every: float = station_heap.EVERY_S) -> None:
    """Раз в десять минут — отдать системе освободившуюся память (:mod:`station_heap`)."""
    while True:
        await asyncio.sleep(every)
        await asyncio.to_thread(station_heap.give_back, log)


async def log_keeper(path: Path, every: float = LOG_CHECK_S) -> None:
    """Сторож размера лога (:func:`trim_log`); копирование — в потоке, цикл событий не стоит."""
    while True:
        await asyncio.sleep(every)
        size = int(LOG_MAX_MB * 2**20)
        if await asyncio.to_thread(trim_log, path, size):
            log(f"лог перерос {LOG_MAX_MB:g} МБ — прошлое в {path.name}.1, начинаю файл заново")


#: Микрофон заглушён «на время речи» дольше этого — что-то зависло: колонка снова слушает.
DEAF_MAX_S = float(os.environ.get("RBX_DEAF_MAX_S", "60"))

#: Инъекция фразы текстом (#5027): путь к fifo в /tmp. Пусто — выключено, живой хост не меняется.
#: Читается на каждом заходе в цикл, а не на импорте: тесты и хост задают его окружением.
MIC_FIFO_MAX = 300  # фраза длиннее — не фраза, а мусор в fifo; отбрасываем


def mic_fifo_path() -> "Path | None":
    """Путь fifo из ``RBX_MIC_FIFO`` или ``None``. Только путь внутри ``/tmp``: иначе переменная игнорируется."""
    raw = os.environ.get("RBX_MIC_FIFO", "").strip()
    if not raw:
        return None
    path = Path(raw)
    if path.parent != Path("/tmp"):
        log(f"⚠ RBX_MIC_FIFO={raw}: не в /tmp — игнорирую")
        return None
    return path


def open_mic_fifo() -> "int | None":
    """Fifo для инъекции фразы. ``None`` — вход выключен. Создаётся только при явном ``RBX_MIC_FIFO`` в ``/tmp``."""
    path = mic_fifo_path()
    if path is None:
        return None
    if path.is_dir() or path.is_symlink():
        log(f"⚠ RBX_MIC_FIFO={path}: каталог или ссылка — не открываю")
        return None
    if not path.exists():
        os.mkfifo(path, 0o600)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    log(f"🎤 fifo фраз: {path}")
    return fd


#: Недописанный хвост строки по fd: между заходами в цикл строка ещё может дописываться.
_FIFO_TAIL: "dict[int, bytes]" = {}
#: fd, у которых идёт слишком длинная строка: её остаток дочитывается и отбрасывается, сколько бы заходов это ни заняло.
_FIFO_SKIP: set = set()


def read_mic_fifo(fd: int) -> str:
    """Одна строка из fifo — одна фраза. Пусто, оборвано или длиннее ``MIC_FIFO_MAX`` — пустая строка.

    Читает по байту до перевода строки, хвост без перевода строки помнит до следующего захода: иначе
    недописанная фраза терялась бы. Строка длиннее предела вычитывается до конца и отбрасывается целиком — и тогда,
    когда её дописывают частями: до 07.12 остаток такой строки, пришедший следующей записью, уходил как фраза."""
    buf = _FIFO_TAIL.pop(fd, b"")
    while True:
        try:
            chunk = os.read(fd, 1)
        except BlockingIOError:
            if fd not in _FIFO_SKIP:
                _FIFO_TAIL[fd] = buf  # строка ещё не дописана — вернёмся за ней на следующем заходе
            return ""
        if not chunk:  # писатель закрыл fifo на полустроке — хвост (и недочитанный мусор) забываем
            _FIFO_SKIP.discard(fd)
            return ""
        if fd in _FIFO_SKIP:
            if chunk == b"\n":  # мусорная строка кончилась; следующая фраза — на следующем заходе
                _FIFO_SKIP.discard(fd)
                return ""
            continue
        if chunk == b"\n":
            return buf.decode("utf-8", "replace").strip()
        buf += chunk
        if len(buf) > MIC_FIFO_MAX:  # мусор, а не фраза: остаток строки — выбросить
            _FIFO_SKIP.add(fd)
            buf = b""


async def fifo_phrase(fd, buttons, live, updater, reporter, bt, mic, hfp, stand) -> bool:
    """Фраза из fifo — та же ветка, что ``heard.text`` после STT: адрес, код-команда, ход. Пусто — ``False``.

    Вынесено из цикла, чтобы ветку можно было проверить без живого микрофона и без всего, что ``serve``
    поднимает до цикла (#5027)."""
    if fd is None:
        return False
    phrase = read_mic_fifo(fd)
    if not phrase:
        return False
    text = buttons.address(answer_to_bell(live, phrase), buttons.armed())
    log(f"🎤 fifo: «{text}»")
    await typed_phrase(text, live, updater, reporter, bt, mic, hfp, stand)
    return True


async def answer_letter(letter: "station_page.Letter", live, updater, reporter, bt, mic, hfp, stand) -> None:
    """Фраза, написанная на странице: ответ на неё — туда же, текстом, а вслух — только если просили. Или сказанная
    раньше, но связи тогда не было (``again``)."""
    live.called = station_name.in_text(letter.text, WAKE_WORDS) == "start"
    text = station_page.addressed(answer_to_bell(live, letter.text), WAKE_WORDS)
    log(f"⌨ {'из чата' if letter.who else 'со страницы'}{' вслух' * letter.aloud}: «{text}»" if not letter.again
        else f"🕓 связь вернулась, отвечаю на: «{text}»")
    live.begin(steady())
    with live.letter(letter.aloud, letter.who) as lines:
        answered = await typed_phrase(text, live, updater, reporter, bt, mic, hfp, stand,
                                      letter.text if letter.again else "",
                                      **({"who": letter.who, "aloud": letter.aloud} if letter.who else {}))
    if letter.again and answered:
        live.pending.drop()
    if not letter.answer.done():  # страница могла и не дождаться
        letter.answer.set_result(station_page.told(lines) or "Готово.")


async def typed_phrase(text: str, live, updater, reporter, bt, mic, hfp, stand, wish: str = "", **writer) -> bool:
    """Фраза текстом: команда кода, а нет — ход модели. Сбой хода хост не роняет: ответ — ``False``. ``wish`` — просьба,
    на которую надо ответить, когда вернётся связь, ``writer`` — для :func:`take_turn`."""
    text = agreed(live, live.dress(text))
    if await safe_code_command(text, live, updater, reporter, bt, mic, hfp):
        return True
    remember_heard(text)
    try:
        result = await asyncio.wait_for(take_turn(stand, text, **writer), TURN_TIMEOUT_S)
    except asyncio.TimeoutError:
        log(f"ход дольше {TURN_TIMEOUT_S:.0f} с — прерван")
        await turn_failed(stand, live, wish)
        return False
    except Exception as exc:  # noqa: BLE001 — сбой хода не роняет хост
        log(f"ход упал: {type(exc).__name__}: {str(exc)[:200]}")
        await turn_failed(stand, live, wish)
        return False
    if not result.addressed:
        log(f"… не адресовано ({result.reason})")
        return True
    log(f"ход: {said_in_log(stand, result.said)}")
    if await gave_up(live, wish):
        return False
    await live.drain()
    return True


async def deaf_watchdog(mic: Mic, live: "LiveOut", in_call=lambda: False, every: float = 5.0,
                        buttons: "Buttons | None" = None) -> None:
    """Сторож глухоты: 09.11 колонка 35 мин не слышала ничего — висел ``aplay``, а микрофон ждал конца речи.
    Длиннее ``DEAF_MAX_S`` своей речи не бывает (анекдот — 20 с): обрываем звук и снимаем заглушку. И микрофон, который
    выключили, когда мы этого не видели: с него ни звука."""
    flat = False
    while True:
        await asyncio.sleep(every)
        if buttons and mic.flat != flat:
            flat = mic.flat
            log("🎤 с микрофона ни звука: питания у него нет" if flat else "🎤 микрофон снова даёт звук")
            if flat and not mic.cut:
                buttons.found_cut()
        if getattr(mic, "released", False):  # отпущен нарочно (#5027) — не зависшая речь, заглушку не снимаем
            continue
        if getattr(mic, "media", False):  # играет передача: она и длиннее, и проигрыватель не виснет
            continue
        if mic.muted and not in_call() and steady() - mic.muted_since > DEAF_MAX_S:
            log(f"⚠ микрофон заглушён {steady() - mic.muted_since:.0f} с — что-то зависло, снова слушаю")
            live.stop()
            mic.flush()
            mic.muted = False


async def on_time(text: str, live: "LiveOut") -> None:
    """Дело по часам — «через час пропылесось»: та же просьба тем же путём, что и сказанная вслух. Ночью — молча.
    Пылесос не переспрашивает: договорились заранее."""
    aloud = NIGHT[1] <= time.localtime().tm_hour < NIGHT[0] and not station_nap.on()
    sweep = live.vacuum.asked(text) if live.vacuum else None
    if sweep:
        said = await asyncio.to_thread(live.vacuum.now, sweep)
        if aloud:
            live.speak(said)
    else:
        said = await live.page.say(text, aloud)
    log(f"⏰ сделано: {quoted(said)}")


async def mail_carrier(live: "LiveOut", in_call, every: float = 5.0, expect=lambda: None) -> None:
    """Письма от бригады — вслух, когда колонка только ждёт: не говорит, не думает, не звонит и не слушает. ``expect``
    — слушать ответ без имени: письмо его ждёт."""
    while live.mail:
        await asyncio.sleep(every)
        ringing = live.alarms and live.alarms.ringing
        busy = live.busy() or not live.waiting or bool(ringing) or in_call() or station_nap.on()
        parts = live.mail.due(time.localtime().tm_hour, busy,
                              bool(live.player and live.player.playing and not live.player.waiting))
        if parts:
            live.tone("ok")
            for line, sound in parts:  # слова говорит колонка, а голосовое звучит само
                live.recording(sound, line) if sound else live.speak(line)
            await live.drain()
            if live.mail.listen(ANSWER_S):
                expect()


#: Как часто смотреть, в какой мы сети: сразу после запуска и потом. Столько после приветствия тот, кто включил колонку,
#: ещё рядом.
NET_SOON_S, NET_S, NEAR_S = 5.0, 60.0, 180.0


async def place_keeper(live: "LiveOut", greeted: bool, expect=lambda: None, pause=asyncio.sleep,
                       clock=time.monotonic) -> None:
    """Знакомая сеть — значит, и место: вернуть его город и часы. Незнакомая — спросить, куда приехали, но только сразу
    после приветствия (``greeted``): позже спрашивать может быть некого."""
    began = clock()
    while live.place:
        await pause(NET_S if clock() - began > NEAR_S else NET_SOON_S)
        if live.busy() or not live.waiting or station_nap.on():
            continue
        ask = greeted and clock() - began < NEAR_S
        said = await asyncio.to_thread(lambda: live.place.seen(wifi_now()["ssid"], ask))
        if said and (ask or NIGHT[1] <= time.localtime().tm_hour < NIGHT[0]):
            live.speak(said)
            await live.drain()
            if live.place.asking():
                expect()


def asleep(called: float) -> bool:
    """Велели спать — или ночь, и с колонкой давно не говорили (``called`` — когда в последний раз): вслух — только
    будить."""
    night = not NIGHT[1] <= time.localtime().tm_hour < NIGHT[0]
    return station_nap.on() or night and steady() - called > AWAKE_S


async def net_crier(live: "LiveOut", guard: "station_netwatch.Guard", calling=lambda: False,
                    pause=asyncio.sleep, clock=time.monotonic) -> None:
    """Интернета долго не было, и вот он — сказать об этом (:mod:`station_back`). Передача, которая сама его ждала, сама
    и скажет, как и ответ на просьбу, которую он не застал. А недостающие фразы — озвучить сейчас же: в машине раздача
    включается позже колонки, и первая попытка всегда мимо, а следующая — через десять минут, когда уже приехали."""
    back, gone = station_back.Back(clock), False
    while True:
        await pause(NET_SOON_S)
        if gone and not guard.lost:
            live.refresh_offline(delay=NET_SOON_S)
        gone = guard.lost
        back.seen(gone)
        ringing = live.alarms and live.alarms.ringing
        if not back.news or live.busy() or not live.waiting or ringing or calling() or asleep(live._called):  # noqa: SLF001
            continue
        back.told()
        if not live.pending.wish and not (live.player and live.player.tells_of_net()):
            live.say_offline("net_back")


async def start_hfp(live: "LiveOut", mic: Mic, ring: "Ring"):
    """Звонки через телефон (``station_hfp``, #16): ``RBX_HFP=0`` — выключить (bluealsa остаётся как у Алисы)."""
    if os.environ.get("RBX_HFP", "1").strip().lower() in ("0", "off", "false", "no"):
        return None
    import station_hfp  # noqa: PLC0415

    def on_ring(who: str) -> None:
        if station_nap.on():  # телефон звонит и сам
            return
        live.tone("ok")
        live.speak(f"Звонит {who}. Скажи «Игорёк, прими» или нажми кнопку сверху.")

    def on_call(up: bool) -> None:
        if up:
            live.stop()  # своя речь в разговор не лезет
            # со звуком через колонку микрофон уходит в звонок; без звука — колонка слушает дальше («Игорёк, сбрось»)
            mic.tap = hfp.audio.feed if hfp.audio and station_hfp.CALL_AUDIO else None
            ring.set("call")
        else:
            mic.tap = None
            mic.flush()
            ring.idle()
            live.tone("ok")

    hfp = station_hfp.Hfp(log, on_ring, on_call)
    await asyncio.to_thread(station_hfp.Hfp.ensure_profile, log)
    asyncio.ensure_future(hfp.keep_attached())
    return hfp


#: Звонок не тише этого из 255: на тридцати процентах голос слышно за столом, а будильник во сне — нет.
RING_VOLUME = 205


def ring_volume(ringing: bool, least: int = RING_VOLUME) -> None:
    """Зазвонил — прибавить громкость, если она мала, замолчал — вернуть, какая стоит."""
    volume = STATION_STATE["volume"]
    if volume < least:
        subprocess.run(["amixer", "-q", "sset", "Master", str(least if ringing else volume)], check=False)


#: Ночь по часам колонки; столько после включения в розетку человек ждёт, что она отзовётся, с; отметки в окружении:
#: перезапуск просил человек (:func:`start_anew`) и просили перезапустить молча: ``RBX_HUSH=1 S99zzzrbxhost restart``.
NIGHT, PLUGGED_S, AWAITED, HUSH = (22, 8), 300.0, "RBX_AWAITED", "RBX_HUSH"


def plugged_in(uptime: Path = Path("/proc/uptime")) -> bool:
    """Только что включили в розетку: рядом кто-то есть."""
    try:
        return float(uptime.read_text(encoding="utf-8").split()[0]) <= PLUGGED_S
    except (OSError, ValueError):
        return True


def nobody_waits(uptime: Path = Path("/proc/uptime")) -> bool:
    """Ночью поднялась сама — после сбоя или по сети, а не из розетки и не по просьбе: голос только разбудит. Днём молчит,
    когда так попросили: рядом могут и спать."""
    awaited, hushed = (os.environ.pop(mark, "") for mark in (AWAITED, HUSH))
    if awaited or not hushed and NIGHT[1] <= time.localtime().tm_hour < NIGHT[0]:
        return False
    return not plugged_in(uptime)


def announce_start(live: "LiveOut", version: str, deaf: bool = False) -> bool:
    """Голосом сказать, что колонка поднялась (#15: «когда стартуешь, ничего не говоришь, непонятно, запустился ли»).
    Сказала — ``True``: рядом кто-то есть.

    Новая версия — «Обновился до …» (синтезом: версия меняется, заранее её не запишешь), иначе офлайн-фраза. ``deaf`` —
    микрофон выключен: «слушаю» было бы неправдой (30.12: «говорит, что слушает, а горит красным»).
    """
    mark = BASE / "announced_version"
    live.begin(steady())  # отсчёт задержки — от старта, а не от нуля эпохи
    try:
        before = mark.read_text(encoding="utf-8").strip()
    except OSError:
        before = ""
    if station_nap.on() and plugged_in():  # включили в розетку — значит, нужна
        rouse()
    silent, untold = nobody_waits() or station_nap.on(), UNTOLD.exists()
    UNTOLD.unlink(missing_ok=True)
    if silent:
        log("🔊 о запуске молчу: сплю, ночь или так просили")
    elif before and version and before != version:
        live.speak(f"Обновился до версии {version}." + (" Спроси, чему я научился." if untold else " Слушаю.") * (not deaf))
        if deaf:
            live.say_offline("mic_off")
    else:
        live.say_offline("mic_off" if deaf else "started")
    try:
        mark.write_text(version, encoding="utf-8")
    except OSError:
        pass
    return not silent


async def serve(voice: Voice, args: argparse.Namespace) -> None:
    import station_bt  # noqa: PLC0415  (Bluetooth-музыка: сопряжение и пульт плеера телефона)
    import station_setup as setup  # noqa: PLC0415  (порог удержания кнопки для бага)
    import station_update  # noqa: PLC0415  (обновление колонки с GitHub по тегу)

    stand = make_stand(args)
    log("слушаю")
    mic = Mic()
    ring = Ring(mic)
    if getattr(stand, "rbx_frame", None):
        mic.face = station_face.Together(stand.rbx_frame, station_mood.awake)
        ring.follower = mic.face.notice
    if getattr(stand, "rbx_light", None):
        mic.room = stand.rbx_light.fields.overhear
    ring.idle()
    loop = asyncio.get_running_loop()
    ready = station_net.Ready([*voice.lines(), *stand.rbx_lines])

    def on_name() -> None:
        """Имя прозвучало — кольцо слушает сразу, а не после фразы: человек видит, что его услышали. И облака — на
        связи, пока он договаривает."""
        if station_nap.on():
            return
        ready.open()
        if ring.state == "off":
            ring.set("listen")

    live = LiveOut(stand, voice, mic, ring)
    buttons = Buttons(mic, ring, live)
    listeners = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="ahead")
    guard = station_netwatch.Guard(log)
    station_net.PACE.hurry = guard.look

    def on_pause(pcm: bytes, seconds: float) -> "concurrent.futures.Future | None":
        """Кажется, договорил: облако спрашиваем уже сейчас. Своего щелчка («услышал») распознавать незачем."""
        needless = guard.lost or station_nap.on() or own_click(mic.heard_at - seconds, seconds)
        return None if needless else listeners.submit(voice.hear, pcm, True)

    vad = Vad(station_ear.Ear(BASE, log), name=lambda heard: station_name.in_sound(heard, WAKE_WORDS),
              on_name=lambda: loop.call_soon_threadsafe(on_name), on_pause=on_pause,
              expects=lambda: buttons.armed() or bool(getattr(live.alarms, "ringing", ())))
    buttons.talking = lambda: not vad.idle

    def hush(word: str, said: str = "") -> None:
        log(f"🔑 {said or word} поверх своего голоса — замолкаю")
        by_button = False
        if word == station_name.STOP:
            by_button = bool(live.alarms) and not live.alarms.heard()
            if live.player and live.player.sounding:
                live.player.pause()
        else:
            ready.open()
            buttons.arm(ring)  # имя уже прозвучало: просьба — колонке, даже если облако его не разберёт
            if live.player:
                live.player.hold()
        called = time.monotonic()
        live.stop(asked=word == station_name.STOP)
        if by_button:  # звонит дальше: просили замолкать только от кнопки
            live.say_offline("button_only")
        if word == station_name.NAME:
            buttons.doubted = called
            loop.call_later(DOUBT_S, nobody_called)

    def nobody_called() -> None:
        """За именем никто не заговорил: оно только послышалось. Говорят сейчас — решит сама фраза."""
        if buttons.doubted and live.waiting and vad.idle:
            speak_on("никто не звал", buttons.doubted)
        elif buttons.doubted:
            loop.call_later(1.0, nobody_called)

    def speak_on(why: str, since: float, mistaken: bool = True) -> None:
        """Просьбы больше не ждать, а то, на чём прервали в ``since``, — досказать."""
        buttons.doubted = buttons.armed_until = 0.0
        if live.unsaid.at >= since and live.go_on(mistaken):
            log(f"🔑 {why} — говорю дальше")
            asyncio.ensure_future(live.drain())
        elif ring.state in ("listen", "think"):
            ring.idle()

    def on_over(word: str, frames: list) -> None:
        if word == station_name.NAME:
            mic.catch(frames)  # в потоке микрофона: следующий кадр ляжет в очередь сразу за этими
        loop.call_soon_threadsafe(hush, word, f"{word} {mic.over.sure}")

    def on_word(word: str) -> None:
        """Заводское слово поверх своего звука. Имени перед ним не ждём: так было и у Алисы."""
        if mic.muted and not mic.over.deaf:
            loop.call_soon_threadsafe(obey, word)

    def obey(word: str) -> None:
        # звонку «тише» — то же, что «хватит»: так его понимает и station_alarm_ask.hushed
        if word in station_hearing.ENOUGH or word == station_hearing.QUIETER and getattr(live.alarms, "ringing", ()):
            hush(station_name.STOP, f"«{word}»")
        elif word in (station_hearing.LOUDER, station_hearing.QUIETER):
            log(f"🔑 «{word}» поверх своего голоса")
            buttons.louder(VOL_STEP if word == station_hearing.LOUDER else -VOL_STEP)

    if mic.fronts:
        mic.over = station_over.Over(
            [station_ear.Ear(BASE, log, every=2) for _ in range(min(2, mic.fronts[0].channels))], act=on_over,
            words=station_hearing.Words(mic.fronts[0].program, on_word, log) if mic.fronts[0].channels > 1 else None,
            word=lambda told: station_over.word_for_me(told, WAKE_WORDS, bool(getattr(live.alarms, "ringing", ()))))
    hfp = None

    def quiet() -> bool:
        """Никто не говорит, и колонке сказать нечего: передача может идти дальше."""
        return (live.waiting and vad.idle and not (
            mic.muted or mic.caught or live.busy() or buttons.armed() or getattr(live.alarms, "ringing", ())
            or hfp and (hfp.ringing or hfp.in_call)))

    if live.player:
        live.player.mic, live.player.quiet = mic, quiet
        live.player.tell = lambda line: loop.call_soon_threadsafe(live.later, line)
        live.player.lost = lambda: guard.lost
    bt = station_bt.BtMedia(log)
    asyncio.ensure_future(bt.ensure_alias())  # имя для телефонов слетает с перезагрузкой
    if getattr(live, "light", None):
        words = next((cloud.recognize for cloud in voice.stt.providers), None)  # одно облако: спешить некуда
        live.light.follower = station_follow.open_follow(live.light, station_follow.Around(
            live.player, words, lambda: asyncio.run_coroutine_threadsafe(bt.track(), loop).result(5), recently_heard,
            log), log)
        threading.Thread(target=live.light.watch, daemon=True).start()
    if getattr(live, "tv", None):
        threading.Thread(target=live.tv.watch, daemon=True).start()
    car = getattr(live, "car", None)
    if car:
        car.start()
    threading.Thread(target=keep_forecast, daemon=True).start()

    def on_bt(name: str, up: bool) -> None:
        """Телефон подключился — перезвон и «Телефон подключён»; отключился — две ноты вниз и «отключён». Адаптер в
        машине — не телефон: о ней колонка скажет сама."""
        if not (car and car.owns(name) or station_nap.on()):
            live.tone("connect" if up else "disconnect")
            live.say_offline("bt_on" if up else "bt_off")
        if not up and buttons.improv:
            loop.call_later(1.0, lambda: asyncio.ensure_future(buttons.improv.advertise()))

    updater = station_update.Updater(BASE, lambda: os.environ.get("GITHUB_TOKEN", ""), log)
    reporter = stand.rbx_reporter
    kws = station_kws.KwsCollector(KWS_DIR, log, peak=mic.levels.peak, pack=station_opus.Opus(BASE, log).pack)
    loop.call_later(30, station_update.OK_MARK.touch)  # «здоров» — сторож отката не нужен
    asyncio.ensure_future(settle_in_peace(updater, live))
    choice = getattr(live.player, "choice", None)
    if choice:  # на полку подкастов уходит секунда-другая: пусть не из ожидания человека
        loop.call_later(60, lambda: loop.run_in_executor(None, choice.shelf.load))
    version = updater.current()
    log(f"версия колонки: {version}")
    try:
        await bt.watch_connections(on_bt)
    except Exception as exc:  # noqa: BLE001 — без BlueZ колонка работает и так
        log(f"🎵 Bluetooth: не слежу за подключениями: {type(exc).__name__}: {exc}")
    hfp = await start_hfp(live, mic, ring)
    buttons.hfp = hfp
    if hfp:
        station_phrases.people = lambda: [name for _number, name in hfp.book]
        hfp.on_book = lambda: loop.run_in_executor(None, station_phrases.learn_book)
    install_phone_tool(stand, hfp, live)
    Keys(asyncio.get_running_loop(), buttons.on_key, buttons.on_hold, setup.BUG_HOLD_S)
    letters = station_page.Letters()
    live.page = station_page.Page(
        live, letters, STATION_STATE, percent=lambda: volume_percent(STATION_STATE["volume"]),
        volume=lambda percent: ring.level(set_volume(volume_at(percent))), mute=buttons.mute,
        wifi=lambda: wifi_now()["ssid"], version=version, path=BASE / "assets" / "page" / "index.html")
    await start_setup(stand, mic, ring, buttons, live.page)
    chat = getattr(stand, "rbx_chat", None)
    if chat:
        live.page.chat, opus = chat.later, station_opus.Opus(BASE, log)
        chat.start(station_telegram.Station(
            ask=lambda text, aloud, who: asyncio.run_coroutine_threadsafe(
                live.page.say(text, aloud, who), loop).result(station_page.LETTER_S + 5),
            bare=without_wake, frame=live.page.shot, sound=opus.sound, message=opus.message,
            words=lambda sound: voice.hear(audioop.ratecv(sound, 2, 1, station_opus.OPEN_RATE, RATE, None)[0]).text,
            secret=lambda who, talk, words: stand.rbx_duck.private(who, talk, words),
            again=lambda who, text: asyncio.run_coroutine_threadsafe(
                live.again(who, text), loop).result(station_page.LETTER_S),
            **({"see": live.light.see} if getattr(live, "light", None) else {})))
    duck = getattr(stand, "rbx_duck", None)
    if duck:
        duck.start(lambda line, until, asked: asyncio.run_coroutine_threadsafe(
            live.deliver(line, until, asked, lambda: bool(hfp and hfp.in_call)), loop).result(),
            chat.card if chat else lambda _chat, _words: False)
    asyncio.ensure_future(deaf_watchdog(mic, live, lambda: bool(hfp and hfp.in_call), buttons=buttons))
    station_pulse.keep(loop)  # а за самим циклом событий следит поток: сторожа из цикла встают вместе с ним
    asyncio.ensure_future(log_keeper(setup.LOG_PATH))  # лог в /tmp (ОЗУ) не растёт без предела
    asyncio.ensure_future(heap_keeper())
    asyncio.ensure_future(mail_carrier(live, lambda: bool(hfp and hfp.in_call),
                                       expect=lambda: mic.flush() or expect_answer(buttons, ring)))
    asyncio.ensure_future(station_guest.wait_for_words(
        live, expect=lambda: mic.flush() or expect_answer(buttons, ring, live.patience()),
        talking=lambda: not vad.idle))
    if os.environ.get("RBX_NET_GUARD", "1") != "0":  # у пробы рядом с рабочей колонкой сторож не нужен
        await setup.bring_networks_back(log)
        threading.Thread(target=guard.run, daemon=True).start()
        asyncio.ensure_future(net_crier(live, guard, lambda: bool(hfp and hfp.in_call)))
        threading.Thread(target=station_clock.keep_right, args=(log,), daemon=True).start()
        asyncio.ensure_future(asyncio.to_thread(station_door.shut, log))
    asyncio.ensure_future(answer_pending(live, voice, guard, letters, lambda: quiet() and not station_nap.on()))

    async def idle() -> bool:
        """Колонкой никто не занят: не говорят, не играют, не слушают — и не спят рядом."""
        busy = (live.player and live.player.sounding or live.games and live.games.on()
                or steady() - live._called < UPDATE_HUSH_S)  # noqa: SLF001
        if busy or not quiet() or asleep(live._called):  # noqa: SLF001
            return False
        with contextlib.suppress(Exception):  # телефона с музыкой может и не быть
            return not await bt.track()
        return True

    asyncio.ensure_future(finish_update(updater, live, guard, mic, idle))
    fifo = open_mic_fifo()  # None, пока нет явного RBX_MIC_FIFO: живой хост не меняется (#5027)
    greeted = announce_start(live, version, buttons.deaf())
    live.refresh_offline(delay=8.0)  # пока сеть есть — досинтезировать фразы на случай, когда её не будет
    if getattr(live, "jokes", None):
        live.learn(station_guest.hums()[0], station_guest.HUM, station_guest.hums()[1])
        live.learn(station_hours.pieces())
    if getattr(live, "games", None):
        live.games.ready = lambda text: not live.only_ready or live.sayable(text)
        live.games.lost = lambda: guard.lost
        live.games.riddled = lambda: live.learn(live.games.stock(), station_riddles.AHEAD)
        live.games.claimed = lambda: live.learn(live.games.claims(), station_belief.AHEAD)
        live.learn(live.games.lines(), station_zoo.AHEAD)
        live.games.riddled()
        live.learn(live.games.voices(), station_cry_game.AHEAD)
    if getattr(live, "jokes", None):  # после игр: без них анекдотов хватит и прежних, а игра без последнего слова не начнётся
        live.learn(live.jokes.stock(), station_jokes.AHEAD)
    if getattr(live, "tales", None):
        live.learn_tales()
    if getattr(live, "games", None):  # городов полтысячи, на них уходит четверть часа
        live.games.claimed()
        live.learn(live.games.towns(), station_cities.AHEAD)
        live.learn(live.games.drawn(), station_picture_game.AHEAD)
    asyncio.ensure_future(place_keeper(live, greeted, lambda: mic.flush() or expect_answer(buttons, ring)))
    alarms = getattr(live, "alarms", None)
    if alarms:
        light, singer = getattr(live, "light", None), getattr(live, "singer", None)

        def rings(on: bool) -> None:
            """Звонок начался или кончился. Будильник будит и саму колонку, а таймер — нет."""
            ring_volume(on)
            if on and any(alarm.kind == "alarm" for alarm in alarms.ringing) and rouse():
                log("😴 разбудил будильник")

        bell = station_bell.Bell(
            alarms, live, BASE / "alarm_lines", log, synth=voice.synth_pcm, loud=rings,
            heard=lambda: not vad.idle, calling=lambda: bool(hfp and hfp.in_call),
            dawn=lambda seconds: light and light.do(station_light.Order("dawn", str(seconds))),
            sing=singer and singer.wake, deed=lambda text: on_time(text, live))
        asyncio.ensure_future(bell.run())

    def ask_for_time() -> bool:
        """«Не знаю, который час» — тому, кто только что её включил."""
        free = greeted and live.waiting and not live.busy() and not (hfp and hfp.in_call)
        if free:
            live.say_offline("no_time")
        return bool(free)

    async def cry_ahead(line: str, name: str) -> bytes:
        """Крик к полуночи — впрок."""
        await live.aside()
        return await voice.tts.synthesize_bytes(line, name or None, format=TTS_FORMAT, **station_midnight.SHOUT)

    live.party = station_midnight.Party(
        live, log, mode=lambda: os.environ.get(station_midnight.SETTING, ""),
        shelf=station_offline.OfflinePhrases(BASE / "new_year", log, {}, opus=station_opus.Opus(BASE, log)),
        ahead=cry_ahead, voice=lambda: live.voice() or "",
        shout=lambda line: voice.tts.synthesize_bytes(line, live.voice(), format=TTS_FORMAT, **station_midnight.SHOUT),
        loud=lambda on: ring_volume(on, VOL_MAX), quiet=lambda: voice.whispers(),
        talking=lambda: not live.waiting or buttons.armed(), calling=lambda: bool(hfp and hfp.in_call),
        right=lambda: station_clock.right() or os.environ.get("RBX_NET_GUARD", "1") == "0", blind=ask_for_time,
        music=bt.give_way)
    asyncio.ensure_future(live.party.run())
    called_asleep = float("-inf")  # когда спящую звали в последний раз — или когда она объяснила, что спит

    async def disturbed(ended: float, seconds: float, pcm: bytes, own: dict, name: float, named: bool) -> None:
        """Рядом со спящей говорят, и нужно ей одно: не будят ли её. Только что звали — имени не ждёт: «Игорёк!..
        Проснись!». Просят о другом — сказать, что спит: молчащая колонка кажется сломанной. Имени ухо не знает —
        решает облако, как и всегда."""
        nonlocal called_asleep
        began, just_called = steady(), ended - seconds - called_asleep <= ANSWER_S
        over = buttons.doubted  # звали поверх шума дождя — или поверх «я сплю»
        if over:
            buttons.doubted = buttons.armed_until = 0.0
        if not (named or just_called) and own and station_name.learnt(WAKE_WORDS):
            return
        live.begin(ended)
        text = await overheard(voice, pcm, own, name, guard.lost)
        called = without_wake(text) is not None
        if text and just_called and not called:
            text = f"{WAKE_WORDS[0]}, {text}"
        said = without_wake(text)
        if over and station_nap.roused(said or "") is None:  # не разбудили — пусть звучит дальше
            speak_on("сплю", over, mistaken=False)
        if said is None:  # не ей
            return
        if station_nap.roused(said) is not None:
            live.called, live.only_ready = True, guard.lost
            try:
                await typed_phrase(text, live, updater, reporter, bt, mic, hfp, stand)
            finally:
                live.only_ready = False
            mic.flush()
            if not station_nap.roused(said) or live.asking():
                expect_answer(buttons, ring, live.patience())
            return
        explains = bool(said or just_called) and station_nap.explains(steady())
        if explains:
            live.say_offline("nap_hint")
            await live.drain()
            mic.flush()
        if called or explains:
            called_asleep = ended + steady() - began

    aside, apart = float("-inf"), station_apart.Apart(log)  # когда рядом последний раз говорили не колонке — и что
    voice_heard: "asyncio.Future | None" = None  # фраза, которую ждём от микрофона
    try:
        while True:
            if await fifo_phrase(fifo, buttons, live, updater, reporter, bt, mic, hfp, stand):
                continue  # фраза из fifo ушла в ту же ветку, что heard.text после STT (#5027)
            live.waiting, live.phrase = True, b""
            voice_heard = voice_heard or asyncio.ensure_future(asyncio.to_thread(vad.utterance, mic))
            letter = await letters.before(voice_heard)
            if letter:
                live.waiting = stand.rbx_asked = False
                await answer_letter(letter, live, updater, reporter, bt, mic, hfp, stand)
                if letter.again and (live.asking() or stand.rbx_asked):
                    mic.flush()
                    expect_answer(buttons, ring, live.patience())
                continue
            pcm, seconds, own, named, ahead = await voice_heard
            voice_heard = None
            live.waiting = mic.caught = False
            t1 = mic.heard_at  # конец фразы по записи: из очереди она читается позже, чем сказана
            if own_click(t1 - seconds, seconds):
                log(f"🔔 в микрофоне свой щелчок ({seconds:.1f} с) — не фраза, в облако не идёт")
                continue
            name, loud = station_name.in_sound(own, WAKE_WORDS), station_name.loud(pcm, mic.levels.peak)
            early, ringing = named or name >= NAME_EARLY, bool(alarms and alarms.ringing)
            armed = buttons.armed(t1 - seconds)
            ours = ahead or early or ringing or armed or buttons.doubted
            by_letters = functools.partial(
                asyncio.to_thread, station_phrases.called, BASE, pcm[: int(station_name.HEAD_S * RATE) * 2], log)
            unsure = not ours and loud and name >= NAME_MUTTERED
            spelled = await by_letters() if unsure else None
            early, ours = early or bool(spelled), ours or bool(spelled)
            sounds = station_name.SURE if spelled else name
            if station_nap.on() and not ringing and (buttons.doubted or not armed):
                await disturbed(t1, seconds, pcm, own, sounds, ours)
                continue
            late = None if ours or ringing else await late_answer(live, pcm)
            armed = armed or bool(late)
            if not (ours or late) and apart.keeps(own, WAKE_WORDS, station_apart.Said(t1, seconds, pcm), spelled is False):
                aside = t1
                continue
            live.begin(t1)
            live.phrase = pcm
            if early and ring.state in ("off", "listen"):
                ring.set("think")  # своя модель слышит имя: показать сразу, а не через 2–3 с облака
            asked, trouble, wishes = steady(), "", None
            own_words = functools.partial(asyncio.to_thread, station_own_words.asked, BASE, pcm, own, log)
            to_us = (early and loud or armed) and not ringing
            # гул дороги глушит и имя: слышно оно еле-еле — просьбе верим, если ясно слышно и слово
            faint = loud and name >= station_apart.FAINT_SLOW and not to_us and not ringing
            own_words = functools.partial(own_words, drowned=True) if faint else own_words
            game = live.games.expects() if to_us and not buttons.doubted and live.games else ()
            alone = guard.lost or station_net.PACE.slow  # облака нет, или слушать оно будет секунд десять
            reply = late or (await asyncio.to_thread(station_phrases.picked, BASE, pcm, game, log, alone) if game else None)
            bump = not early and station_phrases.wordless(reply)
            if bump and alone:
                log(f"🎤 {seconds:.1f} с: ни буквы — это не ответ")
                if live.games.deafened():
                    live.say_offline("noisy")
                    await live.drain()
                    mic.flush()
                expect_answer(buttons, ring, live.patience())  # кочка могла его и заглушить: скажут ещё раз
                continue
            trust = station_phrases.SURE if guard.lost else station_phrases.HASTY
            by_ear = station_phrases.sure(reply, station_phrases.REPEATED if game and live.games.trusting() else trust)
            if guard.lost and not by_ear:  # облака не дождаться: 27.12 его ждал каждый шум, 15–20 с, и колонка «висла»
                trouble = await asyncio.to_thread(net_trouble) if early or armed else "no_internet"
            if by_ear:  # «да», «нет», «не знаю» в игре: без облака и быстрее, и в дороге
                heard = station_stt.Heard(text=reply.phrase, provider="своё ухо")
            elif trouble:
                heard = station_stt.Heard(error=trouble)
            else:
                cloud = asyncio.ensure_future(asyncio.wrap_future(ahead) if ahead else asyncio.to_thread(
                    voice.hear, pcm, early or ringing or armed))
                patience = 0.0 if station_net.PACE.slow else OWN_S
                # поверх своего голоса своё ухо не спрашиваем: «расход» могла сказать и сама колонка
                if (to_us or faint) and not buttons.doubted and not (
                        await asyncio.wait({cloud}, timeout=patience))[0]:
                    riding = getattr(getattr(live, "car", None), "here", False)
                    wish = await own_words(frozenset() if riding else station_own_words.CAR, True)
                    if wish and not cloud.done():
                        log(f"🎤 {seconds:.1f} с → облако молчит {steady() - asked:.2f} с, а своё ухо разобрало")
                        if await own_deed(wish, guard.lost, live, buttons, updater, reporter, bt, mic, hfp):
                            if early or faint:
                                kws.unheard(pcm, name, wish[0])
                            if ring.state == "think":
                                ring.idle()
                            if wish != station_phrases.ALONE:  # а после имени просьба уже в очереди
                                mic.flush()
                            continue
                    wishes = () if wish else None  # второй раз не пробуем: без облака этого не сделать
                heard = await cloud
                if (heard.error or station_phrases.odd(heard.text, game)) and station_phrases.sure(reply, station_phrases.SURE):
                    by_ear, heard = True, station_stt.Heard(text=reply.phrase, provider="своё ухо")
            if heard.error == "offline" and to_us and not guard.lost:
                wishes = await own_words() if wishes is None else wishes
                if not wishes:  # своим ухом не разобрать
                    heard, trouble = await insisted(voice, live, pcm, heard, lambda: guard.lost)
            text, t2 = heard.text, steady()
            log(f"🎤 {seconds:.1f} с → STT {heard.provider or heard.error} {t2 - asked:.2f} с: «{text}»"
                + (f"  🔑 kws {station_name.loudest(own)}" if own else ""))
            over, buttons.doubted = buttons.doubted, 0.0  # когда имя услышано поверх своего голоса
            if over and heard.ok and not station_unsaid.really_called(text, early, WAKE_WORDS, live.unsaid.line):
                speak_on("имя послышалось", over)
                continue
            if not heard.ok:  # сбой облака — не тишина: если звали колонку, сказать, что не так
                if ringing and loud and max(name, own.get(station_name.STOP, 0.0)) >= BELL_HEARD:
                    log(f"⏰ «стоп» звонку без облака: {station_name.loudest(own)}")
                    live.earcon() if alarms.heard() else live.say_offline("button_only")
                elif bump:  # не понял и никто другой: это не слова
                    continue
                elif (early and loud) or armed:
                    if wishes is None:
                        wishes, why = await asyncio.gather(own_words(), asyncio.to_thread(why_deaf, heard, trouble))
                    else:
                        why = await asyncio.to_thread(why_deaf, heard, trouble)
                    if early:
                        kws.unheard(pcm, name, wishes[0] if wishes else "")
                    mute = why in ("no_net", "no_internet")
                    if wishes and await own_deed(wishes, mute, live, buttons, updater, reporter, bt, mic, hfp):
                        pass
                    elif game and mute:
                        await asked_again(live, buttons, reply)
                    else:
                        await unanswered(live, why, station_pending.Wish(pcm, name, armed))
                elif faint:
                    wishes = await own_words(hasty=True) if wishes is None else wishes
                    if wishes and await own_deed(wishes, guard.lost, live, buttons, updater, reporter, bt, mic, hfp):
                        kws.unheard(pcm, name, wishes[0])
                if ring.state == "think":
                    ring.idle()
                if heard.error == "limited":
                    await asyncio.sleep(3)  # все провайдеры в лимите — переждать, а не жечь квоту шумом
                if wishes != station_phrases.ALONE:
                    mic.flush()
                continue
            kws.observe(pcm, text, WAKE_WORDS, name, heard.provider, now=t1)
            if not text:
                # облако текста не дало, а своя модель слышит голое имя — коротко ответить и ждать фразу без вейка.
                # Только на короткую фразу и не внутри уже открытого окна: 09.11 шум 12 с дал «igorek 0.97» →
                # «Слушаю», а эхо этого «Слушаю» в открытом окне — снова «Слушаю», и так по кругу
                short = seconds <= NAME_ALONE_S
                if not armed and short and loud and sounds >= station_name.SURE:
                    live.earcon()
                    live.say_offline("heard")
                    await live.drain()
                    buttons.arm(ring)
                elif ring.state == "think":
                    ring.idle()
                continue  # очередь не чистим: после своего «Слушаю» её очистила озвучка, после шума в ней — человек
            text = station_name.called(text, WAKE_WORDS, sounds, log, awaited=armed)
            if loud and not (unsure or armed or by_ear or ringing) and station_name.in_text(text, WAKE_WORDS) == "none" and (
                    await by_letters()):
                text = station_name.called(text, WAKE_WORDS, station_name.SURE, log)  # облако имя переврало, а буквами оно есть
            if station_name.in_text(heard.text, WAKE_WORDS) == "none" and (armed or text != heard.text) and not by_ear:
                live.to_me.wonder(heard.text, armed)
            live.called = station_name.in_text(text, WAKE_WORDS) == "start"  # назвал человек, а не код — ниже
            if live.called or armed:
                live.pending.drop()  # попросили снова — или уже о другом
            if live.called:
                tries = kws.promote_misses(now=t1)
                if tries:
                    log(f"🔑 вейк с {tries + 1}-й попытки: до этого {tries} фраз(ы) без имени — в kws_real/miss")
            text = agreed(live, live.dress(live.hush(buttons.address(text, armed))))
            live.silent, live.only_ready = False, by_ear and guard.lost
            done = await safe_code_command(answer_to_bell(live, text), live, updater, reporter, bt, mic, hfp)
            live.only_ready = False
            if done:
                if not live.silent:  # молчала или ждала ответа вплотную — в очереди только люди, и слово уже могло начаться
                    mic.flush()
                if live.asking():
                    expect_answer(buttons, ring, live.patience())
                continue
            log(f"🧠 окно до хода: записей {len(stand.engine.log.window())}, токенов {stand.engine.log.tokens()}")
            if station_name.alone(text, WAKE_WORDS):
                if await name_alone(stand, mic, vad, ring, t1, aside):
                    await say_again(stand, voice, apart.recall(t1 - BEFORE_NAME_S))
            remember_heard(text)  # реплика человека — тулу звонка для сверки номера
            stand.rbx_asked, volume = False, STATION_STATE["volume"]
            try:
                with mulling(live):
                    result = await asyncio.wait_for(take_turn(stand, text, t1, seconds), TURN_TIMEOUT_S)
            except asyncio.TimeoutError:
                log(f"ход дольше {TURN_TIMEOUT_S:.0f} с — прерван")
                await turn_failed(stand, live, text)
                mic.flush()
                continue
            except Exception as exc:  # noqa: BLE001 — сбой хода не роняет хост (раньше — рестарт и тишина)
                log(f"ход упал: {type(exc).__name__}: {str(exc)[:200]}")
                await turn_failed(stand, live, text)
                mic.flush()
                continue
            t3 = steady()
            if not result.addressed:
                log(f"… не адресовано ({result.reason})")
                aside = t1
                if ring.state == "think" and not live.busy():
                    ring.idle()
                continue
            for line in result.log.splitlines():
                if any(k in line for k in ("violation", "bad_", "repair", "rejected", "fields_dropped")):
                    log(f"   ядро: {line[:300]}")
            log(f"ход {t3 - t2:.2f} с: {said_in_log(stand, result.said)}")
            log(f"🧠 окно после хода: записей {len(stand.engine.log.window())}, токенов {stand.engine.log.tokens()}")
            if await gave_up(live, text):
                mic.flush()
                continue
            await finish_turn(live, mic, ring, result, buttons, live.asking() or stand.rbx_asked)
            if over and STATION_STATE["volume"] != volume:  # «тише» посреди сказки — не просьба замолчать
                speak_on("громкость другая", over, mistaken=False)
    finally:
        kws.close()
        if live.player:
            live.player.pause()  # место в выпуске переживёт перезапуск
        live.close()
        ring.idle()  # что бы ни случилось в цикле, кольцо не должно остаться в «думаю»/«говорю»
        if fifo is not None:
            os.close(fifo)
        mic.close()  # отпущенный микрофон (#5027) — тоже: его arecord уже снят своим SIGTERM
        stand.close()


class _PartyClip:
    """Звук праздника или личная сводка в общей очереди. Отмена касается только его, а не чужой реплики рядом.
    ``began`` — зазвучал, ``whole`` — прозвучал целиком."""

    def __init__(self, key, over) -> None:
        self.key, self.over, self.began, self.whole = key, over, False, False
        self.done = asyncio.get_running_loop().create_future()

    def finish(self, unused: bool = False) -> None:
        if self.done.done():
            return
        if unused and isinstance(self.key, station_song.Render):
            self.key.stop()
        self.done.set_result(None)


class LiveOut:
    """Выходы хода — в динамик сразу, а не после хода.

    * ``stage("addressed", "started")`` → earcon «услышал» (у робота ``EARCON_SOUNDS["heard"]`` = ``button_click``).
    * ``speech.say`` → очередь проигрывателя: реплика-заглушка («Секунду, думаю») звучит, пока модель думает.

    Обёртки — через ``functools.wraps``: ход сверяет сигнатуру портов (``turn._accepts`` по ``inspect.signature``).
    """

    #: Песня, которую заказал тул: уже считается, в очередь встанет после реплики модели (:meth:`drain`).
    _held: "tuple | None" = None
    #: Она же от заказа до последнего звука: пока не кончилась, второй не будет.
    _song: "station_song.Render | None" = None
    #: Хост ждёт, пока заговорят; иначе — разбирает сказанное или отвечает.
    waiting = False
    #: Что сейчас звучит и с какого времени; фраза, на которой своё имя уже послышалось.
    _now: "tuple | None" = None
    _since, _deaf_to = 0.0, ""
    #: Страница колонки; что ответили на письмо с неё и отвечать ли на него ещё и вслух; когда с неё просили и кто,
    #: если просили из чата.
    page: "station_page.Page | None" = None
    routines: "station_routine.Routines | None" = None
    #: Гость по телефону.
    call: "station_guest.Call | None" = None
    _letter: "list | None" = None
    _aloud, _paged, _called, _writer = True, 0.0, 0.0, ""
    #: Ответ на письмо вместе с голосами — и то, что кому ответили только буквами: его ещё могут попросить вслух.
    _parts: tuple = ()
    _unheard: dict = {}
    #: Фраза, на которую отвечаем, как она прозвучала (написанная — пусто), и назвали ли в ней колонку по имени.
    phrase, called = b"", True
    #: Чьим голосом просили ответить: «поздравь нас голосом Деда Мороза».
    guise = ""
    #: Интернета нет и у голоса: говорить только озвученное заранее (:func:`own_deed`). Когда подсказали, какие слова
    #: колонка понимает и так. ``unvoiced`` — ответ был, но прозвучать не смог.
    only_ready, unvoiced, _hinted = False, False, float("-inf")
    #: Своего голоса в микрофоне нет: игроки говорят между собой или ответят вплотную (:func:`play_move`).
    silent = False
    #: Сколько раз просили замолчать — и праздник ли сейчас (``station_midnight``): он идёт и в паузах между криками.
    hushes, partying = 0, False
    #: Ядро закрыло ход словами «не ответил — повтори»: что делать дальше, решает :func:`gave_up`.
    gave_up = False
    #: «Ты здесь?» — «слушаю»: просьба сейчас прозвучит, и уже без имени.
    hailed = False

    def __init__(self, stand, voice: Voice, mic: Mic | None, ring: "Ring | None" = None) -> None:
        import functools  # noqa: PLC0415

        self._voice, self._mic, self._ring = voice, mic, ring
        self.singer = getattr(stand, "rbx_singer", None)  # нет программы пения — нет и команды «спой»
        self.alarms = getattr(stand, "rbx_alarms", None)
        self.light = getattr(stand, "rbx_light", None)
        self.frame = getattr(stand, "rbx_frame", None)
        self.duck = getattr(stand, "rbx_duck", None)
        self.vacuum, self.mail = getattr(stand, "rbx_vacuum", None), getattr(stand, "rbx_mail", None)
        self.memory, self.tv = getattr(stand, "rbx_memory", None), getattr(stand, "rbx_tv", None)
        self.car = getattr(stand, "rbx_car", None)
        self.routines, self.spent = getattr(stand, "rbx_routines", None), getattr(voice, "spent", None)
        self.player, self.offer = getattr(stand, "rbx_player", None), station_offer.Offer()
        self.loud = station_loud.Loud(lambda: volume_percent(STATION_STATE["volume"]),
                                      lambda percent, keep: set_volume(volume_at(percent), keep), log)
        self.countdown, self.world = station_midnight.Countdown(), station_world.World()
        self.will, self.place = station_midnight.Will(), getattr(stand, "rbx_place", None)
        self.jokes, self.tales = getattr(stand, "rbx_jokes", None), getattr(stand, "rbx_tales", None)
        self.games, self.lists = getattr(stand, "rbx_games", None), getattr(stand, "rbx_lists", None)
        self.diary = getattr(stand, "rbx_diary", None)
        self.speaker = station_memory.Speaker()
        self.call = station_guest.Call(log, offer=self.offer.make, wish=lambda what: self.lists and self.lists.note(
            station_guest.WISHES, what))
        if self.player:
            self.player.offer = self.offer.make
        loop = asyncio.get_running_loop()
        for device in filter(None, (self.light, self.frame, self.vacuum, self.tv)):
            device.tell = lambda line, lamp=device is self.light: loop.call_soon_threadsafe(self.later, line, lamp)
        if self.car:  # за рулём не спят: о беде — вслух и ночью
            self.car.tell = lambda line: loop.call_soon_threadsafe(self.speak, line)
            self.car.resting = station_nap.on
            self.car.learn = lambda phrases: loop.call_soon_threadsafe(self.learn, phrases)
            self.car.ready, self.car.online = lambda line: self.offline.ready(line), station_net.online
            trace, chat = self.car.trace, getattr(stand, "rbx_chat", None)  # чёрный ящик: графики — в Телеграм
            trace.tell = self.car.tell
            trace.deliver = chat.parcel if chat else trace.deliver
        #: (текст, голос, офлайн-ключ | Render песни | готовый звук)
        self._queue: asyncio.Queue = asyncio.Queue()
        self._ahead: dict = {}  # какие из них уже озвучиваются: ``id`` фразы в очереди → ``station_tts.Ahead``
        self.unsaid, self.pending = station_unsaid.Unsaid(), station_pending.Pending()
        self.to_me = station_to_me.ToMe(log)  # судья, ей ли сказано: пока только в журнал
        self._stand = stand
        self._t1 = 0.0
        self.early = station_early.Early(self._start_early)
        station_early.listener = self.early.hear
        self.offline = station_offline.OfflinePhrases(OFFLINE_DIR, log, opus=station_opus.Opus(BASE, log))
        self._refreshing: asyncio.Future | None = None
        self._again: asyncio.TimerHandle | None = None
        self._again_s = AGAIN_S
        stand.rbx_live = self
        self._player = asyncio.ensure_future(self._play())
        doing = getattr(stand, "doing", dict)
        stand.doing = lambda: {**doing(), **({"speak_as": station_guest.speaks_as(self.guise)} if self.guise else {})}
        stage, say = stand.ports.stage, stand.speech.say

        @functools.wraps(stage)
        def live_stage(turn_id, epoch, stage_name, status, *a, **kw):
            if stage_name == "addressed" and status == "started":
                self.earcon()
                if self._ring:
                    self._ring.set("think")
            return stage(turn_id, epoch, stage_name, status, *a, **kw)

        @functools.wraps(say)
        def live_say(turn_id, epoch, text, voice_id):
            ref = say(turn_id, epoch, text, voice_id)
            words = without_labels(text or "")
            left = self.early.rest(words)
            if GAVE_UP.fullmatch(words):
                self.gave_up = True
            elif left and self.early.cut:  # прервали, а рассказ только дописан: «продолжай» — и он пойдёт дальше
                self.unsaid.more(left, voice_id or self.voice())
            elif left:
                self._put(left, voice_id or self.voice(), "")  # у героя сказки голос свой
            elif words:
                return ref  # это уже звучит
            elif text and text.strip():
                log(f"модель ответила меткой, а не словами: {quoted(text)}")
            return ref

        stand.ports.stage, stand.speech.say = live_stage, live_say

    def _start_early(self, paragraph: str) -> str:
        """Первый абзац рассказа — вслух, пока модель пишет остальные. Просили чужой голос, ответа ждут письмом, идёт
        сценарий — как раньше: сначала дослушать модель."""
        words, asked = without_labels(paragraph), " ".join(recently_heard()[-1:]).lower()
        if (self._letter is not None or self.only_ready or self.guise or self._following() or self.performing()
                or "голос" in asked or "химер" in asked):
            return ""
        log(f"📖 первый абзац готов через {steady() - self._t1:.1f} с после фразы — рассказываю, модель ещё пишет")
        self._put(words, self.voice(), "")
        return words

    def voice(self) -> str | None:
        """Голос беседы (``set_voice`` хода) для MiniMax; ``None`` — голос провайдера по умолчанию."""
        applied = self._stand.session.snapshot.voice.applied
        if applied and applied != os.environ.get("RBX_VOICE"):
            if os.environ.get("RBX_USUAL_VOICE") is None:  # «верни обычный» — к тому, что был до первой просьбы
                save_setting("RBX_USUAL_VOICE", os.environ.get("RBX_VOICE", ""))
            save_setting("RBX_VOICE", applied)  # голос, выбранный словами, переживает перезапуск
            self.refresh_offline(delay=5.0)  # офлайн-фразы — новым голосом
        return applied or os.environ.get("RBX_VOICE") or None

    def refresh_offline(self, delay: float = 0.0) -> None:
        """Досинтезировать офлайн-фразы текущим голосом в фоне (пока сеть есть); уже идёт — не дублировать."""
        if self._refreshing is not None and not self._refreshing.done():
            return

        async def run() -> None:
            await asyncio.sleep(delay)
            done = await self.offline.refresh(self._voice_ahead, self.voice() or "", self.aside)
            await asyncio.to_thread(station_heap.give_back, log)
            # в дороге сеть то есть, то нет: дозвучить позже, но не долбиться
            self._again_s = AGAIN_S if done else min(2 * self._again_s, 3600.0)
            if self._again:
                self._again.cancel()  # попытка вне очереди (сеть вернулась) — следующая одна, а не две
            if self.offline.cut:
                self._again = asyncio.get_running_loop().call_later(self._again_s, self.refresh_offline)

        self._refreshing = asyncio.ensure_future(run())

    async def aside(self) -> None:
        """Подождать своей очереди: дорога в облако бывает узкой, и пока колонку слушают, она отвечает или должна ответ,
        озвучивать впрок — потом."""
        while self.phrase or self.busy() or self.pending.wish:
            await asyncio.sleep(ASIDE_S)

    async def _voice_ahead(self, text: str, voice: str) -> bytes:
        """Озвучить фразу впрок."""
        await self.aside()
        return await self._voice.synth_pcm(text, voice or None)

    def learn_tales(self) -> None:
        """Озвучить впрок следующие сказки."""
        told = self.tales.stock()
        self.learn({line.key: line.text for line in told}, station_tales.AHEAD, {line.key: line.who for line in told if line.who})

    def learn(self, phrases: dict, instead: str = "", whose: "dict | None" = None) -> None:
        """Ещё фразы, которые должны звучать без сети. Прежние озвучиваются — эти следом за ними."""
        if self.offline.learn(phrases, instead, whose):
            going = self._refreshing
            if going is not None and not going.done():
                going.add_done_callback(lambda _done: self.refresh_offline())
            else:
                self.refresh_offline(delay=8.0)

    def begin(self, t1: float) -> None:
        self._t1 = t1

    def earcon(self) -> None:
        if self._letter is not None or self._following():  # письмо — не голос: щёлкать «услышал» незачем
            return
        self._paged, self._called = 0.0, steady()
        if self.diary:
            self.diary.called()
        try:
            play_click()
            log(f"🔔 услышал, от конца фразы {steady() - self._t1:.2f} с")
        except OSError as exc:
            log(f"earcon не сыграл: {exc}")

    def _prepare(self) -> None:
        """Пока звучит эта фраза, озвучить следующую, а за ней — ещё: между фразами сказки ни пауз, ни провала в
        туннеле. По одной: медленной сети и одной хватает."""
        if any(speech.fetching for speech in self._ahead.values()):
            return
        for item in list(self._queue._queue)[:AHEAD]:  # noqa: SLF001
            line, voice, key = item
            if isinstance(key, str) and not key and id(item) not in self._ahead and not self.offline.key_for(line):
                self._ahead[id(item)] = speech = self._voice.ahead(line, voice)
                speech.then(self._prepare)
                return

    def _fetched(self) -> None:
        """Эта фраза здесь — сеть есть: что заранее не вышло, просим ещё раз."""
        self._ahead = {item: speech for item, speech in self._ahead.items() if not speech.failed}
        self._prepare()

    async def _play(self) -> None:
        while True:
            line, voice_id, key = self._now = await self._queue.get()
            ahead = self._ahead.pop(id(self._now), None)
            clip = key if isinstance(key, _PartyClip) else None
            if clip:
                if clip.done.done() or clip.over():
                    clip.finish(unused=True)
                    self._now = None
                    self._queue.task_done()
                    continue
                key = clip.key
            self._since = 0.0
            if self.player:
                self.player.hold()  # передача подождёт, пока колонка говорит
            song = isinstance(key, station_song.Render)
            if self._mic and self._mic.over:
                # «Игорёк на связи», «скажи „стоп“» говорит она сама
                own_name = without_wake(line) is not None or station_name.learnt(line.split())  # и «Игорьян»
                self._mic.over.deaf = (own_name or station_hearing.names_a_word(line) or line == self._deaf_to
                                       or bool(clip and isinstance(key, bytes)))
            self._show("think" if song else "speak")  # песня до первого звука ещё считается
            started: list = []

            def mark(started=started) -> None:
                started.append(steady())
                self._since = started[0]
                if clip:
                    clip.began = True
                self._show("speak")

            try:
                if song:
                    await self._voice.play_render(key, self._mic, mark)
                    log(f"🎵 {line}, от конца фразы до звука {self._gap(started)} с; {key.report}")
                elif isinstance(key, bytes):  # звонок будильника, крик зверя
                    await self._voice.play_pcm(key, self._mic, mark)
                else:
                    key = key or self.offline.key_for(line, voice_id or "")
                    cached = await asyncio.to_thread(self.offline.pcm, key) if key else None
                    if key == "tone":
                        await self._voice.play_pcm(station_offline.tone(line), self._mic, mark)
                    elif cached:  # заранее синтезированная — сразу, без сети
                        self._prepare()
                        await self._voice.play_pcm(self._voice.softly(cached), self._mic, mark)
                        log(f"🔊 офлайн «{key}», от конца фразы до звука {self._gap(started)} с: «{line}»")
                    else:
                        synth = await self._tell(line, voice_id, ahead, mark, started)
                        if synth is not None:
                            log(f"🔊 синтез до звука {synth:.2f} с, от конца фразы до звука {self._gap(started)} с, "
                                f"голос {voice_id or '—'}: «{line}»")
            except Exception as exc:  # noqa: BLE001
                log(f"реплика не прозвучала ({type(exc).__name__}): «{line}»")
                if not started and not clip:  # праздник и личная сводка обойдутся: «не могу говорить» — не к месту
                    await self._fallback_sound("sing_fail" if song else "tts_fail")
            finally:
                if clip:
                    clip.whole = bool(started) and not getattr(self._voice, "cut", False)
                    clip.finish()
                self._now = None
                if started and not getattr(self._voice, "cut", False) and len(line) > station_unsaid.LONG:
                    self.unsaid.forget()
                if started and not (song or isinstance(key, bytes)):
                    self.to_me.said(line)
                if self._song is key:
                    self._song = None
                self._queue.task_done()
                if self._ring and self._queue.empty() and self._ring.state != "error":
                    self._ring.idle()

    async def _tell(self, line: str, voice: str | None, ahead: "station_tts.Ahead | None", mark,
                    started) -> "float | None":
        """Сказать фразу; не прозвучала — ``None``. Сеть пропала посреди рассказа — дождаться и сказать её же: в туннеле
        терялось по фразе, и о каждой звучало «не получается говорить». Ответ в одну фразу ждать не заставляет: он
        прозвучит, когда сеть вернётся (:mod:`station_pending`), а слушать колонка тем временем может."""
        clip = bool(self._now) and isinstance(self._now[2], _PartyClip)
        for attempt in range(1, TRIES + 1):
            silent, gap = len(started), None
            try:
                gap = await self._voice.say(line, self._mic, on_sound=mark, voice=voice, ahead=ahead,
                                            fetched=self._fetched)
                if clip or not getattr(self._voice, "torn", False):
                    self.pending.told(line)
                    return gap
                broken = "оборвался на полуслове"
            except Exception as exc:  # noqa: BLE001
                hopeless = clip or attempt == TRIES or attempt > 1 and self._queue.empty()
                if hopeless or len(started) > silent or getattr(self._voice, "cut", False):
                    raise
                broken = type(exc).__name__
            if attempt == TRIES or getattr(self._voice, "cut", False):
                return gap
            ahead, there = None, await asyncio.to_thread(station_net.online)
            if not there and self._queue.empty():
                log(f"🔊 ответ не прозвучал ({broken}), сети нет — скажу, когда вернётся: «{line}»")
                self.pending.keep(station_pending.Wish(line=line, voice=voice))
                await self._fallback_sound("net_lost")
                return None
            log(f"🔊 голос не договорил ({broken}) — {'повторяю' if there else 'жду сеть'}")
            if attempt == 1 and not there:
                await self._fallback_sound("net_lost")
            until = steady() + LOST_S
            while not there and not getattr(self._voice, "cut", False) and steady() < until:
                await asyncio.sleep(1.0)
                there = await asyncio.to_thread(station_net.online)
            if getattr(self._voice, "cut", False):  # попросили замолчать, пока ждали
                return None
        raise AssertionError  # сюда не доходит: последняя попытка говорит или падает

    def _show(self, state: str) -> None:
        if self._ring and self._ring.state != "error":
            self._ring.set(state)

    def _gap(self, started: list) -> str:
        return f"{started[0] - self._t1:.2f}" if started else "—"

    async def _fallback_sound(self, key: str) -> None:
        if self._ring:
            self._ring.flash("error", 2.0)
        pcm = self.offline.pcm(key) or station_offline.tone("error")
        try:
            await self._voice.play_pcm(pcm, self._mic)
            log("🔊 синтез не ответил — сыграл запасной звук")
        except Exception as exc:  # noqa: BLE001
            log(f"запасной звук не сыграл: {type(exc).__name__}")

    def hold(self, title: str, render: "station_song.Render") -> None:
        """Песня заказана и считается; зазвучит, когда доскажет модель."""
        self._held, self._song = (title, None, render), render
        if self.diary and title.startswith("«"):  # а сказанное Химерой — слова человека, их не записываем
            self.diary.note("sang", title)

    def performing(self) -> bool:
        """Песня считается, ждёт очереди или звучит."""
        return self._song is not None

    def _queue_held(self) -> None:
        if self._held is not None:
            self._queue.put_nowait(self._held)
            self._held = None

    def hush(self, text: str) -> str:
        """«Расскажи сказку шёпотом»: ответ — шёпотом, а просьба дальше идёт без этого слова."""
        self._voice.hushed = station_whisper.asked(without_wake(text) or "") == "once"
        return station_whisper.bare(text) if self._voice.hushed else text

    def dress(self, text: str) -> str:
        """«Поздравь нас голосом Деда Мороза»: весь ответ — им, а просьба дальше идёт без этих слов."""
        self.guise, text = station_guest.borrowed(text)
        return text

    def whisper(self, on: bool) -> None:
        """Шептать до утра — или снова говорить вслух."""
        self._voice.hushed = False
        save_setting(station_whisper.SETTING, f"{station_whisper.morning(time.time()):.0f}" if on else "")
        self.speak(random.choice(station_whisper.STARTED if on else station_whisper.ENDED))

    def speak_as(self, text: str, voice: str) -> None:
        """То же, но чужим голосом: гостя (:mod:`station_guest`)."""
        self._put(text, voice, "")

    def speak(self, text: str, key: str = "", who: str = "") -> None:
        """Фраза кода (не хода модели) — в ту же очередь динамика; ``key`` — офлайн-фраза, если она уже есть, ``who`` —
        герой сказки, если говорит он. Озвучено впрок каждое её предложение — прозвучит сразу, из них."""
        whole = key or who or self.guise or self._letter is not None
        for one in not whole and self.offline.pieces(text) or [text]:
            self._put(one, who or self.voice(), key)

    def _put(self, line: str, voice: str | None, key: str) -> None:
        """Слова — в очередь динамика. Отвечаем на письмо — они уходят и на страницу, а вслух — только если просили.
        Песен и звуков это не касается: их не прочитать."""
        if self._letter is not None:
            if line not in STALLING:
                self._letter.append(line)
                self._parts += ((line, voice, key),)
            if not self._aloud:
                return
        if self.only_ready and not key and not self.offline.ready(line):
            log(f"🔇 без интернета не озвучить: {quoted(line)}")
            self.unvoiced = True
            return
        self._queue.put_nowait((line, voice if key else self.guise or voice, key))
        if self._now and self._since:  # что-то уже звучит — эту успеем озвучить
            self._prepare()

    @contextlib.contextmanager
    def letter(self, aloud: bool, who: str = ""):
        """Ответить на письмо со страницы или из чата (``who``): всё, что скажем за это время, — в список, который
        отдаём. Просили вслух — вслух и то, что выяснится позже."""
        self._letter, self._aloud, self._writer, self._parts = [], aloud, who, ()
        self._paged = 0.0 if aloud else steady()
        try:
            yield self._letter
        finally:
            self._letter, self._aloud = None, True
            self._unheard = {**self._unheard, who: () if aloud else self._parts}

    async def again(self, who: str, text: str) -> bool:
        """«На колонке»: что ``who`` ответили буквами — сказать вслух, теми же голосами; ``text`` — не последнее, а вот это.
        Нечего — ``False``."""
        parts, self._unheard = self._unheard.get(who, ()), {**self._unheard, who: ()}
        if text and text != station_page.told([line for line, *_ in parts]):
            parts = tuple((line, self.voice(), "") for line in text.splitlines() if line.strip())
        for part in parts:
            self._put(*part)
        return bool(parts)

    def at_home(self) -> bool:
        """Звучит ли ответ дома: на письмо из чата без просьбы вслух — нет."""
        return self._letter is None or self._aloud

    @property
    def writer(self) -> str:
        """Кто пишет из чата, пока отвечаем на его письмо; голосом или со страницы — неизвестно кто."""
        return self._writer if self._letter is not None else ""

    def from_page(self) -> None:
        """Просят на странице: что выяснится позже ответа, рассказать там же."""
        self._paged, self._writer = steady(), ""

    def later(self, line: str, lamp: bool = False) -> None:
        """Выяснилось уже после ответа («готово: кот на крыше»): тому, кто просил, — вслух, на страницу или в чат.
        Пылесос, который закончил в четыре утра, никого не будит. ``lamp`` — речь о лампе: в чат её можно и показать."""
        paged = self.page and steady() - self._paged < PAGED_S
        if paged and self._writer:
            self.page.chat(self._writer, line, lamp)
        elif paged or self.page and asleep(self._called):
            self.page.note(line)
        else:
            self.speak(line)

    def answer(self, asked: str, said: str) -> None:
        """Ответить на вопрос кодом — вслух и в память разговора."""
        remember_answer(self._stand, asked, said)
        self.speak(said)

    def did(self, asked: str, tool: str, args: dict, said: str, refused: str = "") -> None:
        """Код исполнил просьбу сам (или отказал: ``refused``) и ответил: модель об этом должна знать."""
        remember_deed(self._stand, asked, tool, args, said, refused)

    def forget_talk(self) -> None:
        """Память дома стёрта — забыт и разговор: в прошлых репликах записи ещё звучат."""
        self._stand.engine.reset_window("память дома стёрта")
        if self.diary:
            self.diary.forget()

    def say_offline(self, key: str) -> None:
        """Офлайн-фраза по ключу, случайным вариантом: файл есть — звучит сразу, нет — синтезом или тоном."""
        vid, text = self.offline.pick(key)
        self.speak(text or key, vid or key)

    def mull(self) -> None:
        """Хмыкнуть — если ещё тихо: ответ мог уже прийти и озвучивается."""
        if self._now is None and not self.busy():
            self.say_offline("mulls")

    def ready(self, key: str) -> bool:
        """Озвучена ли эта офлайн-фраза: без сети иначе не прозвучит."""
        return self.offline.pcm(key) is not None

    def sayable(self, text: str) -> bool:
        """Прозвучит ли это без сети: озвучено целиком или каждое предложение."""
        return self.offline.ready(text) or bool(self.offline.pieces(text))

    def tone(self, kind: str) -> None:
        if self._letter is None or self._aloud:
            self._queue.put_nowait((kind, None, "tone"))

    def sound(self, pcm: bytes, what: str, whole: bool = False) -> None:
        """Готовый звук — в ту же очередь. ``whole`` — своего имени в нём не ищем: прервёт его только кнопка."""
        self._deaf_to = what if whole else self._deaf_to
        self._queue.put_nowait((what, None, pcm))

    async def play_party(self, over, *sounds) -> None:
        """Поставить рядом цифры и поздравление. Ждать только свои звуки; уступить даже пока звучит один из них."""
        clips = []
        try:
            for line, key in sounds:
                clip = _PartyClip(key, over)
                clips.append(clip)
                self._queue.put_nowait((line, self.voice() if key is None else None, clip))
            while not over() and (left := [clip.done for clip in clips if not clip.done.done()]):
                await asyncio.wait(left, timeout=0.25)
        finally:
            current = self._now and self._now[2]
            if isinstance(current, _PartyClip) and current in clips and not current.done.done():
                self._voice.stop()
            for clip in clips:
                clip.finish(unused=clip is not current)

    async def deliver(self, line: str, until: float, asked: bool, calling=lambda: False) -> str:
        """Личная сводка из DuckSidian: прозвучала целиком — ``spoken``, не началась до ``until`` (или сейчас нельзя) —
        ``busy``, оборвали — ``failed``. Ночью — только ответ на вопрос отсюда (``asked``). «Продолжай» её не повторит и
        модель о ней не узнает: человек разрешил сказать её один раз."""
        night = not NIGHT[1] <= time.localtime().tm_hour < NIGHT[0]
        if calling() or (night or station_nap.on()) and not asked:
            return "busy"
        clip = _PartyClip(None, lambda: not clip.began and time.monotonic() > until)
        self._queue.put_nowait((line, self.voice(), clip))
        await clip.done
        return "spoken" if clip.whole else "failed" if clip.began else "busy"

    def recording(self, pcm: bytes, words: str) -> None:
        """Чей-то голос, и что он говорит: назовёт колонку — это не её зовут. Просили шёпотом — тише и он."""
        self.sound(self._voice.softly(pcm), words)

    def wordless(self) -> bool:
        """Ответ прочтут глазами — на странице или в чате, — а вслух его не будет."""
        return self._letter is not None and not self._aloud

    def wordy(self) -> bool:
        """Рассказ — одни слова: его читают на странице или шепчут. Крикам зверей в нём не место."""
        return self._voice.whispers() or self.wordless()

    def played(self):
        """Дождаться, пока доиграет всё, что в очереди."""
        return self._queue.join()

    def listen(self, on: bool) -> None:
        """Кольцо «слушаю», пока ответа ждут без имени."""
        if self._ring and on:
            self._ring.set("listen")
        elif self._ring and self._ring.state == "listen":
            self._ring.idle()

    async def trouble(self, key: str) -> None:
        """Сбой, о котором человек должен узнать: кольцо «ошибка» и фраза, что именно не так (офлайн, без сети)."""
        log(f"⚠ {key}: {self.offline.text(key)}")
        if self._ring:
            self._ring.flash("error", 2.5)
        unready = self.offline.pcm(key) is None and self._letter is None
        if unready and key in ("no_net", "no_internet", "stt_fail", "llm_fail", "stt_limited"):
            self.tone("error")  # фразы ещё нет, а сеть, скорее всего, и есть причина — тон точно прозвучит
        else:
            self.say_offline(key)
        if (key in ("no_net", "no_internet", "will_answer") and self.car and self.car.known()
                and steady() - self._hinted > HINT_S):
            if self.offline.pcm("own_words"):  # раз в час: какие слова колонка в дороге понимает и так
                self._hinted = steady()
                self.say_offline("own_words")
        await self.drain()

    def asking(self) -> bool:
        """Спросила ли колонка сама, а не моделью: «на когда поставить?», «запустить пылесос?». Второй раз — уже нет."""
        choice = getattr(getattr(self, "player", None), "choice", None)
        hailed, self.hailed = self.hailed, False
        return any([hailed, *(one.asking() for one in (self.alarms, self.vacuum, self.memory, self.mail, self.offer, self.games,
                                                       self.lists, self.call, self.place, self.car, choice) if one)])

    def closely(self) -> None:
        """На эту фразу ответят вплотную: слушать сразу, как она договорена."""
        self.silent = self._voice.hot = True

    def patience(self) -> float:
        """Сколько ждать ответа без имени: гость у трубки терпеливее, чем колонка с вопросом, а над сказкой думают дольше."""
        if self.call.on:
            return station_guest.PATIENCE_S
        return self.games and self.games.patience() or ANSWER_S

    @property
    def doing(self) -> str:
        """Чем колонка занята — как это показывает кольцо."""
        return self._ring.state if self._ring else "off"

    def busy(self) -> bool:
        return (not self._queue.empty() or self.performing() or self.partying
                or (self._voice.proc is not None and self._voice.proc.poll() is None))

    def stop(self, asked: bool = True) -> None:
        """Кнопка Алисы во время речи: оборвать реплику и всё, что стоит в очереди. Песню — и пока она считается.
        Что не дали досказать, помним: :meth:`go_on`. ``asked`` — просили замолчать, а не просто назвали по имени."""
        self.hushes += asked
        self.early.interrupted()
        if asked and self.call:
            self.call.hang_up()
        self._queue_held()
        left = [self._now] if self._now and not isinstance(self._now[2], _PartyClip) else []
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if isinstance(item[2], _PartyClip):
                item[2].finish(unused=True)  # «продолжай» — не повторять уже отменённый крик
            else:
                left.append(item)
                if isinstance(item[2], station_song.Render):
                    item[2].stop()
            self._queue.task_done()
        for speech in self._ahead.values():
            speech.drop()
        self._ahead.clear()
        if left:  # озвученное заранее звучит только целиком: досказывать его — с начала абзаца
            whole = not self._since or self.offline.ready(left[0][0])
            self.unsaid.keep(left, 0.0 if whole else steady() - self._since, self._voice.hushed)
        self._song = None
        self._voice.stop()

    def go_on(self, mistaken: bool = False) -> bool:
        """Досказать, на чём прервали. ``False`` — нечего. ``mistaken`` — прервала себя сама: имя послышалось."""
        left, hushed = self.unsaid.take()
        self.early.cut = False
        self._voice.hushed = self._voice.hushed or bool(left) and hushed
        if left and mistaken:
            (line, voice, key), *others = left
            self._deaf_to, rest = (line, "") if self.offline.ready(line) else station_unsaid.split(line, station_unsaid.MISTAKEN)
            left = [(self._deaf_to, voice, key), *([(rest, voice, key)] if rest else []), *others]
        for item in left:
            self._queue.put_nowait(item)
        return bool(left)

    def _following(self) -> bool:
        """Идёт сценарий: дела — одно за другим, а ответы на них догонят."""
        return bool(self.routines and self.routines.running)

    async def drain(self) -> None:
        self._queue_held()
        if self._following():
            return
        await self._queue.join()
        self._voice.hushed, self.guise = False, ""
        # Ход без реплики (адресовано, но `said` пуст) ничего не кладёт в очередь — `_play` не проснётся,
        # и кольцо останется в «думаю» навсегда (08.11: «Игорёк, задумался» — think висел 3 минуты).
        if self._ring and self._queue.empty() and self._ring.state != "error":
            self._ring.idle()

    def close(self) -> None:
        self._player.cancel()


#: Родные анимации кольца Алисы (прошивка колонки): ``loop`` / ``gammacorrection`` в заголовке, дальше кадры
#: «цвет1 цвет2 цвет3 мс» (hex RGB трёх диодов). Нет каталога — эффекты кольца считает код (``Ring._frame``).
LED_PATTERNS = Path(os.environ.get("RBX_LED_PATTERNS", "/system/vendor/quasar/ledpatterns"))
#: Состояние кольца → шаблон Алисы.
RING_PATTERNS = {"listen": "alice_listening", "think": "alice_thinking", "speak": "alice_speaking",
                 "connect": "connecting_to_network", "error": "error"}


def load_led_pattern(path: Path):
    """Шаблон ``.led`` → (зациклен, гамма, [((r,g,b)×3, мс)]); битый или нет файла — ``None``."""
    try:
        lines = path.read_text(encoding="ascii").split("\n")
    except (OSError, UnicodeDecodeError):
        return None
    loop = gamma = False
    frames = []
    for line in lines:
        parts = line.split()
        if not parts:
            continue
        if parts[0] in ("loop", "gammacorrection"):
            loop, gamma = loop or parts[0] == "loop", gamma or parts[0] == "gammacorrection"
            continue
        if len(parts) != 4:
            continue
        try:
            leds = tuple(tuple(int(c[i:i + 2], 16) for i in (0, 2, 4)) for c in parts[:3])
            frames.append((leds, max(10, int(parts[3]))))
        except ValueError:
            continue
    return (loop, gamma, frames) if frames else None


class Ring:
    """Кольцо из трёх RGB-диодов (``/sys/class/leds/micro:{red,green,blue}:ring{1,2,3}``): состояние колонки эффектом.

    Стиль — ``RBX_RING_STYLE`` (страница настроек, читается на каждом кадре):

    * ``color`` (по умолчанию) — эффекты кода, у каждого диода свой цвет (:data:`PALETTES`). Шифу 09.11: «три
      светодиода, а горят всегда одним цветом — нельзя разноцветно?» — у каждого диода свои R, G, B, можно.
    * ``alice`` — родные анимации Алисы (``RING_PATTERNS``), где они есть; остальное — эффекты кода.

    Микрофон выкл — ровный красный, громкость — белые диоды по уровню на 1,2 с. Яркость ``LED_BRIGHT`` из 255.
    В sysfs пишется только изменившееся."""

    #: Состояние → цвета трёх диодов (0..1). Оттенки рядом по кругу, чтобы бегущий огонёк переливался.
    PALETTES = {
        "off": ((0, 0, 0),) * 3,
        "listen": ((0, 0.35, 1), (0, 0.9, 1), (0.35, 0, 1)),  # синий · бирюзовый · фиолетово-синий
        "think": ((0.8, 0, 1), (1, 0, 0.45), (0.25, 0.1, 1)),  # фиолетовый · малиновый · индиго
        "speak": ((0, 1, 0.15), (0.45, 1, 0), (0, 0.85, 0.6)),  # зелёный · салатовый · морская волна
        "connect": ((1, 1, 1), (0.4, 0.7, 1), (1, 1, 1)),
        "call": ((0, 1, 0.3), (0, 0.55, 1), (0, 1, 0.3)),  # разговор по телефону: зелёный с голубым
        "muted": ((1, 0, 0),) * 3,
        "nap": ((0, 0, 0),) * 3,  # спит: темно, как и в покое, но лицо в рамке закрывает глаза
        "error": ((1, 0, 0), (1, 0.35, 0), (1, 0, 0)),
    }
    #: Цвет состояния для экрана без анимации (один на всё кольцо) — первый цвет палитры.
    COLORS = {state: colors[0] for state, colors in PALETTES.items()}
    FPS = 12
    #: Кому ещё знать о новом состоянии (``station_face.Together.notice``).
    follower = None

    def __init__(self, mic: Mic | None) -> None:
        self._mic = mic
        self.state = "off"
        self._warned = False
        self._last: dict = {}
        self._override: tuple | None = None  # (rgb, сколько диодов, до какого времени) — громкость
        self._since = time.monotonic()
        self._patterns = {state: load_led_pattern(LED_PATTERNS / f"{name}.led")
                          for state, name in RING_PATTERNS.items()}
        found = [s for s, p in self._patterns.items() if p]
        log(f"кольцо: анимации Алисы — {', '.join(found) or 'нет (эффекты кода)'}")
        try:
            self._task = asyncio.get_running_loop().create_task(self._run())
        except RuntimeError:  # без цикла (тесты, --say) — без анимации
            self._task = None

    def _led(self, color: str, i: int, value: int) -> None:
        key = (color, i)
        if self._last.get(key) == value:
            return
        try:
            with open(f"/sys/class/leds/micro:{color}:ring{i}/brightness", "w") as led:
                led.write(str(value))
            self._last[key] = value
        except OSError as exc:
            if not self._warned:
                log(f"LED недоступны: {exc}")
                self._warned = True

    def _show(self, leds) -> None:
        """Три цвета ``(r, g, b)`` 0..255 — на диоды, с яркостью ``LED_BRIGHT``."""
        k = max(0, min(255, LED_BRIGHT)) / 255
        for i, rgb in enumerate(leds, start=1):
            for color, value in zip(("red", "green", "blue"), rgb):
                self._led(color, i, int(value * k))

    def _frame(self, t: float) -> list:
        """Запасной эффект кода: яркость (0..1) трёх диодов в момент ``t`` от начала состояния."""
        import math  # noqa: PLC0415

        if self.state == "listen":
            k = 0.25 + 0.75 * (0.5 - 0.5 * math.cos(2 * math.pi * t / 1.6))
            return [k, k, k]
        if self.state in ("think", "connect", "call"):
            head = (t / (1.6 if self.state == "call" else 0.9) * 3) % 3  # огонёк обходит три диода за 0,9 с
            return [max(0.12, 1 - min(abs(i - head), 3 - abs(i - head))) for i in range(3)]
        if self.state == "speak":
            k = 0.45 + 0.55 * (0.5 - 0.5 * math.cos(2 * math.pi * t / 0.7))
            return [k, k, k]
        return [1.0, 1.0, 1.0] if self.state in ("muted", "error") else [0.0, 0.0, 0.0]

    def _pattern_frame(self, pattern, t: float):
        """Кадр шаблона Алисы в момент ``t``; шаблон без ``loop`` кончился — ``None``."""
        loop, gamma, frames = pattern
        total = sum(ms for _, ms in frames) / 1000
        if not loop and t >= total:
            return None
        t = t % total
        for leds, ms in frames:
            t -= ms / 1000
            if t < 0:
                return tuple(tuple(int(255 * (v / 255) ** 2.2) for v in rgb) for rgb in leds) if gamma else leds
        return frames[-1][0]

    async def _run(self) -> None:
        while True:
            now = time.monotonic()
            wait = 1 / self.FPS
            if self._override and now < self._override[2]:
                rgb, lit, _ = self._override
                self._show([tuple(255 * c for c in rgb) if i < lit else (0, 0, 0) for i in range(3)])
            else:
                self._override = None
                alice = os.environ.get("RBX_RING_STYLE", "color").strip().lower() == "alice"
                pattern = self._patterns.get(self.state) if alice else None
                frame = self._pattern_frame(pattern, now - self._since) if pattern else None
                if frame is not None:
                    self._show(frame)
                    wait = 0.04  # кадры Алисы — по 40 мс
                elif pattern is not None:  # одноразовый шаблон (ошибка) кончился
                    self.idle()
                else:
                    colors = self.PALETTES.get(self.state, self.PALETTES["off"])
                    if alice:  # стиль Алисы: эффекты кода одним цветом, как раньше
                        colors = (colors[0],) * 3
                    self._show([tuple(int(255 * c * k) for c in rgb)
                                for rgb, k in zip(colors, self._frame(now - self._since))])
                    if self.state in ("off", "muted", "nap"):
                        wait = 0.2  # без анимации — реже просыпаться
                    if self.state == "nap" and not station_nap.on():  # утро
                        self.idle()
            await asyncio.sleep(wait)

    def set(self, state: str) -> None:
        if state != self.state:
            self._since = time.monotonic()
            if self.follower:
                self.follower(state)
        self.state = state
        if self._task is None:
            rgb = self.COLORS.get(state, (0, 0, 0))
            self._show([tuple(255 * c for c in rgb)] * 3)

    def idle(self) -> None:
        muted = self._mic is not None and self._mic.user_muted
        self.set("muted" if muted else "nap" if station_nap.on() else "off")

    def flash(self, state: str, seconds: float = 3.0) -> None:
        """Показать состояние на время (итог смены Wi-Fi) и вернуть покой."""
        self.set(state)
        asyncio.get_running_loop().call_later(seconds, self.idle)

    def level(self, volume: int) -> None:
        """Громкость белым: 1–3 диода по уровню на 1,2 с, потом — прежний эффект."""
        lit = 1 + round(2 * (volume - VOL_MIN) / (VOL_MAX - VOL_MIN))
        self._override = ((1, 1, 1), lit, time.monotonic() + 1.2)


class Keys:
    """Кнопки колонки: поток читает ``/dev/input/event0,1`` и отдаёт код нажатия в цикл asyncio.

    ``on_hold`` — удержание дольше порога (value 2 автоповтор ядро шлёт, пока палец не отпущен; value 0 —
    отпустили). Короткое нажатие идёт в ``handler``, как раньше.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop, handler, on_hold=None, hold_s: float = 0.0) -> None:
        self._loop, self._handler, self._on_hold = loop, handler, on_hold
        self._hold_s = hold_s
        self._last = 0.0
        self._down: dict = {}
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        import select  # noqa: PLC0415
        import struct  # noqa: PLC0415

        fds = [os.open(f"/dev/input/event{i}", os.O_RDONLY) for i in (0, 1)]
        while True:
            ready, _, _ = select.select(fds, [], [])
            for fd in ready:
                data = os.read(fd, 16 * 16)
                for off in range(0, len(data) - 15, 16):
                    _sec, _usec, typ, code, value = struct.unpack_from("IIHHi", data, off)  # input_event armhf
                    if typ == 1 and value == 1:
                        self._press(code)
                    elif typ == 1 and value == 0:
                        self._release(code)
                    elif typ == 1 and value == 2:
                        self._repeat(code)

    def _press(self, code: int) -> None:
        now = time.monotonic()
        if now - self._last < KEY_GUARD_S and code not in self._down and code != KEY_MUTE:
            return  # пара сенсорных кнопок в одну метку — второе нажатие не считаем; микрофон же кнопка уже выключила
        self._last = now
        self._down[code] = now
        self._loop.call_soon_threadsafe(self._handler, code)

    def _release(self, code: int) -> None:
        self._down.pop(code, None)

    def _repeat(self, code: int) -> None:
        """Автоповтор ядра: палец всё ещё на кнопке. Порог перейдён — один раз, не на каждом повторе."""
        started = self._down.get(code)
        if started is None or self._on_hold is None or self._hold_s <= 0:
            return
        if time.monotonic() - started < self._hold_s:
            return
        self._down.pop(code, None)  # второй раз за то же удержание не зовём
        self._loop.call_soon_threadsafe(self._on_hold, code)


def click() -> None:
    """Короткий щелчок (тот же звук, что «услышал») — отклик кнопки."""
    play_click()


class Buttons:
    """Кнопки: громкость ±, «микрофон выкл», кнопка Алисы (во время речи — стоп, иначе — слушать без вейка)."""

    def __init__(self, mic: Mic, ring: Ring, live: LiveOut, auth=None) -> None:
        self._mic, self._ring, self._live, self.auth = mic, ring, live, auth
        self.armed_until = 0.0
        self.doubted = 0.0  # когда окно открыло имя, услышанное поверх своего голоса: оно могло и послышаться
        self.hfp = None  # звонок: кнопка Алисы принимает/сбрасывает (station_hfp)
        self.bug = None  # удержание кнопки: завести баг (ставится в start_setup)
        self.improv = None  # Wi-Fi с телефона (там же): после каждого отключения объявляется заново
        self.talking: Callable[[], bool] = lambda: False  # говорят ли сейчас и разобрано ли сказанное (ставит serve)
        self._reminder: asyncio.TimerHandle | None = None
        self._told_deaf = float("-inf")  # когда сказано, что микрофон выключен
        STATION_STATE["mic_muted"] = self.deaf()

    def on_key(self, code: int) -> None:
        if self.auth is not None:
            # окно настройки (Improv по Bluetooth, страница) — любой кнопкой: важно, что человек рядом с колонкой;
            # 07.11 Шифу искал «авторизационную кнопку» и нажал микрофон
            self.auth.grant()
        alarms = getattr(self._live, "alarms", None)
        if alarms and alarms.ringing:  # спросонья попадают в любую
            alarms.heard(button=True)
            self._live.stop()
            log("🔘 звонок остановлен кнопкой")
            if code != KEY_MUTE:  # а эта уже выключила микрофон: промолчать — и колонка до вечера глухая
                return
        if code in (KEY_VOL_UP, KEY_VOL_DOWN):
            self.louder(VOL_STEP if code == KEY_VOL_UP else -VOL_STEP)
        elif code == KEY_MUTE:
            self._mic.cut, self._mic.hushed = not self._mic.cut, False
            self._mic_changed()
            # голосом, а не только красным кольцом: днём кольцо плохо видно (Шифу 09.11: «непонятно, что произошло»)
            if self._mic.cut:
                if self._live.busy():  # письмо читали ещё полминуты, и лишь потом колонка сказала, что её выключили
                    self._live.stop(asked=False)
                self.say_deaf()
                self._reminder = asyncio.get_running_loop().call_later(REMIND_S, self._remind)
            else:
                rouse()
                self._live.say_offline("mic_on")
        elif code == KEY_ACTION:
            self._action()

    def deaf(self) -> bool:
        """Микрофон выключен — кнопкой или со страницы: сказанного колонка не услышит."""
        return bool(getattr(self._mic, "cut", False) or getattr(self._mic, "hushed", False))

    def say_deaf(self, asked: bool = False) -> None:
        """Сказать, что микрофон выключен и как его включить. Только что сказано — промолчать, если не спросили."""
        if asked or steady() - self._told_deaf > JUST_TOLD_S:
            self._told_deaf = steady()
            self._live.say_offline("mic_off")

    def found_cut(self) -> None:
        """С микрофона ни звука: выключили его, пока мы не видели, — до запуска или пока перезапускались."""
        self._mic.cut = True
        self._mic_changed()
        if not nobody_waits():
            self.say_deaf()

    def _remind(self) -> None:
        if self.deaf() and getattr(getattr(self._live, "car", None), "here", False) and not self._live.busy():
            self.say_deaf()

    def mute(self, on: bool) -> bool:
        """Не слушать или слушать снова — со страницы. Слушает ли теперь: выключенный кнопкой отсюда не включить."""
        self._mic.hushed = on
        if not on:
            rouse()
        self._mic_changed()
        return not self.deaf()

    def _mic_changed(self) -> None:
        if self._reminder:
            self._reminder.cancel()
        STATION_STATE["mic_muted"] = self.deaf()
        self._mic.flush()
        if not self._live.busy():
            self._ring.idle()
        log(f"🔘 микрофон {'выключен' if self.deaf() else 'включён'}")

    def louder(self, step: int) -> None:
        """Прибавить громкости или убавить. Прежняя — из общего состояния: голосом её мог поменять ``set_volume``."""
        volume = set_volume(STATION_STATE["volume"] + step)
        self._ring.level(volume)
        player = getattr(self._live, "player", None)
        if not self._live.busy() and not (player and player.sounding):  # играет — громкость и так слышна
            self._click()
        log(f"🔘 громкость {volume}")

    def on_hold(self, code: int) -> None:
        """Удержание любой кнопки дольше порога: завести баг. Короткое нажатие сюда не приходит."""
        if self.bug is not None:
            self.bug(code)

    def _action(self) -> None:
        hfp = self.hfp
        if hfp is not None and (hfp.ringing or hfp.in_call):
            asyncio.ensure_future(hfp.press())
            log(f"🔘 звонок: {'сброс' if hfp.in_call else 'принять'}")
            return
        if rouse():
            log("😴 разбудили кнопкой")
        if self._live.busy():
            self._live.stop()
            log("🔘 стоп: речь оборвана кнопкой")
            return
        player = getattr(self._live, "player", None)
        if player and player.playing:
            player.pause()
            log("🔘 передача на паузе")
        if self._mic.hushed:  # выключен со страницы — включить можем и сами
            self.mute(False)
        if self.deaf():  # нажал «слушай» — пусть знает, почему не слышит: 30.12 кнопка молчала, и он снял питание
            self.say_deaf(asked=True)
        else:
            self.armed_until, self.doubted = steady() + ARM_S, 0.0
            self._click()
            self._ring.set("listen")
            asyncio.get_running_loop().call_later(ARM_S, self._disarm)
            log(f"🔘 слушаю без вейка {ARM_S:.0f} с")

    def _click(self) -> None:
        """Щелчок отклика при заглушённом микрофоне: свой звук не должен уйти в VAD и облачный STT (07.11: каждый
        щелчок давал пустое распознавание)."""
        self._mic.muted = True
        click()

        def unmute() -> None:
            self._mic.flush()
            if not self._live.busy():
                self._mic.muted = False

        asyncio.get_running_loop().call_later(0.5, unmute)

    def _disarm(self) -> None:
        if self.armed() or self._ring.state != "listen":
            return
        if self.talking():  # погасить кольцо посреди ответа — сказать «не слушаю»
            asyncio.get_running_loop().call_later(0.5, self._disarm)
        else:
            self._ring.idle()

    def armed(self, since: "float | None" = None) -> bool:
        """Идёт окно «слушаю без вейка» (кнопка, голое имя, «Слушаю.»). ``since`` — шло ли оно, когда заговорили: пока
        ответ договаривают, а облако его разбирает — в машине по пятнадцать секунд, — окно кончается."""
        return (steady() if since is None else since) < self.armed_until

    def arm(self, ring: "Ring | None" = None, seconds: float = ARM_S) -> None:
        """Окно без вейка без щелчка: следующая фраза адресована колонке, и команды кода (обновись, пожалуйся)
        в ней работают — 08.11 «Игорёк» … «проверь обновления» ушло модели, и та ответила «не могу» (#13)."""
        self.armed_until, self.doubted = steady() + seconds, 0.0
        ring = ring or self._ring
        ring.set("listen")
        asyncio.get_running_loop().call_later(seconds, self._disarm)

    def address(self, text: str, armed: bool) -> str:
        """Фраза после кнопки Алисы (``armed``) адресована колонке: без вейка код подставляет его сам."""
        if not text or not armed:
            return text
        self.armed_until = 0.0
        if any(w in text.lower() for w in WAKE_WORDS):
            return text
        return f"Игорёк, {text}"


async def file_bug_from_button(code: int, reporter=None) -> None:
    """Удержание кнопки колонки: тот же сценарий, что «Завести баг» на странице, с хвостом лога на этот момент. Нет
    токена — готовое письмо разработчикам ляжет на страницу (``reporter``).

    Сеть — в потоке, чтобы не держать цикл. Ошибку не глотаем: строка ``📮`` в логе скажет, вышло или нет.
    """
    import station_setup as setup  # noqa: PLC0415

    token = os.environ.get("GH_ISSUE_TOKEN", "").strip()
    if not token:
        try:
            token = setup.read_env(KEYS).get("GH_ISSUE_TOKEN", "").strip()
        except OSError:
            token = ""
    log(f"🔘 удержание {setup.BUG_HOLD_S:.0f} с (кнопка {code}) — завожу баг, прикладываю хвост лога")
    if not token and reporter:
        await asyncio.to_thread(reporter.file, "Держали кнопку на колонке: что-то пошло не так.")
        return
    note, url = await asyncio.to_thread(setup.file_bug_from_hold, setup.LOG_PATH, BASE, token)
    log(f"📮 {note}" + (f" {url}" if url else ""))


async def start_setup(stand, mic: Mic, ring: Ring, buttons: "Buttons", page=None) -> None:
    """Improv Wi-Fi по Bluetooth и страница настроек (``station_setup``); сбой одного не роняет хост."""
    import station_setup as setup  # noqa: PLC0415

    auth = setup.Auth()
    buttons.auth = auth
    buttons.bug = lambda code: asyncio.get_running_loop().call_soon(
        lambda: asyncio.ensure_future(file_bug_from_button(code, getattr(stand, "rbx_reporter", None))))
    for name, value in (("RBX_WAKE", ",".join(WAKE_WORDS)), ("RBX_VOLUME", VOLUME), ("RBX_LED", str(LED_BRIGHT)),
                        ("RBX_RING_STYLE", "color")):
        os.environ.setdefault(name, value)  # форма страницы показывает то, что сейчас в силе

    def on_saved(new: dict, keys: list) -> bool:
        """Сохранили на странице. Ключи, имя и голос беседа берёт при запуске: сменились — запуск новый. До v0.4 новое
        имя ядро не узнавало, а голос, выбранный раньше словами, возвращался поверх выбранного на странице."""
        global LED_BRIGHT
        anew = bool(keys) or new["RBX_WAKE"] != ",".join(WAKE_WORDS) or (
            new.get("RBX_VOICE", "") != os.environ.get("RBX_VOICE", ""))
        zone, light = os.environ.get("RBX_TZ"), getattr(stand, "rbx_light", None)
        os.environ.update(new)
        if set_timezone() != zone and light:
            light.new_timezone()
        LED_BRIGHT = int(new["RBX_LED"])
        set_volume(int(new["RBX_VOLUME"]))
        ring.idle()
        if anew:
            asyncio.get_running_loop().call_later(1.0, restart_self, mic, "новые ключи, имя или голос")
        return anew

    def wifi_tried(outcome: str) -> None:
        wifi_done(outcome, ring, mic, buttons._live)  # noqa: SLF001

    def joined(why: str) -> None:
        """Словами кода новое устройство слушается уже сейчас, а тул о нём модель получит после перезапуска. Итог на
        странице прежде успеют увидеть."""
        loop.call_soon_threadsafe(loop.call_later, 2 * setup.AGAIN_S, restart_self, mic, why)

    loop, vacuum, tv = asyncio.get_running_loop(), getattr(stand, "rbx_vacuum", None), getattr(stand, "rbx_tv", None)
    chat = getattr(stand, "rbx_chat", None)

    # страница первой и Improv под тайм-аутом: 09.11 BlueZ не ответил на регистрацию Improv (после перезапусков
    # bluealsa для звонков), ``await improv.start()`` повис — и вместе с ним страница, приветствие и весь слух колонки
    try:
        await setup.SettingsServer(SETTINGS, KEYS, auth, on_saved, log,
                                   prompts=station_prompts(setup),
                                   on_prompt=lambda: asyncio.get_running_loop().call_later(
                                       1.0, restart_self, mic, "промпт"),
                                   on_wifi=wifi_tried,
                                   page=page, memory=getattr(stand, "rbx_memory", None),
                                   vacuum=vacuum and station_vacuum_page.VacuumPage(
                                       vacuum, log, lambda: joined("подключён пылесос")),
                                   tv=tv and station_tv_page.TvPage(tv, log, lambda: joined("подключён телевизор")),
                                   mail=getattr(stand, "rbx_mail", None),
                                   telegram=chat and station_telegram_page.TelegramPage(chat),
                                   voices=station_stand.voices()).start()
    except OSError as exc:
        log(f"⚙ страница настроек не поднялась: {exc}")
    buttons.improv = await start_improv(setup, auth, ring, wifi_tried)


async def start_improv(setup, auth, ring: "Ring", wifi_tried) -> "object | None":
    """Wi-Fi с телефона по Bluetooth. Не поднялся — ``None``, остальное работает."""
    def identify() -> None:
        click()
        ring.set("listen")
        asyncio.get_running_loop().call_later(1.5, ring.idle)

    improv = setup.Improv(auth, identify, log, wifi_tried)
    try:
        await asyncio.wait_for(improv.start(), IMPROV_START_S)
        return improv
    except asyncio.TimeoutError:
        log(f"📶 Improv не ответил за {IMPROV_START_S:.0f} с — без Wi-Fi по Bluetooth, остальное работает")
    except Exception as exc:  # noqa: BLE001
        log(f"📶 Improv не поднялся: {type(exc).__name__}: {exc}")
    return None


def wifi_done(outcome: str, ring: "Ring", mic: Mic, live: "LiveOut") -> None:
    """Итог смены сети: кольцо цветом и голосом; удача — перезапуск, чтобы факты устройства взяли новый адрес."""
    ring.flash("speak" if outcome == "joined" else "muted")
    live.say_offline(f"wifi_{outcome}")
    if outcome == "joined":
        asyncio.get_running_loop().call_later(4.0, restart_self, mic, "сеть Wi-Fi", False)


def wordless_tail(ring: "Ring | None", result, buttons: "Buttons | None" = None) -> bool:
    """Ход без слов (ядро: ``Addressed("", BARE_WAKE)`` — голое «Игорёк»): показать, что продолжаем слушать.

    08.11 Шифу: «на Игорька он булькает, но молчит» — кольцо гасилось сразу после earcon, и человек
    не понимал, ждут его или нет. Отвечать голосом на голое имя не надо (в ядре это штатный пустой ход),
    но кольцо должно держать «слушаю» столько же, сколько кнопка (``ARM_S``). Крик зверя — тоже без слов, но это уже
    ответ: ждать после него нечего.
    """
    if ring is None or not result.addressed or result.said or result.acted:
        return False
    if buttons is not None:
        buttons.arm(ring)  # и фраза следом без имени — колонке (с командами кода), а не только кольцо
        return True
    ring.set("listen")
    asyncio.get_running_loop().call_later(ARM_S, ring.idle)
    return True


def expect_answer(buttons: "Buttons", ring: "Ring | None", seconds: float = ANSWER_S) -> None:
    """Колонка спросила: ответ на это говорят без имени. Микрофон выключен — сказать: ждать молча нечего."""
    if buttons.deaf():
        buttons.say_deaf()
        return
    buttons.arm(ring, seconds)
    log(f"🎤 колонка спросила — ответ жду без имени {seconds:.0f} с")


async def finish_turn(live: "LiveOut", mic: Mic, ring: "Ring | None", result, buttons: "Buttons | None",
                      asks: bool = False) -> None:
    """Конец хода: дать договорить и убрать из микрофона свой голос — если он был. ``asks`` — колонка задала вопрос:
    ответ на него говорят без имени.

    23.12 на ``10.1.1.13``: «Игорёк… включи музыку» — после имени человек переводит дух, 0,8 с тишины кончают фразу,
    и ход «без слов» идёт над одним именем. Просьба тем временем уже лежит в очереди микрофона, а очередь после хода
    чистилась всегда: из девяти таких просьб целиком дошла одна, пять пропали. Своего звука в ходе без слов нет,
    кроме щелчка (:func:`own_click`), — в очереди только человек, и чистить её нельзя."""
    await live.drain()
    if wordless_tail(ring, result, buttons):
        log(f"🎤 ход без слов — слушаю дальше {ARM_S:.0f} с")
        return
    mic.flush()
    if asks and buttons is not None:
        expect_answer(buttons, ring, live.patience())


async def serve_setup_only() -> None:
    """Ключей STT нет. Колонка сама говорит, чего ей не хватает (:mod:`station_first`), берёт Wi-Fi с телефона и держит
    страницу: ключ впишут там, и процесс перезапустится."""
    import station_setup as setup  # noqa: PLC0415

    loop, auth, ring = asyncio.get_running_loop(), setup.Auth(), Ring(None)
    opus = station_opus.Opus(BASE, log)
    for name, value in (("RBX_WAKE", ",".join(WAKE_WORDS)), ("RBX_VOLUME", VOLUME), ("RBX_LED", str(LED_BRIGHT))):
        os.environ.setdefault(name, value)  # форма показывает то, что сейчас в силе

    async def address() -> str:
        return setup.wpa_status(await setup.wpa("status")).get("ip_address", "")

    async def play(words: tuple) -> None:
        words = words or station_first.lines(await address())
        pcm = await asyncio.to_thread(station_first.sound, BASE, words, opus.open)
        log(f"👋 первый день: {' '.join(words)}")
        if pcm:
            player = subprocess.Popen(aplay_cmd(), stdin=subprocess.PIPE)
            try:
                await wait_player(player, pcm, len(pcm) / (2 * TTS_RATE) + PLAY_SLACK_S, "первые слова")
            finally:
                stop_player(player, "перебили")  # договорил — уже вышел сам

    teller = station_first.Teller(play)

    def pressed(_code: int) -> None:
        """Любая кнопка открывает окно настройки. Страница уже открыта — значит, жмут, чтобы сохранить."""
        auth.grant()
        teller.say(*["save"] * (steady() - page.opened < station_first.READING_S))

    def wifi_tried(outcome: str) -> None:
        ring.flash("speak" if outcome == setup.JOINED else "muted")
        teller.say(*[f"wifi_{outcome}"] * (outcome != setup.JOINED))

    def on_saved(new: dict, keys: list) -> bool:
        os.environ.update(new)
        set_timezone()
        volume = int(new.get("RBX_VOLUME", VOLUME))
        subprocess.run(["amixer", "-q", "sset", "Master", str(volume)], check=False)
        if keys:
            log("⚙ ключи сохранены — перезапуск")
            asyncio.ensure_future(leave())
        return bool(keys)

    async def leave() -> None:
        """Ключи читает только новый процесс. Сперва — ответ странице: без него человек видит ошибку."""
        await asyncio.sleep(1.0)
        await asyncio.wait({teller.say("saved")})
        start_anew()

    page = setup.SettingsServer(SETTINGS, KEYS, auth, on_saved, log, prompts=station_prompts(setup),
                                on_wifi=wifi_tried, voices=station_stand.voices())
    try:
        await page.start()
    except OSError as exc:
        log(f"⚙ страница настроек не поднялась: {exc}")
        return
    Keys(loop, pressed)
    ring.set("connect")
    station_pulse.keep(loop)
    await start_improv(setup, auth, ring, wifi_tried)
    if os.environ.get("RBX_NET_GUARD", "1") != "0":
        await setup.bring_networks_back(log)
        await asyncio.to_thread(station_door.shut, log)
    for _ in range(10):  # после включения сеть находится не сразу
        if await address():
            break
        await asyncio.sleep(2)
    teller.say()
    await asyncio.Event().wait()


def station_prompts(setup):
    """Промпт колонки: свои копии в ``BASE/prompts`` (persona.txt, station_extra.txt); заводская персона — в коде."""
    return setup.Prompts(BASE / "prompts")


#: Абсолютный путь хоста: ``main`` уходит в каталог ядра (``os.chdir(CORE)``), и относительный ``sys.argv[0]`` после
#: ``execv`` не находился (07.11: rc=2, хост поднимал только init-цикл через 10 с).
SELF = str(Path(__file__).resolve())


def start_anew() -> None:
    """Этот же процесс — с начала. Просил человек: он ждёт, что колонка отзовётся, хоть бы и ночью."""
    os.environ[AWAITED] = "1"
    os.execv(sys.executable, [sys.executable, "-X", "utf8", "-u", SELF] + sys.argv[1:])


def restart_self(mic: Mic, why: str = "сменились ключи", announce: bool = True) -> None:
    """Перезапуск хоста тем же процессом (init-цикл не считает это падением): новые ключи, промпт, версия.

    ``announce`` — сказать «Перезапускаюсь» офлайн-фразой (у обновления своя фраза — там ``False``)."""
    log(f"⚙ перезапуск хоста: {why}")
    mic.close()
    opus = station_opus.Opus(BASE, log)  # фразы сжаты: без него «Перезапускаюсь» с 30.12 не звучало
    pcm = station_offline.OfflinePhrases(OFFLINE_DIR, log, opus=opus).pcm("restarting") if announce else None
    if pcm:
        subprocess.run(aplay_cmd(), input=pcm, check=False, timeout=15)
    start_anew()


def main() -> int:
    station_heap.thrifty()  # раньше всего: пока потоков нет
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--say", default="", help="только синтез текста в динамик")
    ap.add_argument("--selftest", nargs="?", const="Робот, который час?", default=None, help="фраза самопроверки")
    ap.add_argument("--turn", default="", help="один ход по тексту (без микрофона), звук живой")
    ap.add_argument("--db", default="", help="постоянная e2e-память колонки")
    ap.add_argument("--workdir", default="/tmp/rbx_station", help="каталог стенда")
    args = ap.parse_args()
    import station_setup  # noqa: PLC0415
    import station_update  # noqa: PLC0415

    def update_token() -> str:
        env = station_setup.read_env(CORE / station_update.CORE_ENV)
        return os.environ.get("GITHUB_TOKEN", env.get("GITHUB_TOKEN", "")).strip().strip("'\"")

    updater = station_update.Updater(BASE, update_token, log)
    changed = updater.sync_core()
    sys.dont_write_bytecode = updater.cramped()  # старт без кешей дольше на пять секунд, зато место цело
    if changed:
        station_update.OK_MARK.unlink(missing_ok=True)
    try:
        return run_host(args)
    except (Exception, SystemExit):
        if changed and not station_update.OK_MARK.exists():
            os.chdir(BASE)
            updater.restore_core()
        raise


def run_host(args: argparse.Namespace) -> int:
    station_net.PACE.tell = log
    station_net.remember_names(log)
    station_net.mind_dead_lines()
    station_net.remember_speed()
    os.makedirs(args.workdir, exist_ok=True)
    os.chdir(CORE)
    load_env()
    subprocess.run(["amixer", "-q", "sset", "Master", str(STATION_STATE["volume"])], check=False)
    try:
        voice = Voice()
    except SystemExit as exc:  # ключа STT нет: диалога не будет, но страницу для ввода ключа отдаём
        log(f"⚙ {exc} — поднимаю только страницу настроек")
        asyncio.run(serve_setup_only())
        return 0
    if args.say:
        log(f"синтез {asyncio.run(voice.say(args.say)):.2f} с")
    elif args.turn:
        asyncio.run(one_turn(voice, args))
    elif args.selftest is not None:
        asyncio.run(selftest(voice, args.selftest))
    else:
        asyncio.run(serve(voice, args))
    return 0


if __name__ == "__main__":
    sys.exit(main())
