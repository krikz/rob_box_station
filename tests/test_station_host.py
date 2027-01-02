"""Хост колонки: кольцо не залипает в «думаю», вейк своей моделью.

Повтор на 429 и запасной провайдер STT — ``test_station_stt.py`` (цепочка ``station_stt``).
08.11 баг на живой второй колонке: адресованный ход с пустой репликой (`ход 0.05 с: []`) оставлял кольцо
в `think` навсегда: в очередь озвучки ничего не попадало, `_play` не просыпался и `ring.idle()` не вызывался.
"""

import asyncio
import contextlib
import io
import itertools
import json
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_unsaid  # noqa: E402
import station_update  # noqa: E402


class _Ring:
    def __init__(self) -> None:
        self.states: list = []
        self.state = "think"

    def set(self, state: str) -> None:
        self.states.append(state)
        self.state = state

    def idle(self) -> None:
        self.states.append("idle")
        self.state = "off"


def test_drain_idles_ring_without_speech():
    """Ход без реплики: очередь пуста — кольцо возвращается в покой, а не висит в `think`."""
    live = object.__new__(sh.LiveOut)
    live._ring, live._queue, live._voice = _Ring(), asyncio.Queue(), types.SimpleNamespace(hushed=True)

    asyncio.run(live.drain())

    assert live._ring.states == ["idle"] and not live._voice.hushed  # шёпотом просили только этот ответ


def test_whispered_request_goes_on_without_that_word():
    live = object.__new__(sh.LiveOut)
    live._voice = types.SimpleNamespace(hushed=False)
    for said, asked, hushed in (("Игорёк, расскажи сказку шёпотом", "Игорёк, расскажи сказку", True),
                                ("Игорёк, который час", "Игорёк, который час", False),
                                ("расскажи сказку шёпотом", "расскажи сказку шёпотом", False)):  # не колонке
        assert (live.hush(said), live._voice.hushed) == (asked, hushed)


def test_the_whole_answer_in_a_borrowed_voice():
    """«Поздравь нас голосом Деда Мороза»: им звучит весь ответ, а заготовленное «сейчас, соображаю» — своим."""
    live = object.__new__(sh.LiveOut)
    live._queue, live._letter = asyncio.Queue(), None
    assert live.dress("Игорёк, поздравь нас голосом Деда Мороза") == "Игорёк, поздравь нас"
    live._put("Сейчас, соображаю.", "свой", "thinking")
    live._put("С Новым годом!", "свой", "")
    assert live.dress("Игорёк, который час") == "Игорёк, который час"
    live._put("Полдень.", "свой", "")
    assert [live._queue.get_nowait()[1] for _ in range(3)] == ["свой", "Дед Мороз", "свой"]


@pytest.mark.parametrize("words, kept", [("говори шёпотом", True), ("говори вслух", False)])
def test_whisper_is_kept_in_the_settings(monkeypatch, tmp_path, words, kept):
    """Перезапуск ночью не должен никого разбудить: шёпот переживает его до утра."""
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setenv(sh.station_whisper.SETTING, "")  # и после теста её не останется
    live = object.__new__(sh.LiveOut)
    live._voice, live.said = types.SimpleNamespace(hushed=False), []
    live.earcon, live.speak = lambda: None, live.said.append

    async def drain():
        pass

    live.drain = drain
    assert asyncio.run(sh.code_command(f"Игорёк, {words}", live, None, None, None, None))
    assert live.said[0] in (sh.station_whisper.STARTED if kept else sh.station_whisper.ENDED)
    assert sh.station_whisper.on() is kept
    assert bool(json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))[sh.station_whisper.SETTING]) is kept


@pytest.mark.parametrize("words, mode", [
    ("на Новый год поздравь нас громко", "loud"), ("не кричи на Новый год", "lamp")])
def test_how_to_meet_the_new_year_is_kept_in_the_settings(monkeypatch, tmp_path, words, mode):
    """Раньше будильника: «в полночь» у него — ближайшая, а праздник — раз в году."""
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setenv(sh.station_midnight.SETTING, "")
    live = _Live()
    live.will = sh.station_midnight.Will()
    live.alarms = types.SimpleNamespace(asked=lambda _rest: pytest.fail("просьба ушла будильнику"))
    live.light = types.SimpleNamespace(known=lambda: False, asked=lambda _rest: pytest.fail("просьба ушла лампе"))
    assert asyncio.run(sh.code_command(f"Игорёк, {words}", live, None, None, None, None))
    assert json.loads((tmp_path / "settings.json").read_text(encoding="utf-8")) == {"RBX_NEW_YEAR": mode}
    assert sh.os.environ["RBX_NEW_YEAR"] == mode and len(live.said) == 1


class _Result:
    def __init__(self, addressed: bool, said: list, acted: bool = False) -> None:
        self.addressed, self.said, self.acted = addressed, said, acted


def test_wordless_turn_keeps_ring_listening():
    """Голое «Игорёк» (ход без слов): кольцо показывает «слушаю», а не гаснет молча."""
    ring = _Ring()

    async def run() -> bool:
        return sh.wordless_tail(ring, _Result(addressed=True, said=[]))

    assert asyncio.run(run()) is True
    assert ring.states == ["listen"]


@pytest.mark.parametrize("said, acted", [(["У меня всё отлично."], False), ([], True)])
def test_answered_turn_does_not_touch_ring(said, acted):
    """Обычным ответом и криком зверя кольцом управляет динамик, а не этот хелпер."""
    ring = _Ring()

    async def run() -> bool:
        return sh.wordless_tail(ring, _Result(addressed=True, said=said, acted=acted))

    assert asyncio.run(run()) is False
    assert ring.states == []


class _Buttons:
    def __init__(self) -> None:
        self.armed_with = None

    def arm(self, ring) -> None:
        self.armed_with = ring
        ring.set("listen")


def test_wordless_turn_arms_window_without_wake():
    """#13: после голого «Игорёк» фраза «проверь обновления» без имени уходила модели — теперь окно без вейка."""
    ring, buttons = _Ring(), _Buttons()

    async def run() -> bool:
        return sh.wordless_tail(ring, _Result(addressed=True, said=[]), buttons)

    assert asyncio.run(run()) is True
    assert buttons.armed_with is ring and ring.states == ["listen"]


#: Тулы движения, лица и камеры (ADR-0160 §8 К3) — хост колонки их не ставит.
MOTION_FACE_CAMERA_TOOLS = (
    "get_perception_context",
    "play_animation",
    "people_list",
    "person_photo",
    "name_person",
    "find_similar",
    "merge_people",
    "navigate_to_waypoint",
    "navigate_to_coordinates",
    "move_direction",
    "stop_navigation",
    "get_current_pose",
    "list_waypoints",
    "save_waypoint",
    "delete_waypoint",
    "clear_waypoints",
    "start_mapping",
    "continue_mapping",
    "finish_mapping",
    "optimize_map",
    "load_map",
    "list_maps",
    "delete_map",
)


def test_device_facts_tell_model_it_can_report(monkeypatch):
    """Тул модели виден — факты велят им пользоваться (Шифу 09.11: «надо дать инструмент модели»)."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    facts = sh.device_facts({"report_issue", "phone_call", "search_web"})

    assert "report_issue" in facts and "never say you cannot" in facts
    assert "`phone_call` tool" in facts
    assert "проверь обновление" in facts


def test_device_facts_do_not_promise_tools_the_model_lacks(monkeypatch):
    """Тула у модели нет (срез по владельцам его отрезал) — факты не велят его вызывать: это делает код, модель
    называет человеку слова. 07.12 факты говорили «never say you cannot», а в запросе модели тула не было."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    facts = sh.device_facts({"search_web", "get_current_time"})

    assert "report_issue" not in facts and "phone_call" not in facts and "never say you cannot" not in facts
    assert facts.count("You have no tool for it") == 2
    assert "«Игорёк, пожалуйся, что …»" in facts and "«Игорёк, позвони маме»" in facts
    assert "never say «звоню»" in facts  # главное правило звонка остаётся при любом раскладе
    assert "проверь обновление" in facts and sh.JOKE_RULES in facts
    assert sh.SEARCH_FACT in facts  # незнакомое — искать, а не переспрашивать
    assert sh.device_facts() == facts.replace(sh.SEARCH_FACT, "")  # без сведений о срезе — как будто тулов нет


@pytest.mark.parametrize("gate, ear", [("1", True), ("0", False)])
def test_device_facts_know_the_city_and_the_ear(monkeypatch, gate, ear):
    """29.12: «будет ли снег на Новый год?» — «а в каком городе?»; «ты подслушиваешь?» — отвечала наугад. Сам город — в
    каждом ходе: в поездке он другой."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "home", "ip": "10.0.0.2"})
    monkeypatch.setenv("RBX_EAR_GATE", gate)
    facts = sh.device_facts()
    assert sh.PLACE_FACT in facts and (sh.EARS_FACT in facts) is ear and "Игорёк, перезагрузись" in facts


def test_device_facts_point_to_the_state_tool(monkeypatch):
    """«На сколько процентов ты сейчас говоришь»: с этим фактом модель зовёт тул состояния (3 из 3), без него — ни разу
    из трёх, в описании тула о громкости ни слова. Тула в срезе нет — факт о нём молчит."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    assert "volume" in sh.STATE_FACT and "`get_robot_status`" in sh.STATE_FACT

    assert sh.STATE_FACT in sh.device_facts({"get_robot_status"})
    assert "get_robot_status" not in sh.device_facts({"search_web"})


def test_volume_is_told_on_the_scale_it_is_set_in(monkeypatch):
    """«Поставь громкость на 50» и «какая громкость» — одна шкала, проценты кнопок, а не «157 из 255»."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    monkeypatch.setattr(sh.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setitem(sh.STATION_STATE, "volume", 230)
    monkeypatch.setattr(sh, "internet_now", lambda: "есть")
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sh.install_station_tools(stand)

    done, change = stand.tools._t_set_volume({"action": "set", "level": 50})
    known, state = asyncio.run(stand.tools._t_get_robot_status({}))

    assert done and known and state["volume"] == f"{change['new_volume']} %" == "50 %"
    assert (change["old_volume"], sh.volume_percent(sh.VOL_MIN), sh.volume_percent(sh.VOL_MAX)) == (87, 0, 100)


@pytest.mark.parametrize("wake, fronts, fact", [
    ("игорёк", ["echo"], "HUSH_FACT"), ("игорёк", [], "BUTTON_FACT"), ("марвин", ["echo"], "BUTTON_FACT")])
def test_device_facts_tell_how_to_stop_it(monkeypatch, wake, fronts, fact):
    """До v0.3.3 модель и после v0.3.2 отвечала, что песню останавливает только кнопка. Своё ухо знает одно имя."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    monkeypatch.setattr(sh, "WAKE_WORDS", [wake])
    monkeypatch.setattr(sh.station_hearing, "fronts", lambda base: fronts)
    facts = sh.device_facts({"sing"})

    assert getattr(sh, fact) in facts and ("hear nobody" in facts) is (fact == "BUTTON_FACT")


def test_device_facts_say_what_the_speaker_does_not_have(monkeypatch):
    """23.12 «включи музыку» → «Включаю» и тишина, «включи радио» → «Скажите «Игорёк, включи радио»»: о том, чего у
    колонки нет, факты молчали, и модель додумывала."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    assert sh.NOT_HERE in sh.device_facts()

    for missing in ("music player", "radio", "timers", "alarms", "lights"):
        assert missing in sh.NOT_HERE
    assert "never say «включаю»" in sh.NOT_HERE and "«Игорёк, включи блютуз»" in sh.NOT_HERE


def test_device_facts_give_the_lamp_only_to_a_model_that_has_its_tool(monkeypatch):
    """Иначе факты спорили бы с собой: «лампа — твоя» и тут же «светом ты не управляешь»."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    able, unable = sh.device_facts({"lamp"}), sh.device_facts({"search_web"})

    assert sh.station_light.LAMP_FACTS in able and "control of home devices other than the lamp" in able
    assert sh.OTHER_DEVICES not in able
    assert "lamp" not in unable and sh.OTHER_DEVICES in unable


@pytest.mark.parametrize("offered, ours", [
    ({"vacuum"}, "the vacuum cleaner"), ({"lamp", "vacuum"}, "the lamp and the vacuum cleaner")])
def test_device_facts_give_the_vacuum_only_when_it_is_joined(monkeypatch, offered, ours):
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    facts = sh.device_facts(offered)

    assert sh.station_vacuum.VACUUM_FACTS in facts and f"control of home devices other than {ours}." in facts
    assert sh.station_vacuum.NO_VACUUM_FACTS not in facts


def test_without_a_vacuum_the_model_is_told_not_to_promise_cleaning(monkeypatch):
    """28.12, пылесос ещё не подключён: «Игорёк, начни уборку» — «Запускаю общую уборку», и так трижды."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    facts = sh.device_facts({"lamp"})

    assert sh.station_vacuum.NO_VACUUM_FACTS in facts and sh.station_vacuum.VACUUM_FACTS not in facts
    assert "control of home devices other than the lamp." in facts


def test_invited_along_it_is_glad_to_go(monkeypatch):
    """30.12 семья звала с собой на праздники, а она: «меня не перевезти, останусь здесь»."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    assert "be glad to go" in sh.device_facts()


@pytest.mark.parametrize("now, offered, known, lamp", [
    ("2026-12-28", {"lamp"}, True, True), ("2027-01-01", set(), True, False), ("2027-06-01", {"lamp"}, False, False)])
def test_device_facts_know_new_years_eve_when_it_is_near(monkeypatch, now, offered, known, lamp):
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    noon = time.mktime(time.strptime(f"{now} 12", "%Y-%m-%d %H"))
    monkeypatch.setattr(sh.time, "time", lambda: noon)
    facts = sh.device_facts(offered)
    assert ("на Новый год поздравь нас громко" in facts) is known and ("a salute on the lamp" in facts) is lamp


@pytest.mark.parametrize("about, lamp, doing", [
    ({}, "", {}), ({"playing": False, "show": "Радио", "title": "Маяк"}, "", {}),
    ({"playing": True, "show": "Радио «Маяк»", "title": "Любэ - Конь"}, "every 5 min you yourself draw",
     {"plays": "Радио «Маяк»: Любэ - Конь", "lamp": "every 5 min you yourself draw"})])
def test_model_is_told_what_goes_on_by_itself(monkeypatch, about, lamp, doing):
    monkeypatch.delenv(sh.station_midnight.SETTING, raising=False)
    player = types.SimpleNamespace(about=lambda: about)
    light = types.SimpleNamespace(doing=lambda: lamp, known=lambda: True)
    assert sh.doing_now(player, light) == doing and sh.doing_now(None, None) == {}
    car = types.SimpleNamespace(doing=lambda: {"joined": True, "rpm": 750})
    assert sh.doing_now(None, None, car) == {"car": {"joined": True, "rpm": 750}}


def test_model_is_told_that_midnight_is_arranged(monkeypatch):
    """30.12 дома крик в полночь был включён, а на «ты нас поздравишь?» модель просила сказать, чтобы включили."""
    eve = time.mktime(time.strptime("2026-12-30 12", "%Y-%m-%d %H"))
    monkeypatch.setattr(sh.time, "time", lambda: eve)
    monkeypatch.setenv(sh.station_midnight.SETTING, sh.station_midnight.LOUD)
    light = types.SimpleNamespace(doing=lambda: "", known=lambda: True)
    assert "light a salute on the lamp and cheer" in sh.doing_now(None, light)["new_year"]
    assert "salute" not in sh.doing_now(None, None)["new_year"]


def test_device_facts_know_the_alarm_only_with_its_tool(monkeypatch):
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "net", "ip": "10.1.1.13"})
    able, unable = sh.device_facts({"alarm"}), sh.device_facts({"search_web"})

    assert sh.station_alarm.ALARM_FACTS in able and sh.ALARMS not in able and "radio, control of" in able
    assert "`alarm`" not in unable and sh.ALARMS in unable


def test_offered_tools_reads_the_slice_from_core(monkeypatch):
    """Срез берётся у ядра: агент «Личность», владельцы профиля колонки."""
    import types

    asked = []
    agents = types.ModuleType("rob_box_dialog.agents")
    agents.agent_spec = lambda name: f"spec:{name}"
    agents.tools_for = lambda spec, owners: asked.append((spec, owners)) or ("search_web", "set_volume")
    dialog = types.ModuleType("rob_box_dialog")
    dialog.agents = agents
    monkeypatch.setitem(sys.modules, "rob_box_dialog", dialog)
    monkeypatch.setitem(sys.modules, "rob_box_dialog.agents", agents)

    assert sh.offered_tools(["speech", "web"]) == frozenset({"search_web", "set_volume"})
    assert asked == [("spec:personality", ("speech", "web"))]


def test_offered_tools_is_empty_when_core_cannot_tell(monkeypatch):
    """Ядра нет или оно другое — пусто и строка в логе, а не падение старта хоста."""
    import types

    logs = []
    monkeypatch.setattr(sh, "log", logs.append)
    agents = types.ModuleType("rob_box_dialog.agents")
    agents.agent_spec = lambda name: (_ for _ in ()).throw(KeyError(name))
    dialog = types.ModuleType("rob_box_dialog")
    dialog.agents = agents
    monkeypatch.setitem(sys.modules, "rob_box_dialog", dialog)
    monkeypatch.setitem(sys.modules, "rob_box_dialog.agents", agents)

    assert sh.offered_tools(("speech",)) == frozenset()
    assert len(logs) == 1 and "срез тулов у ядра не узнать" in logs[0]


def _fake_core(monkeypatch):
    """Каталог тулов и knowledge ядра — подмена: пакетов ядра в окружении тестов нет."""
    import types
    from dataclasses import dataclass, field
    from types import MappingProxyType

    @dataclass(frozen=True)
    class Entry:
        name: str
        description: str
        parameters: object
        llm_visible: bool = True
        read_only: bool = False
        destructive: bool = True
        idempotent: bool = False
        skill: tuple = ()
        signature: object = field(default_factory=dict)

    tc = types.ModuleType("rob_box_core.tool_catalog")
    tc.ToolCatalogEntry, tc.CORE_SKILL = Entry, "core"
    tc.TOOL_CATALOG = (Entry("get_current_time", "time", {}),)
    tc._BY_NAME = MappingProxyType({"get_current_time": tc.TOOL_CATALOG[0]})

    @dataclass(frozen=True)
    class OwnerText:
        whole: str = ""

    @dataclass(frozen=True)
    class ToolGroup:
        stems: tuple
        tools: tuple

    kn = types.ModuleType("rob_box_dialog.knowledge")
    kn.ToolGroup, kn.TOOL_GROUPS = ToolGroup, MappingProxyType({"status": ToolGroup(("заряд",), ("get_robot_status",))})
    kn.TOOL_CLASSES = MappingProxyType({"get_current_time": "query"})
    kn.TOOLS_ALWAYS, kn.TOOLS_VISIBLE_MAX = ("speak_text", "get_current_time"), 12
    kn.OwnerText, kn.OUTCOME_OWNER_TEXT = OwnerText, MappingProxyType({"people_list": OwnerText("summary")})
    kn.SILENT_DONE_TOOLS = ("play_sound",)
    core, dialog = types.ModuleType("rob_box_core"), types.ModuleType("rob_box_dialog")
    core.tool_catalog, dialog.knowledge = tc, kn
    for name, mod in (
        ("rob_box_core", core),
        ("rob_box_core.tool_catalog", tc),
        ("rob_box_dialog", dialog),
        ("rob_box_dialog.knowledge", kn),
    ):
        monkeypatch.setitem(sys.modules, name, mod)
    return tc, kn


def _fake_owner_tables(monkeypatch):
    """Таблицы владельцев тулов ядра (``rob_box_dialog.owners``) — подмена, устроенная как в ядре v0.7: неизменяемые
    таблицы, срез с кэшем, чужой владелец — ``ValueError``."""
    import functools
    from types import MappingProxyType

    ow = types.ModuleType("rob_box_dialog.owners")
    ow.TOOL_OWNERS = MappingProxyType({"speech": ("set_volume",), "web": ("search_web",)})
    ow.OWNERS = tuple(ow.TOOL_OWNERS)
    ow._OWNER_OF = MappingProxyType({tool: port for port, tools in ow.TOOL_OWNERS.items() for tool in tools})
    ow.owner_of = lambda tool: ow._OWNER_OF.get(tool)

    @functools.lru_cache(maxsize=32)
    def _owned(names):
        unknown = sorted(set(names) - set(ow.OWNERS))
        if unknown:
            raise ValueError(f"незнакомые владельцы {unknown}")
        return frozenset(tool for port in names for tool in ow.TOOL_OWNERS[port])

    ow._owned = _owned
    ow.owned_tools = lambda owners: ow._owned(tuple(owners))
    dialog = types.ModuleType("rob_box_dialog")
    dialog.owners = ow
    for name, mod in (("rob_box_dialog", dialog), ("rob_box_dialog.owners", ow)):
        monkeypatch.setitem(sys.modules, name, mod)
    return ow


def test_host_tools_get_an_owner_in_core_tables(monkeypatch):
    """07.12: модель получала 7 тулов без ``report_issue`` и ``phone_call`` — у дописанных в каталог тулов не было
    владельца, а ядро отдаёт модели только тулы владельцев профиля. Хост заводит им порт «station»."""
    ow = _fake_owner_tables(monkeypatch)
    with pytest.raises(ValueError):
        ow.owned_tools(("speech", "station"))  # до правки такого владельца ядро не знает

    assert sh.adopt_host_tools(["report_issue", "phone_call"]) is True

    assert ow.TOOL_OWNERS["station"] == ("report_issue", "phone_call")
    assert ow.OWNERS == ("speech", "web", "station")
    assert ow.owner_of("phone_call") == "station" and ow.owner_of("set_volume") == "speech"
    assert ow.owned_tools(("speech", "web", "station")) == {"set_volume", "search_web", "report_issue", "phone_call"}
    with pytest.raises(TypeError):
        ow.TOOL_OWNERS["extra"] = ()  # таблица осталась неизменяемой, как в ядре


