#!/usr/bin/env python3
"""Собрать полку подкастов ``assets/player/shelf.txt``: живые русские передачи, у каждой — темы и пара слов о ней.

    python shelf.py charts     чарты Apple по всем разделам и карточки передач     минуты две
    python shelf.py topics     поиск Apple по темам из topics.txt                    четверть часа: чаще он не даёт
    python shelf.py episodes   последние выпуски каждой: есть ли они и MP3 ли это   минут пять
    python shelf.py tag        модель: что это, для кого, какими словами спросят   четверть часа, нужен MINIMAX_API_KEY
    python shelf.py build      отобрать и записать полку

Каждый шаг кладёт своё в ``out/`` и начатое продолжает: оборвался — запустите ещё раз. Ленты самих передач не читаем:
сервер, на котором их больше всего, отвечает по девять секунд, а выпуски знает и Apple."""
import concurrent.futures
import gzip
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT, OUT = HERE.parents[1], HERE / "out"
SHELF = ROOT / "assets" / "player" / "shelf.txt"
AGENT = {"User-Agent": "rob_box_station (+https://github.com/krikz/rob_box_station)", "Accept-Encoding": "gzip"}
APPLE = "https://itunes.apple.com"
#: Разделы, которым в семейной колонке не место, и сколько первых брать из прочих: где слушателей больше — больше.
SKIP = {"Сексуальность", "Политика", "Государство", "Тру-крайм", "Нетрадиционная медицина", "Обсуждение новостей"}
FIRST, MORE = 40, {"Подкасты": 200, "Изучаем языки": 160, "Дети и семья": 90, "Истории для детей": 90,
                   "Детское образовательное шоу": 90, "История": 80, "Наука": 80, "Технологии": 80}
FAITH = {"Религия и духовность", "Буддизм", "Христианство", "Индуизм", "Ислам", "Иудаизм", "Религия", "Духовность"}
BAD = re.compile(r"иностранн\w* агент|иноагент|нежелательн\w* организац|экстремист|18\+|минюст", re.I)
POLITICS = re.compile(r"политик|спецоперац|оппозиц|репресс|протест|выбор(?:ы|ов) президент", re.I)
PLACES = (("https://api.minimax.io/v1/chat/completions", "DeepSeek-Flash", "MINIMAX_API_KEY"),
          ("https://api.deepseek.com/chat/completions", "deepseek-flash", "DEEPSEEK_API_KEY"))
SYSTEM = """Ты составляешь каталог подкастов для умной колонки: её просят голосом, дома и в машине, рядом бывают дети.
Тебе дают передачи по номерам. Для каждой верни строку JSON. Ответ — только JSON-массив, без пояснений:
[{"n": 1, "ok": true, "name": "", "about": "", "tags": [], "for": "все", "style": "беседа", "stars": 3}]
ok — false, если это политика, агитация, проповеди, эзотерика и астрология, откровенное и 18+, ставки и казино, продажа
своих курсов вместо содержания, передача не на русском (уроки языка для русских — годятся), мёртвая или из обрывков.
name — как назвать её вслух: коротко, до 45 букв, по-русски и без эмодзи; латинское имя — как читается по-русски.
about — что в ней, до 75 букв, кириллицей, со строчной буквы, без имени передачи и слова «подкаст»: «уроки китайского».
tags — от пяти до двенадцати слов и коротких сочетаний в именительном падеже, по которым её попросят на слух, главные
первыми: тема, что шире и что уже, синонимы, как говорят дети; для языка — и «китайский язык», и «уроки китайского».
for — дети, все или взрослые. style — одно из: уроки, лекция, беседа, рассказ, сказки, новости, юмор, спектакль, музыка,
звуки, медитация.
stars — от 1 до 5: насколько уверенно ты посоветовал бы её незнакомому. 5 — известная, сделана мастерски, тема ясна."""
_door = threading.Lock()


def ask(url: str, tries: int = 6, body: "bytes | None" = None, headers: "dict | None" = None):
    for attempt in range(1, tries + 1):
        try:
            request = urllib.request.Request(url, body, {**AGENT, **(headers or {})})
            with urllib.request.urlopen(request, timeout=90 if body else 30) as answer:
                raw = answer.read()
            return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        except Exception as exc:  # noqa: BLE001 — сеть: подождать и ещё раз
            if attempt == tries:
                raise
            print(f"   {type(exc).__name__}: {str(exc)[:80]} — жду", flush=True)
            time.sleep(6 * attempt)


def rows(name: str) -> dict:
    """Строки из ``out/<имя>.jsonl``: ключ → значение; последняя запись главнее."""
    path = OUT / f"{name}.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return {row["id"]: row for row in map(json.loads, lines)}


