"""Startup رو توی ترمینال تست کن، با پروفایل موقت."""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ascxconv.cli import parser
from ascxconv.startup import powershell, unix, windows
from ascxconv.startup.manager import artworks

SOURCE = Path(__file__).resolve().parents[1] / "examples" / "fire.png"
TITLE = "Startup test"
END = "TERMINAL-DONE"


def write_cache(cache):
    cache.mkdir()
    args = parser().parse_args(
        ["startup", "install", str(SOURCE), "--shell", "cmd", "--title", TITLE]
    )
    for name, data in artworks(args).items():
        (cache / name).write_bytes(data)


def environment(**changes):
    env = os.environ.copy()
    for name in (
        "ASCXCONV_SHOWN",
        "NO_COLOR",
        "COLORTERM",
        "WT_SESSION",
        "COLUMNS",
        "LINES",
    ):
        env.pop(name, None)
    env.update({"TERM": "xterm-256color", **changes})
    return env


def capture_windows(argv, folder, keys, env, size, *, raw_options=None):
    winpty = pytest.importorskip("winpty")
    if raw_options is None:
        process = winpty.PtyProcess.spawn(
            argv, cwd=str(folder), env=env, dimensions=size
        )
    else:
        # CMD بخش بعد از /k رو با قواعد خودش می‌خونه، نه با قواعد CRT.
        terminal = winpty.PTY(size[1], size[0])
        block = "\0".join(f"{key}={value}" for key, value in env.items()) + "\0"
        terminal.spawn(argv[0], cwd=str(folder), env=block, cmdline=" " + raw_options)
        process = winpty.PtyProcess(terminal)
    process.fileobj.settimeout(8)
    chunks = []
    try:
        chunks.append(process.read(65536))
        process.write(keys)
        while True:
            chunks.append(process.read(65536))
    except EOFError:
        pass
    finally:
        process.close(force=True)
    return "".join(chunks)


def capture_posix(argv, folder, keys, env, size):
    import fcntl
    import pty
    import select
    import struct
    import termios

    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", *size, 0, 0))
    with subprocess.Popen(
        argv,
        cwd=folder,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        start_new_session=True,
        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),  # noqa: PLW1509
    ) as child:
        os.close(slave)
        deadline = time.monotonic() + 8
        chunks = []
        try:
            os.write(master, keys.encode())
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
            child.wait(timeout=2)
        finally:
            os.close(master)
            if child.poll() is None:
                child.kill()
    return b"".join(chunks).decode("utf-8", "replace")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console")
@pytest.mark.parametrize(
    "terminal,color,size",
    [
        ("cmd.exe", True, (24, 80)),
        ("cmd.exe", False, (18, 54)),
        ("cmd.exe", True, (12, 32)),
        ("powershell.exe", True, (24, 80)),
        ("pwsh.exe", True, (24, 80)),
    ],
)
def test_windows_conpty(tmp_path, terminal, color, size):
    executable = shutil.which(terminal)
    if not executable:
        pytest.skip(f"{terminal} unavailable")
    cache = tmp_path / "cache with spaces"
    write_cache(cache)
    (cache / "console.exe").write_bytes(windows.viewer_bytes())
    raw_options = None
    if terminal == "cmd.exe":
        import json

        script = cache / "startup.cmd"
        script.write_bytes(windows.script_bytes())
        command = json.loads(windows.fragment_bytes(script))["profiles"][0][
            "commandline"
        ]
        raw_options = command.partition(" ")[2]
        keys = "startup.cmd\recho TERMINAL-DONE\rexit\r"
        argv = [executable]
    else:
        (cache / "hook.ps1").write_text(powershell.hook(cache), encoding="ascii")
        # PSReadLine رو بردار تا موقع تایپ، خط رو دوباره نکشه.
        keys = (
            "Remove-Module PSReadLine -ErrorAction Ignore; "
            "& ([ScriptBlock]::Create([IO.File]::ReadAllText((Join-Path $PWD 'hook.ps1')))); "
            "Write-Host TERMINAL-DONE; exit\r"
        )
        argv = [executable, "-NoProfile", "-NoLogo"]
    env = environment(WT_SESSION="test", **({} if color else {"NO_COLOR": "1"}))
    result = capture_windows(argv, cache, keys, env, size, raw_options=raw_options)
    assert END in result, repr(result[-1000:])
    if size[1] < 37:
        assert TITLE not in result, repr(result[-1000:])
    else:
        assert result.count(TITLE) == 1, repr(result[-1200:])
        assert ("▎" in result) == color
        assert "\ufffd" not in result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console")
