"""Списки дома: что записать, что вычеркнуть, что сказать — и что к ним не относится."""
import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402
import station_list as sl  # noqa: E402
from station_list import Order  # noqa: E402


class _Home(sl.Lists):
    """Списки, часы и разговор фраза за фразой."""

    def __init__(self, base: Path) -> None:
        self.now, self.lines = 0.0, []
        super().__init__(base, self.lines.append, clock=lambda: self.now)

    def say(self, text: str, **how) -> str:
        order = self.asked(text)
        return self.do(order, **how) if order else ""


@pytest.fixture
def home(tmp_path):
    return _Home(tmp_path)


# ------------------------------------------------------------------ товары


@pytest.mark.parametrize("said, goods", [
    ("молоко яйца хлеб", ["молоко", "яйца", "хлеб"]),  # распознавание запятых не ставит
    ("молоко, яйца и хлеб", ["молоко", "яйца", "хлеб"]),
    ("туалетную бумагу зубную пасту и мыло", ["туалетная бумага", "зубная паста", "мыло"]),
    ("два пакета кефира десяток яиц килограмм картошки", ["два пакета кефира", "десяток яиц", "килограмм картошки"]),
    ("двести граммов сыра", ["двести граммов сыра"]), ("пачку сливочного масла", ["пачка сливочного масла"]),
    ("хлеб бородинский молоко", ["хлеб бородинский", "молоко"]),
    ("зелёный горошек майонез солёные огурцы варёную колбасу",
     ["зелёный горошек", "майонез", "солёные огурцы", "варёная колбаса"]),
    ("корм для кота сок без сахара", ["корм для кота", "сок без сахара"]),
    ("средство для мытья посуды губки", ["средство для мытья посуды", "губки"]),
    ("сахару чаю тофу", ["сахар", "чай", "тофу"]), ("мороженое пирожное", ["мороженое", "пирожное"]),
    ("красную икру шампанское мандарины", ["красная икра", "шампанское", "мандарины"])])
def test_goods_are_told_apart(said, goods):
    assert sl.split_goods(said) == goods


@pytest.mark.parametrize("said, deeds", [
    ("позвонить врачу и забрать заказ", ["позвонить врачу", "забрать заказ"]),
    ("маме духи, папе носки", ["маме духи", "папе носки"]), ("тётя Валя", ["тётя Валя"])])
def test_deeds_are_kept_as_said(said, deeds):
    assert sl.split_deeds(said) == deeds


# ------------------------------------------------------------------ просьба


@pytest.mark.parametrize("text, order", [
    ("добавь в список покупок молоко", Order("add", "покупок", ("молоко",))),
    ("Добавь молоко и яйца в список, пожалуйста", Order("add", "", ("молоко", "яйца"))),
    ("запиши в список для магазина соль", Order("add", "покупок", ("соль",))),
    ("надо купить картошку и лук", Order("add", "покупок", ("картошка", "лук"))),
    ("купи хлеба", Order("add", "покупок", ("хлеба",))),
    ("добавь в список дел позвонить врачу", Order("add", "дел", ("позвонить врачу",))),
    ("что в списке?", Order("tell")), ("список покупок", Order("tell", "покупок")),
    ("что у нас в списке покупок", Order("tell", "покупок")), ("что нужно купить?", Order("tell", "покупок")),
    ("прочитай список подарков", Order("tell", "подарков")),
    ("вычеркни молоко из списка", Order("remove", "", ("молоко",))),
    ("очисти список покупок", Order("clear", "покупок")), ("удали весь список", Order("clear")),
    ("верни список", Order("back")), ("составь список гостей", Order("begin", "гостей")),
    ("добавь в список", Order("begin")), ("составь список гостей на Новый год", Order("begin", "гостей")),
    ("запомни: купить батарейки", Order("add", "покупок", ("батарейки",))),
    ("не забудь купить хлеб", Order("add", "покупок", ("хлеб",)))])
def test_what_is_asked(home, text, order):
    assert home.asked(text) == order