def put(name: str, found: list) -> None:
    OUT.mkdir(exist_ok=True)
    with _door, (OUT / f"{name}.jsonl").open("a", encoding="utf-8") as book:
        book.writelines(json.dumps(row, ensure_ascii=False) + "\n" for row in found)


def russian(text: str) -> bool:
    letters = [letter for letter in text.lower() if letter.isalpha()]
    ours = sum("а" <= letter <= "я" or letter == "ё" for letter in letters)
    return bool(letters) and ours / len(letters) >= 0.45 and sum(letter in "іїєґ" for letter in letters) < 4


def card(item: dict, place: int, summary: str = "") -> dict:
    return {"id": str(item["collectionId"]), "title": item["collectionName"], "by": item.get("artistName") or "",
            "feed": item.get("feedUrl") or "", "count": item.get("trackCount") or 0, "place": place,
            "genres": [genre for genre in item.get("genres") or [] if genre != "Подкасты"][:3],
            "explicit": item.get("contentAdvisoryRating") == "Explicit", "about": " ".join(summary.split())[:330]}


def charts() -> None:
    tree, genres = ask(f"{APPLE}/WebObjects/MZStoreServices.woa/ws/genres?id=26&cc=ru")["26"], {}

    def walk(node: dict) -> None:
        genres[node["id"]] = node["name"]
        for child in node.get("subgenres", {}).values():
            walk(child)

    walk(tree)
    places, told = {}, {}
    for number, genre in genres.items():
        found, taken = ask(f"{APPLE}/ru/rss/toppodcasts/limit=200/genre={number}/json")["feed"].get("entry", []), 0
        for place, entry in enumerate(found if isinstance(found, list) else [found]):
            name, about = entry["im:name"]["label"], entry.get("summary", {}).get("label", "")
            most = 0 if genre in SKIP else 12 if genre in FAITH else MORE.get(genre, FIRST)
            if taken < most and russian(f"{name} {about[:600]}"):
                one, taken = entry["id"]["attributes"]["im:id"], taken + 1
                places[one], told[one] = min(place, places.get(one, place)), about
    print(len(places), "передач в чартах")
    ids = [one for one in places if one not in rows("cards")]
    for start in range(0, len(ids), 150):
        found = ask(f"{APPLE}/lookup?id={','.join(ids[start:start + 150])}&country=ru&entity=podcast")["results"]
        put("cards", [card(item, places[str(item["collectionId"])], told[str(item["collectionId"])]) for item in found])


def topics() -> None:
    done = rows("topics")
    for topic in filter(None, (HERE / "topics.txt").read_text(encoding="utf-8").splitlines()):
        if topic in done:
            continue
        found = ask(f"{APPLE}/search?" + urllib.parse.urlencode(
            {"term": topic, "media": "podcast", "country": "RU", "limit": 40}))["results"]
        known = rows("cards")
        put("cards", [card(item, 500) for item in found[:15] if str(item.get("collectionId")) not in known
                      and russian(f"{item.get('collectionName')} {item.get('artistName')}")])
        put("topics", [{"id": topic}])
        time.sleep(3)


def episodes() -> None:
    known = rows("episodes")
    left = [row["id"] for row in rows("cards").values()
            if row["id"] not in known and row["feed"] and not row["explicit"] and row["count"] >= 5]

    def look(ids: list) -> None:
        found = {one: [] for one in ids}
        query = f"id={','.join(ids)}&country=ru&media=podcast&entity=podcastEpisode&limit=6"
        for item in ask(f"{APPLE}/lookup?{query}")["results"]:
            if item.get("wrapperType") == "podcastEpisode" and str(item.get("collectionId")) in found:
                title, about = (" ".join((item.get(key) or "").split()) for key in ("trackName", "description"))
                found[str(item["collectionId"])].append({
                    "title": title, "mp3": item.get("episodeFileExtension") == "mp3", "about": about[:260],
                    "day": (item.get("releaseDate") or "")[:10]})
        put("episodes", [{"id": one, "items": items} for one, items in found.items()])
        time.sleep(2)

    with concurrent.futures.ThreadPoolExecutor(3) as crew:
        list(crew.map(look, [left[start:start + 20] for start in range(0, len(left), 20)]))


def fit(row: dict, items: list) -> bool:
    """Есть ли что играть и то ли это, что можно предложить при детях."""
    words = " ".join([row["title"], row["about"], *(f"{item['title']} {item['about']}" for item in items)])
    return (bool(items) and sum(item["mp3"] for item in items) * 2 >= len(items) and items[0]["day"] > "2017"
            and not BAD.search(words) and len(POLITICS.findall(words)) < 3)