def test_host_tools_owner_refreshes_cached_slice(monkeypatch):
    """Срез ядро кэширует: тул, добавленный порту позже, должен попасть в уже спрошенный срез; повтор — без дублей."""
    ow = _fake_owner_tables(monkeypatch)
    assert sh.adopt_host_tools(["report_issue"])
    assert ow.owned_tools(("web", "station")) == {"search_web", "report_issue"}  # теперь это в кэше

    assert sh.adopt_host_tools(["report_issue", "phone_call"])

    assert ow.TOOL_OWNERS["station"] == ("report_issue", "phone_call")
    assert ow.owned_tools(("web", "station")) == {"search_web", "report_issue", "phone_call"}


def test_core_tools_the_model_need_not_see_are_hidden(monkeypatch):
    """Поиск по памяти: записи и так перед моделью. У порта он пропал — срез его не отдаёт."""
    ow = _fake_owner_tables(monkeypatch)
    assert sh.adopt_host_tools(["report_issue"], hidden=("search_web",))
    assert ow.owned_tools(("speech", "web", "station")) == {"set_volume", "report_issue"}
    assert ow.owner_of("search_web") is None


def test_host_tools_owner_fails_softly_on_another_core(monkeypatch):
    """Ядро другое (у среза нет кэша) — таблицы возвращаются как были, старт хоста не падает, в логе одна строка."""
    ow = _fake_owner_tables(monkeypatch)
    before = (ow.TOOL_OWNERS, ow.OWNERS, ow._OWNER_OF)
    del ow._owned
    ow.owned_tools = lambda owners: frozenset()
    logs = []
    monkeypatch.setattr(sh, "log", logs.append)

    assert sh.adopt_host_tools(["report_issue"]) is False

    assert (ow.TOOL_OWNERS, ow.OWNERS, ow._OWNER_OF) == before
    assert len(logs) == 1 and "модель их не увидит" in logs[0]


def test_host_tools_owner_is_not_claimed_when_slice_ignores_it(monkeypatch):
    """Подмена легла, а срез ядра тулов не отдаёт (считает иначе) — владельца в профиль писать нельзя: ``False``."""
    ow = _fake_owner_tables(monkeypatch)
    ow.owned_tools = lambda owners: frozenset({"set_volume"})
    monkeypatch.setattr(sh, "log", lambda line: None)

    assert sh.adopt_host_tools(["report_issue"]) is False
    assert "station" not in ow.OWNERS and "station" not in ow.TOOL_OWNERS


def test_host_tools_owner_without_core(monkeypatch):
    monkeypatch.setitem(sys.modules, "rob_box_dialog", None)  # пакета ядра нет — ImportError
    monkeypatch.setattr(sh, "log", lambda line: None)

    assert sh.adopt_host_tools(["report_issue"]) is False


def test_report_tool_registered_once(monkeypatch):
    tc, kn = _fake_core(monkeypatch)

    assert sh.register_report_tool() and sh.register_report_tool()
    assert [e.name for e in tc.TOOL_CATALOG].count("report_issue") == 1
    assert tc._BY_NAME["report_issue"].parameters["required"] == ["complaint"]
    assert kn.TOOL_CLASSES["report_issue"] == "query"
    assert kn.TOOLS_ALWAYS.count("report_issue") == 1 and kn.TOOLS_VISIBLE_MAX == 13  # своим местом, а не чужим

    sh.only_when_named("report_issue", sh.REPORT_WORDS)  # о жалобе молчат — и модель о ней не знает
    assert "report_issue" not in kn.TOOLS_ALWAYS and list(kn.TOOL_GROUPS) == ["report_issue", "status"]
    assert kn.TOOL_GROUPS["report_issue"] == kn.ToolGroup(sh.REPORT_WORDS, ("report_issue",))


def test_report_tool_handler_files_issue(monkeypatch):
    _fake_core(monkeypatch)
    calls = []

    class _Reporter:
        def file_by_model(self, complaint, title, details, with_log):
            calls.append((complaint, title, details, with_log))
            return {"status": "done", "issue_number": 21, "say": "Завёл issue номер 21."}

    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    monkeypatch.delenv("RBX_REPORT_DRY", raising=False)
    assert sh.install_report_tool(stand, _Reporter())
    ok, data = stand.tools._t_report_issue({"complaint": "нет логов на странице", "title": "логи", "with_log": False})

    assert ok and data["issue_number"] == 21
    assert calls == [("нет логов на странице", "логи", "", False)]


def test_own_click_is_not_a_phrase():
    """07.12 на колонке: после голого «Игорёк» щелчок «услышал» попадал в открытый микрофон фразой в 1,1 с и уходил
    в распознавание. Свой щелчок — фраза, начавшаяся при нём, в которой больше ничего нет. Числа — замер 23.12
    живым микрофоном: 12 щелчков, фраза всегда 1,11 с, начало от −0,09 до +0,07 с от начала щелчка."""
    clicked = (100.0, 100.232)  # щелчок: 0,232 с

    assert sh.own_click(99.91, 1.11, clicked) is True
    assert sh.own_click(100.07, 1.11, clicked) is True
    assert sh.own_click(100.3, 1.11, clicked) is True  # aplay запустился не сразу
    assert sh.own_click(99.9, 1.9, clicked) is False  # человек заговорил сразу после щелчка — фраза целиком в облако
    assert sh.own_click(103.0, 1.11, clicked) is False  # короткая фраза через три секунды — не щелчок
    assert sh.own_click(98.0, 1.11, clicked) is False  # началась задолго до щелчка
    assert sh.own_click(99.9, 1.11, (0.0, 0.0)) is False  # щелчка ещё не было


def test_short_words_near_the_click_are_not_the_click():
    """23.12 на колонке: просьбы «включи музыку» и «какая у тебя версия» начались за 0,34 с до щелчка «услышал», и
    хост выбросил их как щелчок — ни ответа, ни следа в распознавании."""
    clicked = (100.0, 100.232)

    assert sh.own_click(99.66, 1.26, clicked) is False  # «включи музыку»
    assert sh.own_click(99.66, 1.47, clicked) is False  # «какая у тебя версия»
    assert sh.own_click(99.66, 1.11, clicked) is False  # «да» до щелчка: короче фразы не бывает
    assert sh.own_click(100.05, 1.32, clicked) is False  # щелчок и сразу «да»: на 0,2 с дольше одного щелчка
    assert sh.own_click(100.5, 1.11, clicked) is False  # «да» через четверть секунды после щелчка


def test_play_click_remembers_when_it_sounded(monkeypatch, tmp_path):
    clip = tmp_path / "heard.raw"
    clip.write_bytes(b"\x00" * 11146)  # столько весит щелчок колонки: 0,232 с при 24 кГц
    spawned = []
    monkeypatch.setattr(sh, "HEARD_PCM", clip)
    monkeypatch.setattr(sh.subprocess, "Popen", lambda cmd, stdin=None: spawned.append(cmd))
    monkeypatch.setattr(sh, "_CLICK", [0.0, 0.0])

    before = sh.steady()
    sh.click()  # отклик кнопки — тот же щелчок, что «услышал»

    begin, end = sh._CLICK
    assert spawned and spawned[0][0] == "aplay"
    assert before <= begin <= sh.steady() and abs((end - begin) - 0.232) < 0.001
    assert sh.own_click(begin - 0.05, 1.11) is True and sh.own_click(begin + 5, 1.11) is False


def test_ring_tells_of_a_change_once():
    ring, told = sh.Ring(None), []
    ring.follower = told.append
    for state in ("listen", "listen", "think"):
        ring.set(state)
    ring.idle()
    assert told == ["listen", "think", "off"]


def test_ring_leds_get_different_colors(monkeypatch):
    """Шифу 09.11: «три светодиода, а горят одним цветом». Стиль color — у диодов разные цвета, alice — один."""
    shown = []
    ring = sh.Ring(None)
    monkeypatch.setattr(ring, "_show", shown.append)
    monkeypatch.setattr(sh, "LED_BRIGHT", 255)

    async def frame(style):
        monkeypatch.setenv("RBX_RING_STYLE", style)
        ring._patterns = {}
        ring.set("listen")
        ring._since = sh.time.monotonic() - 0.8  # пик дыхания
        task = asyncio.ensure_future(ring._run())
        await asyncio.sleep(0.02)
        task.cancel()
        return shown[-1]

    colored = asyncio.run(frame("color"))
    assert len({tuple(c) for c in colored}) == 3
    single = asyncio.run(frame("alice"))
    assert len({tuple(c) for c in single}) == 1
    assert set(sh.Ring.PALETTES) >= {"listen", "think", "speak", "call", "muted", "error", "off", "connect"}


def test_without_wake_anywhere_in_phrase():
    """09.11: «Набери Кир, Игорёк» (имя в конце) ушло модели, и та «позвонила» словами."""
    wake = sh.WAKE_WORDS[0]
    assert sh.without_wake(f"Набери кир {wake}") == "Набери кир"
    assert sh.without_wake(f"{wake}, набери маму") == "набери маму"
    assert sh.without_wake("набери маму") is None


@pytest.mark.parametrize("said, asked", [
    ("Студия, ты что, игорёк выключи радио", "игорёк, выключи радио"),  # 1.01, дома: до имени говорили не колонке
    ("Включи игорёк включи игорёк, радио джаз!", "игорёк, радио джаз!"),
    ("Игорёк, выключи радио", ""), ("Выключи радио, Игорёк!", ""), ("Игорёк, Игорёк, выключи радио", ""), ("выключи радио", ""),
    ("Не надо, Игорёк, петь", ""), ("Хватит, Игорёк, рисовать кота", "")])
def test_request_after_the_name_when_something_else_was_said_before_it(monkeypatch, said, asked):
    monkeypatch.setattr(sh, "WAKE_WORDS", ["игорёк"])
    assert sh.called_late(said) == asked


@pytest.mark.parametrize("phrase, known", [
    ("Скажи там, Игорёк, через пять минут напомни мне снять макароны", True), ("Поставь, Игорёк, таймер на пять минут", True),
    ("Не надо, Игорёк, напомни через пять минут маме", False), ("Кот, Игорёк, спит", False)])
def test_what_was_said_before_the_name_does_not_hide_the_request(tmp_path, phrase, known):
    """1.01 «Скажи там, Игорёк, через пять минут напомни…» ушло к модели: вместе с началом код просьбы не узнал."""
    live, phone = _Live(), types.SimpleNamespace(handle=lambda _rest: asyncio.sleep(0))
    live.alarms = sh.station_alarm.Alarms(tmp_path, lambda _line: None)
    assert asyncio.run(sh.safe_code_command(phrase, live, None, None, phone, None)) is known
    assert len(live.alarms.items) == known


def test_one_word_is_a_request_the_code_knows(tmp_path):
    """«Игорёк, музыку!» — так просят чаще, чем целой фразой. Каждую просьбу, в которую слово превращается, код понимает."""
    asked, phone = [], types.SimpleNamespace(handle=lambda _rest: asyncio.sleep(0), player=lambda: asyncio.sleep(0))
    live, listens = _Live(), types.SimpleNamespace(playing=False, asked=lambda rest: asked.append(rest))
    live.player = listens
    for word in ("Музыку!", "книгу", "города"):
        asyncio.run(sh.code_command(f"Игорёк, {word}", live, None, None, phone, None))
    assert asked == ["включи музыку", "включи книгу", "давай играть в города"]
    games = sh.station_games.Games(print, cities=Path(sh.__file__).parents[1] / "assets/cities.txt")
    for ask in set(sh.ONE_WORD.values()) - {"спой песню"}:  # что поёт, проверяет сам певец
        assert sh.station_media_ask.asked(ask) or games.asked(ask), ask


@pytest.mark.parametrize("letter, hailed", [(None, True), ([], False)], ids=["голосом", "в чате"])
def test_when_called_it_answers_at_once_and_listens(letter, hailed):
    """1.01 на «Игорёк, ты здесь?» модель отвечала через четыре секунды, а 30.12 в машине — через девять."""
    live = _Live()
    live.wordless = lambda: letter is not None
    assert asyncio.run(sh.code_command("Игорёк, ты здесь?", live, None, None, None, None))
    assert live.said == ["[heard]"] and live.hailed is hailed


def test_phone_tool_registered_and_dispatches(monkeypatch):
    tc, kn = _fake_core(monkeypatch)
    assert sh.register_tool(sh.PHONE_TOOL, sh.PHONE_TOOL_DESCRIPTION, sh.PHONE_TOOL_PARAMETERS)
    assert kn.TOOL_CLASSES["phone_call"] == "query" and "phone_call" in kn.TOOLS_ALWAYS
    asked, spoken = [], []

    class _Hfp:
        async def handle(self, text):
            asked.append(text)
            return "Звоню: Кир."

    class _Live:
        def speak(self, text):
            spoken.append(text)

    stand = types.SimpleNamespace(tools=types.SimpleNamespace())

    async def run():
        sh.install_phone_tool(stand, _Hfp(), _Live())
        ok, data = stand.tools._t_phone_call({"action": "dial", "who": "Киру"})
        bad = stand.tools._t_phone_call({"action": "dial"})
        await asyncio.sleep(0.01)
        return ok, data, bad

    ok, data, bad = asyncio.run(run())
    assert ok and data["status"] == "done" and bad[0] is False
    assert asked == ["набери Киру"] and spoken == ["Звоню: Кир."]


def test_action_tool_answers_with_its_own_words(monkeypatch):
    """Действие кругом кончается: человеку — фраза из исхода, а нет её — удача молчит, дело и так слышно."""
    _tc, kn = _fake_core(monkeypatch)
    before = dict(kn.OUTCOME_OWNER_TEXT)
    assert sh.register_tool("sing", "Sing.", {}, "action.local", "say")
    assert sh.register_tool("chimera_say", "Say.", {}, "action.local")
    assert sh.register_tool("lookup", "Look up.", {})
    assert [kn.TOOL_CLASSES[name] for name in ("sing", "chimera_say", "lookup")] == ["action.local"] * 2 + ["query"]
    assert kn.OUTCOME_OWNER_TEXT == {**before, "sing": kn.OwnerText(whole="say")}
    assert kn.SILENT_DONE_TOOLS == ("play_sound", "chimera_say")
    assert sh.register_tool("sing", "Sing.", {}, "action.local", "say")  # второй раз — ничего
    assert kn.TOOLS_ALWAYS.count("sing") == 1


def _phone_tool(monkeypatch, heard=()):
    """Тул ``phone_call`` с телефоном-подменой: (вызов, что ушло в звонки, строки лога)."""
    import collections

    asked, logs = [], []

    class _Hfp:
        async def handle(self, text):
            asked.append(text)
            return ""

    monkeypatch.setattr(sh, "HEARD", collections.deque(maxlen=20))
    monkeypatch.setattr(sh, "log", logs.append)
    for text in heard:
        sh.remember_heard(text)
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sh.install_phone_tool(stand, _Hfp(), types.SimpleNamespace(speak=lambda text: None))

    def call(args):
        async def run():
            result = stand.tools._t_phone_call(args)
            await asyncio.sleep(0.01)
            return result

        return asyncio.run(run())

    return call, asked, logs


@pytest.mark.parametrize("number, heard, said", [
    ("+7 916 123-45-67", "набери мне 8 916 123 45 67", True),  # «8…» и «+7…» — один номер
    ("89161234567", "запиши: +7 (916) 123-45-67, это Кир", True),
    ("123-45-67", "городской 123 45 67", True),  # короткий номер сверяется целиком
    ("+7 900 000-00-00", "позвони в пиццерию", False),  # цифр человек не называл
    ("+7 900 000-00-00", "набери 8 916 123 45 67", False),  # назвал другой номер
    ("8 916 123 45 67", "", False),
    ("+", "набери 8 916 123 45 67", False),  # в «номере» нет цифр
])
def test_number_was_said(number, heard, said):
    assert sh.number_was_said(number, heard) is said


def test_number_was_said_looks_at_each_phrase_separately():
    assert sh.number_was_said("89161234567", ["привет", "запомни номер 8 916 123 45 67"])
    assert not sh.number_was_said("12345", ["код 123", "через 45 минут"])  # цифры разных реплик не склеиваются
    assert not sh.number_was_said("89161234567", [])


def test_phone_tool_refuses_number_the_person_did_not_say(monkeypatch):
    """Номер из выдачи поиска или из чужого текста колонка не набирает: решает код, а не модель (ADR-0148)."""
    call, asked, logs = _phone_tool(monkeypatch, heard=["найди телефон пиццерии и позвони туда"])

    ok, data = call({"action": "dial", "who": "+7 900 000-00-00"})

    assert ok is False and data["status"] == "rejected" and data["reason"] == "number_not_said"
    assert asked == []  # до телефона дело не дошло
    assert not any("900" in line for line in logs)


@pytest.mark.parametrize("who", ["номер 8 900 000 00 00", "мне +7 900 000-00-00", "на номер 89000000000"])
def test_phone_tool_guard_reads_who_the_way_the_dialer_does(monkeypatch, who):
    """Сверяется тот номер, который наберёт ``station_hfp``: «номер …» и «мне …» он отбрасывает перед набором."""
    call, asked, _ = _phone_tool(monkeypatch, heard=["позвони в доставку"])

    ok, data = call({"action": "dial", "who": who})

    assert ok is False and data["reason"] == "number_not_said" and asked == []


def test_phone_tool_dials_number_the_person_said(monkeypatch):
    call, asked, logs = _phone_tool(monkeypatch, heard=["запомни номер Кира: 8 916 123-45-67", "а теперь набери его"])

    ok, data = call({"action": "dial", "who": "+79161234567"})

    assert ok and data["status"] == "done"
    assert asked == ["набери +79161234567"]
    assert any("«номер»" in line for line in logs) and not any("9161234567" in line for line in logs)


def test_phone_tool_forgets_numbers_said_long_ago(monkeypatch):
    call, asked, _ = _phone_tool(monkeypatch)
    sh.HEARD.append((sh.time.monotonic() - sh.HEARD_KEEP_S - 1, "набери 8 916 123-45-67"))

    ok, data = call({"action": "dial", "who": "89161234567"})

    assert ok is False and data["reason"] == "number_not_said" and asked == []


def test_phone_tool_dials_contact_whatever_was_said(monkeypatch):
    """Имя идёт в книгу контактов телефона — сверять его с репликой незачем; принять и сбросить можно всегда."""
    call, asked, logs = _phone_tool(monkeypatch)

    assert call({"action": "dial", "who": "маме"})[0] is True
    assert call({"action": "answer"})[0] is True and call({"action": "hangup"})[0] is True
    assert asked == ["набери маме", "прими", "сбрось"]
    assert any("«маме»" in line for line in logs)


def test_phone_tool_without_phone_link_refuses(monkeypatch):
    """Тул показан модели, а связи с телефоном нет (ход без микрофона, ``RBX_HFP=0``) — честный отказ."""
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sh.install_phone_tool(stand, None, None)

    ok, data = stand.tools._t_phone_call({"action": "dial", "who": "маме"})

    assert ok is False and data["reason"] == "unavailable"


class _Updater:
    def __init__(self, current: str = "v0.1.13", ends: str = "") -> None:
        """``ends`` — чем кончится установка; пусто — связь оборвалась."""
        self.installed, self.owed, self.ends, self.come = [], "", ends, 0
        self._current = current

    def owe(self, tag):
        self.owed = tag

    def arm_watchdog(self):
        self.installed.append("сторож")

    def current(self):
        return self._current

    def latest(self):
        return "v9.9.9", "Есть новая версия v9.9.9, у меня v0.1.13. Что нового: кольцо."

    def install(self, tag):
        self.installed.append(tag)
        return self.ends  # пусто — «не скачалось»: без перезапуска хоста в тесте


class _Live:
    def __init__(self) -> None:
        self.said, self.done, self._ring = [], [], None

    def earcon(self):
        pass

    def answer(self, asked, said):
        self.speak(said)

    def did(self, *deed):
        self.done.append(deed)

    def speak(self, text, key=""):
        self.said.append(text)

    def say_offline(self, key):
        self.said.append(f"[{key}]")

    async def drain(self):
        pass


def _update(text, updater, monkeypatch):
    import station_update as real_update

    fake = types.ModuleType("station_update")
    fake.update_command = lambda rest: "check" if "провер" in rest else ("install" if "обнов" in rest else "")
    fake.newer_than, fake.asks_news = real_update.newer_than, real_update.asks_news
    fake.offer_suffix = real_update.offer_suffix
    fake.install_phrase = real_update.install_phrase
    fake.should_restart, fake.told_not_to = real_update.should_restart, real_update.told_not_to
    fake.NEWEST = real_update.NEWEST
    monkeypatch.setitem(sys.modules, "station_update", fake)
    report = types.ModuleType("station_report")
    report.report_command = lambda rest: ("", "")
    monkeypatch.setitem(sys.modules, "station_report", report)
    live = _Live()
    asyncio.run(sh.code_command(f"{sh.WAKE_WORDS[0]}, {text}", live, updater, None, None, None))
    return live.said


def test_offers_are_told_one_by_one_and_more_is_not_for_the_lamp():
    """Варианты — отдельными фразами: первый звучит, пока озвучиваются остальные. «Ещё» после них — о них, а не о лампе и
    не о громкости."""
    told = {"найди подкаст про китай": "Первый — «А».\nВторой — «Б».\nКакой включить?", "ещё": "Больше ничего нет."}
    live = _Live()
    live.player = types.SimpleNamespace(choice=types.SimpleNamespace(
        asked=lambda rest: sh.station_choice.Wish("offer", "podcast", rest) if rest in told else None,
        do=lambda wish: told[wish.what]))
    live.light = live.loud = live.alarms = types.SimpleNamespace(
        ringing=(), asked=lambda *_args, **_given: pytest.fail("просьба ушла другому"))
    for phrase in told:
        assert asyncio.run(sh.code_command(f"{sh.WAKE_WORDS[0]}, {phrase}", live, None, None, None, None))
    assert live.said == ["Первый — «А».", "Второй — «Б».", "Какой включить?", "Больше ничего нет."]
    assert live.done[0][2] == {"do": "suggest", "kind": "podcast", "what": "найди подкаст про китай"}


def test_update_news_read_once_per_version(monkeypatch):
    """Шифу 09.11: «проверь» зачитал, «обновись» — то же самое ещё раз. Сводка по версии — один раз."""
    updater = _Updater()
    assert "Что нового" in " ".join(_update("проверь обновление", updater, monkeypatch))
    said = _update("обновись", updater, monkeypatch)
    assert not any("Что нового" in s for s in said) and updater.installed == ["v9.9.9"]