@pytest.mark.parametrize("text", [
    "напомни купить молоко", "добавь луну", "добавь громкости", "убери со стола", "я купил машину", "и ещё один",
    "какой список литературы нужен по физике", "что купить маме на новый год", "верни прошлую картинку", "всё купили",
    "запиши: ужин в семь", "расскажи про списки кораблей", "составь список лучших фильмов года", "",
    "добавь всё это в список покупок", "что мне сегодня делать?", "запомни, что я люблю чай"])
def test_what_is_not_about_lists(home, text):
    assert home.asked(text) is None


# ------------------------------------------------------------------ разговор


def test_shopping(home):
    assert home.say("добавь в список покупок молоко") in ("Записал: молоко.", "Добавил: молоко.")
    assert home.say("и ещё яйца и хлеб").endswith(": яйца и хлеб. Всего в списке — три.")
    assert home.say("добавь хлеб") == "Хлеб — уже в списке."
    assert home.say("что в списке?") == "В списке покупок: молоко, яйца и хлеб."
    assert home.say("убери яйца").endswith(": яйца. В списке ещё два.")
    assert home.say("вычеркни сыр") == "Такого в списке нет."
    assert home.say("я купил молоко").endswith(": молоко. В списке ещё один.")
    assert home.say("хлеб мы купили").endswith("Список пуст.") and home.say("список покупок") == "Список покупок пуст."


@pytest.mark.parametrize("said, gifts", [
    ("маме шарф папе носки", ["маме шарф", "папе носки"]), ("шарф маме носки папе", ["шарф маме", "носки папе"]),
    ("маме шарф и перчатки, папе носки", ["маме шарф", "перчатки", "папе носки"]),
    ("маме большой тёплый шарф", ["маме большой тёплый шарф"]),
    ("бабушке плед дедушке тапочки детям конфеты", ["бабушке плед", "дедушке тапочки", "детям конфеты"])])
def test_gifts_are_told_apart_by_whom_they_are_for(said, gifts):
    """29.12: «маме шарф папе носки» стало одним подарком, и «вычеркни носки» унесло оба."""
    assert sl.split_gifts(said) == gifts


def test_cleared_by_mistake_comes_back(home):
    home.say("добавь в список подарков маме духи")
    assert "верни список" in home.say("очисти список подарков")
    assert home.say("верни список") == "Вернул: маме духи." and home.say("верни список") == "Возвращать нечего."
    home.say("добавь в список покупок соль")
    assert home.say("всё купили").startswith("Список покупок пуст.")


def test_after_other_talk_one_more_is_not_about_the_list(home):
    home.say("добавь в список молоко")
    assert home.say("расскажи сказку") == "" and home.say("и ещё яйца") == "" and home.say("добавь соль") == ""
    home.say("добавь в список сыр")
    home.now += sl.NEAR_S + 1
    assert home.say("и ещё яйца") == ""


def test_last_list_is_forgotten_with_the_talk(home):
    """Поговорили о подарках, а через час «добавь в список молоко» — это покупка."""
    home.say("добавь в список подарков маме духи")
    home.now += sl.NEAR_S + 1
    home.say("добавь в список молоко")
    assert home.items == {"подарков": ["маме духи"], "покупок": ["молоко"]}


def test_dictation_needs_no_name(home):
    assert "Диктуй" in home.say("составь список гостей") and home.asking() and not home.asking()
    assert home.say("бабушка и дедушка").endswith("бабушка и дедушка. Дальше?") and home.asking()
    home.say("тётя Валя")
    assert home.say("всё") == "В списке гостей: бабушка, дедушка и тётя Валя." and not home.asking()
    assert home.say("дядя Коля") == ""


def test_what_to_do_today(home):
    home.say("добавь в список дел помыть машину")
    assert home.say("что мне сегодня делать?") == "В списке дел: помыть машину."
    assert home.say("машину помою завтра") == "" == home.say("я помыл посуду")
    assert home.say("а машину я уже помыл").endswith(": помыть машину. Список пуст.")


