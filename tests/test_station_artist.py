"""Художник: три рисунка, взгляд на них точками, лучший — в память. Облака здесь нет: отвечает :class:`_Cloud`."""

import base64
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import station_artist  # noqa: E402
from station_artist import Artist, Refused, artist_here, nameless  # noqa: E402
from station_dots import sheet  # noqa: E402
from station_sight import Sitter  # noqa: E402

HERO = base64.b64encode((ROOT / "tests" / "data" / "hero.jpg").read_bytes()).decode()
SONIC = "Sonic the Hedgehog, blue spiky hedgehog, side view, red shoes"
TOLD = '{"name": "дракон над замком", "look": "green dragon breathing fire above a castle at night"}'
#: Рисунки, какими их отдаёт :mod:`station_dots`: первый, второй и третий; а это — две картины для рамки.
WALLS = [base64.b64encode(bytes([shade]) * (64 * 64 * 3)).decode() for shade in (50, 200)]
DRAFTS = ["ff0000|A.../AAAA|ff0000|AA../AAAA", "00ff00|A.../AAAA|00ff00|AA../AAAA", "0000ff|A.../AAAA|0000ff|AA../AAAA"]


class _Cloud:
    """Рисует и смотрит. ``refuses`` — слово, на котором отказывает, ``stuck`` — чем рисовать не отвечает."""

    def __init__(self) -> None:
        self.orders, self.looks, self.into = [], [], "figure"  # во что просят перевести: со светом и тенью, плоским, головой
        self.best, self.faces, self.refuses, self.stuck, self.blind = 2, "left", "", "", False

    def __call__(self, path: str, body: dict, within: float) -> dict:
        assert 0 < within <= 60
        if self.refuses and self.refuses in body["prompt"]:
            raise Refused("1026 input new_sensitive")
        if path == "coding_plan/vlm":
            self.looks.append(body)
            if self.blind:
                raise TimeoutError("молчит")
            seen = ["красное пятно", "зелёная черепаха", "синее пятно"]
            return {"content": f"```json\n{json.dumps({'seen': seen, 'best': self.best, 'faces': self.faces})}\n```"}
        assert path == "image_generation"
        self.into = "head" if "HEAD AND NECK" in body["prompt"] else "flat" if "subject_reference" in body else "figure"
        self.orders.append(body)
        if self.stuck and self.stuck in body["prompt"]:
            raise TimeoutError("The write operation timed out")
        return {"data": {"image_base64": [HERO] * body["n"]}}


@pytest.fixture
def cloud() -> _Cloud:
    return _Cloud()


@pytest.fixture
def studio(tmp_path, cloud):
    """Художник, его журнал и то, что он отдал считать."""
    log, counted, told = [], [], []

    def count(argv, *, input, **_how):  # noqa: A002 — имя, как у subprocess.run
        pictures = json.loads(input)
        if argv[-1] == "wall":
            counted.append("wall")
            return subprocess.CompletedProcess(argv, 0, json.dumps([WALLS[counted.count("wall") - 1]]).encode(), b"")
        assert argv[-1] == cloud.into, "плоский рисунок — без теней, а голова — ещё и во все ряды"
        counted.append(len(pictures))
        drafts = DRAFTS[:2] if len(pictures) == 2 else DRAFTS[2:]
        return subprocess.CompletedProcess(argv, 0, json.dumps(drafts).encode(), b"")

    sights = {"Маяк": ("image/jpeg", b"\xff\xd8\xfflighthouse")}
    artist = Artist(tmp_path, log.append, lambda asked: told.append(asked) or TOLD, ask=cloud, run=count,
                    sight=lambda article: sights.get(article, ("", b"")))
    artist.told = told
    artist.said, artist.counted = log, counted
    return artist


