"""Память колонки: что настроено и отдаётся ли свободное."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_heap as sh  # noqa: E402


class _Libc:
    """Вместо glibc: помнит, о чём просили."""

    def __init__(self, works: int = 1) -> None:
        self.works, self.asked = works, []

    def mallopt(self, what: int, size: int) -> int:
        self.asked.append((what, size))
        return self.works

    def malloc_trim(self, spare: int) -> int:
        self.asked.append(("отдать", spare))
        return 1


def test_big_pieces_go_apart_and_heaps_are_few():
    libc = _Libc()
    assert sh.thrifty(libc) and dict(libc.asked) == {-3: sh.BIG, -1: sh.BIG, -8: sh.HEAPS}
    assert not sh.thrifty(_Libc(works=0))


@pytest.mark.parametrize("after, said", [(71, ["🧹 память: 108 → 71 МБ"]), (106, [])])
def test_what_is_given_back_is_told_when_it_is_much(after, said):
    log, sizes, libc = [], iter([108, after]), _Libc()
    assert sh.give_back(log.append, libc, lambda: next(sizes)) == 108 - after
    assert log == said and libc.asked == [("отдать", 0)]


def test_size_is_read_from_the_system(tmp_path):
    told = tmp_path / "statm"
    told.write_text("80000 25600 2000 1900 0 30000 0\n", encoding="ascii")
    assert sh.taken(str(told)) == 100 and sh.taken(str(tmp_path / "нет")) == 0


@pytest.mark.skipif(sys.platform != "linux", reason="настоящая glibc — на Linux")
def test_the_real_library_knows_these_words():
    assert sh.thrifty() and sh.taken() > 0 and sh.give_back(print) >= 0


@pytest.mark.skipif(sys.platform == "linux", reason="а это — где её нет")
def test_without_the_library_nothing_breaks():
    assert not sh.thrifty() and sh.give_back(print) == 0
