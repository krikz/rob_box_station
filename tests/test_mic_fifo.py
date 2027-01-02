"""Инъекция фразы в хост колонки через fifo (#5027).

Живой микрофон держит ``arecord`` хоста эксклюзивно, и штатно отпустить его было нечем: ``muted`` только
выбрасывает кадры. ``RBX_MIC_FIFO`` — явный вход: хост отпускает свой ``arecord`` и кормит строку из fifo
в ту же ветку, что ``heard.text`` после STT. По умолчанию переменная пуста — живой хост не меняется.
"""

import asyncio
import os
import sys
import time
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import station_host as sh  # noqa: E402

#: Fifo — POSIX: на Windows (ПК разработчика) ``os.mkfifo`` нет, эти тесты идут в CI на Linux.
needs_fifo = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="fifo — POSIX, на Windows его нет")


class _Arecord:
    """Мок своего ``arecord``: настоящего не запускаем."""

    def __init__(self) -> None:
        self.signals: list = []
        self.alive = True
        self.stdout = self
        self.closed = False

    def poll(self):
        return None if self.alive else 0

    def terminate(self) -> None:
        self.signals.append("TERM")
        self.alive = False

    def kill(self) -> None:
        self.signals.append("KILL")
        self.alive = False

    def wait(self, timeout=None) -> int:
        return 0

    def read(self, n: int) -> bytes:
        # В темпе, а не мгновенно: поток качалки ``Mic._pump`` — демон и живёт до конца сессии pytest. Чтение без
        # паузы превращало его в занятой цикл: два-три таких потока, и остальные тесты того же процесса вставали
        # (07.12: полный ``pytest tests`` на ПК не закончился за 3,5 мин, 135 с процессора).
        # Остановленный процесс — как настоящий ``arecord``: закрытый stdout бросает ``ValueError`` (issue #41),
        # умерший процесс отдаёт конец трубы.
        if self.closed:
            raise ValueError("read of closed file")
        if not self.alive:
            return b""
        time.sleep(0.005)
        return b"\x00" * n

    def close(self) -> None:
        self.closed = True

    def __enter__(self) -> "_Arecord":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def _mic(monkeypatch) -> "tuple[sh.Mic, list]":
    """``Mic`` с подменённым ``Popen``: поток качалки читает нули, настоящего ``arecord`` нет."""
    spawned: list = []

    def popen(cmd, **kw):
        proc = _Arecord()
        proc.cmd = cmd
        spawned.append(proc)
        return proc

    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    mic = sh.Mic()
    return mic, spawned