def test_the_best_of_three_is_kept_and_found_in_any_form(studio, cloud):
    figure = studio.draw("Черепашка-ниндзя", "ninja turtle, front view, green skin, blue mask")
    assert figure.big.colours == [(0, 255, 0)], "второй: на нём героя узнали"
    assert sum(body["n"] for body in cloud.orders) == 3 and sorted(studio.counted) == [1, 2]
    assert "front view, green skin, blue mask" in cloud.looks[0]["prompt"]
    seen = cloud.looks[0]["image_url"].removeprefix("data:image/png;base64,")
    assert base64.b64decode(seen) == sheet(DRAFTS), "смотрит на точки, а не на красивый рисунок"
    assert "2 из 3 — «зелёная черепаха»" in studio.said[0]
    assert studio.known("черепашку-ниндзя") == studio.known("Черепашки ниндзя") == figure
    assert studio.known("черепаха") is None and studio.known("") is None
    assert studio.names() == ["Черепашка-ниндзя"]


def test_hero_who_looks_right_is_turned_left(studio, cloud):
    """В наборе все смотрят влево, а повернуть вправо умеет сценка."""
    cloud.faces = "right"
    assert studio.draw("утюг", "steam iron").big.rows == ["..AA", "AAAA"]
    cloud.faces = "front"
    assert studio.draw("утюг", "steam iron").big.rows == ["AA..", "AAAA"]


def test_thing_without_a_face_does_not_blink(studio, cloud):
    """Тёмная точка на самоваре — не глаз: моргающий самовар человек увидел бы первым."""
    studio._run = lambda argv, **_: subprocess.CompletedProcess(argv, 0, json.dumps(["ffaa00|AoA/AAA"]).encode(), b"")
    cloud.best, cloud.faces = 1, "none"
    assert studio.draw("самовар", "golden samovar").big.rows == ["AxA", "AAA"]
    cloud.faces = "front"
    assert studio.draw("робот", "golden robot").big.alive


def test_flat_heroes_are_drawn_anew(studio, tmp_path):
    """Плоских, каких рисовали до 31.12, модели не называем: опишет — нарисуем заново. А без сети сойдут и они."""
    (tmp_path / "lamp_heroes.txt").write_text("hero|самовар|ffaa00|A.A/AAA\n", encoding="utf-8")
    assert studio.names() == [] and studio.known("самовар") is None
    assert studio.known("самовар", flat=True).big.rows == ["A.A", "AAA"]
    drawn = studio.draw("самовар", "golden samovar")
    assert studio.known("самовар") == drawn and studio.names() == ["самовар"]
    assert len((tmp_path / "lamp_heroes.txt").read_text(encoding="utf-8").splitlines()) == 1


def test_artist_looks_at_the_photo_first(studio, cloud):
    """31.12: «не знаешь, что это такое, — зайди посмотри, как он выглядит»."""
    def sees(path, body, within):
        if "photo from the article «Маяк»" in body["prompt"]:
            assert base64.b64decode(body["image_url"].removeprefix("data:image/jpeg;base64,")) == b"\xff\xd8\xfflighthouse"
            return {"content": "A tall white tower\nwith two red stripes."}
        return cloud(path, body, within)

    studio._ask = sees
    assert studio.draw("маяк", "old lighthouse, front view.", "Маяк")
    told = "of old lighthouse, front view. On a photo: A tall white tower with two red stripes."
    assert all(told in body["prompt"] for body in cloud.orders) and "«Маяк» на снимке" in studio.said[0]


@pytest.mark.parametrize("sight, why", [
    (lambda article: ("", b""), "снимка в статье «Маяк» нет"), (lambda article: 1 / 0, "«Маяк» не посмотрел"),
    (lambda article: ("image/png", b"\x89PNG"), "«Маяк» не посмотрел")])
def test_no_photo_is_not_a_dead_end(studio, cloud, sight, why):
    """Статьи нет, сеть молчит, снимок не разглядеть — рисуем, как описала модель."""
    def blind(path, body, within):
        if "photo from the article" in body["prompt"]:
            raise TimeoutError("молчит")
        return cloud(path, body, within)

    studio._sight, studio._ask = sight, blind
    assert studio.draw("маяк", "old lighthouse", "Маяк") and why in studio.said[0]
    assert all("of old lighthouse. A few" in body["prompt"] for body in cloud.orders)


@pytest.mark.parametrize("face, words, not_words", [
    (False, "The same subject in the same pose as in the reference picture", "only the head"),
    (True, "only the head, very large", "in the same pose")])
