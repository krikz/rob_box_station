#!/usr/bin/env python3
"""Собрать станции со всего света ``assets/player/world.txt``: по три-четыре на страну и жанр, звук каждой проверен.

    python stations.py find     каталог radio-browser и проба звука       минут пять
    python stations.py tag      модель: имя, слова и что на станции       минуты две, нужен MINIMAX_API_KEY
    python stations.py build    записать список

Русские станции — в ``radio.txt``, его правят руками."""
import concurrent.futures
import random
import sys
import time
import urllib.parse
import urllib.request

from shelf import AGENT, ROOT, ask, put, rows, think

WORLD, KIT = (ROOT / "assets" / "player" / name for name in ("world.txt", "radio.txt"))
HOSTS = ("at1", "de1", "fi1")
#: Сколько станций на страну или жанр и на сколько секунд слушать каждую.
NEED, LISTEN_S = 4, 9.0
COUNTRIES = (
    "JP IN CN KR FR IT ES DE GB US BR MX CU AR JM GR TR IL GE AM AZ KZ UZ BY RS BG PL CZ HU RO FI SE NO DK IS IE PT NL "
    "BE CH AT AU NZ CA EG MA TN ZA KE ET NG SN TH VN ID PH MY MN NP IR AE KG TJ MD EE LV LT HR ME CY PE CO CL LK SG TW "
    "HK").split()
GENRES = (
    "jazz|smooth jazz|swing|blues|classic rock|metal|punk|indie|reggae|soul|funk|disco|80s|90s|70s|60s|country|folk"
    "|celtic|latin|salsa|bossa nova|tango|flamenco|chanson|classical|baroque|piano|opera|soundtrack|ambient|chillout"
    "|lounge|meditation|sleep|nature|house|techno|trance|drum and bass|synthwave|hip-hop|rnb|k-pop|j-pop|anime"
    "|video game music|children|christmas|bollywood|arabic|african|hawaiian|lofi|acoustic|guitar|new age|world music"
    "|dance|romantic|organ|balkan").split("|")
SYSTEM = """Ты составляешь список радиостанций мира для умной колонки в России: её просят голосом («радио Японии»,
«французский шансон», «спокойная музыка»), дома и в машине, рядом бывают дети. Тебе дают станции по номерам: имя,
страна, жанры из каталога, язык. Для каждой верни строку. Ответ — только JSON-массив, без пояснений:
[{"n": 1, "ok": true, "name": "", "words": [], "about": "", "stars": 3}]
ok — false, если станция проповедует, политическая, для взрослых, новостная на чужом языке или непонятно, что на ней.
name — как назвать её вслух по-русски, до 35 букв, кириллицей: «Токио Сити Поп», «Радио Свисс Джаз». Без частоты.
words — от четырёх до десяти отдельных слов в именительном падеже, по которым её попросят: страна («япония»),
прилагательное женского рода от страны («японская»), город, если станция оттуда, жанр («джаз», «рэгги»), настроение
(«спокойная», «весёлая»), для детей — «детская». Только правда о ней.
about — что на ней, до 45 букв, со строчной буквы, без имени станции и слова «радио»: «японский сити-поп».
stars — от 1 до 5: насколько уверенно посоветовал бы тому, кто просит радио этой страны или этого жанра."""
#: Слова, которые о станции ничего не говорят, а с просьбой совпадут: «новое радио» — не Новая Зеландия.
EMPTY = frozenset("музыка радио хиты новая новый хорошая лучшая разная мировая другая интересная приятная".split())


def sounds(row: dict) -> bool:
    """Пошёл ли звук и поспевает ли он за динамиком."""
    began, got = time.monotonic(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(row["url"], headers={
                "User-Agent": AGENT["User-Agent"]}), timeout=6) as answer:
            if any(kind in (answer.headers.get("Content-Type") or "").lower() for kind in ("mpegurl", "html", "video")):
                return False
            while time.monotonic() - began < LISTEN_S:
                piece = answer.read1(16384)
                if not piece:
                    return False
                got += len(piece)
    except Exception:  # noqa: BLE001 — чем бы она ни ответила, это не звук
        return False
    return got / LISTEN_S > 0.9 * row["bitrate"] * 1000 / 8


def look(place: str, **query) -> None:
    host = random.choice(HOSTS)
    found = ask(f"https://{host}.api.radio-browser.info/json/stations/search?" + urllib.parse.urlencode(
        {**query, "order": "clickcount", "reverse": "true", "hidebroken": "true", "limit": 60}))
    good = [{"id": item["url_resolved"] or item["url"], "url": item["url_resolved"] or item["url"], "place": place,
             "title": " ".join(item["name"].split()), "country": item.get("countrycode", ""),
             "tags": item.get("tags", ""), "language": item.get("language", ""), "bitrate": item["bitrate"],
             "clicks": item.get("clickcount") or 0} for item in found
            if item.get("codec", "").upper() in ("MP3", "AAC", "AAC+") and 40 <= (item.get("bitrate") or 0) <= 200
            and not item.get("hls") and item.get("lastcheckok")]
    heard: list = []
    for start in range(0, min(len(good), 30), 6):
        with concurrent.futures.ThreadPoolExecutor(6) as crew:
            part = good[start:start + 6]
            heard += [row for row, sound in zip(part, crew.map(sounds, part)) if sound]
        if len(heard) >= NEED:
            break
    put("stations", heard[:NEED])
    print(place, len(heard[:NEED]), flush=True)


def find() -> None:
    done = {row["place"] for row in rows("stations").values()}
    with concurrent.futures.ThreadPoolExecutor(5) as crew:
        jobs = [crew.submit(look, code, countrycode=code) for code in COUNTRIES if code not in done]
        jobs += [crew.submit(look, genre, tag=genre) for genre in GENRES if genre not in done]
        for job in jobs:
            job.result()


def tag() -> None:
    known = rows("station_tags")
    left = [row for one, row in rows("stations").items() if one not in known]
    for start in range(0, len(left), 10):
        batch = left[start:start + 10]
        told = {int(row.pop("n")): row for row in think(SYSTEM, "\n".join(
            f"{number}. {row['title'][:90]} | {row['country']} | {row['tags'][:120]} | {row['language'][:40]}"
            for number, row in enumerate(batch, 1)))}
        put("station_tags", [{**told[number], "id": row["id"]}
                             for number, row in enumerate(batch, 1) if number in told])


def build() -> None:
    stations, lines, names = rows("stations"), [], set()
    ours = KIT.read_text(encoding="utf-8")
    told = [row for row in rows("station_tags").values() if row.get("ok") and int(row.get("stars") or 0) >= 3]
    for row in sorted(told, key=lambda row: (-int(row["stars"]), -stations[row["id"]]["clicks"])):
        words = [str(word).lower().replace("ё", "е").replace("босса-нова", "босанова") for word in row["words"]]
        words = [word for word in dict.fromkeys(words) if word.replace("-", "").isalnum() and word not in EMPTY]
        name, about = (" ".join(str(row.get(key) or "").replace("|", "/").split()) for key in ("name", "about"))
        if len(words) > 1 and name and about and name.lower() not in names and row["id"] not in ours:
            names.add(name.lower())
            lines.append(f"{name}|{row['id']}|{' '.join(words)}|{about.rstrip('.')}")
    head = "\n".join(line for line in WORLD.read_text(encoding="utf-8").splitlines() if line.startswith("#"))
    WORLD.write_text(head + "\n" + "\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(len(lines), "станций")


if __name__ == "__main__":
    steps = {"find": find, "tag": tag, "build": build}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    steps[sys.argv[1]]()
