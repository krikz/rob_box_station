"""Буквы, которыми сеть записывает слышанное: русские без «ё», пробел и пустой знак CTC — нулевой."""

LETTERS = " абвгдежзийклмнопрстуфхцчшщъыьэюя"
BLANK = 0
PLACE = {letter: number for number, letter in enumerate(LETTERS, 1)}


def plain(text: str) -> str:
    """«Игорёк, стоп!» → «игорек стоп». Чего буквами не записать (латиница, цифры), отдаёт как есть: видно и отсеется."""
    text = text.lower().replace("ё", "е")
    return " ".join("".join(sign if sign.isalnum() else " " for sign in text).split())


def fits(text: str) -> bool:
    return bool(text) and all(letter in PLACE for letter in text)


def spelled(text: str) -> list:
    return [PLACE[letter] for letter in text]


def read(numbers) -> str:
    """Самый правдоподобный знак каждого кадра → текст: повторы и пустые знаки — долой."""
    said, before = [], BLANK
    for number in numbers:
        if number != before and number != BLANK:
            said.append(LETTERS[number - 1])
        before = number
    return "".join(said)
