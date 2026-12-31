"""Сторож цикла событий: встал цикл — колонка запускается заново, а в журнале видно, на чём он встал."""
import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_pulse  # noqa: E402


def _waits_for_a_lock_nobody_gives(left: threading.Event) -> None:
    left.wait(10)


def test_a_frozen_loop_is_left(tmp_path):
    """31.12: цикл ждал замка одиннадцать минут, и сторожа, что жили в нём же, стояли вместе с ним."""
    left, codes = threading.Event(), []

    async def run(journal) -> None:
        station_pulse.keep(asyncio.get_running_loop(), frozen=0.2, every=0.01, journal=journal,
                           leave=lambda code: (codes.append(code), left.set()))
        for _ in range(100):  # десяткам чужих потоков рядом — тоже место в журнале, но сперва тому, кто стоит
            threading.Thread(target=left.wait, args=(10,), daemon=True).start()
        await asyncio.sleep(0.1)
        assert not codes  # пока жив — не мешает
        _waits_for_a_lock_nobody_gives(left)

    with open(tmp_path / "station.log", "w+", encoding="utf-8") as journal:
        asyncio.run(run(journal))
        journal.seek(0)
        seen = journal.read()
    assert codes == [station_pulse.FROZEN_RC]
    assert "всё замерло" in seen and "_waits_for_a_lock_nobody_gives" in seen  # и видно, где стоял


def test_a_busy_loop_is_not_touched(tmp_path):
    """Задумался на полсекунды — это не встал. Закрыли цикл — сторож уходит сам."""
    codes: list = []

    async def run(journal) -> threading.Thread:
        keeper = station_pulse.keep(asyncio.get_running_loop(), frozen=1.0, every=0.01, journal=journal,
                                    leave=codes.append)
        for _ in range(3):
            time.sleep(0.1)
            await asyncio.sleep(0.02)
        return keeper

    with open(tmp_path / "station.log", "w", encoding="utf-8") as journal:
        keeper = asyncio.run(run(journal))
        keeper.join(5)
    assert codes == [] and not keeper.is_alive()
