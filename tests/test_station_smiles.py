"""Смайлики вслух: одни — словами, посреди слов — молча."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from station_smiles import aloud, named  # noqa: E402


@pytest.mark.parametrize("text, said", [
    ("❤️", "сердечко"), ("❤️❤️😘", "сердечко и поцелуй"), ("❤️ 🎉 😂", "сердечко, «ура» и смех до слёз"),
    ("👍🏻", "большой палец вверх"), ("🤷‍♂️", "«не знаю»"), ("🗿", "смайлик"),
    ("Кириллу — ❤️", "Кириллу — сердечко"),  # смайлик и есть то, что передают
    ("Молодец! 👍❤️", "Молодец!"), ("еду домой 🚗, купил хлеб 🍞 !", "еду домой, купил хлеб!"), ("2️⃣ пиццы", "2 пиццы"),
    ("привет", "привет"), ("10 % скидка №5 ₽", "10 % скидка №5 ₽"), ("", ""),
])
def test_smiles_aloud(text, said):
    assert aloud(text) == said


def test_names_are_said_once():
    assert named("😂😂😂🤣") == "смех до слёз" and named("слова") == ""