def test_artist_draws_after_the_picture(studio, cloud, face, words, not_words):
    """31.12: по словам вышел кот вообще, а с картинки, данной облаку образцом, — тот самый и в той же позе. У портрета
    в шести точках не видно глаз, поэтому он — одна голова."""
    assert studio.draw("кошка", "gray cat", sitter=Sitter("data:image/jpeg;base64,Y2F0", face))
    assert len(cloud.orders) == 2 and studio.counted == [2, 2] and studio.names() == ["кошка"]
    for body in cloud.orders:
        assert body["subject_reference"] == [{"type": "character", "image_file": "data:image/jpeg;base64,Y2F0"}]
        assert words in body["prompt"] and not_words not in body["prompt"] and "of gray cat" in body["prompt"]


def test_head_alone_is_another_drawing(studio, cloud):
    """01.01: пони целиком — голубое пятно. Голову облако рисует, только когда ей сказано про шахматного коня."""
    assert studio.draw("пони крупно", "white pony, side view, red mane", close=True)
    assert len(cloud.orders) == 2 and studio.known("пони") is None and studio.known("пони крупно")
    for body in cloud.orders:
        assert "HEAD AND NECK ONLY of white pony" in body["prompt"] and "chess knight" in body["prompt"] and body["n"] == 2
    studio.draw("кот крупно", "gray cat", sitter=Sitter("data:image/jpeg;base64,Y2F0", False), close=True)
    assert "subject_reference" in cloud.orders[-1] and "HEAD AND NECK ONLY of gray cat" in cloud.orders[-1]["prompt"]


def test_picture_was_refused_and_words_were_not(studio, cloud):
    """С такой картинки облако рисовать не станет — нарисует по словам."""
    def picky(path, body, within):
        if "subject_reference" in body:
            raise Refused("1026 input new_sensitive")
        return cloud(path, body, within)

    studio._ask = picky
    assert studio.draw("кошка", "gray cat", sitter=Sitter("data:image/jpeg;base64,Y2F0", False))
    assert "1026" in studio.said[0] and sum(body["n"] for body in cloud.orders) == 3


def _counts(*drawings: str):
    """Отдельная программа: что она нашла на картинке."""
    return lambda argv, *, input, **_how: subprocess.CompletedProcess(argv, 0, json.dumps(drawings).encode(), b"")  # noqa: A002


def test_artist_looks_at_what_was_sent(studio):
    studio._ask, studio._run = lambda path, body, within: {"content": "Кот.\nA gray cat.\nwhole"}, _counts()
    assert studio.see(b"\xff\xd8\xffcat", "").look == "A gray cat" and studio.names() == []


def test_pixel_picture_is_taken_dot_by_dot(studio):
    """01.01: пиксельных медведя и кошку художник нарисовал по рассказу о них — и вышли другие."""
    asked = []

    def ask(path, body, within):
        asked.append(body["prompt"])
        return {"content": '["розовый медведь", "рыжая кошка"]' if "separate drawings" in body["prompt"]
                else "Медведь и кошка стоят рядом\nA pink bear and an orange cat\ngroup"}

    studio._ask, studio._run = ask, _counts(DRAFTS[0], DRAFTS[2])
    seen = studio.see(b"\xff\xd8\xffpixels", "пусть танцуют")
    assert seen.line == "медведь и кошка стоят рядом" and seen.sitter.people == ("розовый медведь", "рыжая кошка")
    assert len(asked) == 2, "о приметах каждого не спрашивал"
    assert studio.names() == ["розовый медведь", "рыжая кошка"]
    assert studio.known("рыжую кошку").big.colours == [(0, 0, 255)] and "точки: розовый медведь, рыжая кошка" in studio.said[-1]


def test_question_about_a_picture_is_only_a_question(studio):
    studio._ask, studio._run = lambda path, body, within: {"content": "Это медведь."}, None
    assert studio.see(b"\xff\xd8\xffpixels", "кто это?") == ("Это медведь.", "", None)


@pytest.mark.parametrize("run", [
    lambda argv, **_: subprocess.CompletedProcess(argv, 1, b"", "беда с точками".encode()),
    lambda argv, **_: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 60))])