def test_update_without_check_tells_news_first(monkeypatch):
    """Сразу «обновись», без проверки, — сначала что нового, потом ставит."""
    updater = _Updater()
    said = _update("обновись", updater, monkeypatch)
    assert "Что нового" in said[0] and updater.installed == ["v9.9.9"]


def test_an_update_cut_by_the_road_goes_on_by_itself(monkeypatch):
    """Связь оборвалась посреди выпуска: он за колонкой, и повторять просьбу не нужно. Озвучена фраза заранее."""
    updater = _Updater()
    assert _update("обновись", updater, monkeypatch)[-1] == "[update_cut]" and updater.owed == "v9.9.9"


def test_even_which_version_is_new_it_learns_by_itself(monkeypatch):
    """Связи не хватило и на вопрос, есть ли новая: просьба всё равно за колонкой. А «проверь» — ответить, что не вышло."""
    import station_update

    updater = _Updater()
    updater.latest, updater.reached = (lambda: (None, "Не смог проверить обновление: гитхаб не ответил.")), False
    assert _update("обновись", updater, monkeypatch) == ["[update_cut]"] and updater.owed == station_update.NEWEST
    updater.owe("")
    assert "гитхаб не ответил" in _update("проверь обновление", updater, monkeypatch)[0] and not updater.owed


def test_changed_their_mind_about_the_update(monkeypatch):
    updater = _Updater()
    updater.owe("v9.9.9")
    assert _update("не надо обновляться", updater, monkeypatch) == ["Хорошо, обновляться не буду."] and not updater.owed


def test_slow_line_is_for_the_files_and_not_for_the_story(monkeypatch):
    """1.01 в машине рассказ «что нового» шёл по той же связи две минуты, и на файлы её не осталось. Качает она в стороне:
    тем временем с ней говорят."""
    monkeypatch.setattr(sh.station_net, "PACE", types.SimpleNamespace(slow=True))
    updater = _Updater()
    assert _update("обновись", updater, monkeypatch) == ["[update_slow]"]
    assert updater.owed == "v9.9.9" and not updater.installed
    assert _update("проверь обновление", _Updater(), monkeypatch)[0].startswith("Есть новая версия"), "спросили — расскажет"


@pytest.fixture
def owing(monkeypatch, tmp_path):
    """Колонка, за которой выпуск: прокрутить ``finish_update`` столько шагов. ``free`` — не занята ли она."""
    restarts = []
    monkeypatch.setattr(sh, "restart_self", lambda _mic, why, announce: restarts.append((why, announce)))
    monkeypatch.setattr(sh, "UNTOLD", tmp_path / "news_untold")

    def run(updater, steps, *, lost=(), free=lambda: True):
        rests, live = [], _Live()
        live.ready = lambda key: key == "update_go"
        guard = types.SimpleNamespace(lost=False)

        async def pause(seconds):
            rests.append(seconds)
            guard.lost = len(rests) in lost
            if len(rests) > steps:
                raise asyncio.CancelledError

        async def idle():
            return free()

        with pytest.raises(asyncio.CancelledError):
            asyncio.run(sh.finish_update(updater, live, guard, None, idle, pause))
        return live.said, rests, restarts

    return run


def test_it_brings_the_release_when_the_line_is_back(owing):
    """Связи нет — ждёт. Не выходит — пробует всё реже. Скачала — ставит и перезапускается, а о новом предложит спросить."""
    updater = _Updater(ends="Обновляюсь до v9.9.9, через минуту вернусь.")
    updater.owe("v9.9.9")
    answers = iter([False, False, True])
    updater.bring = lambda: next(answers)
    said, rests, restarts = owing(updater, 4, lost=(1,))
    assert said == ["[update_go]"] and updater.installed == ["v9.9.9", "сторож"] and restarts == [("обновление", False)]
    import station_update

    soon = station_update.SOON_S
    assert rests[:4] == [soon, soon, 2 * soon, 4 * soon] and sh.UNTOLD.exists()


def test_while_something_comes_it_does_not_wait_longer(owing):
    """Связь живёт по полминуты: каждый раз приходит кусок, и следующий просить сразу."""
    import station_update

    updater = _Updater()
    updater.owe("v9.9.9")

    def bring():
        updater.come += 1000
        return False

    updater.bring = bring
    assert owing(updater, 5)[1] == [station_update.SOON_S] * 6


def test_it_waits_till_nobody_listens(owing):
    """Скачано, а колонка рассказывает сказку: перезапуск посреди неё хуже старой версии."""
    updater = _Updater(ends="Обновляюсь до v9.9.9, через минуту вернусь.")
    updater.owe("v9.9.9")
    updater.bring = lambda: True
    assert owing(updater, 5, free=lambda: False)[0] == [] and not updater.installed


def test_it_owes_nothing(owing):
    updater = _Updater()
    updater.bring = lambda: pytest.fail("никто не просил")
    assert owing(updater, 3)[0] == []


def test_update_same_version_does_not_install(monkeypatch):
    """Версия совпала — latest не отдаёт тег, install не зовётся, фраза из результата проверки."""
    updater = _Updater(current="v0.2.5")

    def already():
        return None, f"Обновлений нет, у меня версия {updater.current()}."

    updater.latest = already
    said = _update("обновись", updater, monkeypatch)
    assert updater.installed == []
    assert said == ["Обновлений нет, у меня версия v0.2.5."]


@pytest.mark.parametrize("phrase, own", [
    ("какая у тебя громкость?", True),
    ("А какая сейчас громкость", True),
    ("Какой у тебя уровень громкости?", True),
    ("на какой громкости ты говоришь", True),
    ("насколько громко ты сейчас говоришь", True),
    ("скажи громкость в процентах", True),
    ("поставь громкость на пятьдесят", False),  # просьба, а не вопрос — тул модели
    ("ты громко говоришь", False),  # не вопрос: это просят потише
    ("какая громкость вредна для слуха", False),  # спрашивают не о колонке
    ("на сколько процентов ты сейчас говоришь", False),  # окольный вопрос: модели помогает факт о туле
    ("какой у тебя голос", False),
])
def test_volume_question(phrase, own):
    assert sh.volume_question(phrase) is own


def test_volume_question_is_answered_by_code(monkeypatch):
    """23.12 «какая у тебя громкость» → трижды из трёх «сообщить не могу»: число знает код, он и отвечает."""
    monkeypatch.setitem(sh.STATION_STATE, "volume", 230)
    live = _Live()

    done = asyncio.run(sh.code_command(f"{sh.WAKE_WORDS[0]}, какая у тебя громкость?", live, None, None, None, None))

    assert done and live.said == ["Громкость 87 из ста."]


def test_what_was_spent_is_told_by_code():
    """Модель этого не знает: спросили бы её — ответила бы числом с потолка."""
    live = _Live()
    live.spent = types.SimpleNamespace(told=lambda: "Сегодня на Яндекс ушло 3 рубля.")
    done = asyncio.run(sh.code_command("Игорёк, сколько ты потратил?", live, None, None, None, None))
    assert done and live.said == ["Сегодня на Яндекс ушло 3 рубля."]


ON = sh.station_light.Order("on")


class _Slow:
    """Лампа и жалобщик разом: оба отвечают человеку через сеть. Запоминает, чьим потоком их ждали."""

    def __init__(self) -> None:
        self.heard, self.work, self.threads = [], [], set()

    def asked(self, rest):
        self.heard.append(rest)
        return ON if "ламп" in rest else None

    def _slowly(self, *work):
        self.work.append(work)
        self.threads.add(threading.get_ident())
        return "Сделано."

    do = file = _slowly


def _code(phrase, light, reporter=None) -> tuple:
    """Фраза до модели: выполнил ли её код, и что было с динамиком и кольцом."""
    live = _Live()
    live.light, live._ring = light, _Ring()
    return asyncio.run(sh.code_command(phrase, live, None, reporter, None, None)), live


@pytest.mark.parametrize("phrase, work", [
    ("Игорёк, включи лампу", (ON,)),
    ("Игорёк, пожалуйся, что не поёшь", ("что не поёшь", True)),
])
def test_slow_work_does_not_hold_the_speaker(phrase, work):
    """Лампа и GitHub отвечают не сразу: кольцо показывает «думаю», а микрофон и кнопки тем временем живы."""
    slow = _Slow()
    done, live = _code(phrase, slow, slow)
    assert done and live.said == ["Сделано."] and live._ring.states == ["think"]
    assert slow.work == [work] and threading.get_ident() not in slow.threads


def test_what_the_code_did_with_the_lamp_is_told_to_the_model():
    """27.12: рисовал код, а «перерисуй» услышала модель — и перерисовала то, о чём просили три просьбы назад."""
    live = _code("Игорёк, включи лампу", _Slow())[1]
    assert live.done == [("включи лампу", "lamp", {"do": "on", "what": ""}, "Сделано.")]


def test_picture_from_the_chat_goes_straight_to_the_lamp():
    """Что на картинке, рассказала зрячая модель: «будильник на семь» и «портрет в рамке» на ней — не просьбы."""
    live, light = _Live(), _Slow()
    stranger = types.SimpleNamespace(asked=lambda *_args, **_given: pytest.fail("просьба ушла другому"), ringing=())
    live.light, live.alarms, live.frame, live.mail, live.routines = light, stranger, stranger, stranger, stranger
    phrase = sh.station_lamp_ask.after_picture("будильник в рамке показывает семь", "A red alarm clock", "разбуди меня")
    assert asyncio.run(sh.code_command(f"Игорёк, {phrase}", live, None, None, None, None))
    assert light.work == [(ON,)] and len(light.heard) == 1 and live.said == ["Сделано."] and len(live.done) == 1


def test_lamp_hears_every_phrase_said_to_the_speaker(monkeypatch):
    """После разговора о лампе «выключи» — тоже ей, а заговорили о другом — уже нет: для этого ей нужны и чужие фразы.
    Сказанного не колонке она не слышит."""
    monkeypatch.setitem(sh.STATION_STATE, "volume", 230)
    light = _Slow()
    assert _code("Игорёк, какая у тебя громкость?", light)[1].said == ["Громкость 87 из ста."]
    assert _code("включи лампу", light)[0] is False
    assert light.heard == ["какая у тебя громкость"] and light.work == []


class _Vacuum:
    """Пылесос: понимает «пропылесось», ``aside`` — играла ли в это время передача."""

    def __init__(self, joined: bool = True) -> None:
        self.aside: list = []
        self.known = lambda: joined

    def asked(self, rest, aside):
        self.aside.append(aside)
        return sh.station_vacuum.Order("start") if "пропылесось" in rest else None

    def do(self, order):
        return "Запустить пылесос?"


@pytest.mark.parametrize("status, refused", [("done", ""), ("unconfirmed", "unconfirmed")])
def test_named_frame_does_not_change_the_lamp_and_tells_the_real_result(status, refused):
    class FrameWall:
        def __init__(self):
            self.orders, self.thread = [], None

        asked = staticmethod(sh.station_frame.asked)

        def do(self, order):
            self.orders.append(order)
            self.thread = threading.get_ident()
            return sh.station_frame.Answer(status, "Проверил рамку.")

    live, light = _Live(), _Slow()
    live.light, live.frame = light, FrameWall()
    asyncio.run(sh.code_command("Игорёк, нарисуй на рамке кота", live, None, None, None, None))
    assert live.said == ["Проверил рамку."] and light.heard == [""] and not light.work
    assert live.frame.orders == [sh.station_frame.Order("draw", "кота")]
    assert live.frame.thread != threading.get_ident()
    assert live.done[0][:4] == ("нарисуй на рамке кота", "frame", {"do": "draw", "what": "кота"}, "Проверил рамку.")
    assert (live.done[0][4] if len(live.done[0]) > 4 else "") == refused


def test_a_sentence_about_an_alarm_on_the_frame_is_not_an_alarm():
    class FrameWall:
        def __init__(self):
            self.orders = []

        asked = staticmethod(sh.station_frame.asked)

        def do(self, order):
            self.orders.append(order)
            return sh.station_frame.Answer("done", "Надпись на рамке.")

    live = _Live()
    live.frame = FrameWall()
    live.alarms = types.SimpleNamespace(asked=lambda _text: pytest.fail("это не будильник"), heard=lambda: None)
    done = asyncio.run(sh.code_command("Игорёк, напиши на рамке «разбуди меня в 7»", live, None, None, None, None))
    assert done and live.frame.orders == [sh.station_frame.Order("text", "разбуди меня в 7")]


def test_an_unclear_request_for_the_frame_does_not_become_a_picture_on_the_lamp():
    """«Нарисуй на рамке» — а что, не сказано: спросит модель. Лампа раньше рисовала «на рамке»."""
    live, light = _Live(), _Slow()
    live.light, live.frame = light, types.SimpleNamespace(asked=sh.station_frame.asked,
                                                          do=lambda _order: pytest.fail("нечего показывать"))
    phone = types.SimpleNamespace(handle=_no_phone)
    assert not asyncio.run(sh.code_command("Игорёк, нарисуй на рамке", live, None, None, phone, None))
    assert light.heard == [""] and not light.work


@pytest.mark.parametrize("playing", [True, False])
def test_vacuum_is_asked_before_the_player_and_told_to_the_model(playing):
    """«Включи пылесос» — не радио с таким названием. А пока играет передача, «хватит» — ей."""
    live = _Live()
    live.vacuum, live._ring = _Vacuum(), _Ring()
    live.player = types.SimpleNamespace(playing=playing, asked=lambda _rest: pytest.fail("просьба ушла проигрывателю"))
    done = asyncio.run(sh.code_command("Игорёк, пропылесось", live, None, None, None, None))
    assert done and live.said == ["Запустить пылесос?"] and live.vacuum.aside == [playing]
    assert live.done == [("пропылесось", "vacuum", {"do": "start", "what": ""}, "Запустить пылесос?", "")]


def test_refusal_of_a_vacuum_that_is_not_joined_is_told_as_a_refusal():
    """28.12: в след попало «сделано», и на «попылесось» модель ответила, что пылесос подключён и убирает."""
    live = _Live()
    live.vacuum = _Vacuum(joined=False)
    assert asyncio.run(sh.code_command("Игорёк, пропылесось", live, None, None, None, None))
    assert live.done[0][-1] == "not_joined"


def test_memory_of_the_home_is_erased_with_the_talk_about_it():
    """«Сотри всё, что ты обо мне знаешь» — вопрос, «да» — стёрто: и записи, и разговор, в котором они звучали."""
    import station_memory

    class _Facts:
        def __init__(self):
            self.rows = {1: "Код домофона — 38", 2: "На даче две кошки"}

        def get_facts(self, limit, speaker_id):
            return [{"id": number, "fact": fact} for number, fact in self.rows.items()]

        def delete_fact(self, number):
            del self.rows[number]

    async def talk(*phrases):
        for phrase in phrases:
            assert await sh.code_command(f"Игорёк, {phrase}", live, None, None, None, None)

    live, facts, forgotten = _Live(), _Facts(), []
    live.memory = station_memory.Memory(facts, print)
    live.forget_talk = lambda: forgotten.append(len(facts.rows))

    asyncio.run(talk("сотри всё, что ты обо мне знаешь", "нет, не надо"))
    assert live.said[0].startswith("Стереть всё, что я помню? Это две записи.") and len(facts.rows) == 2
    assert forgotten == []
    asyncio.run(talk("забудь меня", "да, сотри всё"))
    assert facts.rows == {} and forgotten == [2] and "две записи" in live.said[-1]


@pytest.mark.parametrize("phrase, told", [("выключись", ["quiet"]), ("хватит", [])])
def test_told_to_turn_off_it_falls_silent_and_says_so(phrase, told):
    """28.12: на «выключайся» модель погасила лампу. Замолкает колонка сама, лампа горит."""
    live, light, stopped, offline = _Live(), _Slow(), [], []
    light.asked = lambda rest: None
    live.light, live.say_offline = light, offline.append
    live.stop, live.player = lambda: stopped.append("речь"), types.SimpleNamespace(
        playing=False, asked=lambda _rest: None, pause=lambda: stopped.append("передача"))
    bluetooth = types.SimpleNamespace(handle=lambda _rest: asyncio.sleep(0))
    assert asyncio.run(sh.code_command(f"Игорёк, {phrase}", live, None, None, bluetooth, None))
    assert stopped == ["речь", "передача"] and offline == told and live.said == [] and light.work == []


@pytest.mark.parametrize("hour, aloud", [(12, True), (23, False), (3, False)])
def test_a_deed_of_its_hour_goes_the_usual_way(monkeypatch, hour, aloud):
    """«В 23:55 включи радио» — та же просьба тем же путём, но ночью молча. Пылесос не спрашивает, запускать ли."""
    pages, sure = [], []

    async def say(text: str, loud: bool) -> str:
        pages.append((text, loud))
        return "Включаю."

    live = _Live()
    live.page = types.SimpleNamespace(say=say)
    live.vacuum = types.SimpleNamespace(asked=lambda text: "уборка" if "пылесос" in text else None,
                                        now=lambda order: sure.append(order) or "Поехал убирать.")
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=hour))
    monkeypatch.setattr(sh, "log", lambda line: None)
    asyncio.run(sh.on_time("включи радио", live))
    assert pages == [("включи радио", aloud)] and live.said == []
    asyncio.run(sh.on_time("пропылесось", live))
    assert sure == ["уборка"] and len(pages) == 1 and live.said == ["Поехал убирать."] * aloud


def _with_routine(monkeypatch, tmp_path, deeds: tuple) -> tuple:
    """Колонка со сценарием «я ушёл» и что с ней было: по порядку, вместе со звуками."""
    went: list = []

    class _Voice:
        """Говорит долго: пока ``slow`` не отпустят, первая фраза всё звучит."""

        proc, hushed, cut, slow = None, False, False, None

        async def say(self, line, mic, on_sound, voice, **_more):
            on_sound()
            await self.slow.wait()
            went.append(line)
            return 0.1

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "play_click", lambda: went.append("щелчок"))
    monkeypatch.setattr(sh, "remember_deed", lambda *_args: None)
    routines = sh.station_routine.Routines(tmp_path, lambda line: None)
    routines.save("я ушёл", list(deeds))
    lamp = types.SimpleNamespace(asked=lambda text: ON if "свет" in text else None,
                                 do=lambda wish: went.append("погас") or "Лампа погасла.")
    vacuum = types.SimpleNamespace(asked=lambda text, aside=False: "уборка" if text == "пропылесось" else None,
                                   now=lambda order: went.append("поехал") or "Поехал убирать.")
    stand = types.SimpleNamespace(rbx_routines=routines, rbx_light=lamp, rbx_vacuum=vacuum,
                                  ports=types.SimpleNamespace(stage=lambda *_: None),
                                  session=types.SimpleNamespace(snapshot=types.SimpleNamespace(
                                      voice=types.SimpleNamespace(applied=""))),
                                  speech=types.SimpleNamespace(say=lambda *_: None))
    return stand, _Voice(), went


def test_routine_does_everything_at_once_and_tells_after(monkeypatch, tmp_path):
    """«Я ушёл»: свет и пылесос не ждут, пока договорят про свет. Щелчок один, и пылесос не переспрашивает."""
    stand, voice, went = _with_routine(monkeypatch, tmp_path, ("погаси свет", "пропылесось"))

    async def leave() -> bool:
        voice.slow = asyncio.Event()
        live = sh.LiveOut(stand, voice, None)
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        leaving = asyncio.ensure_future(sh.code_command("Игорёк, я ушла", live, None, None, None, None))
        while "поехал" not in went:
            await asyncio.sleep(0.01)
        assert went == ["щелчок", "погас", "поехал"] and not leaving.done()
        voice.slow.set()
        done = await leaving
        live.close()
        return done

    assert asyncio.run(leave()) and went[3:] == ["Лампа погасла.", "Поехал убирать."]
    assert not stand.rbx_routines.running


@pytest.mark.parametrize("offline, ready, starts", [(True, True, True), (True, False, False), (False, True, False)],
                         ids=["облака нет", "праздновать нечем", "облако есть"])
def test_happy_new_year_without_the_cloud_starts_the_party(monkeypatch, tmp_path, offline, ready, starts):
    """«Игорёк, с Новым годом!» — а интернета нет: праздновать, а не отвечать, что его нет. Есть — ответит модель."""
    stand, voice, _went = _with_routine(monkeypatch, tmp_path, ())
    asked: list = []

    async def not_for_me(_text: str) -> None:
        return None

    async def midnight() -> bool:
        live, bt = sh.LiveOut(stand, voice, None), types.SimpleNamespace(handle=not_for_me)
        live.party = types.SimpleNamespace(at_once=lambda: asked.append(True) or ready)
        live.only_ready = offline
        done = await sh.code_command("Игорёк, с Новым годом!", live, None, None, bt, None)
        live.close()
        return done

    assert asyncio.run(midnight()) is starts and asked == [True] * offline


def test_question_about_the_car_is_answered_by_the_code(monkeypatch, tmp_path):
    """«Какой расход» — без модели и по фразам: каждая озвучена заранее. Чего в пути не озвучили, пробуем ещё раз."""
    stand, voice, went = _with_routine(monkeypatch, tmp_path, ())
    net, deeds = [], []
    car = types.SimpleNamespace(asked=lambda text: "расход" if "расход" in text else None, known=lambda: True,
                                trace=types.SimpleNamespace(deliver=None),
                                do=lambda order: ["Средний расход за поездку.", "Семь литров на сто."])
    stand.rbx_car = car
    monkeypatch.setattr(sh.station_car, "answer", _car_answer(sh.station_car.answer))
    monkeypatch.setattr(sh, "remember_deed", lambda _stand, *deed: deeds.append(deed[:3]))
    monkeypatch.setattr(sh, "OFFLINE_DIR", tmp_path / "offline")
    monkeypatch.setattr(sh, "AGAIN_S", 0.02)
    monkeypatch.setattr(sh, "ASIDE_S", 0.02)  # первая фраза ещё звучит — вторая попытка ждёт её конца, но не секунду

    async def synth(line, _voice):
        net.append(line)
        if len(net) == 2:
            raise OSError("тоннель")
        return b"\0" * 4800

    async def ride() -> tuple:
        voice.slow, voice.synth_pcm = asyncio.Event(), synth
        voice.slow.set()
        live = sh.LiveOut(stand, voice, None)
        live.offline.phrases.clear()
        real = live.refresh_offline
        monkeypatch.setattr(live, "refresh_offline", lambda delay=0.0: real())  # восьми секунд после старта не ждём
        car.learn({"car-1": "Средний расход за поездку.", "car-2": "Семь литров на сто."})
        done = await sh.code_command("Игорёк, какой расход", live, None, None, None, None)
        for _ in range(500):
            await asyncio.sleep(0.01)
            if car.ready("Семь литров на сто."):
                break
        live.close()
        return done, car.ready("Средний расход за поездку."), car.ready("Семь литров на сто.")

    assert asyncio.run(ride()) == (True, True, True)
    assert [line for line in went if line != "щелчок"] == ["Средний расход за поездку.", "Семь литров на сто."]
    assert deeds == [("какой расход", "car", {"what": "burn"})] and len(net) == 3