def think(system: str, question: str) -> list:
    """Вопрос модели → список из её ответа. Первой — подписка, а откажет — второе место."""
    places = [place for place in PLACES if os.environ.get(place[2])]
    if not places:
        raise SystemExit("нужен MINIMAX_API_KEY или DEEPSEEK_API_KEY")
    messages = [{"role": "system", "content": system}, {"role": "user", "content": question}]
    for url, model, key in places:
        body = json.dumps({"model": model, "temperature": 0.2, "max_tokens": 4000, "messages": messages,
                           "thinking": {"type": "disabled"}}).encode()
        try:
            told = ask(url, 3, body, {"Authorization": f"Bearer {os.environ[key]}", "Content-Type": "application/json"})
            text = told["choices"][0]["message"]["content"]
            return json.loads(text[text.find("["):text.rfind("]") + 1])
        except Exception:  # noqa: BLE001 — спросим во втором месте
            if key == places[-1][2]:
                raise
    return []


def tag() -> None:
    known, items = rows("tags"), {one: row["items"] for one, row in rows("episodes").items()}
    left = [row for row in rows("cards").values() if row["id"] not in known and fit(row, items.get(row["id"], []))]
    print(len(left), "передач", flush=True)

    def look(batch: list) -> None:
        lines = [f"{number}. {row['title'][:110]} | {row['by'][:50]} | {', '.join(row['genres'])} | "
                 f"{row['about'] or ' / '.join(item['about'][:110] for item in items[row['id']][:3])} | "
                 f"выпуски: {' ; '.join(item['title'][:70] for item in items[row['id']][:3])}"
                 for number, row in enumerate(batch, 1)]
        try:
            told = {int(row.pop("n")): row for row in think(SYSTEM, "\n".join(lines))}
        except Exception as exc:  # noqa: BLE001 — останутся на следующий запуск
            print("не вышло:", type(exc).__name__, str(exc)[:100], flush=True)
            return
        put("tags", [{**told[number], "id": row["id"]} for number, row in enumerate(batch, 1) if number in told])

    with concurrent.futures.ThreadPoolExecutor(4) as crew:
        list(crew.map(look, [left[start:start + 10] for start in range(0, len(left), 10)]))


HEAD = """# Полка подкастов (scripts/station_shelf.py): живые русские передачи из чартов Apple и по двумстам темам, без
# политики, проповедей и 18+. Проверены {day}: выпуски есть, звук — MP3; разметила модель. Собирает tools/shelf. Имя |
# номер у Apple | лента | о чём | слова, по которым её попросят, главные — первыми | для кого | вид | насколько хороша.
"""


def line(row: dict, one: dict) -> str:
    def cell(text) -> str:
        return " ".join(str(text).replace("|", "/").split())

    name = cell(one["name"]).replace("«", "").replace("»", "")
    tags = [cell(word).lower().replace(",", " ") for word in one["tags"] if str(word).strip()]
    tags = [word for word in dict.fromkeys(tags) if word != name.lower()][:9]
    about, stars = cell(one["about"]).rstrip("."), str(int(one["stars"]))
    return "|".join((name, row["id"], row["feed"], about, ",".join(tags), one["for"], one["style"], stars))


def build() -> None:
    """Четыре звезды и выше — все, а тройки — только на темы, где таких не набралось и трёх."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import station_shelf  # noqa: PLC0415

    cards, fixes = rows("cards"), json.loads((HERE / "fixes.json").read_text(encoding="utf-8"))
    good = {one: {**row, **fixes.get(one, {})} for one, row in rows("tags").items() if row.get("ok")
            and all(map(row.get, ("name", "about", "tags", "stars"))) and row.get("style") != "музыка"}

    def written(folder: Path, some: dict) -> "station_shelf.Shelf":
        folder.mkdir(parents=True, exist_ok=True)
        order = sorted(some, key=lambda one: (-int(some[one]["stars"]), cards[one]["place"]))
        (folder / SHELF.name).write_text(HEAD.format(day=time.strftime("%d.%m.%Y")) + "".join(
            line(cards[one], some[one]) + "\n" for one in order), encoding="utf-8", newline="\n")
        return station_shelf.Shelf(folder)

    strong = {one: row for one, row in good.items() if int(row["stars"]) >= 4}
    weak = {one: row for one, row in good.items() if int(row["stars"]) == 3 and row["style"] != "новости"}
    first, second = written(OUT / "strong", strong), written(OUT / "weak", weak)
    for topic in filter(None, (HERE / "topics.txt").read_text(encoding="utf-8").splitlines()):
        for row in second.pick(topic)[:max(0, 3 - len(first.pick(topic)))]:
            strong[str(row.apple)] = weak[str(row.apple)]
    written(SHELF.parent, strong)
    print(len(strong), "передач,", SHELF.stat().st_size // 1000, "КБ")


if __name__ == "__main__":
    steps = {"charts": charts, "topics": topics, "episodes": episodes, "tag": tag, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    steps[sys.argv[1]]()