def test_dots_cannot_be_counted(studio, run):
    """Не вышло с точками — картинка всё равно увидена, и нарисует её художник."""
    studio._ask, studio._run = lambda path, body, within: {"content": "Кот.\nA gray cat.\nwhole"}, run
    assert studio.see(b"\xff\xd8\xffcat", "").sitter.people == () and "пиксельная ли" in studio.said[0]


def test_dots_are_counted_by_a_real_program(tmp_path):
    """Весь путь: файл из чата — отдельная программа — герои дома. ``nice`` — не на всякой машине, где идут тесты."""
    artist = Artist(tmp_path, print, ask=lambda path, body, within: {"content": "Двое\nTwo\ngroup"},
                    run=lambda argv, **how: subprocess.run(argv[3:], **how))
    seen = artist.see((ROOT / "tests" / "data" / "pixels.jpg").read_bytes(), "")
    assert seen.sitter.people == ("рисунок 1", "рисунок 2") and len(artist.known("рисунок 1").sizes) == 3


def test_new_drawing_takes_the_place_of_the_old_one(studio, cloud):
    studio.draw("утюг", "steam iron")
    studio.draw("самовар", "golden samovar")
    cloud.best = 3
    redrawn = studio.draw("Утюг", "steam iron, side view")
    assert studio.known("утюг") == redrawn and redrawn.big.colours == [(0, 0, 255)]
    assert studio.names() == ["самовар", "Утюг"]


def test_only_so_many_are_remembered(studio, monkeypatch):
    monkeypatch.setattr(station_artist, "_KEPT", 2)
    for name in ("утюг", "самовар", "маяк"):
        studio.draw(name, "a thing")
    assert studio.names() == ["самовар", "маяк"]


def test_forbidden_name_is_told_by_its_marks(studio, cloud):
    """Имя героя из игры облако не пропускает — ни художнику, ни тому, кто смотрит."""
    cloud.refuses = "Sonic"
    assert studio.draw("Соник", SONIC)
    assert all("blue spiky hedgehog, side view, red shoes" in body["prompt"] for body in (*cloud.orders, *cloud.looks))


def test_critic_minds_the_name_alone(studio, cloud):
    """Рисовать не отказались, а смотреть — да: рисунки те же, вопрос без имени."""
    cloud.refuses = "Each is meant to show: Sonic"
    assert studio.draw("Соник", SONIC).big.colours == [(0, 255, 0)]
    assert len(cloud.orders) == 2 and "Sonic" in cloud.orders[0]["prompt"]
    assert "Sonic" not in cloud.looks[0]["prompt"]


@pytest.mark.parametrize("look, left", [
    (SONIC, "blue spiky hedgehog, side view, red shoes"),
    ("Spider-Man in red and blue suit, front view", "red and blue suit, front view"),
    ("Winnie-the-Pooh bear, red shirt", "bear, red shirt"), ("steam iron, blue body", "steam iron, blue body")])
def test_names_are_dropped(look, left):
    assert nameless(look) == left


def test_one_answer_is_enough(studio, cloud, monkeypatch):
    """29.12 в плохой час из пяти соединений с облаком одно зависало насовсем."""
    monkeypatch.setattr(station_artist, "_LATE_S", 0.05)

    def slow(path, body, within):
        if path == "image_generation" and "icon" in body["prompt"]:
            time.sleep(0.4)
        return cloud(path, body, within)

    studio._ask = slow
    started = time.monotonic()
    assert studio.draw("утюг", "steam iron") and "2 из 2" in studio.said[0]
    assert time.monotonic() - started < 0.35, "опоздавших не ждём"


def test_failed_half_is_not_a_failure(studio, cloud):
    cloud.stuck = "sprite"
    assert studio.draw("утюг", "steam iron").big.colours == [(0, 0, 255)], "остался один — он и лучший"
    assert "1 из 1" in studio.said[0]


def test_blind_critic_takes_the_first(studio, cloud):
    cloud.blind = True
    assert studio.draw("утюг", "steam iron").big.colours == [(255, 0, 0)]
    assert "не разглядел" in studio.said[0]


