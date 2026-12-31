"""Что озвучить своими словами: просьбы из ``scripts/station_phrases.py`` и фразы из текстов самого репозитория.

В корпусе Golos «расхода», «оборотов» и «Игорька» почти нет, а здесь их говорят в каждой проверке.

    python texts.py ../.. > texts.jsonl      # корень репозитория; потом — say.py"""
import json
import random
import re
import sys
from pathlib import Path

from letters import fits, plain

QUESTIONS = ("как", "сколько", "что", "есть", "почему", "хватит ли", "который", "ты", "с какой", "двигатель", "аккумулятор заряж")
OURS = re.compile("расход|ошиб|температур|двигател|мотор|аккумулятор|бензин|топлив|машин|автомоб|скорост|оборот|литр|градус|вольт"
                  "|подключ|диагност|обнов|подкаст|радио|музык|песн|сказк|громк|тише|громче|таймер|будильник|ламп|включи|продолж"
                  "|следующ|предыдущ|пауз|стоп|хватит|игор")
#: Сколько раз озвучить просьбу списка, фразу о том же и всё прочее вместе.
WISH, CLOSE, REST = 24, 2, 12000


def spoken(phrase: str, chance: random.Random) -> str:
    """Как просьбу сказал бы человек: с именем и без, вопросом или приказом."""
    mark = "?" if phrase.startswith(QUESTIONS) and chance.random() < 0.8 else chance.choice([".", ".", "!", ""])
    call = chance.choices(["", "Игорёк, ", "Игорёк! ", "Игорёк "], [50, 35, 6, 9])[0]
    line = phrase + (", пожалуйста" if chance.random() < 0.08 else "") + mark
    return call + (line if call.endswith((", ", "к ")) else line[:1].upper() + line[1:])


def written(root: Path) -> dict:
    """Фразы репозитория в «кавычках» и в строках кода: буквы → как написано."""
    found = {}
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".py", ".md", ".yaml", ".yml", ".html") or ".git" in path.parts:
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        for line in re.findall(r"«([^«»\n]{3,90})»", body) + re.findall(r'"([^"\n\\]{3,90})"', body):
            line = " ".join(line.split()).strip(" .,;:—–-")
            letters = plain(line)
            if fits(letters) and 5 <= len(letters) <= 75 and len(letters.split()) <= 10 and re.fullmatch(r"[а-яёА-ЯЁ ,.!?—–:;…'()-]+", line):
                found.setdefault(letters, line)
    return found


def main() -> None:
    root, chance = Path(sys.argv[1]), random.Random(11)
    sys.path.insert(0, str(root / "scripts"))
    import station_phrases  # noqa: PLC0415

    lines = [spoken(phrase, chance) for _do, phrase in station_phrases.ROWS for _ in range(WISH)]
    others = written(root)
    close = [line for letters, line in others.items() if OURS.search(letters)]
    rest = [line for letters, line in others.items() if not OURS.search(letters) and " " in letters]
    for line in close * CLOSE:
        named = "игор" in line.lower() or chance.random() < 0.6
        lines.append(line if named else f"Игорёк, {line[:1].lower()}{line[1:]}")
    lines += chance.sample(rest, min(REST, len(rest)))
    chance.shuffle(lines)
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    print("\n".join(json.dumps(line, ensure_ascii=False) for line in lines))


if __name__ == "__main__":
    main()