# ------------------------------------------------------------------ память, чат, письмо


def test_lists_outlive_a_restart(home, tmp_path):
    home.say("добавь в список молоко")
    assert _Home(tmp_path).say("что в списке") == "В списке покупок: молоко."
    assert "молоко" in home.lines[-1] and "«" in home.lines[-1]  # слова человека — в кавычках: оттуда их вырезают


@pytest.mark.parametrize("spoiled", ["", "[1]", "{", '{"покупок": 5}'])
def test_spoiled_file_is_an_empty_list(tmp_path, spoiled):
    (tmp_path / "lists.json").write_text(spoiled, encoding="utf-8")
    home = _Home(tmp_path)
    assert home.say("что в списке") == "Список покупок пуст." and "не читается" in home.lines[0]
    home.say("добавь в список соль")
    assert json.loads((tmp_path / "lists.json").read_text(encoding="utf-8")) == {"покупок": ["соль"]}


def test_list_for_the_eyes_is_a_column(home):
    home.say("добавь в список молоко и яйца")
    assert home.say("список", column=True) == "Список покупок:\n• молоко\n• яйца"
    assert home.written("список покупок") == "Список покупок:\n• молоко\n• яйца"  # «отправь маме список покупок»
    assert home.written("ужин готов") == "ужин готов" and home.written("список дел") == "список дел"


def test_list_has_an_end(home, monkeypatch):
    monkeypatch.setattr(sl, "MOST", 3)
    home.say("добавь в список молоко и яйца")
    assert "не поместится" in home.say("добавь в список соль и перец") and len(home.items["покупок"]) == 2


# ------------------------------------------------------------------ тул и хост


def test_tool_keeps_the_list(home):
    stand = types.SimpleNamespace(tools=types.SimpleNamespace())
    sl.install_tool(stand, home)
    ours = stand.tools._t_home_list
    assert ours({"do": "add", "items": ["сахар"]})[1]["say"].endswith("сахар.")
    assert ours({"do": "tell"}) == (True, {"status": "done", "say": "В списке покупок: сахар."})
    assert ours({"do": "remove", "items": "сахар"})[0] and not home.items["покупок"]
    assert ours({"do": "add", "name": "врагов", "items": ["сосед"]})[0] is False
    assert ours({"do": "sell"})[0] is False


def _live(home, **more):
    said: list = []

    async def drain():
        pass

    return types.SimpleNamespace(lists=home, earcon=lambda: None, drain=drain, speak=said.append, did=lambda *_: None,
                                 answer=lambda asked, told: said.append(told), **more), said


def test_host_keeps_the_list_before_the_lamp(home, monkeypatch):
    """«И ещё снег» после списка — покупка, а не поправка к рисунку."""
    monkeypatch.setattr(sh, "log", lambda line: None)
    wishes = types.SimpleNamespace(asked=lambda text: Order("draw"), known=lambda: True, do=lambda order: 1 / 0)
    live, said = _live(home, light=wishes)
    for text in ("добавь в список покупок ёлочные игрушки", "и ещё искусственный снег", "что в списке"):
        assert asyncio.run(sh.code_command(f"Игорёк, {text}", live, None, None, None, None))
    assert said[-1] == "В списке покупок: ёлочные игрушки и искусственный снег."


def test_list_in_a_letter(home, monkeypatch):
    monkeypatch.setattr(sh, "log", lambda line: None)
    home.say("добавь в список молоко")
    Letter = types.SimpleNamespace
    sent: list = []

    class _Letter(Letter):
        def _replace(self, text):
            return _Letter(text=text)

    mail = types.SimpleNamespace(asked=lambda *_: _Letter(text="список покупок"),
                                 do=lambda letter, *_: sent.append(letter.text) or "Отправил.")
    live, said = _live(home, mail=mail)
    asyncio.run(sh.code_command("Игорёк, отправь маме список покупок", live, None, None, None, None))
    assert sent == ["Список покупок:\n• молоко"] and said == ["Отправил."]