def _car_answer(answer):
    """Настоящий ответ, а вопрос уже понят: здесь важно, как его озвучат."""
    return lambda live, rest, _order: answer(live, rest, sh.station_car.Order("burn"))


def test_routine_may_ask_the_model_too(monkeypatch, tmp_path):
    """«Расскажи, какая погода» — дело для модели. Слова сценария внутри сценария — просто слова: иначе по кругу."""
    asked = []
    stand, voice, went = _with_routine(monkeypatch, tmp_path, ("расскажи, какая погода", "я ушёл"))

    async def turn(_stand, text, *_when):
        asked.append(text)
        return types.SimpleNamespace(addressed=True, said=[])

    monkeypatch.setattr(sh, "take_turn", turn)

    async def leave() -> None:
        voice.slow = asyncio.Event()
        live = sh.LiveOut(stand, voice, None)
        assert await sh.code_command("Игорёк, я ушёл", live, None, None, types.SimpleNamespace(handle=_no_phone), None)
        live.close()

    asyncio.run(leave())
    assert asked == ["Игорёк, расскажи, какая погода", "Игорёк, я ушёл"] and went == ["щелчок"]


async def _no_phone(_text: str) -> str:
    return ""


def test_routine_is_forgotten_by_the_word(monkeypatch, tmp_path):
    stand, voice, went = _with_routine(monkeypatch, tmp_path, ("погаси свет",))
    monkeypatch.setattr(sh, "remember_answer", lambda *_args: None)

    async def forget() -> None:
        voice.slow = asyncio.Event()
        voice.slow.set()
        live = sh.LiveOut(stand, voice, None)
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        assert await sh.code_command("Игорёк, забудь сценарий «я ушёл»", live, None, None, None, None)
        live.close()

    asyncio.run(forget())
    assert went == ["щелчок", "Забыл: «я ушёл»."] and stand.rbx_routines.items == []


def test_a_letter_about_the_lamp_is_a_letter(tmp_path):
    """«Передай Кульману, что лампа погасла»: слова о лампе в письме — не просьба к ней."""
    live, light = _Live(), _Slow()
    live.light, live.mail = light, sh.station_mail.Mail(tmp_path, print)
    assert asyncio.run(sh.code_command("Игорёк, передай Кульману, что лампа погасла", live, None, None, None, None))
    assert live.said == ["Передал Кульману: лампа погасла"] and light.heard == light.work == []


def test_a_letter_keeps_the_voice_that_dictated_it(tmp_path):
    """«Передай папе» — «что передать?» — и дальше без имени: запись уходит вместе со словами."""
    live = _Live()
    live.mail = sh.station_mail.Mail(tmp_path, print)
    live.mail.family = ("Папа",)
    for text, live.phrase, live.called in (("Игорёк, передай папе", b"call", True), ("Игорёк, включи свет", b"mum", False)):
        assert asyncio.run(sh.code_command(text, live, None, None, None, None))
    assert live.said == ["Что передать папе?", "Передал папе: включи свет"]
    (letter,) = live.mail.letters_to("Папа", 0)
    assert live.mail.sound(letter["id"]) == b"mum"


@pytest.mark.parametrize("state", [
    {"waiting": False}, {"busy": lambda: True}, {"alarms": types.SimpleNamespace(ringing=("подъём",))}, {"call": True},
    {"hour": 3}])
def test_a_letter_from_the_crew_waits_for_a_free_moment(tmp_path, monkeypatch, state):
    """Говорит, думает, звонит или ночь — письмо подождёт; освободилась — прочтёт, один раз."""
    live, clock = _Live(), {"hour": 12, "call": False}
    live.mail, live.alarms, live.player = sh.station_mail.Mail(tmp_path, print), None, None
    live.waiting, live.busy, live.tone = True, lambda: False, lambda _kind: None
    live.mail.asked("который час")
    live.mail.arrive("Кульман", "Приставка готова")
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=clock["hour"]))
    free = {name: vars(live).get(name) for name in ("waiting", "busy", "alarms")}

    async def run():
        for name, value in state.items():
            if name in clock:
                clock[name] = value
            else:
                setattr(live, name, value)
        carrier = asyncio.ensure_future(sh.mail_carrier(live, lambda: clock["call"], 0.01))
        await asyncio.sleep(0.05)
        held = list(live.said)
        clock.update(hour=12, call=False)
        vars(live).update(free)
        await asyncio.sleep(0.05)
        carrier.cancel()
        return held

    assert asyncio.run(run()) == [] and live.said == ["Кульман передаёт: Приставка готова."]


@pytest.mark.parametrize("state, told", [
    ({}, ["net_back"]), ({"waiting": False}, []), ({"busy": lambda: True}, []), ({"hour": 3}, []),
    ({"hour": 3, "_called": 3e9}, ["net_back"]),  # ночь, но с ней только что говорили
    ({"alarms": types.SimpleNamespace(ringing=("подъём",))}, []),
    ({"player": types.SimpleNamespace(tells_of_net=lambda: True)}, []),
    ({"player": types.SimpleNamespace(tells_of_net=lambda: False)}, ["net_back"]),
    ({"pending": types.SimpleNamespace(wish="просьба")}, [])])
def test_station_tells_that_the_net_is_back_when_nobody_talks(monkeypatch, state, told):
    """Говорит, думает, звонит или ночь — молчит. Передача, что ждала интернета, скажет о нём сама, и ответ на просьбу,
    которая его не застала, — тоже. А недостающие фразы озвучиваются сразу, и один раз: 30.12 в машине сеть появилась
    позже колонки, и без звука остались все."""
    said, naps, voiced = [], [], []
    live = types.SimpleNamespace(**{"waiting": True, "busy": lambda: False, "alarms": None, "player": None, "_called": 0.0,
                                    "say_offline": said.append, "hour": 12, "pending": sh.station_pending.Pending(),
                                    **state},
                                 refresh_offline=lambda delay: voiced.append(sum(naps)))
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=live.hour))
    monkeypatch.setattr(sh, "steady", lambda: 3e9)
    guard = types.SimpleNamespace(lost=True)

    async def pause(seconds: float) -> None:
        naps.append(seconds)
        guard.lost = sum(naps) < 400
        if sum(naps) > 900:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sh.net_crier(live, guard, pause=pause, clock=lambda: sum(naps)))
    assert said == told and voiced == [400]


def test_phrases_are_voiced_ahead_only_while_nobody_talks(monkeypatch):
    """В дороге сеть узкая: озвучить впрок можно и потом, а человек ждёт ответа сейчас."""
    monkeypatch.setattr(sh, "ASIDE_S", 0.01)
    live, voiced, talks = object.__new__(sh.LiveOut), [], [True]

    async def synth(text, voice) -> bytes:
        voiced.append((text, voice))
        return b"pcm"

    async def ride() -> list:
        live._voice, live.busy, live.phrase = types.SimpleNamespace(synth_pcm=synth), lambda: talks[0], b"question"
        live.pending = sh.station_pending.Pending()
        ahead = asyncio.ensure_future(live._voice_ahead("Бак полон.", ""))
        early = []
        for live.phrase, talks[0] in ((b"question", False), (b"", True)):  # её слушают; она отвечает
            await asyncio.sleep(0.03)
            early += voiced
        live.phrase, talks[0] = b"", False
        assert await ahead == b"pcm"
        return early

    assert asyncio.run(ride()) == [] and voiced == [("Бак полон.", None)]


def test_voicing_is_put_off_once_however_often_the_net_comes_back(monkeypatch, tmp_path):
    """Сеть вернулась и снова пропала: следующая попытка — одна, а не по одной за каждое её возвращение."""
    stand, voice, _ = _with_routine(monkeypatch, tmp_path, ())
    monkeypatch.setattr(sh, "OFFLINE_DIR", tmp_path / "offline")

    async def synth(_line, _voice) -> bytes:
        raise OSError("тоннель")

    async def ride() -> list:
        voice.synth_pcm = synth
        live, planned = sh.LiveOut(stand, voice, None), []
        for _ in range(3):
            live.refresh_offline()
            await live._refreshing
            planned.append(live._again)
        live.close()
        return [timer.cancelled() for timer in planned]

    assert asyncio.run(ride()) == [True, True, False]


def test_a_voice_from_the_chat_is_played_and_not_retold(tmp_path, monkeypatch):
    live = _Live()
    live.mail, live.alarms, live.player = sh.station_mail.Mail(tmp_path, print), None, None
    live.waiting, live.busy, live.tone = True, lambda: False, lambda _kind: None
    live.recording = lambda sound, words: live.said.append((sound, words))
    live.mail.family = ("Папа",)
    live.mail.arrive("Папа", "еду домой", urgent=True, sound=b"voice")
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=12))

    async def run():
        carrier = asyncio.ensure_future(sh.mail_carrier(live, lambda: False, 0.01))
        await asyncio.sleep(0.05)
        carrier.cancel()

    asyncio.run(run())
    assert live.said == ["Папа передаёт:", (b"voice", "еду домой")]


@pytest.mark.parametrize("whispers, loud", [(False, 1000), (True, 1000 * sh.station_whisper.HUSHED_GAIN)])
def test_a_recording_is_hushed_while_it_whispers(whispers, loud):
    queued = []
    voice = types.SimpleNamespace(whispers=lambda: whispers)
    voice.softly = lambda pcm: sh.Voice.softly(voice, pcm)
    live = types.SimpleNamespace(_voice=voice, sound=lambda pcm, what: queued.append((what, sh.audioop.max(pcm, 2))))
    sh.LiveOut.recording(live, (1000).to_bytes(2, "little") * 10, "еду")
    assert queued == [("еду", pytest.approx(loud, abs=1))]


@pytest.mark.parametrize("again, heard", [(0, []), (10, ["слушаю"])])
def test_after_a_letter_that_waits_for_an_answer_the_speaker_listens(tmp_path, monkeypatch, again, heard):
    """Договорила — и слушает без имени: ребёнок отвечает сразу, а «Игорёк» перед этим не говорит."""
    live, expected = _Live(), []
    live.mail, live.alarms, live.player = sh.station_mail.Mail(tmp_path, print), None, None
    live.waiting, live.busy, live.tone = True, lambda: False, lambda _kind: None
    live.mail.arrive("Кульман", "Ну как там приставка?", urgent=True, again=again)
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=12))

    async def run():
        carrier = asyncio.ensure_future(
            sh.mail_carrier(live, lambda: False, 0.01, expect=lambda: expected.append("слушаю")))
        await asyncio.sleep(0.05)
        carrier.cancel()

    asyncio.run(run())
    assert len(live.said) == 1 and expected == heard


class _Tv:
    """Телевизор: понимает «телевизор», а включать его или нет — по слову."""

    def __init__(self, joined: bool = True) -> None:
        self.aside: list = []
        self.known = lambda: joined

    def asked(self, rest, aside):
        self.aside.append(aside)
        do = "show" if "мультики" in rest else "pause"
        return sh.station_tv.Order(do, "мультики" * (do == "show")) if "телевизор" in rest else None

    def do(self, order):
        return "Ищу." if order.do == "show" else "Пауза."


@pytest.mark.parametrize("phrase, playing, said, hushed", [
    ("включи на телевизоре мультики", True, "Ищу.", ["pause"]), ("включи на телевизоре мультики", False, "Ищу.", []),
    ("телевизор, пауза", True, "Пауза.", [])])
def test_the_tv_and_the_station_do_not_play_together(phrase, playing, said, hushed):
    """Телевизор сейчас зазвучит — своё радио колонка ставит на паузу; а «телевизор, пауза» радио не касается."""
    live, orders = _Live(), []
    live.tv, live._ring = _Tv(), _Ring()
    live.player = types.SimpleNamespace(playing=playing, do=lambda order: orders.append(order.do),
                                        asked=lambda _rest: pytest.fail("просьба ушла проигрывателю"))
    assert asyncio.run(sh.code_command(f"Игорёк, {phrase}", live, None, None, None, None))
    assert live.said == [said] and orders == hushed and live.tv.aside == [playing]
    assert live.done[0][1:] == ("tv", {"do": "show" if said == "Ищу." else "pause",
                                       "what": "мультики" if said == "Ищу." else ""}, said, "")


class _Alarms:
    """Будильник: понимает «таймер» и «стоп», остальное — не к нему."""

    def __init__(self, ringing=()) -> None:
        self.ringing, self.done = ringing, []

    def asked(self, rest):
        return rest if "таймер" in rest or self.ringing and rest == "стоп" else None

    def do(self, order):
        self.done.append(order)
        self.ringing = ()
        return "" if order == "стоп" else "Поставил."

    def heard(self, button=False):
        self.ringing = ()
        return True


@pytest.mark.parametrize("phrase, done, said", [
    ("Игорёк, поставь таймер на пять минут", ["поставь таймер на пять минут"], ["Поставил."]),
    ("Игорёк, стоп", ["стоп"], []), ("Игорёк, включи лампу", [], ["Сделано."])])
def test_alarm_is_asked_first_and_any_request_silences_it(phrase, done, said):
    """Звонит, а с колонкой заговорили о лампе — значит, услышали. Лампа при этом слышит каждую фразу."""
    live, light = _Live(), _Slow()
    live.alarms, live.light, live._ring = _Alarms(ringing=("таймер",)), light, _Ring()
    assert asyncio.run(sh.code_command(phrase, live, None, None, None, None))
    assert (live.alarms.done, live.alarms.ringing, live.said) == (done, (), said)
    assert len(light.heard) == 1


@pytest.mark.parametrize("asks, said, timers", [
    (True, "Хорошо, не запускаю.", 1), (False, "Отменил: таймер на десять минут.", 0)])
def test_not_needed_is_about_the_last_question(tmp_path, asks, said, timers):
    """Поставили таймер, потом колонка спросила, запускать ли пылесос: «не надо» — о нём. Не спрашивала — о таймере."""
    live = _Live()
    live.alarms, live._ring = sh.station_alarm.Alarms(tmp_path, lambda line: None), _Ring()
    live.alarms.do(live.alarms.asked("таймер на 10 минут"))
    leave = sh.station_vacuum.Order("leave")
    live.vacuum = types.SimpleNamespace(asked=lambda rest, aside: leave if asks else None, known=lambda: True,
                                        do=lambda order: "Хорошо, не запускаю.")
    assert asyncio.run(sh.code_command("Игорёк, не надо", live, None, None, None, None))
    assert live.said == [said] and len(live.alarms.items) == timers


def test_words_of_a_person_do_not_leave_with_a_complaint(tmp_path):
    """«Завести баг» уносит хвост журнала в открытый GitHub. Что делал будильник — видно, о чём напомнить и что за
    сценарий — нет."""
    import station_setup

    log = []
    alarms = sh.station_alarm.Alarms(tmp_path, log.append)
    said = alarms.do(alarms.asked("напомни через час забрать анализы"))
    routines = sh.station_routine.Routines(tmp_path, log.append)
    learned = routines.save("я у врача", ["позвони маме"])
    stand = types.SimpleNamespace(rbx_alarms=alarms, rbx_routines=routines)
    log += [f"ход 1.20 с: {sh.said_in_log(stand, [said])}", f"ход 1.30 с: {sh.said_in_log(stand, [learned])}",
            f"ход 1.10 с: {sh.said_in_log(stand, ['Полдень.'])}"]
    path = tmp_path / "station.log"
    path.write_text("\n".join(log), encoding="utf-8")

    assert "анализы" in path.read_text(encoding="utf-8")
    assert station_setup.bug_lines(path, everything=False) == [
        "⏰ reminder: «…»", "🎬 save: «…»", "ход 1.20 с: «…»", "ход 1.30 с: «…»", "ход 1.10 с: ['Полдень.']"]


@pytest.mark.parametrize("key", [sh.KEY_ACTION, sh.KEY_VOL_UP, sh.KEY_VOL_DOWN])
def test_any_button_stops_the_bell_and_does_nothing_else(monkeypatch, key):
    """Спросонья попадают в любую: громкость остаётся как была."""
    monkeypatch.setitem(sh.STATION_STATE, "volume", 200)
    mic, stopped = _mic_key(), []
    live = types.SimpleNamespace(alarms=_Alarms(ringing=("будильник",)), stop=lambda: stopped.append(True))
    sh.Buttons(mic, _Ring(), live).on_key(key)
    assert stopped == [True] and live.alarms.ringing == ()
    assert sh.STATION_STATE["volume"] == 200 and not mic.cut


def test_bell_stopped_by_the_microphone_button_leaves_a_deaf_speaker_and_it_says_so(monkeypatch):
    """Кнопка уже отрезала микрофон, хотя хотели лишь тишины: промолчать — и колонка до вечера глухая."""
    monkeypatch.setitem(sh.STATION_STATE, "mic_muted", False)
    mic, said = _mic_key(), []
    live = types.SimpleNamespace(alarms=_Alarms(ringing=("будильник",)), stop=lambda: None, busy=lambda: False,
                                 say_offline=said.append)

    async def press() -> None:
        sh.Buttons(mic, types.SimpleNamespace(idle=lambda: None), live).on_key(sh.KEY_MUTE)

    asyncio.run(press())
    assert live.alarms.ringing == () and mic.cut and sh.STATION_STATE["mic_muted"] and said == ["mic_off"]


def _mic_key(cut: bool = False) -> types.SimpleNamespace:
    return types.SimpleNamespace(cut=cut, hushed=False, flush=lambda: None)


def test_bell_is_not_quieter_than_a_sleeper_needs(monkeypatch):
    """Громкость прибавлена на время звонка, и только если она мала."""
    mixer = []
    monkeypatch.setattr(sh.subprocess, "run", lambda command, **kwargs: mixer.append(command[-1]))
    for volume in (100, 230):
        monkeypatch.setitem(sh.STATION_STATE, "volume", volume)
        sh.ring_volume(True)
        sh.ring_volume(False)
    assert mixer == [str(sh.RING_VOLUME), "100"]
    sh.ring_volume(True, sh.VOL_MAX)  # новогодняя полночь — во весь голос
    assert mixer[2:] == [str(sh.VOL_MAX)]


def test_bell_sounds_through_the_same_queue_as_speech(monkeypatch):
    """Готовый звук ждёт конца фразы, звучит при заглушённом микрофоне, а кнопка его обрывает."""
    played = []

    class _Voice:
        proc, hushed = None, False

        async def play_pcm(self, pcm, mic=None, on_sound=None):
            on_sound()
            played.append(pcm)

        def stop(self) -> None:
            played.append("стоп")

    monkeypatch.setattr(sh, "log", lambda line: None)
    stand = types.SimpleNamespace(rbx_alarms=_Alarms(), ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))

    async def ring() -> None:
        live = sh.LiveOut(stand, _Voice(), None, _Ring())
        live._ring.state = "off"
        live.tone("ok")
        live.sound(b"\1\2", "звонок")
        await live.played()
        live.sound(b"\3\4", "звонок")
        live.stop()
        await live.played()
        live.close()

    asyncio.run(ring())
    assert played == [sh.station_offline.tone("ok"), b"\1\2", "стоп"]


@pytest.mark.parametrize("first", ["праздник", "чужая речь"])
def test_cancel_in_the_party_queue_keeps_other_requests(first):
    async def check():
        active = asyncio.Event()
        regular = asyncio.Event()
        ended = asyncio.Event()
        quiet = asyncio.Event()
        heard = []

        class Voice:
            proc, hushed = None, False

            async def play_pcm(self, pcm, mic=None, on_sound=None):
                heard.append(pcm)
                on_sound()
                if pcm == b"1":
                    active.set()
                    await ended.wait()
                if pcm == b"3":
                    regular.set()
                    await ended.wait()

            def stop(self):
                heard.append("стоп")
                ended.set()

        stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                      speech=types.SimpleNamespace(say=lambda *_: None))
        live = sh.LiveOut(stand, Voice(), None)
        try:
            if first == "чужая речь":
                live.sound(b"3", "чужая реплика")
                await regular.wait()
            flight = asyncio.create_task(live.play_party(quiet.is_set, ("первый", b"1"), ("второй", b"2")))
            if first == "праздник":
                await active.wait()
            else:
                await asyncio.sleep(0)
            live.sound(b"4", "дальше")
            quiet.set()
            await asyncio.wait_for(flight, 1)
            quiet.clear()  # то, что отменили, не оживает, когда до него дойдёт очередь
            ended.set()
            await live.played()
        finally:
            live.close()
        assert heard == ([b"1", "стоп", b"4"] if first == "праздник" else [b"3", b"4"])

    asyncio.run(asyncio.wait_for(check(), 3))


def test_speaker_tells_a_request_to_be_quiet_from_its_name(monkeypatch):
    """Праздник кончается от «стоп» и от кнопки, а не от имени, которое послышалось; отсчёт имя и вовсе не прервёт. Идёт
    он и в паузах между криками: кнопка тогда — тоже «стоп», а письма бригады ждут."""
    deaf = []

    class _Voice:
        proc, hushed = None, False

        async def play_pcm(self, pcm, mic=None, on_sound=None):
            deaf.append(mic.over.deaf)

        def stop(self) -> None:
            pass

    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))

    async def party() -> None:
        live = sh.LiveOut(stand, _Voice(), types.SimpleNamespace(over=types.SimpleNamespace(deaf=False)))
        live.sound(b"\1\2", "Три! Два! Один!", whole=True)
        live.sound(b"\1\2", "Ура!")
        await live.played()
        assert not live.busy()
        live.partying = True
        assert live.busy()
        live.stop(asked=False)
        assert live.hushes == 0
        live.stop()
        assert live.hushes == 1
        live.close()

    asyncio.run(party())
    assert deaf == [True, False]


