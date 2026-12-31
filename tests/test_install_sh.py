"""install.sh: глушение Алисы и старт хоста по ssh не должны умирать вместе с ssh-сессией
(SIGHUP, krikz/rob_box_project#4551): небезопасный фоновый запуск запрещён, глушение — с
проверкой ps и повтором, старт хоста — отсоединённым (setsid/nohup) с перенаправлением в /dev/null."""
import hashlib
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import station_update

ROOT = Path(__file__).resolve().parents[1]
INSTALL = (ROOT / "install.sh").read_text(encoding="utf-8")
YANDEXOFF = (ROOT / "scripts" / "S99zzyandexoff").read_text(encoding="utf-8")


def _line_with(text: str, haystack: str = INSTALL) -> str:
    hits = [ln for ln in haystack.splitlines() if text in ln]
    assert hits, f"не нашёл «{text}»"
    return hits[0]


def test_no_background_yandexoff_start_over_ssh():
    # именно этот запуск умирал с сессией ssh и оставлял Алису с занятым микрофоном (#4551)
    assert "S99zzyandexoff start" not in INSTALL
    now = _line_with("S99zzyandexoff now")
    assert "SSHN" in now  # одиночный вызов — только ssh -n (stdin — остаток скрипта)


def test_suppression_checks_ps_and_retries():
    now = _line_with("S99zzyandexoff now")
    assert "||" in now  # не заглушилась — второй заход
    body = YANDEXOFF.split("now)", 1)[1]
    assert "ps" in body and "quasar_launcher2" in body and "maind" in body  # критерий «ушла» по ps
    assert "-eq 0" in body  # Алиса жива — неудача по коду возврата


def test_host_start_detached_from_ssh_session():
    # тот же класс бага: фоновый цикл хоста — потомок ssh-сессии и умирает с ней по SIGHUP
    line = _line_with("S99zzzrbxhost restart")
    assert "setsid" in line or "nohup" in line, "старт хоста не отсоединён от ssh-сессии"
    assert "</dev/null" in line and ">/dev/null" in line and "2>&1" in line


@pytest.mark.skipif(shutil.which("sh") is None, reason="нужен sh (на Windows без Git Bash в PATH его нет)")
def test_shell_syntax():
    tools = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tools").glob("*/*.sh"))
    assert "tools/tailscale/install.sh" in tools
    for f in ("install.sh", "scripts/S99zzyandexoff", "scripts/S99zzzrbxhost", "tools/tailscale/S99ztailscale",
              *tools):
        first = (ROOT / f).read_text(encoding="utf-8").splitlines()[0]
        shell = "bash" if "bash" in first else "sh"
        assert subprocess.run([shell, "-n", str(ROOT / f)]).returncode == 0, f


RBXHOST = (ROOT / "scripts" / "S99zzzrbxhost").read_text(encoding="utf-8")


def test_restart_pause_counts_crashes_in_a_row_not_all_starts():
    """Пауза перед рестартом растёт на падениях подряд; хост, проживший ``STABLE_S``, счёт обнуляет. Раньше
    считались все старты с загрузки: тридцатое падение за месяц работы ждало 5 минут."""
    assert 's=$((f * 10))' in RBXHOST and 's=$((n * 10))' not in RBXHOST
    assert '-ge "$STABLE_S" ] && f=0' in RBXHOST and "t0=$(date +%s)" in RBXHOST
    assert RBXHOST.index("t0=$(date +%s)") < RBXHOST.index("-u station_host.py") < RBXHOST.index("&& f=0")
    assert 'rbxhost: старт #$n' in RBXHOST  # номер старта в логе остаётся сквозным


def test_yandexoff_log_does_not_count_its_own_grep():
    """Без ``grep -v grep`` в счёт попадал сам grep: «1 left» в логе при каждой загрузке, хотя Алиса заглушена."""
    line = _line_with("yandex off:", YANDEXOFF)
    assert "grep -v grep | grep -cE" in line


def test_python_already_there_is_known_by_a_library_that_stays():
    """Узнавала по ``openai``, а ядро от неё отказалось: каждая установка поверх качала бы рунтайм заново."""
    library = re.search(r"\$RBX/site/(\w+)", INSTALL).group(1)
    assert library not in station_update.SPENT
    assert f"\n{library}==" in (ROOT / "tools" / "runtime.lock").read_text(encoding="utf-8")


# -- установка целиком на подставных curl и ssh: ассет сверяется с SHA256SUMS до того, как попадёт в колонку -------

#: Сквозной прогон install.sh: нужны sh, tar, awk, sed, mktemp, sha256sum — то есть Linux (CI, WSL).
needs_posix = pytest.mark.skipif(sys.platform == "win32" or shutil.which("sh") is None, reason="нужен POSIX sh")

ASSETS = {"station-runtime-armv7.tar.gz": b"runtime " * 4096, "station-core.tar.gz": b"core " * 2048}

#: Подставной curl: адрес → файл из каталога «релиза» по имени; ``-sIL`` — только код ответа.
FAKE_CURL = r"""#!/bin/sh
out=""; head=0; url=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) out="$2"; shift ;;
    -w) shift ;;
    -sIL) head=1 ;;
    -*) ;;
    *) url="$1" ;;
  esac
  shift
done
echo "$url" >> "$FAKE_WORLD/curl.log"
case "$url" in
  *codeload.github.com*) src="$FAKE_WORLD/code.tar.gz" ;;
  *api.github.com*) printf '[]'; exit 0 ;;
  *) src="$FAKE_WORLD/release/${url##*/}" ;;
