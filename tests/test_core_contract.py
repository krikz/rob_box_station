"""Контракт хоста с ядром диалога по пину ``scripts/core_ref.txt``.

Хост колонки держится за внутренности ядра: дописывает тулы в каталог, собирает из его частей беседу
(``station_stand``). Ядро живёт в своём репозитории и меняется без оглядки на колонку. Этот тест собирает бандл ядра
тем же ``tools/build_core.py``, что и релиз, строит беседу настоящим ``station_host.make_stand`` и сверяет то, на что
хост опирается. Ключи провайдеров — заглушки, сети нет. Ходы сухие: вместо модели заглушка по сценарию, а мост
команд, срез тулов и исполнитель — настоящие; так видно, что тулы хоста модели отданы и вызов доходит до хоста.

Запуск — когда задан чекаут ядра с тегом пина и стоят библиотеки ядра (``httpx``, ``PyYAML``, ``certifi``)::

    RBX_CORE_REPO=../rob_box_dialog_core python -m pytest tests/test_core_contract.py -q

Без ``RBX_CORE_REPO`` тесты пропускаются. В CI это задача ``core-contract`` (``.github/workflows/tests.yml``) —
с библиотеками тех же версий, что в рунтайме колонки (``tools/runtime.lock``); там стоит ``RBX_CONTRACT_REQUIRED=1``,
и пропуск считается провалом: зелёная галочка за тест, который не запускался, хуже красной.

Другой тег вместо пина — ``RBX_CORE_REF=v0.7.36``: проверить подъём ядра до того, как менять ``core_ref.txt``.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from singing_kit import ON_LINUX, kit

ROOT = Path(__file__).resolve().parents[1]
PIN = (ROOT / "scripts" / "core_ref.txt").read_text(encoding="utf-8").split()[0]
#: Тулы, без которых колонка не колонка: время, поиск, память, громкость, свой статус.
REQUIRED_TOOLS = {"get_current_time", "search_web", "memory_save", "set_volume", "get_robot_status",
                  "get_battery_level"}
#: Тулы хоста: будильник, лампа, жалоба и звонок — всегда, пылесос и телевизор — если подключены, пение — если комплект
#: цел (на Windows подмена программы не запускается).
HOST_TOOLS = ["alarm", "car", "chimera_perform", "forget_record", "home_city", "home_list", "lamp", "letter_to_crew",
              "mood",
              "phone_call", "play", "report_issue", "routine", "tv", "vacuum"]
if os.name != "nt":
    HOST_TOOLS = sorted([*HOST_TOOLS, "chimera_say", "sing"])
#: Движение, лицо, камера, музыка — владельцев у колонки нет (ADR-0160 §8 К3): модель этих тулов видеть не должна.
#: Поиска по памяти — тоже: все записи и так перед ней.
FORBIDDEN_TOOLS = {"navigate_to_waypoint", "move_direction", "stop_navigation", "play_animation", "people_list",
                   "get_perception_context", "request_music", "dj_set", "play_sound", "memory_search", "memory_context",
                   "memory_forget", "later", "power_off"}

#: Выполняется отдельным интерпретатором: хост при импорте ставит пути ядра в ``sys.path`` по ``RBX_BASE``.
PROBE = r'''
import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

base = Path(os.environ["RBX_BASE"])
sys.path.insert(0, os.environ["RBX_SCRIPTS"])
import station_host as sh
import station_setup as setup

lines = []
sh.log = lines.append
os.makedirs(base / "work", exist_ok=True)
os.chdir(sh.CORE)  # как run_host

# Модель — заглушка по сценарию, но за НАСТОЯЩИМ мостом команд ядра: цепочку провайдеров собирает оно само,
# подменяется только провайдер.
import rob_box_harness.core.assembly as assembly
from rob_box_llm.provider import LLMMessage, LLMResponse, ProviderCapabilities, ToolCall
from rob_box_llm.providers.fake import FakeLLMProvider

asked, script, about_face, shown, schemas = [], [], [], [], {}


async def on_complete(msgs, tools, settings):
    asked.append([tool["function"]["name"] for tool in tools])
    schemas.update({tool["function"]["name"]: tool["function"]["parameters"]["properties"] for tool in tools})
    shown[:] = [str(message.content) for message in msgs]
    about_face.extend(re.findall(".{0,80}expression.{0,40}", str([msgs, tools])))
    if not script:
        raise AssertionError(f"модель позвали больше раз, чем в сценарии: {shown[-2:]}")
    return LLMResponse(content="", tool_calls=(script.pop(0),), finish_reason="tool_calls")


fake = FakeLLMProvider(on_complete=on_complete, name="deepseek",
                       capabilities=ProviderCapabilities(tools=True, tool_choice=True))
assembly.build_llm_chain = lambda spec: spec.wrap_provider(fake)

# Записано до v0.4: номер собеседника колонка тогда выдумывала при каждом запуске.
from rob_box_dialog_host.voice_memory import VoiceMemory

memory = base / "memory.db"
old = VoiceMemory(str(memory), ollama_base_url="http://127.0.0.1:9", ollama_timeout=0.2)
old.save_fact("В доме живёт кот Батон", speaker_id="36a9d254")
old.close()
(base / "vacuum.json").write_text(json.dumps(
    {"device": 1, "host": "127.0.0.1", "token": "0" * 32, "model": "dreame.vacuum.mc1808", "name": "Пылесос"}))
(base / "tv.json").write_text(json.dumps({"key": ["f", "3"], "host": "127.0.0.1", "name": "DQ08"}))
(base / "lamp.json").write_text(json.dumps({"url": "http://127.0.0.1:9", "version": "0.4.0"}))
stand = sh.make_stand(argparse.Namespace(db=str(memory), workdir=str(base / "work"), turn="", say="", selftest=None))


class Phone:
    # Телефон-заглушка: что хост попросил набрать.
    def __init__(self):
        self.asked = []

    async def handle(self, phrase):
        self.asked.append(phrase)
        return "Звоню: Кир."


class Live:
    # Динамик-заглушка: что сказано, что спето и кто кричал.
    def __init__(self):
        self.said, self.sung, self.cried = [], [], []

    def speak(self, text, key=""):
        self.said.append(text)

    def earcon(self):
        pass

    def performing(self):
        return False

    def hold(self, title, render):
        self.sung.append([title, render.read().decode()])

    def sound(self, pcm, what):
        self.cried.append(what)

    def wordy(self):
        return self.whisper

    whisper = False


phone, live = Phone(), Live()
stand.rbx_live = live
assert stand.rbx_light.chatty() is False, "чата с колонкой ещё ни у кого нет"
sh.install_phone_tool(stand, phone, live)
stand.rbx_light.answer = lambda order: f"{order.do}: {order.what}"  # лампа-заглушка: что её попросили сделать
stand.rbx_player.answer = lambda order: f"{order.do} {order.kind}: {order.what}"  # и проигрыватель
stand.rbx_vacuum.do = lambda order: f"{order.do}?"  # и пылесос
stand.rbx_car.do = lambda order: ["Девять литров на сто."] if order.do == "burn" else []  # и машина
stand.rbx_tv.do = lambda order: f"{order.do}: {order.what}"  # и телевизор


voices, speak = [], stand.speech.say
stand.speech.say = lambda turn_id, epoch, line, voice=None: voices.append(voice) or speak(turn_id, epoch, line, voice)


async def turn(text, steps, ended=0.0, **writer):
    # Одна реплика человека (кончилась в ``ended``) и ответы модели по шагам; возвращает то, что видно снаружи.
    script[:] = steps
    del asked[:], voices[:]
    before, cried, stand.rbx_asked = len(lines), len(live.cried), False
    del stand.tools.calls[:]  # журнал исполненных тулов — с чистого листа, чтобы видеть только этот ход
    sh.remember_heard(text)  # как цикл serve перед ходом
    result = await sh.take_turn(stand, text, ended, 1.0, **writer)
    await asyncio.sleep(0.05)  # фоновая задача звонка
    return {"addressed": bool(result.addressed), "said": list(result.said or ()), "model_calls": len(asked),
            "asks": stand.rbx_asked or stand.rbx_alarms.asking(),
            "offered": sorted(set(asked[0])) if asked else [], "unused_steps": len(script),
            "window": len(stand.engine.log.window()), "asked": shown[-1] if asked else "",
            "executed": [name for name, _args in stand.tools.calls],  # кто бы ни позвал: модель или код ядра
            "cried": live.cried[cried:], "host_log": lines[before:], "core_log": result.log, "voices": list(voices)}


ticked = []


async def count_ticks():
    # Пока ищут, колонка живёт: играет речь, светит кольцом, слышит «стоп».
    while True:
        ticked.append(time.monotonic())
        await asyncio.sleep(0.02)


def slow_search(args):
    time.sleep(0.5)
    return True, {"results": [{"title": args["query"], "snippet": "Флеминг"}]}


# Погода без места — это погода дома: город тулу ядра называет колонка.
from rob_box_core import web_search

searched, plain_find = {}, web_search.WebSearch.find


def find(search, query, max_results=5):
    searched.update(query=query, place=search._environ.get(web_search.HOME_ENV))
    return web_search.SearchAnswer(True, {"results": []}, "пусто")


web_search.WebSearch.find, os.environ["RBX_TZ"] = find, "SAMT-4"
searched["answer"] = sh.web_search({"query": "погода завтра"})
web_search.WebSearch.find, os.environ["RBX_TZ"] = plain_find, "MSK-3"

# Прогноз дома спрашивают заранее. Город по пути сменился — следующий прогноз уже о новом.
went = []


def internet(method, url, headers, body, timeout):
    went.append(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("name", ["прогноз"])[0])
    town = {"name": went[-1], "population": 10**6, "country": "Россия", "latitude": 1, "longitude": len(went)}
    now = {"time": "2026-12-28T04:00", "temperature_2m": -5, "apparent_temperature": -9, "weather_code": 3,
           "wind_speed_10m": 3}
    hours = {"time": [], "temperature_2m": [], "weather_code": []}
    return 200, json.dumps({"results": [town], "current": now, "hourly": hours, "daily": {"time": []}}).encode()


def moved(seconds):
    went.append(seconds)
    if os.environ["RBX_TZ"] != "MSK-3":
        raise InterruptedError
    os.environ["RBX_TZ"] = "SAMT-4"


sh._searcher()._transport = internet
with contextlib.suppress(InterruptedError):
    sh.keep_forecast(moved)
forecast = {"ahead": list(went), "told": sh.web_search({"query": "какая погода"})[1]["results"][0]["title"]}
forecast["asked_again"], os.environ["RBX_TZ"] = went[len(forecast["ahead"]):], "MSK-3"
sh.web_search = slow_search
searched["pages"] = [page["title"] for page in sh.station_pages("голос кореи")]


# Куда приехали, ищем на той же карте, что и погоду.
def atlas(url, **limits):
    name = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("name", [""])[0]
    town = {"name": "Красная Поляна", "country": "Россия", "admin1": "Краснодарский край", "latitude": 43.5,
            "longitude": 40}
    told = {"results": [town] * (name.lower() == "красная поляна")} if name else {
        **json.loads(internet("GET", url, {}, None, 0)[1]), "utc_offset_seconds": 10800}
    return contextlib.nullcontext(io.BytesIO(json.dumps(told).encode()))


sh.station_media.fetch = atlas
searched["spot"] = [sh.on_the_map(said) for said in ("красную поляну", "альпийск")]
run, mixer = sh.subprocess.run, []
sh.subprocess.run = lambda command, *rest, **given: (
    mixer.append(command[-1]) if command[0] == "amixer" else run(command, *rest, **given))


def heard_as():
    # Чьим голосом и как прозвучит ответ.
    how = object.__new__(sh.Voice).manner(stand.voice_now())
    return [how, how.pop("voice")]


async def failure(key):
    """Вместо фразы о сбое."""


async def turns():
    out = {}
    out["yes_to_nothing"] = await turn("Игорёк, да", [])  # первым: сразу после своих слов колонка примет «да» за ответ
    out["clock"] = await turn("Игорёк, время сколько?", [])
    out["date"] = await turn("Игорёк, а что завтра за день?", [])
    out["time"] = await turn("Игорёк, который час в Токио?", [
        ToolCall("c1", "get_current_time", {}),
        ToolCall("c2", "command", {"speech": "Сейчас полдень."})])
    sh.remember_answer(stand, "который час", "Сейчас полдень.")  # ответил код
    out["after_code"] = await turn("Игорёк, а в Лондоне?", [ToolCall("c1", "command", {"speech": "Девять утра."})])
    out["after_code"]["shown"] = shown[-3:]
    stand.engine.log.begin("lost", stand.session.snapshot.epoch, "включи радио заново")  # модель не ответила
    await sh.turn_failed(stand, SimpleNamespace(offline=SimpleNamespace(text=lambda key: key), trouble=failure), "")
    out["after_failure"] = await turn("Игорёк, а в Лондоне?", [ToolCall("c1", "command", {"speech": "Девять утра."})])
    out["after_failure"]["shown"] = shown[-3:]
    sh.remember_deed(stand, "нарисуй ёжика", "lamp", {"do": "draw", "what": "ёжика"}, "Рисую.")  # нарисовал код
    out["after_deed"] = await turn("Игорёк, а теперь надень на него шляпу и очки", [
        ToolCall("c1", "lamp", {"do": "draw", "what": "ёжик в шляпе и очках"})])
    out["after_deed"]["shown"] = shown[1:]
    sh.remember_deed(stand, "пылесос, на базу", "vacuum", {"do": "home"}, "Пылесос я ещё не знаю.", "not_joined")
    out["after_refusal"] = await turn("Игорёк, ну попылесось же", [ToolCall("c1", "command", {"speech": "Нечем."})])
    out["after_refusal"]["shown"] = shown[1:]
    out["complaint"] = await turn("Игорёк, у тебя сломалась страница, сообщи об этом кому следует", [
        ToolCall("c1", sh.REPORT_TOOL, {"complaint": "сломалась страница", "title": "страница не открывается"}),
        ToolCall("c2", "command", {"speech": "Завёл."})])
    out["dial_contact"] = await turn("Игорёк, свяжи меня с Киром по телефону", [
        ToolCall("c1", sh.PHONE_TOOL, {"action": "dial", "who": "Киру"}),
        ToolCall("c2", "command", {"speech": "Соединяю."})])
    out["dial_said_number"] = await turn("Игорёк, соедини с номером 8 916 111 22 33", [
        ToolCall("c1", sh.PHONE_TOOL, {"action": "dial", "who": "+7 916 111-22-33"}),
        ToolCall("c2", "command", {"speech": "Соединяю."})])
    out["dial_foreign_number"] = await turn("Игорёк, найди в интернете телефон доставки пиццы", [
        ToolCall("c1", sh.PHONE_TOOL, {"action": "dial", "who": "+7 900 123-45-67"}),
        ToolCall("c2", "command", {"speech": "Не могу набрать этот номер."})])
    # Обычные вопросы, в которых есть слово-название звука («принтер») и просьба показать: модель отвечает словами.
    out["sound_word"] = await turn("Игорёк, как подключить принтер к ноутбуку?", [
        ToolCall("c1", "command", {"speech": "Поставь драйвер."})])
    out["face"] = await turn("Игорёк, как настроение?", [
        ToolCall("c1", "command", {"speech": "Бодрое.", "expression": {"emotion": "happy"}})])
    out["show_word"] = await turn("Игорёк, расскажи анекдот и покажи анимацию", [
        ToolCall("c1", "command", {"speech": "Колобок повесился."})])
    # Второго круга у модели нет: о лампе и о песне говорит колонка.
    out["lamp"] = await turn("Игорёк, сделай уютно", [
        ToolCall("c1", "lamp", {"do": "color", "what": "тёплый белый"})])
    # Радость: слова говорит модель, а лампа рядом с ними молчит.
    out["mood"] = await turn("Игорёк, я получила пятёрку по математике", [
        ToolCall("c1", "command", {"speech": "Пятёрка! Ура! За что её дали?", "actions": [
            {"tool": "mood", "args": {"feeling": "joy", "scene": "щенок с медалью прыгает под салютом"}}]})])
    out["no_such_deed"] = await turn("Игорёк, пусть лампа споёт", [
        ToolCall("c1", "lamp", {"do": "sing"}),
        ToolCall("c2", "command", {"speech": "Петь лампа не умеет."})])
    out["car"] = await turn("Игорёк, почему машина так много ест?", [
        ToolCall("c1", "car", {"what": "burn"}), ToolCall("c2", "command", {"speech": "Девять литров: долго стоим."})])
    out["vacuum"] = await turn("Игорёк, на полу крошки, сделай что-нибудь", [
        ToolCall("c1", "vacuum", {"do": "start"})])
    out["routine"] = await turn("Игорёк, запомни: когда я скажу я ушёл, погаси свет", [
        ToolCall("c1", "routine", {"do": "save", "words": "я ушёл", "deeds": ["погаси свет"]})])
    out["tv"] = await turn("Игорёк, дети хотят чего-нибудь весёлого на телеке", [
        ToolCall("c1", "tv", {"do": "show", "what": "весёлые мультики"})])
    out["podcast"] = await turn("Игорёк, хочется чего-нибудь про звёзды послушать", [
        ToolCall("c1", "play", {"do": "start", "kind": "podcast", "what": "космос", "about": True})])
    # «Рассказать ещё?» — «да»: для ядра «да» рядом с именем — оклик, а не слова.
    more = [ToolCall("c1", "command", {"speech": "Рассказать подробнее? Там про лучи."})]
    for name, words in (("yes", "Игорёк, да"), ("go_ahead", "Игорёк, ну давай!")):
        await turn("Игорёк, почему небо голубое?", list(more))
        out[name] = await turn(words, [ToolCall("c1", "command", {"speech": "Синие лучи короче."})])
        out[name]["shown"] = shown[-1]
    question = {"text": "На какое время?", "expects": "free"}
    for name, words in (("asked", {}), ("asked_aloud", {"speech": "Поставлю. На какое время?"})):
        out[name] = await turn("Игорёк, поставь будильник", [ToolCall("c1", "command", {**words, "ask": question})])
    out["alarm"] = await turn("Игорёк, толкни меня минут через двадцать", [
        ToolCall("c1", "alarm", {"do": "alarm", "when": "через 20 минут"})])
    out["no_such_time"] = await turn("Игорёк, разбуди меня на рассвете", [
        ToolCall("c1", "alarm", {"do": "alarm", "when": "на рассвете"})])
    if stand.rbx_singer:
        out["song"] = await turn("Игорёк, спой про кота", [
            ToolCall("c1", "sing", {"tune": "kalinka", "words": ["Кот наш ходит по дорожке"]})])
        out["foreign_song"] = await turn("Игорёк, спой токкату Баха", [
            ToolCall("c1", "sing", {"piece": "Токката и фуга ре минор", "by": "Бах"})])
        out["chimera_words"] = await turn("Игорёк, скажи химерой доброе утро", [
            ToolCall("c1", "chimera_say", {"text": "Доброе утро"})])
    # Крик зверя заказывает код ядра; рядом просят ещё что-то — модель, и зверь в перечне один.
    out["cry"] = await turn("Игорёк, пошипи крокодилом", [])
    out["cry_louder"] = await turn("Игорёк, изобрази слона погромче", [
        ToolCall("c1", "chimera_perform", {"creature": "слон", "text": "изобрази"})])
    out["cry_louder"]["choice"] = schemas["chimera_perform"]["creature"]["enum"]
    out["about_animals"] = await turn("Игорёк, чем отличается крокодил от аллигатора?", [
        ToolCall("c1", "command", {"speech": "Мордой."})])
    out["cat"] = await turn("Игорёк, помяукай", [])
    # Сказка: зверь подаёт голос за абзацем, где он назван; шёпотом и на ночь — тихо.
    told = ["Жил-был серый волк.", "Прискакала к нему лягушка.", "Волк: Заходи, чай стынет!"]
    for name, whisper, last in (("tale", False, []), ("tale_whispered", True, []), ("tale_to_bed", False, ["Сладких снов."])):
        live.whisper = whisper
        out[name] = await turn("Игорёк, расскажи сказку про волка", [
            ToolCall("c1", "command", {"perform": {
                "kind": "tale", "cast": [{"name": "Волк", "gender": "male"}], "segments": [*told, *last]}})])
    live.whisper = False
    # Память, голос и поиск: их обработчики — в station_stand и station_host.
    out["remember"] = await turn("Игорёк, запомни: код домофона тридцать восемь", [
        ToolCall("c1", "memory_save", {"fact": "Код домофона — 38"})])
    out["recall"] = await turn("Игорёк, какой код домофона ты записал вчера?", [
        ToolCall("c1", "command", {"speech": "Тридцать восемь."})])
    # Модель ответила «Запомнил» и тул не позвала: записывает код ядра, как бы колонку ни звали.
    out["dictated"] = await turn("Игорёк, запомни: на даче две кошки", [
        ToolCall("c1", "command", {"speech": "Запомнил!"}), ToolCall("c2", "command", {"speech": "Запомнил!"})])
    out["changed"] = await turn("Игорёк, кошек на даче теперь три", [ToolCall("c1", "command", {"actions": [
        {"tool": sh.station_memory.FORGET_TOOL, "args": {"record": "На даче две кошки"}},
        {"tool": "memory_save", "args": {"fact": "На даче три кошки"}}]})])
    out["changed"]["facts"] = [row["fact"] for row in stand.rbx_memory.facts()]
    out["forgotten"] = await turn("Игорёк, забудь про кошек", [
        ToolCall("c1", sh.station_memory.FORGET_TOOL, {"record": "На даче три кошки"})])
    # Имя того, кто говорит, общей памяти не достаётся: голосов колонка не различает (28.12 «Игорьян», ответ 20:11).
    out["own_name"] = await turn("Игорёк, называй меня Игорьяном", [ToolCall("c1", "command", {
        "speech": "Хорошо, Игорьян.", "actions": [{"tool": "memory_save", "args": {
            "fact": "Просит обращаться к нему по имени Игорьян", "category": "name"}}]})])
    out["own_name"]["facts"] = [row["fact"] for row in stand.rbx_memory.facts()]
    out["own_name_dictated"] = await turn("Игорёк, запомни: меня зовут Игорьян", [
        ToolCall("c1", "command", {"speech": "Запомнил!"}), ToolCall("c2", "command", {"speech": "Запомнил!"})])
    out["own_name_dictated"]["facts"] = [row["fact"] for row in stand.rbx_memory.facts()]
    out["new_talk"] = await turn("Игорёк, забудь всё", [])
    out["after_new_talk"] = await turn("Игорёк, какой код домофона?", [
        ToolCall("c1", "command", {"speech": "Тридцать восемь."})])
    out["everything"] = await turn("Игорёк, сотри вообще всё, что накопилось", [
        ToolCall("c1", sh.station_memory.FORGET_TOOL, {"record": "всё"})])
    out["everything"]["left"] = len(stand.rbx_memory.facts())
    sh.LiveOut.forget_talk(SimpleNamespace(_stand=stand, diary=stand.rbx_diary))
    out["everything"]["window"] = [out["everything"]["window"], len(stand.engine.log.window())]
    out["who_am_i"] = await turn("Игорёк, ты меня узнал?", [])
    out["still_usual"] = await turn("Игорёк, верни обычный голос", [])
    out["still_usual"]["manner"] = heard_as()
    out["voice"] = await turn("Игорёк, говори голосом Весельчак", [])
    out["misheard_voice"] = await turn("Игорёк, говорить голосом Васильчак", [  # так его расслышало облако
        ToolCall("c1", "set_voice", {"voice": "Весельчак"})])
    out["speak_as_chimera"] = await turn("Игорёк, говори химерой", [
        ToolCall("c1", "command", {"speech": "Химерой я говорю отдельные фразы."})])
    out["no_such_voice"] = await turn("Игорёк, говори голосом Шаляпин", [
        ToolCall("c1", "command", {"speech": "Такого голоса у меня нет."})])
    for name, words in (("lower", "говори пониже"), ("usual_voice", "верни обычный голос"),
                        ("slower", "говори медленнее"), ("slower_yet", "говори медленнее"),
                        ("slowest", "говори медленнее"), ("usual_speed", "говори нормально")):
        out[name] = await turn("Игорёк, " + words, [])
        out[name]["manner"] = heard_as()
    sh.save_setting(sh.station_whisper.SETTING, str(time.time() + 60))
    whispered = heard_as()
    out["why_whisper"] = await turn("Игорёк, почему ты так тихо говоришь?", [
        ToolCall("c1", "command", {"speech": "Меня просили шёпотом."})])
    out["whisper_ends"] = await turn("Игорёк, говори нормально", [])
    out["whisper_ends"]["manner"] = [whispered, heard_as()]
    for name, aloud in (("from_chat", False), ("aloud_from_chat", True)):
        out[name] = await turn("Игорёк, скажи по-китайски «как дела»", [
            ToolCall("c1", "command", {"speech": "你好吗?"})], who="Папа", aloud=aloud)
    out["voice_after_chat"] = await turn("Игорёк, как у тебя дела?", [ToolCall("c1", "command", {"speech": "Хорошо."})])
    usual, stand.doing = stand.doing, lambda: {"lamp": "every 5 min you yourself draw"}  # что она делает сама
    out["doing"] = await turn("Игорёк, ты сам рисуешь на лампе?", [ToolCall("c1", "command", {"speech": "Сам."})])
    stand.doing = usual
    out["music_volume"] = await turn("Игорёк, сделай музыку потише", [])
    ticks = asyncio.ensure_future(count_ticks())
    out["search"] = await turn("Игорёк, найди, кто открыл пенициллин", [
        ToolCall("c1", "search_web", {"query": "кто открыл пенициллин"}),
        ToolCall("c2", "command", {"speech": "Флеминг."})])
    ticks.cancel()
    # За погодой, новостями и курсом идёт код ядра, модель отвечает по готовому — один вызов, а не два.
    out["weather"] = await turn("Игорёк, какая завтра погода?", [ToolCall("c1", "command", {"speech": "Снег."})])
    # Час спустя: сказанное не колонке, потом одно имя — сразу, через четыре минуты и с просьбой вслед.
    later = time.time() + 3600
    heard = [ToolCall("c1", "command", {"speech": "Полдень."})]
    out["aside"] = await turn("Который час в Токио", [], later)
    out["name_after"] = await turn("Игорёк", list(heard), later + 3)
    out["aside_again"] = await turn("Который час в Лондоне", [], later + 60)
    out["name_much_later"] = await turn("Игорёк", [], later + 300)
    out["aside_at_last"] = await turn("Который час в Риме", [], later + 400)
    stand.backlog.note_addressed(later + 403)  # после имени говорят дальше — host.name_alone
    out["name_before_request"] = await turn("Игорёк", [], later + 403)
    label = "[ответ действием: perform tale — сделано]"
    tale = {"kind": "tale", "cast": [{"name": "Маша", "gender": "female"}],
            "segments": ["Жила-была Маша.", "Маша: Хочу паспорт!"]}
    out["tale_at_last"] = await turn("Игорёк, расскажи сказку про Машу", [
        ToolCall("c1", "command", {"speech": label}), ToolCall("c2", "command", {"perform": tale})], later + 700)
    out["after_tale"] = await turn("Игорёк, а что было дальше?", [
        ToolCall("c1", "command", {"speech": "Дальше — про волшебную печать, извольте."})], later + 720)
    out["after_tale"]["shown"] = list(shown)
    out["promised"] = await turn("Игорёк, давай", [ToolCall("c1", "command", {"speech": "Слушай."})], later + 740)
    out["promised"]["shown"] = list(shown)
    out["mumbled"] = await turn("Игорёк, ну как?", [ToolCall("c1", "command", {"speech": label})] * 2, later + 760)
    out["came"] = await turn("Игорёк, ну всё, доехали наконец, Красная Поляна, ура", [
        ToolCall("c1", "home_city", {"do": "came", "town": "Красная Поляна"})], later + 900)
    out["where"] = await turn("Игорёк, а где мы?", [ToolCall("c1", "command", {"speech": "В горах."})], later + 960)
    out["letter"] = await turn("Игорёк, надо бы твоей бригаде научить тебя свистеть", [
        ToolCall("c1", "letter_to_crew", {"text": "научить тебя свистеть"})], later + 1100)
    return out


from rob_box_core import tool_catalog as tc
import yaml
from rob_box_harness.health import is_quota_exhausted
from rob_box_llm.errors import ProviderError
from rob_box_llm.errors import TimeoutError as TurnTimeout
from rob_box_llm.providers.deepseek import DeepSeekProvider
from rob_box_llm.providers.minimax_tts import MiniMaxTTSProvider, _build_payload

owners = stand.session.snapshot.owners
chain = assembly.AgentSpec(name="p", provider_chain=tuple(sh.llm_chain()))
# настоящую цепочку подменила заглушка, а соединение замечают при её сборке
brains = [assembly.build_provider(name) for name in chain.provider_chain]


async def at_the_silent():
    """Сервер модели берёт трубку и молчит: сколько раз спросили и быстро ли ушли к другой."""
    asked, told = [], []

    async def hold(reader, writer):
        asked.append(1)
        await reader.read()
        writer.close()

    server = await asyncio.start_server(hold, "127.0.0.1", 0)
    sh.station_net.SILENT_S, sh.station_net.AGAIN_S = 0.8, 0.2
    for brain in brains:
        asked.clear()
        brain._inner._client.base_url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        began = time.monotonic()
        try:
            await brain.complete([LLMMessage(role="user", content="Ты где?")])
        except TurnTimeout:
            told.append([brain.name, len(asked), time.monotonic() - began < 3])
    server.close()
    return told


silent = asyncio.run(at_the_silent())


async def while_it_writes():
    """Модель пишет рассказ: первый абзац колонка узнаёт раньше, чем та кончит."""
    written, told = ('{"perform": {"kind": "tale", "cast": [], "segments": ["Жили-были.", ', '"Конец."]}}'), []
    early = sh.station_early.Early(lambda line: told.append([line, time.monotonic()]) or line)
    sh.station_early.listener = early.hear

    async def tell(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
        for part, end in zip(written, (None, "tool_calls")):
            call = {"index": 0, "function": {"name": "" if end else "command", "arguments": part}}
            event = {"id": "1", "choices": [{"index": 0, "delta": {"tool_calls": [call]}, "finish_reason": end}]}
            writer.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            await writer.drain()
            await asyncio.sleep(0.4)
        writer.write(b"data: [DONE]\n\n")
        writer.close()

    server = await asyncio.start_server(tell, "127.0.0.1", 0)
    sh.station_net.SILENT_S = sh.station_net.AGAIN_S = 5.0
    brains[0]._inner._client.base_url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    answer = await brains[0].complete([LLMMessage(role="user", content="Расскажи сказку")])
    server.close()
    call, = answer.tool_calls
    return [line for line, _at in told], time.monotonic() - told[0][1] > 0.3, len(call.arguments["perform"]["segments"])


def voice_asked():
    """Какой звук просят у MiniMax, когда сжатую речь есть чем разобрать."""
    voice, asked = sh.Voice(), []
    voice.mp3 = SimpleNamespace(able=True, bits=32000, sound=lambda stream: stream)
    voice.tts.stream = lambda text, settings: asked.append(settings)
    voice._speakers("Да.", None)[0][1]()
    return _build_payload("Да.", asked[0], stream=True, default_voice="", default_model="")["audio_setting"]


tale = asyncio.run(while_it_writes())
once = DeepSeekProvider(api_key="x", timeout=1)  # вопрос вне разговора: station_deepseek
asyncio.run(once.aclose())
offered = sorted(sh.offered_tools(owners))
host_tools = (sh.REPORT_TOOL, sh.PHONE_TOOL, sh.station_alarm.ALARM_TOOL, sh.station_light.LAMP_TOOL,
              sh.station_memory.FORGET_TOOL, sh.station_player.PLAY_TOOL, sh.station_chimera.CRY_TOOL,
              sh.station_tv.TV_TOOL, sh.station_vacuum.VACUUM_TOOL, sh.station_routine.ROUTINE_TOOL,
              sh.station_mood.MOOD_TOOL, sh.station_list.LIST_TOOL, sh.station_place.PLACE_TOOL,
              sh.station_car.CAR_TOOL, sh.station_mail.LETTER_TOOL, *sh.station_song.TOOLS)
source = dict(line.split(" ", 1) for line in (base / "core" / "SOURCE").read_text(encoding="utf-8").splitlines())
words = yaml.safe_load(
    (base / "core/src/rob_box_dialog/rob_box_dialog/phrases/ru.yaml").read_text(encoding="utf-8"))
report = {
    "core_ref": source.get("ref"),
    "owners": list(owners),
    "offered": offered,
    "in_catalog": sorted(name for name in host_tools if name in tc._BY_NAME),
    "handled": sorted(name for name in tc._BY_NAME if callable(getattr(stand.tools, "_t_" + name, None))),
    "handlers": {name: callable(getattr(stand.tools, "_t_" + name, None))
                 for name in ("get_robot_status", "get_battery_level", "set_volume", "search_web",
                              *(tool for tool in host_tools if tool in offered))},
    "seams": {
        "engine.log._max_tokens": getattr(stand.engine.log, "_max_tokens", 0) == sh.WINDOW_TOKENS,
        "engine.log.window/tokens": callable(getattr(stand.engine.log, "window", None))
        and callable(getattr(stand.engine.log, "tokens", None)),
        "session.snapshot.voice.applied": hasattr(stand.session.snapshot.voice, "applied"),
        "wake": list(stand.wake) == list(sh.WAKE_WORDS),
        "соединение модели открывается заранее": [url.rstrip("/") for _client, url in stand.rbx_lines]
        == ["https://api.minimax.io/v1"],
        "у каждого мозга своё имя": [brain.name for brain in brains] == ["deepseek-minimax", "deepseek", "minimax"],
        "рассказ начинают, пока модель пишет": tale == (["Жили-были."], True, 2),
        "у героев сказки с выбором есть голоса, мужские и женские": {
            "male", "female"} <= {sex for _voice, sex in stand.roles()} and stand.voice_now() not in dict(stand.roles()),
        "молчащего спрашивают дважды и уходят к другому":
        silent == [[name, 2, True] for name in ("deepseek-minimax", "deepseek", "minimax")],
        "и живёт долго": stand.rbx_lines[0][0]._transport._pool._keepalive_expiry == sh.station_net.KEEP_S,
        "спросил один раз — соединение закрыто": once._client.is_closed(),
        "голоса на странице зовутся как вслух": {
            "Russian_ReliableMan": "Надёжный мужчина", "English_Jovialman": "Весельчак (с акцентом)"}.items()
        <= sh.station_stand.voices().items(),
        "остаток на счёте перед вопросом не спрашивают": assembly._default_balance_checkers(chain) == {},
        "денег нет — это видно из ответа": is_quota_exhausted(ProviderError("402: Insufficient Balance")),
        "рассуждения модели включаются тем же полем, каким ядро их выключает": set(DeepSeekProvider._ALWAYS_BODY)
        <= set(sh.station_light.station_deepseek._THOUGHTFUL),
        "«дай подумать» озвучено заранее": sh.station_offline.PHRASES["thinking"] == words["understand.progress"],
        "«сейчас поищу» — тоже": set(words["search.progress"]) <= set(sh.station_offline.PHRASES["searching"]),
        "«не ответил — повтори» колонка узнаёт и повторяет сама": {
            name for name, lines in words.items() if any(
                sh.GAVE_UP.fullmatch(line.replace("{provider}", "deepseek")) for line in lines)} == {
            "understand.timeout", "understand.ceiling", "understand.provider_failed"},
        "соединения распознавания и голоса": [url for _client, url in sh.Voice().lines()] == [
            "https://api.minimax.io", MiniMaxTTSProvider.DEFAULT_BASE_URL + "/v1/t2a_v2"],
        "сказанного синтез в памяти не держит": sh.Voice().tts._cache_size == 0,
        "речь просят сжатой": voice_asked() == {"sample_rate": 24000, "bitrate": 32000, "format": "mp3", "channel": 1},
    },
    "facts": sh.device_facts(offered),
    "log": list(lines),
    "turns": asyncio.run(turns()),
    "about_face": about_face,
    "voice_choice": schemas.get("set_voice"),
    "phone_asked": phone.asked,
    "phone_said": live.said,
    "sung": live.sung,
    "searched": searched,
    "forecast": forecast,
}
stand.close()
# Колонку перезапустили: беседа новая, память та же.
prompts = sh.station_prompts(setup)
again = sh.station_stand.Stand(["deepseek"], prompts.persona(), owners, sh.WAKE_WORDS, memory, 3000,
                               prompts.system_patch())
script[:] = [ToolCall("c1", "command", {"speech": "Тридцать восемь."})]
asyncio.run(sh.take_turn(again, "Игорёк, какой код домофона?"))
report["after_restart"], report["prompt"], report["mixer"] = shown[-1], shown[0], mixer
again.close()
report["ticks"] = len(ticked)
print("CONTRACT " + json.dumps(report, ensure_ascii=False))
'''


def _unavailable(reason: str) -> None:
    """Контракт проверить нечем: на ПК — пропуск, в CI (``RBX_CONTRACT_REQUIRED=1``) — провал."""
    if os.environ.get("RBX_CONTRACT_REQUIRED") == "1":
        pytest.fail(reason)
    pytest.skip(reason)


@pytest.fixture(scope="module")
def contract(tmp_path_factory):
    """Собрать бандл ядра, построить стенд хоста в отдельном процессе, вернуть его отчёт."""
    core_repo = os.environ.get("RBX_CORE_REPO", "").strip()
    if not core_repo:
        _unavailable("нет RBX_CORE_REPO — чекаута krikz/rob_box_dialog_core с тегом пина")
    libs = ("httpx", "yaml", "certifi")
    missing = [name for name in libs if importlib.util.find_spec(name) is None]
    if missing:
        _unavailable(f"нет библиотек ядра: {', '.join(missing)}")
    ref = os.environ.get("RBX_CORE_REF", "").strip() or PIN
    work = tmp_path_factory.mktemp("core")
    bundle = work / "station-core.tar.gz"
    subprocess.run([sys.executable, "-I", str(ROOT / "tools" / "build_core.py"), core_repo, str(bundle), "--ref", ref],
                   check=True, capture_output=True)
    with tarfile.open(bundle) as archive:
        try:
            archive.extractall(work, filter="data")
        except TypeError:  # Питон до 3.12 без фильтра распаковки
            archive.extractall(work)
    kit(work / "rbx")
    env = dict(os.environ, RBX_BASE=str(work / "rbx"), RBX_SCRIPTS=str(ROOT / "scripts"), PYTHONUTF8="1",
               DEEPSEEK_API_KEY="contract-test-no-network", MINIMAX_API_KEY="contract-test-no-network",
               MINIMAX_GROUP_ID="0", RBX_HFP="1", RBX_REPORT_DRY="1", RBX_VOICE="Russian_ReliableMan")
    for name in ("YANDEX_API_KEY", "GH_ISSUE_TOKEN", "GITHUB_TOKEN", "RBX_WAKE", "ROBBOX_LLM_PROVIDERS", "RBX_SPEED",
                 "RBX_PITCH", "RBX_USUAL_VOICE"):
        env.pop(name, None)
    # программа — через stdin: строкой запуска она на Windows уже не помещается
    done = subprocess.run([sys.executable, "-X", "utf8", "-"], input=PROBE, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)
    marked = [line for line in done.stdout.splitlines() if line.startswith("CONTRACT ")]
    assert done.returncode == 0 and marked, (
        f"хост не собрал беседу на ядре {ref}:\n{done.stdout[-1500:]}\n{done.stderr[-3000:]}")
    report = json.loads(marked[-1][len("CONTRACT "):])
    report["asked_ref"] = ref
    return report


def test_host_builds_the_stand_on_the_core(contract):
    """Профиль колонки читается ядром, тулы хоста регистрируются, стенд собирается — на ядре из пина."""
    assert contract["core_ref"] == contract["asked_ref"]
    assert any("ядро готово" in line for line in contract["log"])


def test_seams_the_host_relies_on_exist(contract):
    """Имена ядра, за которые держится хост: обработчики тулов стенда, порты речи, окно ходов, голос сессии."""
    assert contract["in_catalog"] == HOST_TOOLS
    assert all(contract["handlers"].values()), contract["handlers"]
    assert all(contract["seams"].values()), contract["seams"]


def test_every_tool_the_model_sees_does_something(contract):
    """Показанный тул без обработчика кончается словами «Не вышло.»: 27.12 так вышло с «говори химерой»."""
    for name, turn in contract["turns"].items():
        assert set(turn["offered"]) <= {"command", *contract["handled"]}, name
    assert {"set_voice", "set_speed", "set_pitch"} <= set(contract["turns"]["speak_as_chimera"]["offered"])


def test_what_could_sound_instead_of_an_answer_is_opened_by_words(contract):
    """27.12: на «чем отличается крокодил от аллигатора?» — рёв вместо ответа, на вопрос о калориях — жалоба в GitHub,
    о которой никто не просил. Такие тулы модель видит, когда о них сказали слово."""
    opened = {"complaint": "report_issue", "dial_contact": "phone_call", "dial_said_number": "phone_call",
              "cry_louder": "chimera_perform", "routine": "routine", "came": "home_city", "letter": "letter_to_crew"}
    if "chimera_say" in contract["offered"]:
        opened.update(chimera_words="chimera_say")
    for name, tool in opened.items():
        assert set(opened.values()) & set(_turn(contract, name)["offered"]) == {tool}, name
    for name in ("time", "about_animals"):
        assert not set(opened.values()) & set(_turn(contract, name)["offered"]), name


def test_model_gets_the_station_slice_of_tools(contract):
    """Срез тулов колонки: своё есть, чужого (движение, лицо, камера, музыка) нет."""
    offered = set(contract["offered"])
    assert REQUIRED_TOOLS <= offered, sorted(REQUIRED_TOOLS - offered)
    assert not FORBIDDEN_TOOLS & offered, sorted(FORBIDDEN_TOOLS & offered)


def test_host_tools_reach_the_model(contract):
    """Жалоба и звонок — тулы хоста под своим владельцем: ядро отдаёт их модели (решение Шифу 09.11 «дать
    инструмент модели»). 07.12 срез по владельцам их отрезал: в запросе модели было 7 тулов без этих двух."""
    assert "station" in contract["owners"]
    assert set(HOST_TOOLS) <= set(contract["offered"])
    assert f"🧰 тулы хоста у модели: {', '.join(HOST_TOOLS)}" in contract["log"]


def test_device_facts_promise_only_tools_the_model_gets(contract):
    """Факты устройства велят вызвать тул, только если ядро отдаёт его модели."""
    offered, facts = set(contract["offered"]), contract["facts"]
    for tool in ("report_issue", "phone_call", "alarm", "lamp", "play", "routine", "tv", "vacuum"):
        assert (f"`{tool}` tool" in facts) == (tool in offered), tool
    assert ("You have no tool for it" in facts) == (not {"report_issue", "phone_call"} <= offered)
    assert "a music player" not in facts and not {"request_music", "dj_set"} & offered  # играет `play`


def _turn(contract, name):
    turn = contract["turns"][name]
    assert turn["addressed"] and turn["unused_steps"] == 0, (name, turn["said"], turn["core_log"][-1500:])
    return turn


def test_dry_turn_goes_through_the_real_bridge(contract):
    """Ход целиком на ядре из пина: адресация по вейку колонки, тул времени, команда с речью. Модель — заглушка по
    сценарию, мост команд и исполнитель — настоящие."""
    turn = _turn(contract, "time")
    assert turn["model_calls"] == 2 and turn["said"] == ["Сейчас полдень."]
    assert "get_current_time" in turn["offered"] and "command" in turn["offered"]


def test_time_and_date_are_told_without_the_model(contract):
    """Отвечает код ядра по часам колонки: словами, какими она называет час («семь тридцать три утра»)."""
    clock, date = _turn(contract, "clock"), _turn(contract, "date")
    assert clock["model_calls"] == date["model_calls"] == 0 and clock["executed"] == ["get_current_time"]
    assert clock["said"][0].startswith("Сейчас ")
    assert clock["said"][0].endswith((" утра.", " дня.", " вечера.", " ночи.", " полночь.", " полдень."))
    assert date["said"][0].startswith("Завтра ") and "," in date["said"][0]


def test_model_is_told_what_day_it_is(contract):
    """27.12 на «какой сегодня праздник» она искала «3 ноября»: дату взяла из старой выдачи поиска. А какого числа было
    «вчера», 2.01 посчитала сама — и ошиблась на сутки."""
    day = r"[а-я]+, \d{1,2} [а-я]+ 20\d\d"
    assert re.search(rf"<now>{day}, \d\d:\d\d; вчера — {day}</now>", _turn(contract, "recall")["asked"])


def test_weather_is_asked_for_the_home_place(contract):
    """Город — со страницы или по часовому поясу: поиск ядра берёт его из ``HOME_PLACE``."""
    assert contract["searched"] == {
        "query": "погода завтра", "place": "Самара", "answer": [True, {"results": [], "note": "пусто"}],
        "pages": ["голос кореи"],  # и страницы станций ищет он же
        "spot": [["Красная Поляна", "Краснодарский край", 180, "минус пять, пасмурно", False], None]}


def test_model_moves_the_speaker_too(contract):
    """«Ну всё, доехали наконец, Красная Поляна» код не разберёт, а тул у модели есть. Где мы теперь, она видит в каждом
    вопросе."""
    came, where = _turn(contract, "came"), _turn(contract, "where")
    assert "Красная Поляна, Краснодарский край." in came["said"][0] and came["model_calls"] == 1
    assert "home_city" not in where["offered"]
    assert '<position>{"city":"Красная Поляна","home":"Москва","trip":"they took you along"}</position>' in where["asked"]


def test_model_writes_to_the_crew(contract):
    """До 27.12 просьбы разработчикам она складывала в память дома: другого тула у неё не было. Эта колонка — чистая:
    за письмами к ней ещё не приходили, и она так и говорит."""
    letter = _turn(contract, "letter")
    assert letter["model_calls"] == 1 and len(letter["said"]) == 1
    assert letter["said"][0].startswith("Записал, но сам отправить не могу")


def test_forecast_of_the_home_place_is_always_at_hand(contract):
    """Живой хост 27.12: прогноз приходил то за полсекунды, то за девять — и «какая погода» ждала его. Теперь его
    спрашивают заранее, раз в пять минут, и на вопрос отвечает память."""
    assert contract["forecast"] == {
        "ahead": ["Москва", "прогноз", 300.0, "Самара", "прогноз", 300.0], "told": "Прогноз погоды: Самара, Россия",
        "asked_again": []}


def test_code_reads_the_forecast_before_the_model(contract):
    """Живой хост 27.12: «какие новости» — 4,3 с до звука, полторы из них модель только выбирала ``search_web``."""
    turn = _turn(contract, "weather")
    assert turn["executed"] == ["search_web"] and turn["model_calls"] == 1 and turn["said"][-1] == "Снег."
    assert "какая завтра погода" in turn["asked"] and "query_results" in turn["asked"]


def test_request_the_model_did_not_answer_is_closed(contract):
    """30.12: на вопрос о термодинамике колонка включила радио — просьба о нём висела без ответа с прошлого хода."""
    question, answer, now = _turn(contract, "after_failure")["shown"]
    assert question.endswith("включи радио заново") and answer in ("llm_fail", "no_internet", "no_net")
    assert now.endswith("а в Лондоне?")


def test_model_knows_what_the_code_has_answered(contract):
    """«Который час?» ответил код, а «а в Лондоне?» — уже модели: без прошлого вопроса ей не понять, о чём это."""
    turn = _turn(contract, "after_code")
    question, answer, now = turn["shown"]
    assert question.endswith("который час") and answer == "Сейчас полдень." and now.endswith("а в Лондоне?")
    assert turn["said"] == ["Девять утра."]


def test_model_knows_what_the_code_has_drawn(contract):
    """27.12: «нарисуй» понял код, а «перерисуй» услышала модель — и перерисовала картинку трёхминутной давности: о том,
    что на лампе, она не знала. След от кода теперь такой же, как от её собственного тула."""
    turn = _turn(contract, "after_deed")
    seen = "\n".join(turn["shown"])
    assert "нарисуй ёжика" in seen and "Рисую." in seen
    assert re.search(r'"tool": ?"lamp"', seen) and re.search(r'"what": ?"ёжика"', seen), seen[-1500:]
    assert turn["said"] == ["draw: ёжик в шляпе и очках"] or turn["said"] == ["effect: ёжик в шляпе и очках"]


def test_model_knows_what_the_code_has_refused(contract):
    """28.12: код сказал «пылесос я ещё не знаю», а в след записал «сделано» — модель поверила следу и соврала, что
    пылесос подключён и убирает."""
    seen = "\n".join(_turn(contract, "after_refusal")["shown"])
    trace = seen[seen.rindex('"vacuum"') - 40:][:200]
    assert "rejected" in trace and "not_joined" in trace and "done" not in trace, trace


def test_talk_goes_by_real_time(contract):
    """Часы стенда идут по модели марафона, и на колонке время стояло, пока с ней не говорят (26.12): голое имя отвечало
    на сказанное рядом когда угодно, а вчерашний разговор продолжался утром."""
    turns = contract["turns"]
    assert not turns["aside"]["addressed"]
    asked = _turn(contract, "name_after")
    assert asked["model_calls"] == 1 and asked["said"] == ["Полдень."] and "Который час в Токио" in asked["asked"]
    assert asked["window"] == 2  # прошлый разговор — час назад: окно начато заново
    for name in ("name_much_later", "name_before_request"):
        assert _turn(contract, name)["model_calls"] == 0 and turns[name]["said"] == [], name


def test_model_is_not_asked_for_a_face(contract):
    """Лица у колонки нет, и описывать его модель не просят: в запросе о нём ни слова. Напишет по привычке — ответ
    всё равно прозвучит."""
    assert contract["about_face"] == []
    turn = _turn(contract, "face")
    assert turn["model_calls"] == 1 and turn["said"] == ["Бодрое."]


def test_model_can_file_a_complaint(contract):
    """Модель зовёт ``report_issue`` — вызов доходит до обработчика хоста (заводить issue тест не даёт)."""
    turn = _turn(contract, "complaint")
    assert "report_issue" in turn["offered"]
    assert any("тул report_issue: «сломалась страница»" in line for line in turn["host_log"]), turn["host_log"]
    assert turn["said"] == ["Завёл."]


def test_model_can_dial_a_contact_and_a_number_the_person_said(contract):
    """``phone_call``: имя уходит в книгу контактов телефона, номер — только если его назвал сам человек."""
    assert "phone_call" in _turn(contract, "dial_contact")["offered"]
    _turn(contract, "dial_said_number")
    assert contract["phone_asked"][:2] == ["набери Киру", "набери +7 916 111-22-33"]
    assert contract["phone_said"][:2] == ["Звоню: Кир.", "Звоню: Кир."]


def test_joy_is_said_by_the_model_and_shown_by_the_lamp(contract):
    """Слова рядом с этим тулом ядро не отбирает, а виден он, только когда речь о радости или беде."""
    turn = _turn(contract, "mood")
    assert turn["said"] == ["Пятёрка! Ура! За что её дали?"] and turn["executed"] == ["mood"]
    assert turn["model_calls"] == 1 and "mood" not in _turn(contract, "lamp")["offered"]


def test_model_can_control_the_lamp(contract):
    """«Сделай уютно» разбирает модель, а делает и отвечает колонка: заказ доходит до лампы, второго круга нет
    (#5119)."""
    turn = _turn(contract, "lamp")
    assert "lamp" in turn["offered"] and turn["model_calls"] == 1
    assert turn["said"] == ["color: тёплый белый"]
    assert "MYLAMP" in contract["facts"]
    assert _turn(contract, "no_such_deed")["said"] == ["Петь лампа не умеет."]  # чего нет в схеме, ядро вернёт


def test_model_can_ask_the_vacuum_to_clean(contract):
    """«На полу крошки» понимает модель, а спрашивает и запускает колонка (#5119)."""
    turn = _turn(contract, "vacuum")
    assert {"alarm", "lamp", "play", "vacuum"} <= set(turn["offered"])
    assert turn["model_calls"] == 1 and turn["said"] == ["start?"]


def test_model_reads_the_car_and_answers_itself(contract):
    """Показания — данные: отвечает по ним модель, вторым кругом. А без слов о машине этого тула у неё нет."""
    turn = _turn(contract, "car")
    assert "car" in turn["offered"] and turn["model_calls"] == 2 and turn["executed"] == ["car"]
    assert turn["said"] == ["Девять литров: долго стоим."]
    assert "car" not in _turn(contract, "lamp")["offered"]


def test_model_can_set_a_routine(contract):
    """«Запомни: когда я скажу…» — сценарий, и в память дома ядро его не пишет: ответ был бы двойным."""
    turn = _turn(contract, "routine")
    assert turn["model_calls"] == 1 and turn["said"] == ["Запомнил. Скажешь «я ушёл» — сделаю: погаси свет."]


def test_model_can_show_something_on_the_tv(contract):
    """«Чего-нибудь весёлого»: что искать, выбирает модель, а включает и отвечает колонка."""
    turn = _turn(contract, "tv")
    assert {"alarm", "lamp", "play", "tv", "vacuum"} <= set(turn["offered"])
    assert turn["model_calls"] == 1 and turn["said"] == ["show: весёлые мультики"]


def test_model_can_turn_on_a_podcast(contract):
    """Просьбу своими словами разбирает модель, а включает и отвечает колонка (#7275). Из фактов она знает, что песня по
    названию — это полминуты."""
    turn = _turn(contract, "podcast")
    assert "play" in turn["offered"] and turn["model_calls"] == 1 and turn["said"] == ["start podcast: космос"]
    # предел ядра — двенадцать тулов за ход, и свои в него не упёрлись
    assert {"alarm", "lamp", "play"} <= set(turn["offered"])
    assert "One song by its title is `song`" in contract["facts"]


def test_host_sees_that_the_model_has_asked(contract):
    """Поле ``ask`` команды, одно или рядом с речью: ответ на вопрос колонка ждёт без имени. Ход его не помнит."""
    assert [_turn(contract, name)["asks"] for name in ("asked", "asked_aloud", "alarm", "time")] == [
        True, True, False, False]
    assert _turn(contract, "asked")["said"] == ["На какое время?"]
    assert _turn(contract, "no_such_time")["asks"]  # переспросил код


def test_label_instead_of_a_tale_is_asked_again(contract):
    """30.12 на просьбу о сказке модель трижды ответила меткой прошлого хода — «[ответ действием: perform tale —
    сделано]», — и колонка сказала «не расслышал». Теперь ядро спрашивает её ещё раз (0.7.382), а рассказанное видит
    сказкой, не меткой."""
    tale, after = _turn(contract, "tale_at_last"), _turn(contract, "after_tale")
    assert tale["model_calls"] == 2 and tale["said"] == ["Жила-была Маша.", "Хочу паспорт!"]
    assert "Жила-была Маша. Хочу паспорт!" in after["shown"] and "ответ действием" not in str(after["shown"])
    mumbled = _turn(contract, "mumbled")
    assert mumbled["model_calls"] == 2 and mumbled["said"] == ["Не понял, как это сделать. Скажи ещё раз?"]


def test_go_ahead_after_a_promise_is_an_answer(contract):
    """30.12: «Сказку про демонов — извольте» — и «Игорёк, давай» дважды в тишину."""
    assert _turn(contract, "promised")["said"] == ["Слушай."] and "давай" in _turn(contract, "promised")["shown"][-1]


def test_yes_after_a_question_is_an_answer(contract):
    """29.12 на пробе: «Записать сахар в список?» — «Игорёк, да» — и тишина. «Да» и «давай» ядро считает окликом. Без
    вопроса так и есть."""
    for name, words in (("yes", "да"), ("go_ahead", "ну давай")):
        turn = _turn(contract, name)
        assert turn["said"] == ["Синие лучи короче."] and turn["model_calls"] == 1
        assert words in turn["shown"]
    nothing = _turn(contract, "yes_to_nothing")
    assert nothing["addressed"] and nothing["said"] == [] and nothing["model_calls"] == 0


def test_model_can_set_an_alarm(contract):
    """Поставил и назвал время код, второго круга нет. Времени не разобрать — он же и переспросит."""
    turn = _turn(contract, "alarm")
    assert turn["model_calls"] == 1 and turn["said"] == ["Будильник поставил: через двадцать минут."]
    asked = _turn(contract, "no_such_time")["said"]
    assert len(asked) == 1 and asked[0].startswith("Не понял, на какое время.")


@ON_LINUX
def test_model_can_sing(contract):
    """Модель зовёт ``sing`` со своими словами: заказ доходит до программы, а звук — до динамика (#5027). О песне
    говорит колонка, сразу: с классом ``query`` модель поясняла её ещё десять секунд (24.12)."""
    turn = _turn(contract, "song")
    assert "sing" in turn["offered"] and turn["model_calls"] == 1
    assert turn["said"] == ["Мотив — «Калинка», слова мои."]
    assert "SINGING" in contract["facts"]
    refused = _turn(contract, "foreign_song")
    assert len(refused["said"]) == 1 and refused["said"][0].startswith("Нот «Токката и фуга ре минор» у меня нет")
    by_chimera = _turn(contract, "chimera_words")
    assert by_chimera["said"] == [] and "скажи химерой" in by_chimera["asked"]  # говорит она, и модель это слышит
    assert [title for title, _ in contract["sung"]] == ["«Калинка»", "Химера говорит: Доброе утро"]
    assert {sound for _, sound in contract["sung"]} == {"sound"}


def test_animal_cries_at_once(contract):
    """«Пошипи крокодилом»: зверь и крик названы в самой просьбе, модель не нужна. «…погромче» — решает модель, но зверя
    не перепутает: в перечне он один."""
    hiss, louder = _turn(contract, "cry"), _turn(contract, "cry_louder")
    assert hiss["model_calls"] == 0 and hiss["executed"] == ["chimera_perform"] and hiss["said"] == []
    assert louder["model_calls"] == 1 and louder["choice"] == ["слон"] and louder["said"] == []
    assert hiss["cried"] == ["аллигатор: шипение"] and louder["cried"][0].startswith("слон: ")
    assert _turn(contract, "about_animals")["said"] == ["Мордой."]
    cat = _turn(contract, "cat")
    assert cat["model_calls"] == 0 and cat["cried"][0].startswith("кошка: ")


def test_animals_of_a_tale_cry_after_the_words(contract):
    """Волк назван — за абзацем он воет, потом квакает лягушка. Шёпотом и на ночь сказка тихая. Слова — все и по порядку,
    свои волк говорит не голосом колонки."""
    tale = _turn(contract, "tale")
    assert tale["voices"][:2] == [None, None] and tale["voices"][2]
    assert tale["cried"] == ["(воет волк)", "(квакает лягушка)"]
    assert tale["said"] == ["Жил-был серый волк.", "Прискакала к нему лягушка.", "Заходи, чай стынет!"]
    for name in ("tale_whispered", "tale_to_bed"):
        quiet = _turn(contract, name)
        assert quiet["cried"] == [] and quiet["said"][:3] == tale["said"], name


def test_core_code_runs_only_tools_the_station_owns(contract):
    """Код ядра не исполняет тулы владельцев, которых у колонки нет (ADR-0167 §2.4), — как и модель их не видит.

    С v0.7.22 до v0.7.298 код подкладывал в команду модели ``play_sound`` по слову-названию звука в реплике человека
    («принтер», «лифт», «звонок»…) и ``play_animation`` по «покажи», на владельцев не глядя: перед ответом на вопрос
    про принтер колонка сказала бы «Звук robot_work_1 не сыграл.»."""
    slice_ = {*contract["offered"], "set_music_volume"}  # громкость одна: «музыку потише» исполняет общий регулятор
    for name, turn in contract["turns"].items():
        foreign = [tool for tool in turn["executed"] if tool not in slice_]
        assert not foreign, f"ход «{name}»: ядро исполнило тулы вне среза колонки {foreign}, сказано {turn['said']}"
    assert _turn(contract, "sound_word")["said"] == ["Поставь драйвер."]
    assert _turn(contract, "show_word")["said"] == ["Колобок повесился."]


def test_what_it_was_told_to_remember_survives_a_restart(contract):
    """Записанное — перед глазами модели в каждом вопросе, и после перезапуска тоже: собеседник у колонки один, дом.
    До v0.4 его номер был новым при каждом запуске, и память терялась с первым же обновлением. Что успели записать
    тогда, вернулось."""
    remembered = _turn(contract, "remember")
    assert remembered["executed"] == ["memory_save"] and len(remembered["said"]) == 1
    assert any("снова помню записанное раньше — 1" in line for line in contract["log"])
    for asked in (_turn(contract, "recall")["asked"], contract["after_restart"]):
        assert "Код домофона — 38" in asked and "В доме живёт кот Батон" in asked
    assert "Код домофона" not in _turn(contract, "time")["asked"]


def test_what_it_was_told_to_forget_is_gone(contract):
    """«Запомни» записывает и без помощи модели, «забудь» стирает и называет стёртое, а «забудь всё» — это про
    разговор: код домофона остаётся."""
    dictated, changed, gone = (_turn(contract, name) for name in ("dictated", "changed", "forgotten"))
    assert dictated["executed"] == ["memory_save"] and "две кошки" in dictated["said"][0]
    assert changed["facts"] == ["На даче три кошки", "Код домофона — 38", "В доме живёт кот Батон"]
    assert gone["executed"] == ["forget_record"] and "На даче три кошки" in gone["said"][0]
    after = _turn(contract, "after_new_talk")["asked"]
    assert "Код домофона — 38" in after and "три кошки" not in after and "две кошки" not in after


def test_the_name_of_whoever_speaks_is_not_kept_for_the_whole_home(contract):
    """28.12 колонка звала весь дом «Игорьяном»: голосов она не различает, а имя одного лежало в памяти дома. Теперь
    его не пишут ни модель, ни диктовка ядра, а человек слышит фразу ядра о неузнанном голосе, без «Не вышло.»."""
    refused = "Не узнаю твой голос, поэтому не запомню."
    named, dictated = _turn(contract, "own_name"), _turn(contract, "own_name_dictated")
    assert named["said"] == [refused, "Хорошо, Игорьян."] and dictated["said"] == [refused]
    for turn in (named, dictated):
        assert turn["executed"] == ["memory_save"] and not any("горьян" in fact for fact in turn["facts"])


def test_everything_is_not_erased_by_the_model(contract):
    """«Сотри всё» модель передаёт колонке, а та спрашивает человека. Стёрто — и разговор начат заново."""
    turn = _turn(contract, "everything")
    assert turn["said"][0].startswith("Стереть всё, что я помню? Это две записи.") and turn["asks"] and turn["left"] == 2
    before, after = turn["window"]
    assert before > 0 and after == 0


def test_it_does_not_pretend_to_know_the_voice(contract):
    """Голосов колонка не различает: «ты меня узнал?» — честное «нет», и отвечает код."""
    turn = _turn(contract, "who_am_i")
    assert turn["model_calls"] == 0 and turn["said"] == ["По голосу пока не узнаю."]


def test_voice_is_changed_by_its_name(contract):
    """Голос зовут по имени каталога, и сменился он или нет — говорит код по исходу."""
    changed, misheard, usual = (_turn(contract, name) for name in ("voice", "misheard_voice", "usual_voice"))
    assert changed["executed"] == misheard["executed"] == ["set_voice"] and changed["model_calls"] == 0
    assert all("Весельчак" in turn["said"][0] for turn in (changed, misheard))
    assert _turn(contract, "still_usual")["manner"][1] == "Russian_ReliableMan"  # не меняли — и возвращать нечего
    choice = contract["voice_choice"]  # расслышанное с ошибкой модель узнаёт по списку: имена, а не id чужих движков
    assert list(choice) == ["voice"] and {"Весельчак", "Безумная королева", "default"} <= set(choice["voice"]["enum"])
    assert _turn(contract, "no_such_voice")["executed"] == []
    assert usual["model_calls"] == 0 and "обычным голосом" in usual["said"][0], usual["said"]
    assert _turn(contract, "lower")["manner"][1] == "English_Jovialman"  # Весельчак, но пониже
    assert usual["manner"][1] == "Russian_ReliableMan"  # тот, что выбран на странице, а не заводской


def test_it_speaks_slower_and_lower_when_asked(contract):
    """Темп и тон меняет код, без модели, и держит, пока не попросят иначе. До v0.4 на «говори медленнее» колонка
    отвечала «готово» и говорила как прежде."""
    told = {name: (_turn(contract, name)["said"], *_turn(contract, name)["manner"][0].values())
            for name in ("lower", "usual_voice", "slower", "slower_yet", "slowest", "usual_speed")}
    assert told["lower"] == (["Говорю ниже."], 1.0, -3)
    assert told["usual_voice"][1:] == (1.0, 0)
    assert told["slower"] == (["Говорю медленнее."], 0.8, 0)
    assert told["slower_yet"] == (["Говорю медленнее."], 0.6, 0)
    assert told["slowest"] == (["Медленнее уже некуда — скорость на пределе."], 0.6, 0)
    assert told["usual_speed"] == (["Говорю как обычно."], 1.0, 0)


def test_it_whispers_until_asked_to_speak_as_usual(contract):
    """Шепчет другая модель MiniMax и голос, который это умеет: пол — по каталогу голосов ядра. «Говори нормально» —
    снова вслух. Что шепчет, модель знает: 27.12 она сказала шёпотом «я и не шептал»."""
    assert "шёпотом, до утра" in _turn(contract, "why_whisper")["asked"]
    assert "шёпотом, до утра" not in _turn(contract, "weather")["asked"]
    ended = _turn(contract, "whisper_ends")
    (how, voice), aloud = ended["manner"]
    assert how["emotion"] == "whisper" and how["model"] == "speech-2.6-turbo" and voice == "Russian_ReliableMan"
    assert ended["model_calls"] == 0 and aloud == [{"speed": 1.0, "pitch": 0}, "Russian_ReliableMan"]
    assert "Шёпот" not in contract["voice_choice"]["voice"]["enum"] and "говори шёпотом" in contract["facts"]


def test_who_writes_from_the_chat_and_what_languages_it_speaks(contract):
    """28.12 хозяин из чата: «скажи на китайском» — «этот голос говорит только по-русски и по-английски». Языки ядро
    советует смотреть в ``tts_context``, а его у модели не было."""
    asked, aloud = (_turn(contract, name)["asked"] for name in ("from_chat", "aloud_from_chat"))
    assert '"name":"Папа"' in asked and "nobody at home hears it" in asked and "said aloud at home" in aloud
    assert "somebody else's" in asked and "somebody else's" in aloud  # «зови меня Игорьян» просил не он
    assert '"languages":"any"' in asked and _turn(contract, "from_chat")["said"] == ["你好吗?"]
    after = _turn(contract, "voice_after_chat")["asked"]
    assert '"writes"' not in after and '"name":null' in after and '"languages":"any"' in after


def test_model_knows_what_the_speaker_does_by_itself(contract):
    """30.12 лампа рисовала под радио, хозяин объяснял это гостю, а модель его поправила: «сам не перерисовываю»."""
    assert '<robot_tasks>{"lamp":"every 5 min you yourself draw"}</robot_tasks>' in _turn(contract, "doing")["asked"]
    assert "robot_tasks" not in _turn(contract, "voice_after_chat")["asked"]


def test_music_is_turned_down_with_the_same_knob(contract):
    """«Сделай музыку потише»: радио и голос идут через один регулятор. До v0.4 — «не получилось»."""
    assert _turn(contract, "music_volume")["said"] == ["Сделал музыку тише."] and len(contract["mixer"]) == 1


def test_prompt_speaks_only_of_what_it_can(contract):
    """Правила ядра про маршруты, гостей, камеру и знакомство по голосу колонке не достаются: модель, которой они
    достались, их и пересказывает. Анекдоту не задают длину, а об ошибках слуха — предупреждают."""
    rules = contract["prompt"].split("# RULES", 1)[1]
    foreign = [word for word in ("list_waypoints", "approach_person", "register_speaker", "music_library", "camera",
                                 "navigate_to_waypoint", "Задание от оператора", "joke ≥") if word in rules]
    assert not foreign and "memory_save" in rules and "search_web" in rules
    assert "speech recognition" in contract["facts"]


def test_it_lives_while_the_search_waits(contract):
    """Поиск ждёт сети в своём потоке: речь, кольцо и «стоп» в это время работают. Не ответил сразу — «сейчас поищу»."""
    waiting, found = _turn(contract, "search")["said"]
    assert waiting in ("Сейчас поищу.", "Секунду, ищу.", "Сейчас посмотрю.") and found == "Флеминг."
    assert contract["ticks"] > 10  # полсекунды поиска по двадцать миллисекунд


def test_model_cannot_dial_a_number_nobody_said(contract):
    """Номер, которого человек не называл (выдача поиска, чужой текст), колонка не набирает: решает код, не модель."""
    turn = _turn(contract, "dial_foreign_number")
    assert len(contract["phone_asked"]) == 2, contract["phone_asked"]  # третий вызов до телефона не дошёл
    assert any("номер человек не называл" in line for line in turn["host_log"]), turn["host_log"]
    assert not any("900" in line for line in turn["host_log"]), turn["host_log"]  # сам номер в лог не попал