def test_heroes_of_a_tale_have_voices_of_their_own(monkeypatch):
    """Сказка по ролям: рассказывает колонка, а герои говорят голосами, которые им раздало ядро. До v0.4 всех читал
    один голос."""
    spoken = []

    class _Voice:
        async def say(self, line, mic=None, on_sound=None, voice=None, **_more):
            on_sound()
            spoken.append((line, voice))
            return 0.1

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setenv("RBX_VOICE", "Russian_ReliableMan")
    chosen = types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=types.SimpleNamespace(applied=None)))
    stand = types.SimpleNamespace(session=chosen, speech=sh.station_stand.Speech(),
                                  ports=types.SimpleNamespace(stage=lambda *_: None))

    async def tell() -> None:
        live = sh.LiveOut(stand, _Voice(), None)
        stand.speech.say("t", 0, "Вернулись медведи домой.", None)
        stand.speech.say("t", 0, "Кто ел из моей чашки?", "Russian_PowerfulSeniorMan")
        await live.played()
        live.close()

    asyncio.run(tell())
    assert spoken == [("Вернулись медведи домой.", "Russian_ReliableMan"),
                      ("Кто ел из моей чашки?", "Russian_PowerfulSeniorMan")]


def test_ded_moroz_answers_the_phone(monkeypatch):
    """«Позвони Деду Морозу» — и следующие слова уже ему, без имени колонки. Дело для колонки назовут по имени."""
    spoken, guests = [], sh.station_guest

    class _Voice:
        hushed, proc = False, None

        async def say(self, line, mic=None, on_sound=None, voice=None, **_more):
            on_sound()
            spoken.append((voice, line))
            return 0.1

        async def play_pcm(self, pcm, mic=None, on_sound=None):
            on_sound()
            spoken.append(("гудки", len(pcm)))

        def stop(self):
            pass

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "play_click", lambda: None)
    monkeypatch.setattr(sh, "remember_answer", lambda *asked: None)
    monkeypatch.setattr(guests.random, "choice", lambda lines: lines[0])
    monkeypatch.setattr(sh.station_offline.OfflinePhrases, "key_for", lambda *_: "")
    monkeypatch.setenv("RBX_VOICE", "Russian_ReliableMan")
    chosen = types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=types.SimpleNamespace(applied=None)))
    stand = types.SimpleNamespace(session=chosen, speech=sh.station_stand.Speech(),
                                  ports=types.SimpleNamespace(stage=lambda *_: None))

    async def talk() -> None:
        live = sh.LiveOut(stand, _Voice(), None)
        live.call._ask = lambda role, **more: lambda question: json.dumps({"say": question.split("Человек: ")[-1][:6]})
        assert live.patience() == sh.ANSWER_S

        async def hears(text, named=False):
            live.called = named
            before = len(spoken)
            handled = await sh.code_command(f"Игорёк, {text}", live, None, None, _NoBt(), None)
            return handled, spoken[before:]

        assert await hears("позвони Деду Морозу", named=True) == (True, [
            ("Russian_ReliableMan", "Набираю Деда Мороза! Слышишь гудки?"), ("гудки", len(guests.ringing())),
            ("Дед Мороз", guests.MOROZ.hello[0])])
        assert live.asking() and live.patience() == guests.PATIENCE_S
        assert await hears("я Маша!") == (True, [("Дед Мороз", "я Маша")])
        assert (await hears("какая у тебя громкость", named=True))[1][0][0] == "Russian_ReliableMan"
        assert await hears("я Саша!", named=True) == (True, [("Дед Мороз", "я Саша")])
        assert await hears("погромче") == (False, []), "громкость — дело колонки"
        live.stop()
        assert not live.call.on and not live.asking() and await hears("я Маша!") == (False, [])
        live.close()

    asyncio.run(talk())


class _NoBt:
    """Телефон не подключён."""

    async def handle(self, _rest):
        return ""


@pytest.mark.parametrize("whispers", [False, True])
def test_a_guest_has_a_voice_of_his_own(monkeypatch, whispers):
    """Темп и тон колонки, о которых просили дома, гостя не касаются, а шепчет ночью и он."""
    monkeypatch.setenv("RBX_SPEED", "1.4")
    voice = object.__new__(sh.Voice)
    voice.whispers = lambda: whispers
    registry = types.ModuleType("rob_box_dialog_host.tts_voice_registry")
    registry.ROBOT_DEFAULT_PROVIDER, registry.default_voice_for = "minimax", lambda provider: "usual"
    registry.gender_of = lambda provider, name: {"Russian_PessimisticGirl": "female"}.get(name, "male")
    package = types.ModuleType("rob_box_dialog_host")
    package.tts_voice_registry = registry
    monkeypatch.setitem(sys.modules, "rob_box_dialog_host", package)
    monkeypatch.setitem(sys.modules, "rob_box_dialog_host.tts_voice_registry", registry)
    said = voice.manner("Снегурочка")
    whisperer = sh.station_whisper.WHISPERERS["female"][0]
    assert said["voice"] == (whisperer if whispers else "Russian_PessimisticGirl") and said["speed"] == 1.0
    assert voice.manner("Russian_ReliableMan")["speed"] == 1.4


def test_a_label_instead_of_an_answer_is_not_read_aloud(monkeypatch):
    """Модель повторила метку ядра («[ответ действием: …]») рядом со словами: вслух её не читаем. Одну метку вместо
    ответа ядро не пропустит само."""
    put = []
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh.LiveOut, "_put", lambda _self, line, voice, key: put.append((line, key)))
    monkeypatch.setattr(sh.LiveOut, "say_offline", lambda _self, key: put.append(("", key)))
    chosen = types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=types.SimpleNamespace(applied=None)))
    stand = types.SimpleNamespace(session=chosen, speech=sh.station_stand.Speech(),
                                  ports=types.SimpleNamespace(stage=lambda *_: None))

    async def answers() -> None:
        live = sh.LiveOut(stand, None, None)
        for line in ("[ответ действием: осёл не в списке — говорю сам]", "И-а! [ответ действием: сделано]", " "):
            stand.speech.say("t", 0, line, None)
        live.close()

    asyncio.run(answers())
    assert put == [("И-а!", "")]


def test_what_the_lamp_says_later_is_said_in_the_event_loop(monkeypatch):
    """Рисунок готов через секунды после ответа и в своём потоке, а очередь динамика живёт в цикле событий: из чужого
    потока её трогать нельзя."""
    light, vacuum, said = types.SimpleNamespace(tell=None), types.SimpleNamespace(tell=None), []
    monkeypatch.setattr(sh.LiveOut, "speak", lambda _self, line: said.append((line, threading.get_ident())))
    stand = types.SimpleNamespace(rbx_light=light, rbx_vacuum=vacuum,
                                  ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))

    async def later() -> None:
        live = sh.LiveOut(stand, None, None)
        await asyncio.to_thread(light.tell, "Нарисовал.")
        await asyncio.to_thread(vacuum.tell, "Убрал.")
        live.close()

    asyncio.run(later())
    assert said == [("Нарисовал.", threading.get_ident()), ("Убрал.", threading.get_ident())]


@pytest.mark.parametrize("slow, voiced, thinks, hums", [
    (True, True, 0.12, 1), (True, True, 0.0, 0), (False, True, 0.12, 0), (True, False, 0.12, 0)],
    ids=["думает долго", "ответила сразу", "связь быстрая", "ещё не озвучено"])
def test_while_the_model_thinks_on_the_road_it_hums(monkeypatch, pace, slow, voiced, thinks, hums):
    """1–2.01 в дороге первого слова ждали шесть секунд, и тишина после щелчка похожа на поломку."""
    monkeypatch.setattr(sh, "MULL_S", 0.05)
    if slow:
        pace.note(0.5)
    hummed: list = []
    live = types.SimpleNamespace(ready=lambda key: voiced and key == "mulls", mull=lambda: hummed.append(1))

    async def turn() -> None:
        with sh.mulling(live):
            await asyncio.sleep(thinks)
        await asyncio.sleep(0.1)  # ответ уже есть: хмыкать поздно

    asyncio.run(turn())
    assert len(hummed) == hums


@pytest.mark.parametrize("now, busy, said", [(None, False, ["mulls"]), (("Ответ.", None, ""), False, []), (None, True, [])],
                         ids=["тихо", "ответ озвучивается", "ответ звучит"])
def test_it_does_not_hum_over_the_answer(now, busy, said):
    told: list = []
    sh.LiveOut.mull(types.SimpleNamespace(_now=now, busy=lambda: busy, say_offline=told.append))
    assert told == said


def test_what_the_code_asked_is_asked_once():
    """Спросил будильник, пылесос, память, почта, проигрыватель, игра, список или машина — ответ без имени; второй раз
    его не ждём, даже если спросили разом. А позвали — «ты здесь?» — без имени ждём просьбу."""
    asks = [True] * 11
    device = types.SimpleNamespace(asking=lambda: asks.pop() if asks else False)
    live = types.SimpleNamespace(alarms=device, vacuum=device, memory=device, mail=device, offer=device, games=device,
                                 lists=device, call=device, place=device, car=device, hailed=False,
                                 player=types.SimpleNamespace(choice=device))
    assert sh.LiveOut.asking(live) and not sh.LiveOut.asking(live)
    live.hailed = True
    assert sh.LiveOut.asking(live) and not sh.LiveOut.asking(live)
    assert not sh.LiveOut.asking(types.SimpleNamespace(
        alarms=None, vacuum=None, memory=None, mail=None, offer=None, games=None, lists=None, call=None, place=None,
        car=None, hailed=False))


class _Proc:
    """Подмена aplay: ``hang`` — не выходит сам (как висящий на сломанном dmix)."""

    def __init__(self, hang=False, ignore_term=False):
        self.hang, self.ignore_term, self.signals, self.alive = hang, ignore_term, [], True
        self.stdin = io.BytesIO()

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        self.signals.append("TERM")
        if not self.ignore_term:
            self.alive = False

    def kill(self):
        self.signals.append("KILL")
        self.alive = False

    def wait(self, timeout=None):
        if self.alive:
            raise sh.subprocess.TimeoutExpired("aplay", timeout)
        return 0

    def communicate(self, data=None):
        while self.hang and self.alive:
            sh.time.sleep(0.01)
        return b"", b""


TALE = ("Жил на краю деревни мальчик Ваня. Каждую ночь кто-то тихо стучал к нему в окно. Три раза. Не громко. Как будто "
        "пальцем. Ваня спрашивал у соседей, кто это ходит.")


@pytest.mark.parametrize("line, deaf", [
    ("Игорёк на связи.", True), ("Игорьян, уточню: передать мне некому.", True), ("Полдень.", False)])
def test_its_own_name_in_its_own_words_is_not_a_call(monkeypatch, line, deaf):
    """28.12 колонка обратилась к человеку «Игорьян», услышала в этом себя, замолчала и начала фразу сначала."""
    heard: list = []

    class _Voice:
        proc, hushed, cut = None, False, False

        async def say(self, said, mic, on_sound, voice, **_more):
            heard.append(mic.over.deaf)
            return 0.5

        def stop(self) -> None:
            pass

    monkeypatch.setattr(sh, "log", lambda text: None)
    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))

    async def tell() -> None:
        live = sh.LiveOut(stand, _Voice(), types.SimpleNamespace(over=types.SimpleNamespace(deaf=False)))
        monkeypatch.setattr(live.offline, "key_for", lambda *_: "")
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        live._queue.put_nowait((line, None, ""))
        await live.drain()
        live.close()

    asyncio.run(tell())
    assert heard == [deaf]


@pytest.mark.parametrize("mistaken", [True, False])
def test_tale_goes_on_from_where_it_was_cut(monkeypatch, mistaken):
    """27.12 колонка дважды услышала в своей страшной сказке своё имя и замолчала. Договаривает с той же фразы — и на
    ней себя не слушает: остановилась бы снова. Шёпот остаётся шёпотом, а «Секунду, думаю» не повторяется."""
    told, now = [], [1000.0]

    class _Voice:
        proc, hushed, cut, ends = None, True, False, None

        async def say(self, line, mic, on_sound, voice, **_more):
            on_sound()
            self.cut, self.ends = False, asyncio.Event()
            told.append((line, voice, mic.over.deaf, self.hushed))
            if len(told) == 1:
                await self.ends.wait()
            return 0.5

        def stop(self) -> None:
            self.cut = True
            self.ends.set()

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(station_unsaid, "MISTAKEN", 60)
    monkeypatch.setattr(sh, "steady", lambda: now[0])
    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))
    mic = types.SimpleNamespace(over=types.SimpleNamespace(deaf=False))

    async def tell() -> None:
        live = sh.LiveOut(stand, _Voice(), mic)
        monkeypatch.setattr(live.offline, "key_for", lambda *_: "")
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        for item in ((TALE, "рассказчик", ""), ("Кто там?", "Ваня", ""), ("Секунду, думаю.", None, "thinking")):
            live._queue.put_nowait(item)
        while not told:
            await asyncio.sleep(0)
        now[0] += 3.0  # сорок знаков: первое предложение уже прозвучало
        live.stop()
        await live.drain()
        assert len(told) == 1 and live.unsaid.line == TALE and not live._voice.hushed
        assert live.go_on(mistaken) and not live.go_on(mistaken)
        await live.drain()
        live.close()

    asyncio.run(tell())
    rest = TALE[TALE.index("Каждую"):]
    head, other = rest.split(" Как") if mistaken else (rest, "")
    tail = [("Как" + other, "рассказчик", False, True)] if mistaken else []
    assert told[1:] == [(head, "рассказчик", mistaken, True), *tail, ("Кто там?", "Ваня", False, True)]


@pytest.mark.parametrize("said, playing, paused, lamp, goes", [
    ("продолжай", False, 0.0, False, True), ("ну давай дальше", False, 0.0, False, True),
    ("дальше", False, 0.0, True, False),  # о лампе только что говорили: «дальше» — ей
    ("продолжай сказку", False, 0.0, True, True), ("продолжай", True, 0.0, False, False),
    ("продолжай", False, 1e9, False, False),  # подкаст замолчал позже сказки
    ("продолжай в том же духе", False, 0.0, False, False)])
def test_go_on_is_about_what_was_cut_last(said, playing, paused, lamp, goes):
    """27.12: «продолжай» после оборванной сказки включало детское радио."""
    unsaid = station_unsaid.Unsaid()
    live = types.SimpleNamespace(unsaid=unsaid, player=types.SimpleNamespace(playing=playing, left_at=paused))
    assert not sh.goes_on(live, said, lamp)
    unsaid.keep([(TALE, None, "")], 0.0, False)
    assert sh.goes_on(live, said, lamp) is goes


@pytest.mark.parametrize("rest, known, told, left, order", [
    ("продолжи эту сказку", True, 1000.0, 500.0, False),  # только что рассказала сама — модели
    ("продолжи эту сказку", True, 500.0, 1000.0, True),  # играла передача — ей
    ("продолжай", True, 1000.0, 500.0, True), ("продолжай", False, 1000.0, 500.0, False),  # нечего — тоже модели
    ("продолжи сказку", True, 0.0, 500.0, True)])
def test_own_tale_is_continued_by_the_one_who_told_it(monkeypatch, rest, known, told, left, order):
    """30.12 на пробе: «продолжи эту сказку» — «Продолжать пока нечего. Скажи, что включить»."""
    monkeypatch.setattr(sh.time, "monotonic", lambda: 1100.0)
    resume = types.SimpleNamespace(do="resume")
    player = types.SimpleNamespace(playing=False, left_at=left, asked=lambda _text: resume,
                                   can_resume=lambda _order: known)
    live = types.SimpleNamespace(player=player, _stand=types.SimpleNamespace(told_at=told))
    assert (asyncio.run(sh.listening_order(live, rest, False, None)) is resume) is order


class _Teller:
    """Голос рассказчика: что озвучено заранее и что прозвучало. ``fails`` — сколько раз подряд на этой фразе нет сети,
    ``tears`` — сколько раз она обрывается на полуслове; ``holds`` — фраза звучит, пока не отпустят."""

    proc, hushed, cut, torn = None, False, False, False

    def __init__(self, fails=None, holds: str = "", tears=None) -> None:
        self.made, self.told, self.fails, self.holds = [], [], dict(fails or {}), holds
        self.free, self.tears = asyncio.Event(), dict(tears or {})

    def ahead(self, line, voice=None):
        async def speech():
            self.made.append(line)
            yield types.SimpleNamespace(finish_reason="")

        return sh.station_tts.Ahead(speech())

    async def say(self, line, mic, on_sound, voice, ahead=None, fetched=None):
        self.cut = self.torn = False
        if self.fails.get(line):
            self.fails[line] -= 1
            raise OSError("туннель")
        on_sound()
        if self.tears.get(line):
            self.tears[line] -= 1
            self.torn = True
            return 0.0
        self.told.append((line, ahead is not None and not ahead.failed))
        if fetched:
            fetched()
        if line == self.holds:
            await self.free.wait()
        return 0.0

    def stop(self) -> None:
        self.cut = True
        self.free.set()


def _teller_live(monkeypatch, voice, lines) -> "sh.LiveOut":
    """Динамик с рассказом в очереди."""
    monkeypatch.setattr(sh, "log", lambda line: None)
    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  speech=types.SimpleNamespace(say=lambda *_: None))
    live = sh.LiveOut(stand, voice, None)
    monkeypatch.setattr(live.offline, "key_for", lambda *_: "")
    monkeypatch.setattr(live.offline, "pcm", lambda key: None)
    for line in lines:
        live._queue.put_nowait((line, "дед", ""))
    return live


def test_next_phrases_are_ready_while_this_one_sounds(monkeypatch):
    """30.12, сказки в машине: перед каждой фразой — секунда тишины. Теперь следующие уже здесь — но не больше, чем
    нужно: прервут — пропадут."""
    monkeypatch.setattr(sh, "AHEAD", 2)
    tale = ["Жил-был дед.", "И была у него репка.", "Большая-пребольшая.", "Тянет-потянет.", "Вытянул!"]

    async def tell() -> _Teller:
        voice = _Teller(holds=tale[0])
        live = _teller_live(monkeypatch, voice, tale)
        await asyncio.sleep(0.05)
        assert voice.told == [(tale[0], False)] and voice.made == tale[1:3]
        voice.free.set()
        await live.drain()
        assert not live._ahead
        live.close()
        return voice

    voice = asyncio.run(tell())
    assert voice.told == [(tale[0], False), *((line, True) for line in tale[1:])] and voice.made == tale[1:]


def test_what_was_made_ahead_is_dropped_when_it_is_told_to_stop(monkeypatch):
    async def tell() -> None:
        voice = _Teller(holds="Раз.")
        live = _teller_live(monkeypatch, voice, ["Раз.", "Два.", "Три."])
        await asyncio.sleep(0.05)
        assert len(live._ahead) == 2
        live.stop()
        assert not live._ahead
        await live.drain()
        assert [line for line, _ in voice.told] == ["Раз."]
        live.close()

    asyncio.run(tell())


@pytest.mark.parametrize("stopped", [False, True])
def test_tale_waits_for_the_net_to_come_back(monkeypatch, stopped):
    """В туннеле терялось по фразе, и о каждой звучало «не получается говорить». Теперь ждёт и говорит ту же; сказали
    «хватит» — не ждёт."""
    online, sounds, real_sleep = [False, False, True], [], asyncio.sleep
    monkeypatch.setattr(sh.station_net, "online", lambda: online.pop(0) if online else True)

    async def tell() -> _Teller:
        voice = _Teller(fails={"Два.": 1})
        live = _teller_live(monkeypatch, voice, ["Раз.", "Два.", "Три."])

        async def sound(key: str) -> None:
            sounds.append(key)

        async def nap(_seconds: float) -> None:
            if stopped:
                live.stop()
            await real_sleep(0)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        monkeypatch.setattr(sh.asyncio, "sleep", nap)
        await live.drain()
        live.close()
        return voice

    told = [line for line, _ in asyncio.run(tell()).told]
    assert told == (["Раз."] if stopped else ["Раз.", "Два.", "Три."])
    assert sounds[:1] == ["net_lost"] and sounds.count("net_lost") == 1


def test_voice_that_stumbled_is_not_a_lost_net(monkeypatch):
    """Голос запнулся, а интернет на месте: фраза звучит со второго раза, и «связь пропала» никто не говорит."""
    monkeypatch.setattr(sh.station_net, "online", lambda: True)
    sounds = []

    async def tell() -> _Teller:
        voice = _Teller(fails={"Два.": 1})
        live = _teller_live(monkeypatch, voice, ["Раз.", "Два.", "Три."])

        async def sound(key: str) -> None:
            sounds.append(key)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        await live.drain()
        live.close()
        return voice

    assert [line for line, _ in asyncio.run(tell()).told] == ["Раз.", "Два.", "Три."] and not sounds


@pytest.mark.parametrize("trouble", ["fails", "tears"], ids=["ни звука", "на полуслове"])
def test_answer_that_lost_its_voice_waits_for_the_net(monkeypatch, trouble):
    """31.12, проба: загадка готова, а связь пропала, пока её озвучивали, — и человек услышал обрывок и тишину. Ответ в
    одну фразу колонка скажет, когда связь вернётся, а сама тем временем слушает."""
    sounds: list = []
    monkeypatch.setattr(sh.station_net, "online", lambda: False)

    async def tell() -> tuple:
        voice = _Teller(**{trouble: {"Зимой и летом одним цветом?": 1}})
        live = _teller_live(monkeypatch, voice, ["Зимой и летом одним цветом?"])

        async def sound(key: str) -> None:
            sounds.append(key)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        await asyncio.wait_for(live.drain(), 2)  # связи нет, а динамик свободен
        waits = live.pending.wish
        live.speak_as(waits.line, waits.voice)  # вернулась
        await live.drain()
        live.close()
        return voice.told, waits, live.pending.wish

    told, waits, left = asyncio.run(tell())
    assert [line for line, _ in told] == ["Зимой и летом одним цветом?"] and sounds == ["net_lost"]
    assert (waits.line, waits.voice) == ("Зимой и летом одним цветом?", "дед") and left is None