@pytest.mark.parametrize("shell", ["powershell", "pwsh"])
def test_powershell_terminal_profile_launch(tmp_path, shell):
    executable = shutil.which(shell + ".exe")
    if not executable:
        pytest.skip(f"{shell} unavailable")
    cache = tmp_path / "cache with spaces"
    write_cache(cache)
    (cache / "console.exe").write_bytes(windows.viewer_bytes())
    argv = [executable, *powershell.terminal_command(shell, cache).split()[1:]]
    result = capture_windows(
        argv,
        cache,
        "Write-Host TERMINAL-DONE; exit\r",
        environment(WT_SESSION="test"),
        (24, 80),
    )
    assert TITLE in result and "▎" in result and END in result, repr(result[-1200:])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pseudoterminal")
@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
@pytest.mark.parametrize("no_color", [False, True])
def test_posix_cached_startup(tmp_path, shell, no_color):
    executable = shutil.which(shell)
    if not executable:
        pytest.skip(f"{shell} unavailable")
    cache = tmp_path / "cache with spaces"
    write_cache(cache)
    (tmp_path / "startup").write_text(unix.hook(shell, cache), encoding="utf-8")
    keys = "source ./startup\nsource ./startup\nprintf 'TERMINAL-DONE\\n'\nexit\n"
    utf8 = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    env = environment(LC_ALL=utf8, **({"NO_COLOR": "1"} if no_color else {}))
    env.update(XDG_CONFIG_HOME=str(tmp_path), XDG_DATA_HOME=str(tmp_path))
    argv = [executable, "-i"]
    if shell == "bash":
        argv = [executable, "--noprofile", "--rcfile", str(tmp_path / "startup"), "-i"]
    elif shell == "zsh":
        env["ZDOTDIR"] = str(tmp_path)
        shutil.copyfile(tmp_path / "startup", tmp_path / ".zshrc")
    else:
        (tmp_path / "fish").mkdir()
        shutil.copyfile(tmp_path / "startup", tmp_path / "fish" / "config.fish")
    result = capture_posix(argv, tmp_path, keys, env, (24, 80))
    assert END in result and result.count(TITLE) == 1, repr(result[-1200:])
    assert ("▎" in result) != no_color
    quiet = subprocess.run(
        [executable, "-c", "source ./startup"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        check=True,
    )
    assert not quiet.stdout


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX pseudoterminal")
@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
@pytest.mark.parametrize(
    "payload",
    [
        b"\x1b]52;c;QUJD\x07CORRUPT-SENTINEL\n",
        b"\x1b[2JCORRUPT-SENTINEL\n",
        b"\x1b[38;5;300mCORRUPT-SENTINEL\n",
        b"CORRUPT-SENTINEL\x00X\n",
        b"CORRUPT-SENTINEL\xff\xfe\n",
        "CORRUPT-SENTINEL\u202e\n".encode(),
        b"CORRUPT-SENTINEL\n" + b"A" * 262_144,
    ],
)
def test_posix_corrupted_cache_falls_back_and_blocks_controls(tmp_path, shell, payload):
    executable = shutil.which(shell)
    if not executable:
        pytest.skip(f"{shell} unavailable")
    cache = tmp_path / "cache with spaces"
    cache.mkdir()
    (cache / "large.ansi").write_bytes(payload)
    (cache / "large.ansi256").write_bytes(payload)
    (cache / "large.txt").write_bytes(b"SAFE-POSIX-FALLBACK\n")
    (tmp_path / "startup").write_text(unix.hook(shell, cache), encoding="utf-8")
    keys = "source ./startup\nprintf 'TERMINAL-DONE\\n'\nexit\n"
    utf8 = "en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8"
    env = environment(LC_ALL=utf8, COLORTERM="truecolor")
    env.update(XDG_CONFIG_HOME=str(tmp_path), XDG_DATA_HOME=str(tmp_path))
    argv = [executable, "-i"]
    if shell == "bash":
        argv = [executable, "--noprofile", "--rcfile", str(tmp_path / "startup"), "-i"]
    elif shell == "zsh":
        env["ZDOTDIR"] = str(tmp_path)
        shutil.copyfile(tmp_path / "startup", tmp_path / ".zshrc")
    else:
        (tmp_path / "fish").mkdir()
        shutil.copyfile(tmp_path / "startup", tmp_path / "fish" / "config.fish")
    result = capture_posix(argv, tmp_path, keys, env, (24, 80))
    assert END in result
    assert "CORRUPT-SENTINEL" not in result
    assert "SAFE-POSIX-FALLBACK" in result