@pytest.mark.parametrize("told", ["", "{}", '{"best": "второй"}', '{"best": 9, "seen": []}', "[1]"])
def test_critic_who_says_nonsense_is_not_a_dead_end(studio, cloud, told):
    studio._ask = lambda path, body, within: {"content": told} if "vlm" in path else cloud(path, body, within)
    assert studio.draw("утюг", "steam iron").big.colours == [(255, 0, 0)]


def test_nothing_came_out(studio, cloud, tmp_path):
    cloud.stuck = "Pixel art"
    assert studio.draw("утюг", "steam iron") is None
    assert "«утюг» не нарисовал" in studio.said[0] and studio.names() == []
    cloud.stuck = ""
    broken = Artist(tmp_path, studio.said.append, ask=cloud, run=lambda argv, **_: subprocess.CompletedProcess(
        argv, 1, b"", "Traceback: рисунок кончился".encode()))
    assert broken.draw("утюг", "steam iron") is None and "рисунок кончился" in studio.said[-1]
    empty = Artist(tmp_path, studio.said.append, ask=cloud, run=lambda argv, **_: subprocess.CompletedProcess(
        argv, 0, b'["", ""]', b""))
    assert empty.draw("утюг", "steam iron") is None and "пусто" in studio.said[-1]


@pytest.mark.parametrize("look, back", [
    ("steam iron, blue body, white handle", "magenta"), ("pink pig, red dress", "green"),
    ("red mushroom with green grass", "cyan"), ("Spider-Man, red and blue suit", "green"),
    ("clown, red nose, green hair, blue trousers", "magenta")])
def test_back_is_of_a_colour_the_hero_has_not(studio, cloud, look, back):
    studio.draw("герой", look)
    assert all(f"plain solid {back} #" in body["prompt"] for body in cloud.orders)


def test_picture_for_the_wall(studio, cloud):
    painting = studio.paint("дракона над замком ночью")
    assert painting == ("Дракон над замком", bytes([200]) * (64 * 64 * 3)), "второй — его узнали"
    assert studio.told == ["Просьба: дракона над замком ночью"]
    assert len(cloud.orders) == 2 and all("green dragon breathing fire above a castle at night" in body["prompt"]
                                          and "black background" in body["prompt"] for body in cloud.orders)
    seen = cloud.looks[0]["image_url"].removeprefix("data:image/png;base64,")
    assert base64.b64decode(seen).startswith(b"\x89PNG") and studio.names() == [], "картин не храним"


@pytest.mark.parametrize("tell", [lambda asked: "Не знаю.", lambda asked: 1 / 0, None])
def test_picture_in_the_words_of_the_person(studio, cloud, tell):
    """Пересказать некому — художник поймёт и по-русски."""
    studio._tell = tell
    assert studio.paint("кота на крыше").name == "Кота на крыше"
    assert all("кота на крыше" in body["prompt"] for body in cloud.orders) and "не пересказал" in studio.said[0]


def test_picture_did_not_come_out(studio, cloud):
    cloud.stuck = "of green dragon"
    assert studio.paint("дракона") is None and "«Дракон над замком» не нарисовал" in studio.said[-1]


def test_name_cannot_spoil_the_book(studio):
    studio.draw("кот|пёс, оба", "a cat and a dog")
    assert studio.names() == ["кот пёс оба"] and studio.known("кот пёс оба")


def test_real_count_of_a_real_drawing(cloud, tmp_path):
    """Без подмены: рисунок считает та же программа, что и дома."""
    log = []
    cloud.best = 1
    artist = Artist(tmp_path, log.append, ask=cloud, run=lambda argv, **how: subprocess.run(
        argv[argv.index(sys.executable):], **how))
    robot = artist.draw("робот с флажком", "green robot, yellow belly, black boots")
    assert robot.big.alive and len(robot.sizes) == 4, log


def test_no_key_no_artist(tmp_path, monkeypatch):
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    assert artist_here(tmp_path, print) is None
    monkeypatch.setenv("MINIMAX_API_KEY", "ключ")
    assert artist_here(tmp_path, print).names() == []