def test_party_without_a_voice_is_silent(monkeypatch):
    """Крик не озвучен, а интернета нет: «не получается говорить» посреди праздника, да на всю громкость, — ни к чему."""
    sounds: list = []
    monkeypatch.setattr(sh.station_net, "online", lambda: False)

    async def party() -> list:
        voice = _Teller(fails={"Ура!": 1})
        live = _teller_live(monkeypatch, voice, [])

        async def sound(key: str) -> None:
            sounds.append(key)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        monkeypatch.setattr(live, "voice", lambda: "дед")
        await asyncio.wait_for(live.play_party(lambda: False, ("Ура!", None), ("С Новым годом!", None)), 2)
        live.close()
        assert live.pending.wish is None
        return [line for line, _ in voice.told]

    assert asyncio.run(party()) == ["С Новым годом!"] and not sounds


@pytest.mark.parametrize("trouble", ["fails", "tears"], ids=["ни звука", "на полуслове"])
def test_answer_is_tried_again_when_only_the_voice_stumbled(monkeypatch, trouble):
    """Сеть на месте: второй раз — сразу, а не вышло и он — сказать об этом."""
    sounds: list = []
    monkeypatch.setattr(sh.station_net, "online", lambda: True)

    async def tell(times: int) -> list:
        voice = _Teller(**{trouble: {"Снег.": times}})
        live = _teller_live(monkeypatch, voice, ["Снег."])

        async def sound(key: str) -> None:
            sounds.append(key)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        await live.drain()
        live.close()
        assert live.pending.wish is None
        return [line for line, _ in voice.told]

    assert asyncio.run(tell(1)) == ["Снег."] and not sounds
    assert asyncio.run(tell(9)) == [] and sounds == ["tts_fail"] * (trouble == "fails")


def test_phrase_of_a_tale_torn_in_the_middle_is_told_again(monkeypatch):
    """Туннель посреди фразы сказки: раньше её конец пропадал, а сказка шла дальше."""
    online = [False, True]
    monkeypatch.setattr(sh.station_net, "online", lambda: online.pop(0) if online else True)

    async def tell() -> list:
        voice = _Teller(tears={"Два.": 1})
        live = _teller_live(monkeypatch, voice, ["Раз.", "Два.", "Три."])
        await live.drain()
        live.close()
        return [line for line, _ in voice.told]

    assert asyncio.run(tell()) == ["Раз.", "Два.", "Три."]


def test_after_the_tunnel_phrases_are_ready_again(monkeypatch):
    """В туннеле заранее не вышло ни одной; выехали — озвучена и следующая, а не каждая в свой черёд."""
    monkeypatch.setattr(sh, "AHEAD", 2)
    dark = [True]

    class _Tunnel(_Teller):
        def ahead(self, line, voice=None):
            async def speech():
                self.made.append((line, dark[0]))
                yield types.SimpleNamespace(finish_reason="error" if dark[0] else "")

            return sh.station_tts.Ahead(speech())

    async def tell() -> _Teller:
        voice = _Tunnel(holds="Раз.")
        live = _teller_live(monkeypatch, voice, ["Раз.", "Два.", "Три.", "Четыре."])
        await asyncio.sleep(0.05)
        dark[0] = False
        voice.free.set()
        await live.drain()
        live.close()
        return voice

    voice = asyncio.run(tell())
    assert voice.made[:2] == [("Два.", True), ("Три.", True)] and ("Три.", False) in voice.made
    assert voice.told == [("Раз.", False), ("Два.", False), ("Три.", True), ("Четыре.", True)]


def test_last_phrase_does_not_wait_for_the_net(monkeypatch):
    """Дальше сказать нечего: о сбое — сразу."""
    sounds = []
    monkeypatch.setattr(sh.station_net, "online", lambda: True)

    async def tell() -> None:
        live = _teller_live(monkeypatch, _Teller(fails={"Да.": 9}), ["Да."])

        async def sound(key: str) -> None:
            sounds.append(key)

        monkeypatch.setattr(live, "_fallback_sound", sound)
        await live.drain()
        live.close()

    asyncio.run(tell())
    assert sounds == ["tts_fail"]


@pytest.mark.parametrize("network, internet, told", [
    ("Дача", "есть", "Интернет есть. Вайфай — «Дача»."), ("", "есть, но медленный", "Интернет есть, но медленный."),
    ("Дача", "нет", "Вайфай есть, а интернета в нём нет."), ("", "нет", "Сети нет: ни вайфая, ни интернета.")])
def test_net_is_looked_at_and_not_remembered(monkeypatch, network, internet, told):
    """30.12 в машине на «проверь интернет» — «ни сети, ни адреса»: так было при запуске, а не сейчас."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": network, "ip": "10.0.0.2"})
    monkeypatch.setattr(sh, "internet_now", lambda: internet)
    assert sh.net_told() == told
    facts = sh.device_facts({sh.STATUS_TOOL})
    assert "10.0.0.2" not in facts and "whether the internet works" in facts
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sh.install_station_tools(stand)
    done, state = asyncio.run(stand.tools._t_get_robot_status({}))
    assert done and state["network"]["internet"] == internet


@pytest.mark.parametrize("text, asks", [
    ("проверь интернет", True), ("Проверь, пожалуйста, соединение", True), ("ты подключён к сети?", True),
    ("есть ли у тебя интернет", True), ("как работает интернет", False), ("включи интернет-радио", False),
    ("что такое интернет", False), ("проверь обновление", False)])
def test_what_is_asked_about_the_net(text, asks):
    assert sh.asks_for_net(text) is asks


@pytest.mark.parametrize("online, took, pulse, told", [
    (True, 0.2, 0.03, "есть"), (True, 1.5, 0.03, "есть, но медленный"), (True, 0.5, 0.46, "есть, но медленный"),
    (False, 2, 0.03, "нет")])
def test_slow_internet_is_told_apart(monkeypatch, online, took, pulse, told):
    now, pace = [0.0], sh.station_net.Pace()
    pace.note(pulse)

    def looks() -> bool:
        now[0] += took
        return online

    monkeypatch.setattr(sh.station_net, "PACE", pace)
    monkeypatch.setattr(sh.station_net, "online", looks)
    monkeypatch.setattr(sh.time, "monotonic", lambda: now[0])
    assert sh.internet_now() == told


@pytest.mark.parametrize("trouble_now, text, told_now, waits", [
    ("", "Игорёк, какая погода", "thinking", sh.station_pending.Wish(text="Игорёк, какая погода", lost=False)),
    ("", "", "llm_fail", None),
    ("no_internet", "Игорёк, какая погода", "will_answer", sh.station_pending.Wish(text="Игорёк, какая погода")),
    ("no_internet", "", "no_internet", None),  # писали на странице
])
def test_failed_turn_is_closed_in_the_memory_of_the_talk(monkeypatch, trouble_now, text, told_now, waits):
    """30.12: модель молчала сорок пять секунд, просьба осталась без ответа, и следующий ход исполнил и её. Дело в связи —
    просьба дождётся её."""
    said, told, key = [], [], trouble_now or "llm_fail"
    past = types.SimpleNamespace(_turns={"t1": 1, "t2": 2}, said=lambda *line, **given: said.append((line, given)))
    live = types.SimpleNamespace(offline=types.SimpleNamespace(text=lambda key: f"фраза {key}"), ready=lambda _key: True,
                                 pending=sh.station_pending.Pending(), say_offline=told.append)

    async def trouble(key: str) -> None:
        told.append(key)

    live.trouble = trouble
    monkeypatch.setattr(sh, "net_trouble", lambda: trouble_now)
    asyncio.run(sh.turn_failed(types.SimpleNamespace(engine=types.SimpleNamespace(log=past)), live, text))
    assert told == [told_now] and said == [(("t2", "t2-failed", f"фраза {key}"), {"delivered": True})]
    assert live.pending.wish == waits


def test_stop_cuts_the_ready_sound(monkeypatch):
    """Крик, звонок, готовая фраза: штатная остановка чистит очередь и глушит их проигрыватель."""
    spawned = []

    class _Player(_Proc):
        def communicate(self, data=None):
            self.pcm = data
            return b"", b""

    def popen(cmd, **_kw):
        spawned.append(_Player())
        return spawned[-1]

    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    voice = object.__new__(sh.Voice)
    voice.proc, voice.cut = None, False
    asyncio.run(voice.play_pcm(b"\x01\x00" * 100))
    assert [player.pcm for player in spawned] == [b"\x01\x00" * 100]

    queue = asyncio.Queue()
    queue.put_nowait(("ещё", None, ""))
    live_out = object.__new__(sh.LiveOut)
    live_out._queue, live_out._voice, live_out.unsaid = queue, voice, station_unsaid.Unsaid()
    live_out.early = sh.station_early.Early(str)
    live_out._ahead = {}
    live_out.stop()
    assert queue.empty() and spawned[0].signals == ["TERM"] and not spawned[0].alive


def test_stop_player_is_soft_first():
    """09.11 корень глухоты: SIGKILL aplay ломал общий микшер dmix, следующий звук висел. Сначала SIGTERM."""
    soft = _Proc()
    sh.stop_player(soft)
    assert soft.signals == ["TERM"]
    stubborn = _Proc(ignore_term=True)
    sh.stop_player(stubborn)
    assert stubborn.signals == ["TERM", "KILL"]


def test_wait_player_cuts_hung_playback():
    proc = _Proc(hang=True)
    asyncio.run(sh.wait_player(proc, b"\x00" * 100, 0.05, "тест"))
    assert proc.signals == ["TERM"] and not proc.alive


@pytest.mark.parametrize("cut", [False, True], ids=["само", "попросили замолчать"])
def test_a_stuck_player_does_not_stop_everything(monkeypatch, cut):
    """31.12, 16:27: aplay завис, запись в его трубу — вместе с ним, а трубу закрывал сам цикл событий и ждал замка,
    который держала запись. Одиннадцать минут ни слуха, ни кнопок. Здесь вместо aplay — программа, которая звука не
    берёт вовсе."""
    monkeypatch.setattr(sh, "aplay_cmd", lambda rate=0: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(sh, "PLAY_SLACK_S", 0.5)
    monkeypatch.setattr(sh, "log", lambda line: None)
    voice = object.__new__(sh.Voice)
    voice.proc, voice.cut, voice.torn = None, False, False

    class _Words:
        failed = False

        async def __aiter__(self):
            yield types.SimpleNamespace(finish_reason=None, samples=bytes(1 << 20), sample_rate=1 << 23)

        def drop(self) -> None:
            pass

    async def run() -> float:
        beats = [sh.steady()]

        async def beat() -> None:
            while True:
                await asyncio.sleep(0.02)
                beats.append(sh.steady())

        pulse = asyncio.ensure_future(beat())
        if cut:
            asyncio.get_running_loop().call_later(0.2, voice.stop)
        await voice._say_stream("слова", None, ahead=_Words())
        pulse.cancel()
        return max(after - before for before, after in itertools.pairwise(beats))

    assert asyncio.run(run()) < 1.0  # цикл жив всё это время
    assert voice.proc.poll() is not None and voice.torn is not cut  # снят; оборвалось само — фразу повторят


def test_stop_reaches_a_player_that_waits_for_sound():
    """aplay ждёт звука из трубы — SIGTERM его не будит, будит конец трубы. 31.12 без этого дошло до SIGKILL."""
    asleep = [sys.executable, "-c", "import signal, sys; signal.signal(signal.SIGTERM, lambda *_: None);"
                                    "print('ready', flush=True); sys.stdin.buffer.read()"]
    proc = sh.subprocess.Popen(asleep, stdin=sh.subprocess.PIPE, stdout=sh.subprocess.PIPE)
    assert proc.stdout.readline().strip() == b"ready"
    lines, log = [], sh.log
    sh.log = lines.append
    try:
        sh.stop_player(proc, "стоп")
    finally:
        sh.log = log
        proc.stdout.close()
    assert proc.wait(5) is not None and lines == []  # до SIGKILL не дошло


def test_hush_before_the_first_sound_is_not_a_failure():
    """Замолчать попросили между запуском aplay и первым куском: трубу закрыли мы сами."""
    proc = _Proc()
    proc.communicate = lambda data=None: (_ for _ in ()).throw(ValueError("write to closed file"))
    asyncio.run(sh.wait_player(proc, b"\x00" * 100, 5.0, "тест"))


def test_deaf_watchdog_unmutes_after_limit(monkeypatch):
    """Микрофон заглушён «на время речи» дольше DEAF_MAX_S — колонка снова слушает (35 мин глухоты 09.11)."""
    monkeypatch.setattr(sh, "DEAF_MAX_S", 0.0)
    mic = types.SimpleNamespace(muted=True, muted_since=0.0, flush=lambda: None)
    stopped = []
    live = types.SimpleNamespace(stop=lambda: stopped.append(True))

    async def run():
        task = asyncio.ensure_future(sh.deaf_watchdog(mic, live, every=0.01))
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(run())
    assert mic.muted is False and stopped


def test_deaf_watchdog_leaves_phone_call_alone(monkeypatch):
    monkeypatch.setattr(sh, "DEAF_MAX_S", 0.0)
    mic = types.SimpleNamespace(muted=True, muted_since=0.0, flush=lambda: None)
    live = types.SimpleNamespace(stop=lambda: None)

    async def run():
        task = asyncio.ensure_future(sh.deaf_watchdog(mic, live, in_call=lambda: True, every=0.01))
        await asyncio.sleep(0.05)
        task.cancel()

    asyncio.run(run())
    assert mic.muted is True


def test_llm_chain_defaults_to_deepseek_then_minimax(monkeypatch):
    """Цепочка мозгов колонки: DeepSeek основной, MiniMax фолбек (Шифу 20.11); с 28.12 DeepSeek сперва берётся из
    подписки MiniMax.

    Один провайдер ядро цепочкой не считает. Переменная окружения и settings.json важнее дефолта.
    """
    monkeypatch.delenv("ROBBOX_LLM_PROVIDERS", raising=False)
    assert sh.llm_chain() == ["deepseek-minimax", "deepseek", "minimax"]
    monkeypatch.setenv("ROBBOX_LLM_PROVIDERS", "minimax")
    assert sh.llm_chain() == ["minimax"]
    monkeypatch.setenv("ROBBOX_LLM_PROVIDERS", " deepseek, minimax , ")
    assert sh.llm_chain() == ["deepseek", "minimax"]


class _Clock:
    """Монотонные часы для порога удержания: тест двигает время сам, не ждёт 20 с."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


def _keys(clock, handler, on_hold, hold_s):
    keys = object.__new__(sh.Keys)
    keys._handler, keys._on_hold, keys._hold_s = handler, on_hold, hold_s
    keys._last, keys._down = 0.0, {}
    keys._loop = types.SimpleNamespace(call_soon_threadsafe=lambda fn, *a: fn(*a))
    return keys


def test_key_hold_fires_at_threshold_not_before(monkeypatch):
    """19 с удержания баг не заводят, 20 с — заводят один раз, не на каждом автоповторе."""
    clock = _Clock()
    monkeypatch.setattr(sh.time, "monotonic", clock.monotonic)
    presses, holds = [], []
    keys = _keys(clock, presses.append, holds.append, 20.0)

    keys._press(sh.KEY_ACTION)
    clock.now += 19.0
    keys._repeat(sh.KEY_ACTION)  # ядро шлёт автоповтор, палец ещё на кнопке
    assert holds == [] and presses == [sh.KEY_ACTION]

    clock.now += 1.0  # ровно 20 с от нажатия
    keys._repeat(sh.KEY_ACTION)
    keys._repeat(sh.KEY_ACTION)  # тот же палец — второй раз не зовём
    assert holds == [sh.KEY_ACTION]


def test_key_release_before_threshold_files_nothing(monkeypatch):
    """Отпустили раньше порога — удержание не считается, следующее короткое нажатие идёт как обычно."""
    clock = _Clock()
    monkeypatch.setattr(sh.time, "monotonic", clock.monotonic)
    holds = []
    keys = _keys(clock, lambda code: None, holds.append, 20.0)

    keys._press(sh.KEY_MUTE)
    clock.now += 19.0
    keys._release(sh.KEY_MUTE)
    keys._repeat(sh.KEY_MUTE)  # повтора после отпускания быть не должно, но и он не должен завести баг
    assert holds == []


def test_button_hold_files_bug_with_log_tail(tmp_path, monkeypatch):
    """Удержание доходит до file_bug_from_hold: в issue уходит хвост лога, реплика человека вырезана."""
    import station_setup as sh_setup  # noqa: E402

    log = tmp_path / "station.log"
    log.write_text(
        "18:49:12 \U0001f50a синтез: «секретная реплика»\n18:49:13 \U0001f9ed [turn-v2] отказ\n", encoding="utf-8"
    )
    (tmp_path / "VERSION").write_text("v0.7.10\n", encoding="utf-8")
    monkeypatch.setattr(sh, "BASE", tmp_path)
    sent = {}
    monkeypatch.setattr(sh_setup, "LOG_PATH", log)
    monkeypatch.setattr(sh_setup, "station_version", lambda repo=None: "station-test")
    import station_report

    monkeypatch.setattr(
        station_report,
        "_post",
        lambda url, token, payload, timeout=20: sent.update(payload=payload) or (201, {"number": 7}),
    )
    monkeypatch.setenv("GH_ISSUE_TOKEN", "tok")

    asyncio.run(sh.file_bug_from_button(sh.KEY_ACTION))

    body = sent["payload"]["body"]
    assert "удержанием кнопки" in body and "v0.7.10" in body
    assert "turn-v2" in body  # хвост лога на момент удержания
    assert "секретная реплика" not in body


def test_button_hold_without_a_token_leaves_a_letter(monkeypatch):
    """Чужая колонка: токена нет, и до 31.12 долгое нажатие кончалось строкой в журнале."""
    monkeypatch.delenv("GH_ISSUE_TOKEN", raising=False)
    monkeypatch.setattr(sh, "KEYS", Path("/no/such/.env"))
    monkeypatch.setattr("station_setup.file_bug_from_hold", lambda *a: pytest.fail("отправлять нечем"))
    said = []
    asyncio.run(sh.file_bug_from_button(sh.KEY_ACTION, types.SimpleNamespace(file=said.append)))
    assert len(said) == 1 and "кнопку" in said[0]


def test_safe_code_command_survives_a_crashing_command(monkeypatch):
    """Сбой команды кода (обновление, клип, жалоба) не роняет хост: лог, тон ошибки, фраза считается обработанной."""
    logs, tones, drained = [], [], []

    async def crashing(text, *a):
        raise RuntimeError("архив не распаковался")

    class _Live:
        def tone(self, kind):
            tones.append(kind)

        async def drain(self):
            drained.append(True)

    monkeypatch.setattr(sh, "code_command", crashing)
    monkeypatch.setattr(sh, "log", logs.append)

    assert asyncio.run(sh.safe_code_command("игорёк, обновись", _Live(), None, None, None, None)) is True
    assert tones == ["error"] and drained == [True]
    assert any("команда кода упала: RuntimeError: архив не распаковался" in line for line in logs)


def test_safe_code_command_passes_the_answer_through(monkeypatch):
    async def not_a_command(text, *a):
        return False

    monkeypatch.setattr(sh, "code_command", not_a_command)

    assert asyncio.run(sh.safe_code_command("игорёк, который час", None, None, None, None, None)) is False


# ---------------------------------------------------------------- лог в /tmp не растёт без предела (ревью 07.12)


def _log_fd(path, flags):
    pytest.importorskip("fcntl", reason="лог колонки — Linux")
    return os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600)


def test_trim_log_moves_the_past_aside_and_keeps_appending(tmp_path):
    """Лог перерос предел: прошлое — в ``.1``, файл с нуля, следующая строка ложится в начало (без дыры)."""
    log = tmp_path / "station.log"
    fd = _log_fd(log, os.O_APPEND)
    try:
        os.write(fd, b"x" * 2000)
        assert sh.trim_log(log, 1000, fd) is True
        assert (tmp_path / "station.log.1").read_bytes() == b"x" * 2000 and log.stat().st_size == 0
        os.write(fd, b"next line\n")
        assert log.read_bytes() == b"next line\n"
        assert sh.trim_log(log, 1000, fd) is False  # под пределом — не трогаем
    finally:
        os.close(fd)


