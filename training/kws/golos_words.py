#!/usr/bin/env python3
"""Живые голоса для просьб без облака: фразы Golos с нашими словами → ``data/spoken/*.wav`` и ``data/spoken.jsonl``.

Озвучка (``words.py synth``) говорит чисто и одинаково, а человек — как придётся. В Golos (Сбер, SberDevices) почти
миллион фраз, а в разметке ``govnejri/golos_mfa_punctuation`` у каждого слова есть время — по нему слово и попадает в окно
целиком. Весь корпус не нужен: сначала читаются одни тексты, потом звук только подходящих фраз.

    python golos_words.py      # четверть часа, нужны ffmpeg, fsspec, aiohttp и pyarrow
"""
import concurrent.futures as cf
import json
import random
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
DATASET = "govnejri/golos_mfa_punctuation"
#: Сколько фраз на слово хватит.
MOST = 110
FORMS = {
    "podklyuchis": "подключись подключиться подключайся подключусь подключится",
    "diagnostika": "диагностика диагностики диагностику диагностикой",
    "rashod": "расход расхода расходу расходом расходе расходы расходов",
    "oshibki": "ошибка ошибки ошибку ошибок ошибкой ошибками",
    "temperatura": "температура температуры температуру температурой температуре",
    "akkumulyator": "аккумулятор аккумулятора аккумулятору аккумулятором аккумуляторе аккумуляторы",
    "skorost": "скорость скорости скоростью",
    "benzin": "бензин бензина бензину бензином бензине",
    "toplivo": "топливо топлива топливу топливом топливе",
    "dvigatel": "двигатель двигателя двигателю двигателем двигателе двигатели",
    "avtomobil": "автомобиль автомобиля автомобилю автомобилем автомобиле автомобили",
    "mashina": "машина машины машину машиной машине",
    "prodolzhai": "продолжай продолжи продолжить продолжайте",
    "sleduyushchii": "следующий следующая следующую следующее",
}
WORD_OF = {form: word for word, forms in FORMS.items() for form in forms.split()}


def plain(word: str) -> str:
    return "".join(letter for letter in word.lower().replace("ё", "е") if letter.isalpha())


def files() -> list:
    with urllib.request.urlopen(f"https://huggingface.co/api/datasets/{DATASET}/parquet/default/train", timeout=60) as told:
        return json.loads(told.read())


def scan(url: str) -> tuple:
    """Сколько в файле фраз и какие нам подходят: (номер в файле, слово)."""
    import fsspec  # noqa: PLC0415
    import pyarrow.parquet as pq  # noqa: PLC0415

    with fsspec.filesystem("https").open(url, block_size=2 ** 20, cache_type="readahead") as handle:
        texts = pq.ParquetFile(handle).read(columns=["text"]).column("text").to_pylist()
    found = []
    for number, text in enumerate(texts):
        word = next((WORD_OF[form] for form in map(plain, text.split()) if form in WORD_OF), "")
        if word:
            found.append((number, word))
    return len(texts), found


def row(number: int) -> dict:
    query = urllib.parse.urlencode({"dataset": DATASET, "config": "default", "split": "train", "offset": number, "length": 1})
    for _ in range(12):
        try:
            with urllib.request.urlopen(f"https://datasets-server.huggingface.co/rows?{query}", timeout=90) as told:
                return json.loads(told.read())["rows"][0]["row"]
        except urllib.error.HTTPError as error:
            time.sleep(15 if error.code == 429 else 3)
        except (OSError, KeyError, IndexError, ValueError):
            time.sleep(3)
    return {}


def fetch(job: tuple) -> dict:
    """Одна фраза: звук в файл, а в ответ — где в нём слово."""
    number, word = job
    told = row(number)
    words = told.get("words") or []
    words = json.loads(words) if isinstance(words, str) else words
    place = next((one for one in words if WORD_OF.get(plain(one["text"])) == word), None)
    if not place:
        return {}
    sound, name = told["audio"], f"{word}_{number}.wav"
    link = (sound[0] if isinstance(sound, list) else sound)["src"]
    done = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", link, "-ar", "16000", "-ac", "1", "-bitexact",
                           "-map_metadata", "-1", str(DATA / "spoken" / name)], capture_output=True, timeout=120)
    return {} if done.returncode else {"file": name, "kind": word, "begin": place["start"], "end": place["end"],
                                       "text": told["text"]}


def main() -> None:
    (DATA / "spoken").mkdir(parents=True, exist_ok=True)
    started, first, by_word = time.time(), 0, {word: [] for word in FORMS}
    with cf.ThreadPoolExecutor(6) as pool:
        for count, found in pool.map(scan, files()):
            for number, word in found:
                by_word[word].append(first + number)
            first += count
    print(f"просмотрено {first}, {time.time() - started:.0f} с:", {word: len(rows) for word, rows in by_word.items()}, flush=True)
    index_path, have = DATA / "spoken.jsonl", set()
    if index_path.exists():  # оборвалось — продолжаем
        have = {json.loads(line)["file"] for line in index_path.read_text(encoding="utf-8").splitlines()}
    jobs = []
    for word, rows in sorted(by_word.items(), key=lambda pair: len(pair[1])):  # редкие — первыми
        random.Random(word).shuffle(rows)
        jobs += [(number, word) for number in rows[:MOST] if f"{word}_{number}.wav" not in have]
    taken = 0
    with cf.ThreadPoolExecutor(16) as pool, index_path.open("a", encoding="utf-8") as index:
        for number, told in enumerate(pool.map(fetch, jobs), 1):
            if told:
                index.write(json.dumps(told, ensure_ascii=False) + "\n")
                index.flush()
                taken += 1
            if number % 100 == 0:
                print(f"{number} из {len(jobs)}, взято {taken}, {time.time() - started:.0f} с", flush=True)
    print(f"готово: {taken}")


if __name__ == "__main__":
    main()