def _wait(condition, timeout: float = 3.0) -> bool:
    """Дождаться условия от потока качалки; ``False`` — не случилось за ``timeout``."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_fifo_off_by_default(monkeypatch):
    """Без ``RBX_MIC_FIFO`` входа нет: путь пуст, fifo не создаётся, отпустить микрофон нельзя."""
    monkeypatch.delenv("RBX_MIC_FIFO", raising=False)

    assert sh.mic_fifo_path() is None
    assert sh.open_mic_fifo() is None


def test_fifo_rejects_path_outside_tmp(monkeypatch, tmp_path):
    """Путь не в ``/tmp`` — переменная задана, но игнорируется: fifo где попало не создаём."""
    monkeypatch.setenv("RBX_MIC_FIFO", str(tmp_path / "phrases"))

    assert sh.mic_fifo_path() is None


def test_released_refused_without_fifo(monkeypatch):
    """Без явного входа микрофон не отпускается: случайный флаг живой хост не трогает."""
    monkeypatch.delenv("RBX_MIC_FIFO", raising=False)
    mic, spawned = _mic(monkeypatch)

    with pytest.raises(RuntimeError):
        mic.released = True

    assert spawned[0].signals == [] and spawned[0].alive
    mic.close()


def test_release_sigterms_own_arecord_and_reopens(monkeypatch):
    """``released`` шлёт SIGTERM своему ``arecord`` и закрывает его stdout; снятие поднимает тот же ``Popen``."""
    monkeypatch.setenv("RBX_MIC_FIFO", "/tmp/rbx_mic_test_release")
    mic, spawned = _mic(monkeypatch)
    first = spawned[0]

    mic.released = True

    assert mic.released is True
    assert first.signals == ["TERM"] and not first.alive and first.closed
    assert mic.proc is None

    mic.released = False

    assert mic.released is False
    assert len(spawned) == 2 and spawned[1] is mic.proc and spawned[1].alive
    assert spawned[1].cmd[0] == "arecord" and MIC_DEVICE_OK(spawned[1].cmd)
    mic.close()


def MIC_DEVICE_OK(cmd: list) -> bool:
    return cmd[cmd.index("-D") + 1] == sh.MIC_DEVICE


def test_release_is_idempotent(monkeypatch):
    """Повторная установка того же флага второй ``arecord`` не трогает."""
    monkeypatch.setenv("RBX_MIC_FIFO", "/tmp/rbx_mic_test_idem")
    mic, spawned = _mic(monkeypatch)

    mic.released = True
    mic.released = True

    assert len(spawned) == 1 and spawned[0].signals == ["TERM"]
    mic.close()


# ---------------------------------------------------------------- качалка переживает конец arecord (issue #41)


def test_release_and_return_keeps_listening(monkeypatch):
    """issue #41: после «отпустить → вернуть» кадры снова идут. Раньше чтение, оборванное отпусканием, убивало
    поток качалки, новый ``arecord`` никто не читал — колонка была глуха до перезапуска."""
    monkeypatch.setenv("RBX_MIC_FIFO", "/tmp/rbx_mic_test_return")
    monkeypatch.setattr(sh, "MIC_RETRY_S", 0.01)
    mic, spawned = _mic(monkeypatch)
    try:
        assert _wait(lambda: mic.q.qsize() > 0), "кадры не идут с самого начала"

        mic.released = True
        time.sleep(0.1)  # качалка успела споткнуться об оборванное чтение
        queued = mic.q.qsize()
        time.sleep(0.1)
        assert mic.q.qsize() == queued, "отпущенный микрофон продолжает давать кадры"
        assert len(spawned) == 1, "отпущенный микрофон открыт заново — устройство не свободно"
        assert mic._thread.is_alive(), "поток качалки умер на отпускании"

        mic.released = False
        mic.flush()
        assert len(spawned) == 2
        assert _wait(lambda: mic.q.qsize() > 0), "после возврата микрофона кадры не идут"
    finally:
        mic.close()


def test_pump_reopens_arecord_that_died_by_itself(monkeypatch):
    """Свой ``arecord`` умер сам (драйвер, чужой ``killall``) — качалка открывает его заново и говорит об этом в
    логе. Раньше поток молча умирал: хост жил, init-цикл его не перезапускал, колонка не слышала ничего."""
    monkeypatch.setattr(sh, "MIC_RETRY_S", 0.01)
    logs: list = []
    monkeypatch.setattr(sh, "log", logs.append)
    mic, spawned = _mic(monkeypatch)
    try:
        assert _wait(lambda: mic.q.qsize() > 0)

        spawned[0].alive = False  # умер сам: хост его не останавливал

        assert _wait(lambda: len(spawned) == 2), "arecord не открыт заново"
        mic.flush()
        assert _wait(lambda: mic.q.qsize() > 0), "после нового arecord кадры не идут"
        assert spawned[0].closed, "труба умершего arecord осталась открытой"
        assert any("открываю arecord заново" in line for line in logs)
        assert _wait(lambda: any("снова читается" in line for line in logs))
    finally:
        mic.close()


def test_frame_remembers_when_it_was_recorded(monkeypatch):
    """Кадр отдаётся с временем записи: пока колонка думала, сказанное ждало в очереди, и «сейчас» — не то время."""
    mic, _spawned = _mic(monkeypatch)
    try:
        assert _wait(lambda: mic.q.qsize() > 0)
        time.sleep(0.2)
        before = time.time()

        frame = mic.frame()

        assert isinstance(frame, bytes) and len(frame) == sh.FRAME_IN
        assert before - 2 < mic.heard_at < before - 0.1
    finally:
        mic.close()


def test_pump_keeps_trying_while_device_is_busy(monkeypatch):
    """Устройство занято (``arecord`` выходит сразу) — попытки идут с растущей паузой, а не одна и глухота; лог —
    не строка на каждую попытку. Устройство освободилось — кадры пошли."""
    monkeypatch.setattr(sh, "MIC_RETRY_S", 0.001)
    logs: list = []
    monkeypatch.setattr(sh, "log", logs.append)
    spawned: list = []
    busy = {"left": 15}

    def popen(cmd, **kw):
        proc = _Arecord()
        if busy["left"] > 0:  # «Device or resource busy»: процесс есть, но тут же кончается
            busy["left"] -= 1
            proc.alive = False
        spawned.append(proc)
        return proc

    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    mic = sh.Mic()
    try:
        assert _wait(lambda: mic.q.qsize() > 0, timeout=5), "после освобождения устройства кадры не пошли"
        assert len(spawned) == 16
        tries = [line for line in logs if "открываю arecord заново" in line]
        assert 1 <= len(tries) <= 3, tries  # первая попытка и каждая десятая
    finally:
        mic.close()


def test_close_stops_pump_and_arecord_for_good(monkeypatch):
    """Хост уходит: качалка завершается и ``arecord`` больше не открывает — осиротевший процесс держал бы микрофон
    у следующего хоста."""
    monkeypatch.setattr(sh, "MIC_RETRY_S", 0.01)
    mic, spawned = _mic(monkeypatch)
    assert _wait(lambda: mic.q.qsize() > 0)

    mic.close()
    mic._thread.join(2)

    assert not mic._thread.is_alive()
    assert spawned[0].signals == ["KILL"] and mic.proc is None
    time.sleep(0.1)
    assert len(spawned) == 1, "после close arecord открыт заново"


def test_restart_self_with_released_mic_does_not_crash(monkeypatch, tmp_path):
    """Перезапуск хоста при отпущенном микрофоне: раньше ``mic.proc.kill()`` падал на ``None``, и ``execv`` не
    случался — новые ключи, промпт и версия не подхватывались."""
    monkeypatch.setenv("RBX_MIC_FIFO", "/tmp/rbx_mic_test_restart")
    monkeypatch.setenv(sh.AWAITED, "")
    monkeypatch.setattr(sh, "OFFLINE_DIR", tmp_path / "offline")
    monkeypatch.setattr(sh, "log", lambda msg: None)
    execs: list = []
    monkeypatch.setattr(sh.os, "execv", lambda exe, argv: execs.append(argv))
    mic, spawned = _mic(monkeypatch)
    mic.released = True

    sh.restart_self(mic, "проверка", announce=False)

    assert len(execs) == 1 and len(spawned) == 1 and os.environ[sh.AWAITED]
    mic._thread.join(2)
    assert not mic._thread.is_alive()


def _fifo_with(line: str) -> "tuple[int, Path]":
    """Fifo в /tmp с уже записанной строкой: чтение не блокируется."""
    path = Path(f"/tmp/rbx_mic_test_branch_{os.getpid()}")  # тесты идут и параллельно
    if path.exists():
        path.unlink()
    os.mkfifo(path, 0o600)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    wr = os.open(path, os.O_WRONLY)
    os.write(wr, line.encode())
    os.close(wr)
    return fd, path


@needs_fifo
def test_fifo_phrase_reaches_heard_text_branch():
    """Фраза из fifo доходит до ``stand.hear`` — та же ветка, что ``heard.text`` после STT."""
    fd, path = _fifo_with("Игорёк, как дела?\n")
    heard: list = []

    class _Stand:
        async def hear(self, text, began, ended):
            heard.append((text, ended - began))
            return types.SimpleNamespace(addressed=True, said=["хорошо"], reason="")

    buttons = types.SimpleNamespace(armed=lambda: False, address=lambda text, armed: text)
    live = types.SimpleNamespace(drain=_async_none(), trouble=_async_none(), dress=lambda text: text, gave_up=False)

    class _Bt:
        async def handle(self, rest):
            return ""

    try:
        got = asyncio.run(sh.fifo_phrase(fd, buttons, live, None, None, _Bt(), None, None, _Stand()))
    finally:
        os.close(fd)
        path.unlink()

    assert got is True
    assert heard == [("Игорёк, как дела?", 0.0)]  # пришла текстом: сколько звучала, неизвестно


@needs_fifo
def test_fifo_phrase_absent_does_not_touch_stand():
    """Без фразы (вход выключен или fifo пуст) ход не начинается: поведение прежнее."""
    called: list = []

    class _Stand:
        def hear(self, *a, **k):
            called.append(a)

    assert asyncio.run(sh.fifo_phrase(None, None, None, None, None, None, None, None, _Stand())) is False

    fd, path = _fifo_with("")
    try:
        got = asyncio.run(sh.fifo_phrase(fd, None, None, None, None, None, None, None, _Stand()))
    finally:
        os.close(fd)
        path.unlink()

    assert got is False and called == []


@needs_fifo
def test_fifo_phrase_goes_through_address_and_code_command(monkeypatch):
    """Фраза проходит ``buttons.address``, а код-команда съедает её раньше хода — как ``heard.text``."""
    fd, path = _fifo_with("игорек обновись\n")
    seen: list = []

    async def code_command(text, *a):
        seen.append(text)
        return True

    monkeypatch.setattr(sh, "code_command", code_command)
    buttons = types.SimpleNamespace(armed=lambda: True, address=lambda text, armed: text.upper() if armed else text)

    class _Stand:
        def hear(self, *a, **k):
            raise AssertionError("код-команда должна была съесть фразу до хода")

    try:
        live = types.SimpleNamespace(dress=lambda text: text)
        got = asyncio.run(sh.fifo_phrase(fd, buttons, live, None, None, None, None, None, _Stand()))
    finally:
        os.close(fd)
        path.unlink()

    assert got is True and seen == ["ИГОРЕК ОБНОВИСЬ"]


def _async_none():
    async def run(*a, **k):
        return None

    return run


@needs_fifo
def test_read_mic_fifo_skips_empty_and_drops_long():
    """Пустая строка — не фраза. Длиннее предела — отбрасывается целиком, следующая за ней не теряется."""
    path = Path("/tmp/rbx_mic_test_read")
    if path.exists():
        path.unlink()
    os.mkfifo(path, 0o600)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    wr = os.open(path, os.O_WRONLY)
    try:
        os.write(wr, b"\n")
        assert sh.read_mic_fifo(fd) == ""
        os.write(wr, b" \n")
        assert sh.read_mic_fifo(fd) == ""
        os.write(wr, ("я" * (sh.MIC_FIFO_MAX + 1) + "\nдальше\n").encode())
        assert sh.read_mic_fifo(fd) == ""
        assert sh.read_mic_fifo(fd) == "дальше"
    finally:
        os.close(fd)
        os.close(wr)
        path.unlink()


@needs_fifo
def test_read_mic_fifo_keeps_tail_between_calls():
    """Недописанная строка не теряется: хвост помнится до следующего захода, вторая фраза не съедается."""
    path = Path("/tmp/rbx_mic_test_tail")
    if path.exists():
        path.unlink()
    os.mkfifo(path, 0o600)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    wr = os.open(path, os.O_WRONLY)
    try:
        os.write(wr, "половина".encode())
        assert sh.read_mic_fifo(fd) == ""
        os.write(wr, " строки\nвторая\n".encode())
        assert sh.read_mic_fifo(fd) == "половина строки"
        assert sh.read_mic_fifo(fd) == "вторая"
    finally:
        os.close(fd)
        os.close(wr)
        path.unlink()


# ---------------------------------------------------------------- слишком длинная строка частями (ревью 07.12)


def _pipe() -> "tuple[int, int]":
    """Труба с неблокирующим чтением — как fifo хоста, но есть и на Windows (Питон 3.12)."""
    r, w = os.pipe()
    try:
        os.set_blocking(r, False)
    except (OSError, AttributeError):
        os.close(r)
        os.close(w)
        pytest.skip("неблокирующая труба здесь недоступна")
    return r, w


def test_long_line_written_in_parts_is_dropped_whole():
    """Строка длиннее предела, дописанная второй записью, отбрасывается целиком. Раньше её остаток уходил как фраза."""
    r, w = _pipe()
    try:
        os.write(w, ("я" * sh.MIC_FIFO_MAX).encode())  # вдвое длиннее предела в байтах, перевода строки ещё нет
        assert sh.read_mic_fifo(r) == ""
        os.write(w, "остаток той же строки\nнастоящая фраза\n".encode())
        assert sh.read_mic_fifo(r) == ""  # остаток мусора — не фраза
        assert sh.read_mic_fifo(r) == "настоящая фраза"
        assert sh.read_mic_fifo(r) == ""  # больше ничего
    finally:
        os.close(r)
        os.close(w)


def test_line_at_the_limit_is_a_phrase_and_one_byte_over_is_not():
    r, w = _pipe()
    try:
        os.write(w, b"a" * sh.MIC_FIFO_MAX + b"\n" + b"b" * (sh.MIC_FIFO_MAX + 1) + b"\nok\n")
        assert sh.read_mic_fifo(r) == "a" * sh.MIC_FIFO_MAX
        assert sh.read_mic_fifo(r) == ""
        assert sh.read_mic_fifo(r) == "ok"
    finally:
        os.close(r)
        os.close(w)


def test_writer_closing_mid_garbage_does_not_poison_the_next_phrase():
    """Писатель закрыл трубу посреди слишком длинной строки — режим «выбросить остаток» снимается."""
    r, w = _pipe()
    try:
        os.write(w, b"x" * (sh.MIC_FIFO_MAX + 50))
        assert sh.read_mic_fifo(r) == "" and r in sh._FIFO_SKIP
        os.close(w)
        w = -1
        assert sh.read_mic_fifo(r) == "" and r not in sh._FIFO_SKIP
    finally:
        os.close(r)
        if w >= 0:
            os.close(w)


# ---------------------------------------------------------------- «послушай, что шумит»: мимо обработки


def test_raw_sound_goes_around_the_processing(monkeypatch):
    """Обработка вычитает ровный гул, а «что шумит» спрашивают о нём: звук берётся прямо с микрофона, потом всё как было."""
    mic, spawned = _mic(monkeypatch)
    try:
        mic.fronts = [types.SimpleNamespace(program="/нет/такой", channels=3)]
        before = sh.steady()
        began, sound = mic.raw(0.5)

        assert len(sound) == int(0.5 * sh.RATE) * 2 and before - 0.5 <= began <= sh.steady()
        assert spawned[0].signals == ["TERM"] and spawned[1].signals == ["KILL"] and spawned[1].closed
        assert MIC_DEVICE_OK(spawned[1].cmd) and spawned[1].cmd[spawned[1].cmd.index("-c") + 1] == "1"
        assert "multi_capture" in spawned[2].cmd and spawned[3].cmd == ["/нет/такой"] and mic.proc is spawned[3]
        assert not mic.released
    finally:
        mic.close()


def test_raw_sound_waits_until_the_microphone_is_free(monkeypatch):
    """Прежняя цепочка отпускает микрофон не сразу: первые попытки — «занято»."""
    mic, spawned = _mic(monkeypatch)
    plain, busy = sh.subprocess.Popen, [True, True]

    def popen(cmd, **kw):
        proc = plain(cmd, **kw)
        if busy:
            proc.alive = not busy.pop()
        return proc

    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    try:
        assert len(mic.raw(0.1)[1]) == int(0.1 * sh.RATE) * 2 and not busy
        assert len(spawned) == 5 and mic.proc is spawned[-1] and mic.proc.alive
    finally:
        mic.close()


def test_raw_sound_stops_when_told_and_is_not_taken_from_a_muted_microphone(monkeypatch):
    mic, spawned = _mic(monkeypatch)
    try:
        assert mic.raw(30.0, lambda: True) == (0.0, b"") and mic.proc.alive
        mic.hushed = True
        opened = len(spawned)
        assert mic.raw(30.0) == (0.0, b"") and len(spawned) == opened
    finally:
        mic.close()


def test_speaker_hears_again_even_when_the_raw_sound_could_not_be_taken(monkeypatch):
    mic, spawned = _mic(monkeypatch)
    plain, gone = sh.subprocess.Popen, [OSError("нет arecord")]

    def popen(cmd, **kw):
        if gone:
            raise gone.pop()
        return plain(cmd, **kw)

    monkeypatch.setattr(sh.subprocess, "Popen", popen)
    try:
        assert mic.raw(1.0) == (0.0, b"")
        mic.flush()
        assert mic.proc.alive and _wait(lambda: mic.q.qsize() > 0)
    finally:
        mic.close()