def test_trim_log_leaves_alone_a_log_it_cannot_safely_cut(tmp_path):
    """Не на дозапись (запуск руками через ``>``) или stdout — другой файл: обрезка оставила бы дыру или чужой лог."""
    log, other = tmp_path / "station.log", tmp_path / "other.log"
    plain = _log_fd(log, 0)
    elsewhere = _log_fd(other, os.O_APPEND)
    try:
        os.write(plain, b"x" * 2000)
        os.write(elsewhere, b"y" * 2000)
        assert sh.trim_log(log, 1000, plain) is False
        assert sh.trim_log(log, 1000, elsewhere) is False
        assert log.stat().st_size == 2000 and other.stat().st_size == 2000
        assert not (tmp_path / "station.log.1").exists()
    finally:
        os.close(plain)
        os.close(elsewhere)


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="на Windows нет tzset")
@pytest.mark.parametrize("settings, offset", [({}, "+0300"), ({"RBX_TZ": "YEKT-5"}, "+0500")])
def test_new_host_sets_its_own_timezone(tmp_path, settings, offset):
    """23.12: в 14:47 по Москве колонка сказала «двенадцать сорок семь» — старый init-скрипт запускает её с
    ``TZ=CET-1``, а обновление по воздуху его не меняет. Пояс ставит хост: из настроек, без них — Москва."""
    (tmp_path / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
    env = {**os.environ, "RBX_BASE": str(tmp_path), "TZ": "CET-1"}
    env.pop("RBX_TZ", None)
    code = "import time, station_host; print(time.strftime('%z'))"

    out = subprocess.run([sys.executable, "-c", code], cwd=Path(sh.__file__).parent, env=env, check=True,
                         capture_output=True, text=True, encoding="utf-8")

    assert out.stdout.split()[-1] == offset


@pytest.mark.parametrize("mode", ["start_setup", "serve_setup_only"])
def test_timezone_from_the_page_works_at_once(monkeypatch, mode):
    """Пояс сохранили на странице — «который час» верен сразу, без перезапуска: и с ключами, и до них."""
    import station_setup as setup

    class _Page:
        def __init__(self, settings_path, env_path, auth, on_saved, log, **kwargs):
            self.on_saved = on_saved

        async def start(self):
            self.on_saved({"RBX_WAKE": "игорёк", "RBX_VOLUME": "200", "RBX_LED": "60", "RBX_TZ": "YEKT-5"}, [])
            raise OSError("дальше этой строки тесту не надо")

    class _Improv:
        def __init__(self, *args):
            pass

        async def start(self):
            pass

    for name in ("RBX_WAKE", "RBX_VOLUME", "RBX_LED", "RBX_RING_STYLE", "RBX_TZ", "TZ"):
        monkeypatch.setenv(name, os.environ.get(name, ""))  # после теста окружение вернётся
    monkeypatch.setattr(sh, "WAKE_WORDS", list(sh.WAKE_WORDS))
    monkeypatch.setattr(sh, "LED_BRIGHT", sh.LED_BRIGHT)
    monkeypatch.setitem(sh.STATION_STATE, "volume", 0)
    monkeypatch.setattr(sh, "Keys", lambda loop, on_key: None)
    monkeypatch.setattr(sh.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "SettingsServer", _Page)
    monkeypatch.setattr(setup, "Improv", _Improv)
    monkeypatch.setattr(sh.station_stand, "voices", dict)

    if mode == "start_setup":
        coro = sh.start_setup(types.SimpleNamespace(), None, _Ring(), types.SimpleNamespace())
    else:
        coro = sh.serve_setup_only()
    try:
        asyncio.run(coro)
        assert os.environ["TZ"] == "YEKT-5"
        assert not hasattr(time, "tzset") or time.strftime("%z") == "+0500"
    finally:
        monkeypatch.undo()
        if hasattr(time, "tzset"):
            time.tzset()


@pytest.mark.parametrize("changed, keys, anew", [
    ({}, [], False), ({"RBX_VOLUME": "120"}, [], False), ({"RBX_WAKE": "друг"}, [], True),
    ({"RBX_VOICE": "English_Jovialman"}, [], True), ({}, ["DEEPSEEK_API_KEY"], True)])
def test_new_name_voice_and_keys_need_a_fresh_start(monkeypatch, changed, keys, anew):
    """Беседа берёт их при запуске. Новое имя со страницы ядро не узнавало, а голос, выбранный раньше словами,
    возвращался поверх выбранного на странице."""
    import station_setup as setup

    restarts, answers = [], []
    now = {"RBX_WAKE": "игорёк,игорек", "RBX_VOICE": "Russian_ReliableMan", "RBX_VOLUME": "200", "RBX_LED": "60"}

    class _Page:
        def __init__(self, settings_path, env_path, auth, on_saved, log, **kwargs):
            self.on_saved = on_saved

        async def start(self):
            asyncio.get_running_loop().call_later = lambda delay, call, *args: restarts.append(call)
            answers.append(self.on_saved({**now, **changed}, keys))
            raise OSError("дальше этой строки тесту не надо")

    for name, value in now.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sh, "WAKE_WORDS", now["RBX_WAKE"].split(","))
    monkeypatch.setattr(sh, "LED_BRIGHT", sh.LED_BRIGHT)
    monkeypatch.setitem(sh.STATION_STATE, "volume", 0)
    monkeypatch.setattr(sh.subprocess, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(setup, "SettingsServer", _Page)
    monkeypatch.setattr(setup, "Improv", lambda *args: types.SimpleNamespace(start=_nothing))
    monkeypatch.setattr(sh.station_stand, "voices", dict)

    asyncio.run(sh.start_setup(types.SimpleNamespace(), None, _Ring(), types.SimpleNamespace()))
    assert answers == [anew] and restarts == [sh.restart_self] * anew


async def _nothing() -> None:
    pass


def test_usual_voice_is_the_one_before_the_first_ask(monkeypatch, tmp_path):
    """«Говори голосом Весельчак», потом другим, а «верни обычный» — к голосу со страницы, а не к заводскому."""
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(sh, "SETTINGS", settings)
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setenv("RBX_VOICE", "Russian_ReliableMan")
    monkeypatch.setenv("RBX_USUAL_VOICE", "")
    monkeypatch.delenv("RBX_USUAL_VOICE")
    voice = types.SimpleNamespace(applied=None)
    live = object.__new__(sh.LiveOut)
    live.refresh_offline = lambda delay: None
    live._stand = types.SimpleNamespace(session=types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=voice)))

    assert live.voice() == "Russian_ReliableMan" and not settings.exists()
    for voice.applied in ("English_Jovialman", "Russian_AttractiveGuy"):
        assert live.voice() == voice.applied
    assert json.loads(settings.read_text(encoding="utf-8")) == {
        "RBX_USUAL_VOICE": "Russian_ReliableMan", "RBX_VOICE": "Russian_AttractiveGuy"}


@pytest.mark.parametrize("outcome, colour, anew", [
    ("joined", "speak", True), ("refused", "muted", False), ("later", "muted", False)])
def test_change_of_the_network_is_told_aloud(monkeypatch, outcome, colour, anew):
    """Человек смотрит в телефон, а страница о сети, которой рядом нет, скажет лишь «не вышло»."""
    said, flashed, later = [], [], []
    monkeypatch.setattr(sh, "restart_self", lambda mic, why, announce: later.append(announce))
    ring = types.SimpleNamespace(flash=flashed.append)

    async def change():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "call_later", lambda seconds, what, *args: what(*args))
        sh.wifi_done(outcome, ring, None, types.SimpleNamespace(say_offline=said.append))

    asyncio.run(change())
    assert flashed == [colour] and later == ([False] if anew else [])
    assert said == [f"wifi_{outcome}"] and len(sh.station_offline.PHRASES[said[0]]) > 1


def test_name_of_the_network_in_russian(monkeypatch):
    """Имя сети идёт в факты устройства: «Мастерская», а не ``\\xd0\\x9c…``."""
    printed = types.SimpleNamespace(stdout="ssid=\\xd0\\x94\\xd0\\xbe\\xd0\\xbc\nip_address=10.1.1.13\n")
    monkeypatch.setattr(sh.subprocess, "run", lambda *args, **given: printed)
    assert sh.wifi_now() == {"ssid": "Дом", "ip": "10.1.1.13"}


@pytest.mark.parametrize("hour, uptime, awaited, hush, said", [
    (12, 9000.0, "", "", ["Обновился до версии v2. Слушаю."]), (23, 9000.0, "", "", []), (3, 9000.0, "", "", []),
    (3, 90.0, "", "", ["Обновился до версии v2. Слушаю."]),  # включили в розетку
    (3, 9000.0, "1", "", ["Обновился до версии v2. Слушаю."]),  # «обновись» сказали ночью
    (12, 9000.0, "", "1", []), (12, 90.0, "", "1", ["Обновился до версии v2. Слушаю."]),  # рядом спят и днём
    (12, 9000.0, "1", "1", ["Обновился до версии v2. Слушаю."])])
def test_nobody_is_woken_by_a_start_nobody_asked_for(monkeypatch, tmp_path, hour, uptime, awaited, hush, said):
    spoken, clock = [], tmp_path / "uptime"
    clock.write_text(f"{uptime} 1.0\n", encoding="utf-8")
    (tmp_path / "announced_version").write_text("v1", encoding="utf-8")
    monkeypatch.setattr(sh, "BASE", tmp_path)
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh.nobody_waits, "__defaults__", (clock,))
    monkeypatch.setattr(sh.time, "localtime", lambda: types.SimpleNamespace(tm_hour=hour))
    monkeypatch.setenv(sh.AWAITED, awaited)
    monkeypatch.setenv(sh.HUSH, hush)
    sh.announce_start(types.SimpleNamespace(begin=lambda t1: None, speak=spoken.append), "v2")
    assert spoken == said and (tmp_path / "announced_version").read_text(encoding="utf-8") == "v2"
    assert not {sh.AWAITED, sh.HUSH} & set(os.environ)  # следующий запуск — уже не по этой просьбе


def test_untold_news_are_offered_after_the_update(monkeypatch, tmp_path):
    """На плохой связи «что нового» не рассказывали: после обновления — предложить спросить. Один раз."""
    spoken = []
    monkeypatch.setattr(sh, "BASE", tmp_path)
    monkeypatch.setattr(sh, "UNTOLD", tmp_path / "news_untold")
    monkeypatch.setattr(sh, "nobody_waits", lambda: False)
    monkeypatch.setattr(sh.station_nap, "on", lambda: False)
    (tmp_path / "announced_version").write_text("v1", encoding="utf-8")
    sh.UNTOLD.touch()
    live = types.SimpleNamespace(begin=lambda t1: None, speak=spoken.append, say_offline=spoken.append)
    for version in ("v2", "v2", "v3"):
        sh.announce_start(live, version)
    assert spoken == ["Обновился до версии v2. Спроси, чему я научился.", "started", "Обновился до версии v3. Слушаю."]


def test_what_had_no_room_is_voiced_when_the_version_has_settled():
    """1.01: «на флешке тесно» — и двести фраз без голоса, хотя через десять минут места стало пятнадцать мегабайт."""
    done = []

    async def pause(seconds: float) -> None:
        done.append(seconds)

    asyncio.run(sh.settle_in_peace(types.SimpleNamespace(settle=lambda: done.append("убрано")),
                                   types.SimpleNamespace(refresh_offline=lambda: done.append("озвучено")), pause))
    assert done == [station_update.SETTLED_S, "убрано", "озвучено"]


@pytest.mark.parametrize("ip, online, trouble", [
    ("", True, "no_net"), ("10.1.1.13", False, "no_internet"), ("10.1.1.13", True, "")])
def test_no_wifi_and_wifi_without_the_internet_are_told_apart(monkeypatch, ip, online, trouble):
    """27.12 «проверь Wi-Fi» сбивало с толку: Wi-Fi был, интернета не было в нём."""
    monkeypatch.setattr(sh, "wifi_now", lambda: {"ssid": "", "ip": ip})
    monkeypatch.setattr(sh.station_net, "online", lambda: online)
    assert sh.net_trouble() == trouble
    assert not trouble or len(sh.station_offline.PHRASES[trouble]) > 1


@pytest.mark.parametrize("known, hints", [(True, [1, 0, 1, 0]), (False, [0, 0, 0, 0])])
def test_without_the_internet_only_ready_words_are_spoken(monkeypatch, known, hints):
    """Просьбу разобрало своё ухо, а голос — тоже из облака: звучит озвученное заранее, прочее молча пропускается. А
    какие слова понятны и так — раз в час и если машина знакома."""
    told, clock, phrases = [], [0.0], sh.station_offline.PHRASES

    class _Voice:
        proc, hushed, cut = None, False, False

        def softly(self, pcm):
            return pcm

        async def play_pcm(self, pcm, mic, on_sound):
            on_sound()
            told.append(live._now[0])

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "steady", lambda: clock[0])
    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  session=types.SimpleNamespace(snapshot=types.SimpleNamespace(
                                      voice=types.SimpleNamespace(applied=""))),
                                  speech=types.SimpleNamespace(say=lambda *_: None))
    live = None

    async def drive() -> list:
        nonlocal live
        live = sh.LiveOut(stand, _Voice(), None)
        monkeypatch.setattr(live.offline, "pcm", lambda key: b"\0\0" if key else None)
        monkeypatch.setattr(live.offline, "ready", lambda line: line in phrases["lamp_on"])
        live.only_ready = True
        live.speak("«Часть вторая».")
        live.speak(phrases["lamp_on"][0])
        await live.drain()
        live.only_ready, live.car = False, types.SimpleNamespace(known=lambda: known)
        given, hour = [], sh.HINT_S
        for now, key in ((0, "no_internet"), (600, "no_net"), (hour + 1, "no_net"), (3 * hour, "llm_fail")):
            clock[0], before = now, len(told)
            await live.trouble(key)
            assert told[before] in phrases[key]
            given.append(sum(line in phrases["own_words"] for line in told[before + 1:]))
        live.close()
        return given

    assert asyncio.run(drive()) == hints and told[0] == phrases["lamp_on"][0]


def test_line_is_put_together_of_voiced_sentences():
    """«Мимо! Это кит?» впрок не озвучено, а каждое предложение — да. Чужим голосом и в письме фраза остаётся целой."""
    live, put = sh.LiveOut.__new__(sh.LiveOut), []
    live.voice, live._put = lambda: "свой", lambda *item: put.append(item)
    live.offline = types.SimpleNamespace(pieces=lambda text: ["Мимо!", "Это кит?"] * (text == "Мимо! Это кит?"))
    live._letter, live.guise = None, ""
    for text, who in (("Мимо! Это кит?", ""), ("Эх! Это кит?", ""), ("Мимо! Это кит?", "лиса")):
        live.speak(text, who=who)
    live._letter = []
    live.speak("Мимо! Это кит?")
    assert put == [("Мимо!", "свой", ""), ("Это кит?", "свой", ""), ("Эх! Это кит?", "свой", ""),
                   ("Мимо! Это кит?", "лиса", ""), ("Мимо! Это кит?", "свой", "")]


@pytest.mark.parametrize("mute, sayable, said", [
    (True, False, "Ура! Ещё раз?"), (True, True, "Ура! Это кит. Ещё раз?"), (False, False, "Ура! Это кит. Ещё раз?")])
def test_game_says_what_is_voiced_when_there_is_no_net(mute, sayable, said):
    told = []

    async def drain():
        pass

    live = types.SimpleNamespace(only_ready=mute, sayable=lambda text: sayable, earcon=lambda: None, drain=drain,
                                 answer=lambda asked, line: told.append(line))
    move = sh.station_games.Reply("Ура! Это кит. Ещё раз?", brief="Ура! Ещё раз?", asks=True)
    assert asyncio.run(sh.play_move(live, "да", move)) and told == [said]


@pytest.mark.parametrize("aloud", [False, True])
def test_letter_is_answered_with_letters(monkeypatch, aloud):
    """На письмо со страницы ответ — текстом, а вслух — только если просили. Песню не прочитать: она звучит всегда."""
    told, notes = [], []

    class _Voice:
        proc, hushed, cut = None, False, False

        def whispers(self):
            return self.hushed

        async def say(self, line, mic, on_sound, voice, **_more):
            on_sound()
            told.append(line)
            return 0.5

        async def play_render(self, render, mic, on_sound):
            told.append("песня")

    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "play_click", lambda: told.append("щелчок"))
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=12))
    stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                  session=types.SimpleNamespace(snapshot=types.SimpleNamespace(
                                      voice=types.SimpleNamespace(applied=""))),
                                  speech=types.SimpleNamespace(say=lambda *_: None))

    async def answer() -> list:
        live = sh.LiveOut(stand, _Voice(), None)
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        live.page = types.SimpleNamespace(note=notes.append)
        with live.letter(aloud) as lines:
            assert live.wordy() is not aloud  # зверям сказки на странице не место
            stand.ports.stage(1, 1, "addressed", "started")
            live.say_offline("thinking")
            stand.speech.say(1, 1, "Киты поют.", None)
            live.tone("ok") if not aloud else None
            await live.trouble("llm_fail")
            live.hold("«Калинка»", object.__new__(sh.station_song.Render))
            await live.drain()
        live.later("Готово: кит.")
        live.speak("Дальше вслух.")
        await live.drain()
        live.earcon()  # позвали голосом — и рассказывать снова вслух
        live.later("Готово: слон.")
        await live.drain()
        assert not live.wordy()
        live._voice.hushed = True
        assert live.wordy()  # и сказке шёпотом
        live.close()
        return lines

    lines = asyncio.run(answer())
    assert lines[0] == "Киты поют." and lines[1] in sh.station_offline.PHRASES["llm_fail"] and len(lines) == 2
    words = [line for line in told if line not in sh.station_offline.PHRASES["thinking"]]
    late = ["Готово: кит."]  # просили вслух — вслух и то, что выяснилось позже
    assert words == [*(lines if aloud else []), "песня", *(late if aloud else []), "Дальше вслух.", "щелчок",
                     "Готово: слон."]
    assert notes == ([] if aloud else late)


def test_tale_from_the_chat_is_told_at_home_by_the_same_voices(monkeypatch):
    """01.01: сказка пришла в чат буквами, а «на колонке» её не рассказало."""
    told = []
    live = types.SimpleNamespace(_letter=None, _aloud=True, _unheard={}, _queue=types.SimpleNamespace(
        put_nowait=lambda item: told.append(item)), only_ready=False, guise="", _now=None, _since=0.0, voice=lambda: "обычный")
    live._put = lambda *part: sh.LiveOut._put(live, *part)

    def again(who: str, text: str = "") -> tuple:
        told.clear()
        return asyncio.run(sh.LiveOut.again(live, who, text)), told[:]

    with sh.LiveOut.letter(live, False, "Папа"):
        live._put("Жил-был ёж.", "рассказчик", "")
        live._put("Фыр!", "ёж", "")
        live._put(sorted(sh.STALLING)[0], "рассказчик", "")
    with sh.LiveOut.letter(live, True, "Мама"):
        live._put("Минус два.", "обычный", "")
    assert told == [("Минус два.", "обычный", "")], "маме — и вслух"
    assert again("Мама") == (False, [])
    assert again("Папа") == (True, [("Жил-был ёж.", "рассказчик", ""), ("Фыр!", "ёж", "")])
    assert again("Папа") == (False, []), "один раз"
    assert again("Папа", "Давным-давно.\nЖила лиса.") == (
        True, [("Давным-давно.", "обычный", ""), ("Жила лиса.", "обычный", "")])


def test_late_news_goes_where_it_was_asked_from(monkeypatch):
    """Рисунок просили из чата — «готово» туда же и снимком; со страницы — на страницу. Ночью вслух — тоже туда."""
    monkeypatch.setattr(sh, "NIGHT", (24, 0))
    told = []
    live = types.SimpleNamespace(_aloud=True, speak=lambda line: told.append(("вслух", line)), _called=0.0, _unheard={},
                                 page=types.SimpleNamespace(note=lambda line: told.append(("страница", line)),
                                                            chat=lambda *news: told.append(news)))
    for who, aloud in (("Папа", False), ("Папа", True), ("", False)):
        with sh.LiveOut.letter(live, aloud, who):
            pass
        sh.LiveOut.later(live, "Готово: кот.", True)
    with sh.LiveOut.letter(live, False, "Папа"):
        pass
    sh.LiveOut.from_page(live)
    sh.LiveOut.later(live, "Готово: кит.")
    assert told == [("Папа", "Готово: кот.", True), ("вслух", "Готово: кот."), ("страница", "Готово: кот."),
                    ("страница", "Готово: кит.")]


@pytest.mark.parametrize("took, online, reason, asked", [
    (0.1, [False, False, True], "search_unavailable", 2),  # сеть вернулась через секунду
    (0.1, [False] * 99, "search_unavailable", 1),  # не вернулась: дальше ждать незачем, не ждёт и модель
    (7.0, [True], "search_unavailable", 1),  # искали долго: второй раз — уже слишком
    (0.1, [True], "empty_query", 1),
])
def test_search_that_missed_the_net_is_tried_once_more(monkeypatch, took, online, reason, asked):
    """31.12, проба: «какая погода в Самаре» попала на пять секунд без сети, и колонка сдалась: «поиск не отвечает»."""
    now, queries, seen = [0.0], [], list(online)

    def find(query: str, most: int):
        queries.append((query, most))
        now[0] += took
        done = len(queries) > 1
        return types.SimpleNamespace(success=done, note="", data={"results": ["снег"]} if done else {"reason": reason})

    def nap(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(sh, "_tell_the_home", lambda: None)
    monkeypatch.setattr(sh, "_searcher", lambda: types.SimpleNamespace(find=find))
    monkeypatch.setattr(sh, "steady", lambda: now[0])
    monkeypatch.setattr(sh.time, "sleep", nap)
    monkeypatch.setattr(sh.station_net, "online", lambda: seen.pop(0) if seen else False)
    done, found = sh.web_search({"query": "погода в самаре", "max_results": 3})
    assert queries == [("погода в самаре", 3)] * asked and done == (asked == 2)
    assert found == ({"results": ["снег"]} if done else {"reason": reason})


def test_core_that_gave_up_does_not_ask_to_repeat(monkeypatch):
    """«deepseek не ответил — повтори, пожалуйста»: слов этих никто не услышит, а что делать дальше, решит хост."""
    monkeypatch.setattr(sh, "log", lambda line: None)

    async def turn() -> tuple:
        stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None),
                                      speech=types.SimpleNamespace(say=lambda *_: "номер"),
                                      session=types.SimpleNamespace(snapshot=types.SimpleNamespace(
                                          voice=types.SimpleNamespace(applied=None))))
        voice = _Teller()
        live = sh.LiveOut(stand, voice, None)
        monkeypatch.setattr(live.offline, "key_for", lambda *_: "")
        monkeypatch.setattr(live.offline, "pcm", lambda key: None)
        refs = [stand.speech.say("7", 1, line, "") for line in (
            "Секунду, думаю.", "deepseek не ответил — повтори, пожалуйста.")]
        await live.drain()
        live.close()
        return refs, [line for line, _ in voice.told], live.gave_up

    assert asyncio.run(turn()) == (["номер", "номер"], ["Секунду, думаю."], True)