esac
if [ "$head" = 1 ]; then if [ -f "$src" ]; then printf 200; else printf 404; fi; exit 0; fi
[ -f "$src" ] || exit 22
[ "${url##*/}" != "${FAKE_BROKEN:-}" ] || exit 56
if [ -n "$out" ] && [ "$out" != /dev/null ]; then cp "$src" "$out"; else cat "$src"; fi
"""

#: Подставной ssh: последний аргумент — команда на колонке; без ``-n`` всё, что пришло в stdin, пишется в файл.
FAKE_SSH = r"""#!/bin/sh
stdin=1
for a in "$@"; do [ "$a" != -n ] || stdin=0; cmd="$a"; done
n=$(($(cat "$FAKE_WORLD/ssh.count" 2>/dev/null || echo 0) + 1))
echo "$n" > "$FAKE_WORLD/ssh.count"
printf '%s\n' "$cmd" > "$FAKE_WORLD/ssh/$n.cmd"
[ "$stdin" = 0 ] || cat > "$FAKE_WORLD/ssh/$n.in"
case "$cmd" in
  *"uname -m"*) echo armv7l; echo "ubi0 87 7 80 8% /data" ;;
  *"NR==2"*) echo 80 ;;
  *"echo yes || echo no"*) echo no ;;
esac
exit 0
"""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _install(tmp_path, sums="right", piped=False, **env):
    """Запустить install.sh на колонку-подделку. ``sums``: ``right`` | ``wrong`` (у ядра чужая сумма) | ``none``.
    ``piped`` — как в инструкции, ``curl … | sh -s -- IP``: sh читает сам скрипт из stdin."""
    world = tmp_path / "world"
    (world / "release").mkdir(parents=True)
    (world / "ssh").mkdir()
    (world / "bin").mkdir()
    for name, data in ASSETS.items():
        (world / "release" / name).write_bytes(data)
    if sums != "none":
        lines = [f"{_sha(b'not the core') if sums == 'wrong' and 'core' in name else _sha(data)}  {name}"
                 for name, data in ASSETS.items()]
        (world / "release" / "SHA256SUMS").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    code = io.BytesIO()
    with tarfile.open(fileobj=code, mode="w:gz") as archive:
        for name in ("scripts/station_host.py", "scripts/motd.sh", "scripts/core_ref.txt", "scripts/S99zzyandexoff",
                     "scripts/S99zzzrbxhost", "assets/chimera.json", "prompts/persona.txt"):
            info = tarfile.TarInfo("rob_box_station-9.9.9/" + name)
            info.size = len(name)
            archive.addfile(info, io.BytesIO(name.encode()))
    (world / "code.tar.gz").write_bytes(code.getvalue())
    for name, text in (("curl", FAKE_CURL), ("ssh", FAKE_SSH)):
        tool = world / "bin" / name
        tool.write_bytes(text.encode("utf-8"))  # строго LF: скрипт с CRLF sh не исполнит
        tool.chmod(0o755)
    environment = dict(os.environ, PATH=f"{world / 'bin'}{os.pathsep}{os.environ['PATH']}", FAKE_WORLD=str(world),
                       TAG="v9.9.9", **env)
    if piped:
        with open(ROOT / "install.sh", "rb") as script:
            done = subprocess.run(["sh", "-s", "--", "10.0.0.1"], stdin=script, env=environment, capture_output=True,
                                  timeout=120)
        done.stdout, done.stderr = done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")
    else:
        done = subprocess.run(["sh", str(ROOT / "install.sh"), "10.0.0.1"], env=environment, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=120)
    sent = [path.read_bytes() for path in sorted((world / "ssh").glob("*.in"))]
    return done, sent


@needs_posix
@pytest.mark.parametrize("piped", [False, True], ids=["sh install.sh", "curl | sh"])
def test_install_sends_assets_whose_sums_match(tmp_path, piped):
    """И файлом, и как в инструкции — из stdin: ни скачивание, ни сверка не должны съесть остаток скрипта."""
    done, sent = _install(tmp_path, piped=piped)

    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("сумма сошлась") == len(ASSETS)
    for name, data in ASSETS.items():
        assert sent.count(data) == 1, name  # ассет дошёл до колонки целиком и один раз
    assert "готово" in done.stdout  # скрипт дошёл до последней строки


@needs_posix
def test_install_stops_before_the_device_when_a_sum_is_wrong(tmp_path):
    """Сумма ядра не сошлась — в колонку не ушло ничего: ни ядро, ни рунтайм, который был скачан до него."""
    done, sent = _install(tmp_path, sums="wrong")

    assert done.returncode == 1
    assert "сумма station-core.tar.gz не сошлась — колонку не трогал" in done.stdout
    assert _sha(ASSETS["station-core.tar.gz"]) in done.stdout and _sha(b"not the core") in done.stdout
    assert sent == []  # до колонки дошли только вопросы (ssh -n), ни одной записи


@needs_posix
def test_install_stops_before_the_device_when_a_download_breaks(tmp_path):
    done, sent = _install(tmp_path, FAKE_BROKEN="station-core.tar.gz")

    assert done.returncode == 1 and "не скачался station-core.tar.gz" in done.stdout
    assert sent == []


@needs_posix
def test_install_goes_on_with_a_warning_when_the_release_has_no_sums(tmp_path):
    """Релиз без SHA256SUMS (старый тег, свой адрес ассета) — предупреждение, установка идёт, как раньше."""
    done, sent = _install(tmp_path, sums="none")

    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.count("в релизе нет суммы (SHA256SUMS) — ставлю без сверки") == len(ASSETS)
    assert all(sent.count(data) == 1 for data in ASSETS.values())


@needs_posix
def test_install_can_skip_the_check_and_dry_run_touches_nothing(tmp_path):
    done, sent = _install(tmp_path / "skip", sums="wrong", NO_VERIFY="1")
    assert done.returncode == 0 and done.stdout.count("сумма не сверялась (NO_VERIFY=1)") == len(ASSETS)
    assert all(sent.count(data) == 1 for data in ASSETS.values())

    dry, sent = _install(tmp_path / "dry", DRY_RUN="1")
    assert dry.returncode == 0 and sent == []
    assert dry.stdout.count("[dry] curl -fsSL") == len(ASSETS) and "сверка с SHA256SUMS" in dry.stdout
