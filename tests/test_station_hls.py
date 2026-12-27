"""HLS: какой вариант слушать, что в списке нового и что делать, когда эфир встал. Списки — настоящие, укороченные."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_hls as hls  # noqa: E402

BASE = "https://x.ru/live/master.m3u8"
BBC = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=56000,CODECS="mp4a.40.5"
low.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=135680,CODECS="mp4a.40.2"
https://cdn.x.ru/good.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=339200,CODECS="mp4a.40.2"
best.m3u8
"""


def _live(first: int, last: int, over: bool = False, head: str = "") -> str:
    lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:4", f"#EXT-X-MEDIA-SEQUENCE:{first}", *([head] if head else [])]
    lines += [line for number in range(first, last + 1) for line in ("#EXTINF:4.0,", f"{number}.aac")]
    return "\n".join(lines + (["#EXT-X-ENDLIST"] if over else []))


class _Air:
    """Сервер: ``lists`` отдаёт по порядку, потом повторяет последний; кусок — это его имя. ``down`` — не ответит на
    этот кусок один раз."""

    def __init__(self, *lists: str, down: str = "") -> None:
        self.lists, self.down, self.heard, self.slept, self.asked = list(lists), down, [], 0.0, []
        self.source = hls.Hls("https://x.ru/live/list.m3u8", self.read, self.nap)

    def read(self, url: str) -> bytes:
        self.asked.append(url)
        if url.endswith(".m3u8"):
            return (self.lists.pop(0) if len(self.lists) > 1 else self.lists[0]).encode()
        name = url.rpartition("/")[2]
        if name == self.down:
            self.down = ""
            raise ConnectionResetError("оборвалось")
        return name.encode()

    def nap(self, seconds: float) -> None:
        self.slept += seconds

    def pour(self, limit: int = 99) -> bool:
        return self.source.pour(lambda part: self.heard.append(part.decode()), lambda: len(self.heard) >= limit)


def test_the_best_of_what_the_speaker_needs():
    assert hls.chosen(BBC, BASE) == "https://cdn.x.ru/good.m3u8"
    assert hls.chosen(BBC.replace("56000", "300000").replace("135680", "400000"), BASE) == "https://x.ru/live/low.m3u8"
    assert hls.chosen(_live(1, 3), BASE) == ""


def test_sound_without_the_picture():
    """Телеканал вещает и радио: берём отдельную дорожку звука, а нет её — вариант полегче."""
    tv = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=900000,RESOLUTION=640x360\ntv.m3u8\n"
    audio = '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="ru",URI="sound.m3u8"\n'
    assert hls.chosen(tv + audio, BASE) == "https://x.ru/live/sound.m3u8"
    assert hls.chosen(tv, BASE) == "https://x.ru/live/tv.m3u8"


def test_starts_near_the_end_and_goes_on_part_by_part():
    air = _Air(_live(10, 14), _live(11, 15), _live(11, 15), _live(13, 17))
    assert air.pour(6) is False and air.heard == ["12.aac", "13.aac", "14.aac", "15.aac", "16.aac", "17.aac"]
    assert air.slept == 4 * 2  # список смотрим вдвое чаще, чем выходят куски


def test_broken_connection_goes_on_from_the_same_part():
    air = _Air(_live(1, 5), down="4.aac")
    with pytest.raises(ConnectionResetError):
        air.pour()
    air.lists = [_live(2, 6)]
    air.pour(4)
    assert air.heard == ["3.aac", "4.aac", "5.aac", "6.aac"]


@pytest.mark.parametrize("first, last", [(1, 4), (90, 95)])
def test_numbers_that_jumped_are_the_air_of_now(first, last):
    """Сервер перезапустили или мы отстали: ждать прежний номер незачем."""
    air = _Air(_live(50, 53), _live(first, last))
    air.pour(6)
    assert air.heard[3:] == [f"{number}.aac" for number in range(last - 2, last + 1)]


def test_recorded_show_is_played_from_the_beginning_to_the_end():
    air = _Air(_live(0, 5, over=True))
    assert air.pour() is True and air.heard == [f"{number}.aac" for number in range(6)]


def test_air_that_stands_still_is_not_waited_for():
    air = _Air(_live(1, 3))
    with pytest.raises(TimeoutError):
        air.pour()
    assert len(air.heard) == 3 and air.slept <= hls.STALE_S + 4


def test_header_goes_before_the_parts_once():
    air = _Air(_live(1, 2, head='#EXT-X-MAP:URI="init.mp4"'), _live(2, 3, head='#EXT-X-MAP:URI="init.mp4"'))
    air.pour(4)
    assert air.heard == ["init.mp4", "1.aac", "2.aac", "3.aac"]


def test_variant_is_chosen_once():
    air = _Air(BBC, _live(1, 3), _live(2, 4))
    air.pour(4)
    assert air.asked[:2] == ["https://x.ru/live/list.m3u8", "https://cdn.x.ru/good.m3u8"]
    assert air.asked.count("https://x.ru/live/list.m3u8") == 1 and air.heard[-1] == "4.aac"


def test_encrypted_air_is_not_for_us():
    key = '#EXT-X-KEY:METHOD=AES-128,URI="key"'
    with pytest.raises(hls.Unplayable):
        hls.parts(_live(1, 2, head=key), BASE)
    assert hls.parts(_live(1, 2, head="#EXT-X-KEY:METHOD=NONE"), BASE)[0]


@pytest.mark.parametrize("start, known", [
    (b"\xef\xbb\xbf#EXTM3U\n#EXT-X-VERSION:3", True), (b"#EXTM3U\n#EXTINF:-1,Radio\nhttp://x.ru/1", False),
    (b"\xff\xfb\x90\x00", False)])
def test_list_of_parts_is_told_from_a_list_of_links(start, known):
    assert hls.is_list(start) is known