def test_a_letter_from_the_chat_is_told_apart(monkeypatch):
    """Модель знает, кто пишет и что он не дома: 28.12 «Кек» она приняла за продолжение разговора с детьми."""
    heard, lines = [], []

    class _Stand:
        async def hear(self, text, began, ended, **writer):
            heard.append((text, writer))
            return types.SimpleNamespace(addressed=True, said=["Привет!"], acted=False, log="")

    async def no_code(*_args) -> bool:
        return False

    async def drained() -> None:
        pass

    live = types.SimpleNamespace(begin=lambda at: None, letter=lambda aloud, who="": contextlib.nullcontext(["Привет!"]),
                                 drain=drained, alarms=None, dress=lambda text: text, gave_up=False)
    monkeypatch.setattr(sh, "log", lines.append)
    monkeypatch.setattr(sh, "safe_code_command", no_code)
    monkeypatch.setattr(sh, "said_in_log", lambda stand, said: "«…»")
    monkeypatch.setattr(sh, "WAKE_WORDS", ["игорёк"])

    async def write(who: str, aloud: bool) -> str:
        letter = sh.station_page.Letter("как дела", aloud, asyncio.get_running_loop().create_future(), who)
        await sh.answer_letter(letter, live, None, None, None, None, None, _Stand())
        return letter.answer.result()

    assert asyncio.run(write("Папа", True)) == asyncio.run(write("", False)) == "Привет!"
    assert [writer for _text, writer in heard] == [{"who": "Папа", "aloud": True}, {}]
    assert "из чата вслух" in lines[0] and "со страницы:" in "\n".join(lines)


@pytest.mark.parametrize("hour, called, aloud", [(4, 3600, False), (23, 60, True), (12, 3600, True)])
def test_late_news_wakes_nobody(monkeypatch, hour, called, aloud):
    """Пылесос закончил в четыре утра — это прочтут на странице, а вслух услышит тот, кто ещё не лёг."""
    said, notes = [], []
    live = types.SimpleNamespace(page=types.SimpleNamespace(note=notes.append), speak=said.append, _paged=0.0,
                                 _called=sh.steady() - called)
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: types.SimpleNamespace(tm_hour=hour))
    sh.LiveOut.later(live, "Пылесос закончил.")
    assert (said, notes) == ((["Пылесос закончил."], []) if aloud else ([], ["Пылесос закончил."]))


def test_volume_outlives_the_restart(monkeypatch, tmp_path):
    """До 28.12 громкость после каждого перезапуска возвращалась к той, что на странице, — ночью и во весь голос."""
    levels = []
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setitem(sh.STATION_STATE, "volume", 230)
    monkeypatch.setenv("RBX_VOLUME_NOW", "230")
    monkeypatch.setattr(sh.subprocess, "run", lambda command, **given: levels.append(command[-1]))
    assert sh.set_volume(sh.volume_at(50)) == 157 == sh.STATION_STATE["volume"] and levels == ["157"]
    assert sh.volume_percent(157) == 50 and sh.set_volume(999) == sh.VOL_MAX
    assert '"RBX_VOLUME_NOW": "255"' in (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert sh.set_volume(120, keep=False) == 120 == sh.STATION_STATE["volume"]  # на полпути вверх: в память — не пишем
    assert '"RBX_VOLUME_NOW": "255"' in (tmp_path / "settings.json").read_text(encoding="utf-8")
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "нет" / "settings.json")
    assert sh.set_volume(100) == 100  # записать некуда — громкость всё равно меняется


def test_volume_is_turned_and_not_promised(monkeypatch):
    """30.12: «ну давай до 80», «давай на всю теперь» — модель сказала «поднимаю» и ничего не сделала."""
    said, deeds, now = [], [], [50]

    async def drained():
        return None

    live = types.SimpleNamespace(
        loud=sh.station_loud.Loud(lambda: now[0], lambda percent, keep: now.__setitem__(0, percent), lambda line: None),
        speak=said.append, did=lambda *deed: deeds.append(deed), earcon=lambda: None, drain=drained)
    for phrase in ("громкость пятьдесят пять", "ну давай до 80", "давай на всю теперь"):
        assert asyncio.run(sh.code_command(f"{sh.WAKE_WORDS[0]}, {phrase}", live, None, None, None, None))
    assert said == ["Громкость пятьдесят пять.", "Громкость восемьдесят.", "Громкость на всю."] and now == [100]
    assert [deed[:3] for deed in deeds][-1] == ("давай на всю теперь", "set_volume", {"percent": 100, "seconds": 0})


def test_microphone_is_put_out_silently_from_the_page():
    said, mic = [], _mic_key()
    live = types.SimpleNamespace(busy=lambda: False, say_offline=said.append)
    buttons = sh.Buttons(mic, types.SimpleNamespace(idle=lambda: None), live)
    assert not buttons.mute(True) and mic.hushed and sh.STATION_STATE["mic_muted"]
    assert buttons.mute(False) and not mic.hushed and not sh.STATION_STATE["mic_muted"] and not said


def test_microphone_put_out_by_the_button_is_not_brought_back_from_the_page():
    """30.12: «говорит, что слушает, а горит красным и не слышит». Питание микрофонам рвёт сама кнопка, и вернуть его
    программе нечем: обещать «снова слушаю» — обман."""
    said = []
    buttons = sh.Buttons(_mic_key(cut=True), types.SimpleNamespace(idle=lambda: None),
                         types.SimpleNamespace(busy=lambda: False, say_offline=said.append))
    assert not buttons.mute(False) and buttons.deaf() and sh.STATION_STATE["mic_muted"]
    buttons.on_key(sh.KEY_MUTE)
    assert not buttons.deaf() and not sh.STATION_STATE["mic_muted"] and said == ["mic_on"]


@pytest.mark.parametrize("riding, back_on, told", [
    (True, False, ["stop", "mic_off", "mic_off"]), (False, False, ["stop", "mic_off"]),
    (True, True, ["stop", "mic_off", "mic_on"])], ids=["в машине", "дома", "уже включил"])
def test_microphone_put_out_by_the_button_is_told_of_at_once(monkeypatch, riding, back_on, told):
    """30.12 за рулём: нажал посреди письма, письмо читали ещё полминуты, а потом «горит красный светодиод, и он ни на
    что не реагирует». Теперь письмо обрывается, а через минуту в машине колонка напомнит; дома — нет, там нарочно."""
    said, talks = [], [True]
    mic = _mic_key()
    live = types.SimpleNamespace(busy=lambda: talks[0], say_offline=said.append, car=types.SimpleNamespace(here=riding),
                                 stop=lambda asked: said.append("stop") or talks.__setitem__(0, asked))
    monkeypatch.setattr(sh, "REMIND_S", 0.02)
    monkeypatch.setattr(sh, "JUST_TOLD_S", 0.0)

    async def press() -> None:
        buttons = sh.Buttons(mic, types.SimpleNamespace(idle=lambda: None), live)
        buttons.on_key(sh.KEY_MUTE)
        if back_on:
            buttons.on_key(sh.KEY_MUTE)
        await asyncio.sleep(0.1)

    asyncio.run(press())
    assert said == told


@pytest.mark.parametrize("cut, heard, told", [(True, False, ["mic_off"] * 2), (False, True, ["listen"] * 2)],
                         ids=["кнопкой", "со страницы"])
def test_listen_button_tells_why_the_speaker_is_deaf(monkeypatch, cut, heard, told):
    """Прежде «слушай» при выключенном микрофоне молчала, и он снял питание. Выключен со страницы — включит сама, кнопкой —
    скажет, какой, и столько раз, сколько спросят."""
    monkeypatch.setattr(sh, "click", lambda: None)

    async def press() -> tuple:
        did, mic = [], _mic_key(cut)
        mic.hushed = not cut
        ring = types.SimpleNamespace(set=did.append, idle=lambda: None, state="muted")
        buttons = sh.Buttons(mic, ring, types.SimpleNamespace(busy=lambda: False, say_offline=did.append))
        for _ in range(2):
            buttons.on_key(sh.KEY_ACTION)
        return buttons.armed(), did

    assert asyncio.run(press()) == (heard, told)


def test_microphone_button_is_never_taken_for_a_double_touch(monkeypatch):
    """Палец накрыл две кнопки: вторую не считаем, но микрофон кнопка выключает сама — не заметить нельзя."""
    clock, presses = _Clock(), []
    monkeypatch.setattr(sh.time, "monotonic", clock.monotonic)
    keys = _keys(clock, presses.append, lambda code: None, 20.0)
    for code in (sh.KEY_ACTION, sh.KEY_VOL_DOWN, sh.KEY_MUTE):
        keys._press(code)
    assert presses == [sh.KEY_ACTION, sh.KEY_MUTE]


def test_restart_does_not_forget_that_the_microphone_is_off(monkeypatch, tmp_path):
    """Обновилась и сказала «Слушаю», а микрофон отрезан ещё до обновления."""
    said = []
    monkeypatch.setattr(sh, "MIC_CUT", tmp_path / "cut")
    monkeypatch.setattr(sh, "BASE", tmp_path)
    monkeypatch.setattr(sh, "log", lambda line: None)
    monkeypatch.setattr(sh, "nobody_waits", lambda: False)
    mic = object.__new__(sh.Mic)
    mic.cut = True
    assert sh.MIC_CUT.exists() and mic.user_muted
    live = types.SimpleNamespace(begin=lambda t1: None, speak=said.append, say_offline=said.append)
    for version in ("v1", "v2"):
        sh.announce_start(live, version, deaf=True)
    assert said == ["mic_off", "Обновился до версии v2.", "mic_off"]
    mic.cut = False
    assert not sh.MIC_CUT.exists() and not mic.user_muted


@pytest.mark.parametrize("night, told", [(False, ["mic_off"]), (True, [])])
def test_microphone_without_power_is_noticed_by_its_silence(monkeypatch, tmp_path, night, told):
    """Нажали, пока хост поднимался: событие пропущено, а с микрофона — ни шороха. Живой шумит и в пустой комнате."""
    monkeypatch.setattr(sh, "MIC_CUT", tmp_path / "cut")
    monkeypatch.setattr(sh, "nobody_waits", lambda: night)
    mic, said = object.__new__(sh.Mic), []
    mic.fronts, mic.tap, mic.q, mic._muted, mic._released = [], None, sh.queue.Queue(), False, False
    live = types.SimpleNamespace(busy=lambda: False, say_offline=said.append, stop=lambda: None)
    hum, dead = b"\x05\x00\xfb\xff" * (sh.FRAME_IN // 4), bytes(sh.FRAME_IN)

    async def run() -> list:
        buttons, seen = sh.Buttons(mic, types.SimpleNamespace(idle=lambda: None), live), []
        watch = asyncio.ensure_future(sh.deaf_watchdog(mic, live, every=0.01, buttons=buttons))
        for sound in (hum, dead):
            for _ in range(int(sh.FLAT_S / sh.FRAME_S) + 1):
                mic._take(sound, 0.0)
            await asyncio.sleep(0.05)
            seen.append(mic.cut)
        watch.cancel()
        return seen

    assert asyncio.run(run()) == [False, True] and said == told


def test_question_to_a_deaf_speaker_is_not_waited_for_in_silence():
    said, armed = [], []
    mic = _mic_key(cut=True)
    buttons = sh.Buttons(mic, types.SimpleNamespace(set=armed.append), types.SimpleNamespace(say_offline=said.append))
    for _ in range(2):  # сказано только что — не повторять
        sh.expect_answer(buttons, None)
    assert said == ["mic_off"] and not armed and not buttons.armed()


@pytest.mark.parametrize("how, done", [("целиком", "spoken"), ("оборвали", "failed"), ("не дождались", "busy"),
                                       ("ночью сама", "busy"), ("ночью спросили", "spoken"), ("звонок", "busy"),
                                       ("спит", "busy")])
def test_a_private_summary_tells_how_it_ended(monkeypatch, how, done):
    """Сводка из DuckSidian: квитанция — о том, что на самом деле прозвучало."""
    monkeypatch.setenv(sh.station_nap.SETTING, f"{time.time() + 60:.0f}" if how == "спит" else "")

    class Voice:
        proc, hushed, cut = None, False, False

        def __init__(self) -> None:
            self.said, self.gate = [], asyncio.Event()

        async def say(self, line, mic=None, on_sound=None, voice=None, **_more):
            on_sound()
            self.said.append(line)
            if how == "оборвали":
                await self.gate.wait()
            return 0.0

        async def play_pcm(self, pcm, mic=None, on_sound=None):
            on_sound()
            await self.gate.wait()

        def stop(self):
            self.cut = True
            self.gate.set()

    async def check():
        talk = types.SimpleNamespace(snapshot=types.SimpleNamespace(voice=types.SimpleNamespace(applied="")))
        stand = types.SimpleNamespace(ports=types.SimpleNamespace(stage=lambda *_: None), session=talk,
                                      speech=types.SimpleNamespace(say=lambda *_: None))
        voice = Voice()
        live = sh.LiveOut(stand, voice, None)
        try:
            if how == "не дождались":
                live.sound(b"1", "длинная песня")
                await asyncio.sleep(0)
            until = time.monotonic() + (-1 if how == "не дождались" else 5)  # часы Windows шагают по 15 мс
            flight = asyncio.ensure_future(live.deliver("Потрачено 12 345 рублей.", until, how == "ночью спросили",
                                                        lambda: how == "звонок"))
            await asyncio.sleep(0.01)
            if how == "оборвали":
                live.stop()
            voice.gate.set()
            result = await asyncio.wait_for(flight, 2)
            await live.played()
            return result, voice.said, live.unsaid.fresh()
        finally:
            live.close()

    monkeypatch.setattr(sh, "NIGHT", (0, 0) if how.startswith("ночью") else (24, 0))
    result, said, remembered = asyncio.run(check())
    assert result == done and not remembered  # «продолжай» личную сводку не повторит
    assert said == (["Потрачено 12 345 рублей."] if done != "busy" else [])


@pytest.mark.parametrize("answer, handled", [("Подтверди в DuckSidian, и я отвечу.", True), (None, False)])
def test_a_question_about_money_goes_to_ducksidian_first(answer, handled):
    asked = []
    live = _Live()
    live.writer = "Папа"
    live.duck = types.SimpleNamespace(asks=lambda rest: "потратили" in rest,
                                      question=lambda rest, who: asked.append((rest, who)) or answer)
    phone = types.SimpleNamespace(handle=_no_phone)
    done = asyncio.run(sh.code_command("Игорёк, сколько мы потратили в прошлом месяце", live, None, None, phone, None))
    assert bool(done) is handled and asked == [("сколько мы потратили в прошлом месяце", "Папа")]
    assert live.said == ([answer] if answer else [])


# ------------------------------------------------------------------ сон

@pytest.fixture
def napping(monkeypatch, tmp_path):
    """Спит ещё час; настройки — в своей папке."""
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setenv(sh.station_nap.SETTING, f"{time.time() + 3600:.0f}")


def _bluetooth(done: list) -> types.SimpleNamespace:
    async def give_way(on: bool) -> bool:
        done.append("телефон")
        return True

    async def handle(_rest: str) -> str:
        return ""

    return types.SimpleNamespace(give_way=give_way, handle=handle)


@pytest.mark.parametrize("words, told", [("усни", "[nap]"), ("усни на час", "Хорошо, сплю. Проснусь через час.")])
def test_it_falls_asleep_when_told(monkeypatch, tmp_path, words, told):
    """Обещанное и звучащее кончаются, а сон переживает перезапуск. Час назвали — слышно, каким его поняли."""
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setenv(sh.station_nap.SETTING, "")  # и после теста его не останется
    live, done = _Live(), []
    live.pending, live.stop = types.SimpleNamespace(drop=lambda: done.append("просьба")), lambda: done.append("речь")
    live.player = types.SimpleNamespace(playing=True, asked=lambda _rest: None, pause=lambda: done.append("передача"))
    assert asyncio.run(sh.code_command(f"Игорёк, {words}", live, None, None, _bluetooth(done), None))
    assert done == ["речь", "просьба", "передача", "телефон"] and live.said[0].startswith(told) and len(live.said) == 1
    kept = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))[sh.station_nap.SETTING]
    assert sh.station_nap.on() and float(kept) > time.time()


@pytest.mark.parametrize("words, deed", [("включи шум дождя и усни", "включи шум дождя"),
                                         ("расскажи сказку, а потом спи до семи", "расскажи сказку")])
def test_first_the_deed_and_then_the_sleep(monkeypatch, tmp_path, words, deed):
    """Прежнее замолкает раньше, чем зазвучит новое: шум дождя под сон остаётся. А потом — ни слова: под сказку спят."""
    monkeypatch.setattr(sh, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setenv(sh.station_nap.SETTING, "")
    live, done = _Live(), []
    live.pending, live.stop = types.SimpleNamespace(drop=lambda: None), lambda: done.append("речь")
    live.player = types.SimpleNamespace(playing=True, asked=lambda _rest: None, pause=lambda: done.append("передача"))

    async def follow(deeds, *_rest) -> None:
        done.append((deeds, sh.station_nap.on()))

    monkeypatch.setattr(sh, "follow", follow)
    assert asyncio.run(sh.code_command(f"Игорёк, {words}", live, None, None, _bluetooth(done), None))
    assert done == ["речь", "передача", "телефон", ((deed,), False)] and sh.station_nap.on() and live.said == []


def test_waking_words_do_not_hide_the_request(monkeypatch):
    """Не спит, а ей говорят «проснись и замолчи»: дело — второе."""
    monkeypatch.setenv(sh.station_nap.SETTING, "")
    live, stopped = _Live(), []
    live.stop = lambda: stopped.append("речь")
    assert asyncio.run(sh.code_command("Игорёк, проснись и замолчи", live, None, None, _bluetooth([]), None))
    assert stopped == ["речь"]
    assert not asyncio.run(sh.code_command("Игорёк, проснись", live, None, None, _bluetooth([]), None))  # ответит модель


def test_bell_that_rings_is_not_put_to_sleep(monkeypatch, tmp_path):
    """Спросонья на звонок бормочут всякое: «спи» ему — не просьба уснуть до вечера."""
    monkeypatch.setenv(sh.station_nap.SETTING, "")
    live, done = _Live(), []
    live.alarms, live.stop = _Alarms(), lambda: None
    live.alarms.ringing = ("подъём",)
    live.alarms.asked = lambda _rest: None
    asyncio.run(sh.code_command("Игорёк, спи", live, None, None, _bluetooth(done), None))
    assert not sh.station_nap.on() and "телефон" not in done


def test_the_sleeper_does_not_begin_a_talk(monkeypatch, napping):
    """Письмо, «интернет вернулся», «мы в Казани?», дело по часам и «рисунок готов» ждут или уходят на страницу."""
    monkeypatch.setattr(sh.time, "localtime", lambda *_at: time.struct_time((2027, 1, 1, 12, 0, 0, 4, 1, 0)))
    assert sh.asleep(sh.steady())
    said, notes, busy, ways, pauses = [], [], [], [], []

    async def write(_text: str, aloud: bool) -> str:
        ways.append(aloud)
        return "Включаю."

    live = types.SimpleNamespace(page=types.SimpleNamespace(note=notes.append, say=write), speak=said.append, _paged=0.0,
                                 _called=sh.steady(), vacuum=None, waiting=True, busy=lambda: False, alarms=None,
                                 player=None, place=types.SimpleNamespace(seen=lambda *_net: busy.append("место")))
    live.mail = types.SimpleNamespace(due=lambda _hour, held, _playing: busy.append(held) or [])
    sh.LiveOut.later(live, "Готово: кот.")
    asyncio.run(sh.on_time("включи радио", live))

    async def wait(seconds: float) -> None:
        pauses.append(seconds)
        live.place = live.place if len(pauses) < 3 else None

    async def both() -> None:
        carrier = asyncio.ensure_future(sh.mail_carrier(live, lambda: False, 0.01))
        while not busy:
            await asyncio.sleep(0.01)
        carrier.cancel()
        await sh.place_keeper(live, True, pause=wait)

    asyncio.run(both())
    assert notes == ["Готово: кот."] and said == [] and ways == [False] and set(busy) == {True}


@pytest.mark.parametrize("uptime, said, still", [(9000.0, [], True), (90.0, ["started"], False)],
                         ids=["перезапустилась", "включили в розетку"])
def test_restart_does_not_wake_it_and_the_socket_does(monkeypatch, tmp_path, napping, uptime, said, still):
    """Упала и поднялась — спит дальше. А вставили вилку — значит, нужна, и «слушаю» должно быть правдой."""
    spoken, clock = [], tmp_path / "uptime"
    clock.write_text(f"{uptime} 1.0\n", encoding="utf-8")
    monkeypatch.setattr(sh, "BASE", tmp_path)
    monkeypatch.setattr(sh.nobody_waits, "__defaults__", (clock,))
    monkeypatch.setattr(sh.plugged_in, "__defaults__", (clock,))
    sh.announce_start(types.SimpleNamespace(begin=lambda t1: None, say_offline=spoken.append), "v2")
    assert spoken == said and sh.station_nap.on() is still


@pytest.mark.parametrize("how", ["кнопка сверху", "микрофон", "страница"])
def test_it_is_woken_by_hand(monkeypatch, napping, how):
    monkeypatch.setattr(sh, "click", lambda: None)
    told = []

    async def press() -> bool:
        mic = _mic_key()
        mic.hushed = False
        ring = types.SimpleNamespace(set=told.append, idle=lambda: None, state="nap")
        buttons = sh.Buttons(mic, ring, types.SimpleNamespace(busy=lambda: False, say_offline=told.append))
        if how == "страница":
            buttons.mute(False)
        for _ in range({"кнопка сверху": 1, "микрофон": 2}.get(how, 0)):
            buttons.on_key(sh.KEY_ACTION if how == "кнопка сверху" else sh.KEY_MUTE)
        return buttons.armed()

    armed = asyncio.run(press())
    assert not sh.station_nap.on() and armed is (how == "кнопка сверху")
    assert told == {"кнопка сверху": ["listen"], "микрофон": ["mic_off", "mic_on"], "страница": []}[how]


def test_ring_is_dark_and_the_face_sleeps_until_it_wakes(monkeypatch, napping):
    states = []

    async def night() -> None:
        ring = sh.Ring(None)
        ring.follower = states.append
        ring.idle()
        await asyncio.sleep(0.05)
        monkeypatch.setenv(sh.station_nap.SETTING, "")  # утро
        await asyncio.sleep(0.5)
        ring._task.cancel()

    asyncio.run(night())
    assert states == ["nap", "off"] and sh.station_face.MIEN["nap"][0] == "asleep"


def test_model_knows_that_it_can_sleep_and_how_it_is_woken():
    """31.12 на «усни» она пообещала «слушать буду тихо»."""
    facts = sh.device_facts({"search_web"})
    assert "«Игорёк, усни»" in facts and "«Игорёк, проснись»" in facts
    assert all(len(sh.station_offline.PHRASES[key]) > 1 for key in ("nap", "nap_hint", "nap_over"))
