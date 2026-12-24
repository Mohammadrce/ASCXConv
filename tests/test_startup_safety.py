import codecs
import locale
import os
import shutil
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from ascxconv.cli import main
from ascxconv.config import atomic_write, startup_lock, startup_locks
from ascxconv.startup import manager, powershell, unix, windows
from ascxconv.startup.manager import (
    END,
    FORMATS,
    MAX_CACHE_BYTES,
    START,
    VARIANTS,
    cached_count,
    fragment_contents,
    profile_change,
    update_cache,
    update_profile,
    validate_cache_bytes,
)
from tests.test_terminal_sessions import capture_windows, environment


def fake_registry(entries=None):
    entries = {} if entries is None else entries

    def query(key, name):
        if name not in entries:
            raise FileNotFoundError(name)
        return entries[name]

    def store(key, name, reserved, kind, value):
        entries[name] = (value, kind)

    def delete(key, name):
        if name not in entries:
            raise FileNotFoundError(name)
        entries.pop(name)

    return entries, SimpleNamespace(
        HKEY_CURRENT_USER=1,
        KEY_QUERY_VALUE=1,
        KEY_SET_VALUE=2,
        REG_SZ=1,
        REG_EXPAND_SZ=2,
        OpenKey=lambda *args: nullcontext(),
        CreateKeyEx=lambda *args: nullcontext(),
        QueryValueEx=query,
        SetValueEx=store,
        DeleteValue=delete,
    )


def _setup_pwsh_combined(tmp_path, monkeypatch):
    profile = tmp_path / "profile.ps1"
    profile.write_bytes(b"# existing user line\r\n")
    config = tmp_path / "app"
    localapp = tmp_path / "local"
    cache = config / "startup" / "pwsh"
    monkeypatch.setenv("LOCALAPPDATA", str(localapp))
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(powershell, "details", lambda _: (profile, "RemoteSigned"))
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "pwsh", "--apply"])
        == 0
    )
    fragment = windows.fragment_path("pwsh")
    fragment.parent.mkdir(parents=True, exist_ok=True)
    fragment_bytes = fragment_contents("pwsh", cache)
    fragment.write_bytes(fragment_bytes)
    return profile, fragment, fragment_bytes, cache


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell fragment + profile")
def test_pwsh_uninstall_rolls_back_fragment_on_profile_failure(tmp_path, monkeypatch):
    profile, fragment, fragment_bytes, cache = _setup_pwsh_combined(
        tmp_path, monkeypatch
    )
    profile_before = profile.read_bytes()
    cache_before = {p.name: p.read_bytes() for p in cache.iterdir() if p.is_file()}
    real_update = manager.update_profile

    def failing_update(change, apply, *, report=True):
        if apply:
            raise OSError("injected profile write failure")
        return real_update(change, apply, report=report)

    monkeypatch.setattr(manager, "update_profile", failing_update)
    assert main(["startup", "uninstall", "--shell", "pwsh", "--apply"]) == 1
    assert fragment.is_file()
    assert fragment.read_bytes() == fragment_bytes
    assert profile.read_bytes() == profile_before
    assert {
        p.name: p.read_bytes() for p in cache.iterdir() if p.is_file()
    } == cache_before


@pytest.mark.skipif(os.name != "nt", reason="Windows CMD uninstall rollback")
def test_uninstall_rolls_back_on_cache_unlink_failure(tmp_path, monkeypatch):
    entries, registry = fake_registry()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    config = tmp_path / "app"
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    assert (
        main(
            [
                "startup",
                "install",
                "--text",
                "ASCX",
                "--shell",
                "cmd",
                "--autorun",
                "--apply",
            ]
        )
        == 0
    )
    cache = config / "startup" / "cmd"
    autorun_before = dict(entries)
    cache_before = {p.name: p.read_bytes() for p in cache.iterdir() if p.is_file()}
    real_unlink = Path.unlink

    def failing_unlink(self, missing_ok=False):
        if self.name == "console.exe":
            raise PermissionError("console.exe is in use")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", failing_unlink)
    assert main(["startup", "uninstall", "--shell", "cmd", "--autorun", "--apply"]) == 1
    assert entries == autorun_before
    assert {
        p.name: p.read_bytes() for p in cache.iterdir() if p.is_file()
    } == cache_before


@pytest.mark.parametrize(
    "exc_factory,expected_rc",
    [
        (lambda: PermissionError("denied"), 1),
        (lambda: OSError("disk full"), 1),
        (KeyboardInterrupt, 130),
    ],
)
def test_bash_install_rolls_back_cache_on_failure(
    tmp_path, monkeypatch, exc_factory, expected_rc
):
    config = tmp_path / "app"
    profile = tmp_path / ".bashrc"
    profile.write_bytes(b"export KEEP=1\n")
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(unix, "profile", lambda shell: profile)
    real_update = manager.update_profile

    def failing_update(change, apply, *, report=True):
        if apply:
            raise exc_factory()
        return real_update(change, apply, report=report)

    monkeypatch.setattr(manager, "update_profile", failing_update)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == expected_rc
    )
    assert profile.read_bytes() == b"export KEEP=1\n"
    assert not (config / "startup" / "bash").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows CMD install rollback")
@pytest.mark.parametrize("mode", ["fragment", "autorun"])
def test_cmd_install_rolls_back_cache_on_integration_failure(
    tmp_path, monkeypatch, mode
):
    entries, registry = fake_registry()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    config = tmp_path / "app"
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    if mode == "autorun":
        monkeypatch.setattr(
            windows,
            "apply_autorun",
            lambda plan: (_ for _ in ()).throw(PermissionError("registry denied")),
        )
        cmd = [
            "startup",
            "install",
            "--text",
            "ASCX",
            "--shell",
            "cmd",
            "--autorun",
            "--apply",
        ]
    else:
        real_frag = manager.fragment_change

        def failing_frag(path, data, install, apply):
            if apply:
                raise OSError("fragment write failed")
            return real_frag(path, data, install, apply)

        monkeypatch.setattr(manager, "fragment_change", failing_frag)
        cmd = ["startup", "install", "--text", "ASCX", "--shell", "cmd", "--apply"]
    assert main(cmd) == 1
    assert not entries
    assert not windows.fragment_path("cmd").exists()
    assert not (config / "startup" / "cmd").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows CMD shared cache")
def test_cmd_autorun_and_fragment_share_cache(tmp_path, monkeypatch):
    entries, registry = fake_registry()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    config = tmp_path / "app"
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    cache = config / "startup" / "cmd"
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "cmd", "--apply"]) == 0
    )
    assert (
        main(
            [
                "startup",
                "install",
                "--text",
                "ASCX",
                "--shell",
                "cmd",
                "--autorun",
                "--apply",
            ]
        )
        == 0
    )
    fragment = windows.fragment_path("cmd")
    assert fragment.is_file()
    assert "AutoRun" in entries

    assert main(["startup", "uninstall", "--shell", "cmd", "--autorun", "--apply"]) == 0
    assert "AutoRun" not in entries
    assert fragment.is_file()
    assert cached_count(cache) == len(VARIANTS) * len(FORMATS)
    assert (cache / "console.exe").is_file()
    assert (cache / "startup.cmd").is_file()

    assert main(["startup", "uninstall", "--shell", "cmd", "--apply"]) == 0
    assert not fragment.is_file()
    assert cached_count(cache) == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell shared cache")
def test_pwsh_terminal_profile_uninstall_preserves_profile_and_cache(
    tmp_path, monkeypatch
):
    profile, fragment, _, cache = _setup_pwsh_combined(tmp_path, monkeypatch)
    profile_before = profile.read_bytes()
    assert (
        main(
            [
                "startup",
                "uninstall",
                "--shell",
                "pwsh",
                "--terminal-profile",
                "--apply",
            ]
        )
        == 0
    )
    assert not fragment.exists()
    assert profile.read_bytes() == profile_before
    assert cached_count(cache) == len(VARIANTS) * len(FORMATS)
    assert (cache / "console.exe").is_file()


def test_update_cache_rollback_preserves_external_edit(tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    target = cache / "small.ansi"
    target.write_bytes(b"original")
    with (
        pytest.raises(OSError, match="(?i)modified externally|conflict|restore"),
        update_cache(cache, {"small.ansi": b"staged"}),
    ):
        target.write_bytes(b"external-user-edit")
        raise OSError("downstream failure")
    assert target.read_bytes() == b"external-user-edit"


def test_profile_rollback_conflict_preserves_external_edit_and_backup(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "app"
    profile = tmp_path / ".bashrc"
    profile.write_bytes(b"export A=1\n")
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(unix, "profile", lambda shell: profile)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == 0
    )
    real_unlink = Path.unlink

    def conflict_then_fail(self, missing_ok=False):
        if self.name == "small.txt":
            profile.write_bytes(b"export A=1\nexport USER_NEW=2\n")
            raise PermissionError("cache file busy")
        return real_unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", conflict_then_fail)
    assert main(["startup", "uninstall", "--shell", "bash", "--apply"]) == 1
    stderr = capsys.readouterr().err
    assert "Rollback conflicts" in stderr
    assert "backup retained" in stderr
    assert profile.read_bytes() == b"export A=1\nexport USER_NEW=2\n"
    assert list(tmp_path.glob(".bashrc.ascxconv-*.bak"))


def test_autorun_rollback_conflict_preserves_external_edit(tmp_path, monkeypatch):
    entries, registry = fake_registry()
    monkeypatch.setitem(sys.modules, "winreg", registry)
    script = tmp_path / "startup.cmd"
    plan = windows.plan_autorun(script, install=True)
    assert windows.apply_autorun(plan)
    entries["AutoRun"] = ("echo foreign-change", registry.REG_SZ)
    with pytest.raises(windows.AutoRunConflictError, match="modified externally"):
        windows.restore_autorun(plan)
    assert entries["AutoRun"] == ("echo foreign-change", registry.REG_SZ)


def test_dry_run_has_no_side_effects(tmp_path, monkeypatch):
    config = tmp_path / "config"
    profile = tmp_path / "nested" / ".bashrc"
    image = tmp_path / "img.png"
    Image.new("RGBA", (20, 20), (10, 200, 30, 255)).save(image)
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(unix, "profile", lambda shell: profile)
    assert main(["startup", "install", str(image), "--shell", "bash"]) == 0
    assert not config.exists()
    assert not profile.parent.exists()
    assert not list(tmp_path.glob("*.bak"))


def test_preflight_runs_before_rendering(tmp_path, monkeypatch):
    config = tmp_path / "config"
    profile = tmp_path / ".bashrc"
    profile.write_text("# >>> ASCXConv managed startup >>>\n", encoding="utf-8")
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(unix, "profile", lambda shell: profile)
    called = False

    def should_not_render(_args):
        nonlocal called
        called = True
        return {}

    monkeypatch.setattr(manager, "artworks", should_not_render)
    assert main(["startup", "install", "--text", "ASCX", "--shell", "bash"]) == 1
    assert not called


def test_created_profile_removed_on_uninstall_but_existing_empty_preserved(
    tmp_path, monkeypatch
):
    config = tmp_path / "config"
    monkeypatch.setattr(manager, "config_dir", lambda: config)

    created = tmp_path / "absent" / ".bashrc"
    monkeypatch.setattr(unix, "profile", lambda shell: created)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == 0
    )
    assert created.is_file()
    assert main(["startup", "uninstall", "--shell", "bash", "--apply"]) == 0
    assert not created.exists()

    existing_empty = tmp_path / "empty.bashrc"
    existing_empty.write_bytes(b"")
    monkeypatch.setattr(unix, "profile", lambda shell: existing_empty)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == 0
    )
    assert main(["startup", "uninstall", "--shell", "bash", "--apply"]) == 0
    assert existing_empty.is_file()
    assert existing_empty.read_bytes() == b""

    user_added = tmp_path / "added.bashrc"
    monkeypatch.setattr(unix, "profile", lambda shell: user_added)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == 0
    )
    with user_added.open("ab") as fh:
        fh.write(b"export MY_VAR=42\n")
    assert main(["startup", "uninstall", "--shell", "bash", "--apply"]) == 0
    assert user_added.read_bytes() == b"export MY_VAR=42\n"


def test_concurrent_lock_conflict_across_processes(tmp_path):
    lock_file = tmp_path / ".bash.lock"
    with startup_lock(lock_file):
        code = (
            "from pathlib import Path\n"
            "from ascxconv.config import startup_lock\n"
            f"lock = Path({str(lock_file)!r})\n"
            "with startup_lock(lock):\n"
            "    pass\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode != 0
        assert "Could not lock startup settings" in result.stderr


def test_aliased_profile_locks_serialize_different_shells(tmp_path):
    shared_profile = tmp_path / "shared_rc"
    shared_profile.write_bytes(b"")
    root = tmp_path / "startup"
    profile_lock = manager._profile_lock_path(root, shared_profile)
    with startup_locks([root / ".bash.lock", profile_lock]):
        code = (
            "from pathlib import Path\n"
            "from ascxconv.config import startup_locks\n"
            f"locks = [Path({str(root / '.zsh.lock')!r}), Path({str(profile_lock)!r})]\n"
            "with startup_locks(locks):\n"
            "    pass\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        assert result.returncode != 0
        assert "Could not lock startup settings" in result.stderr


def test_startup_status_reports_incomplete_and_corrupt_profiles(
    tmp_path, monkeypatch, capsys
):
    config = tmp_path / "app"
    profile = tmp_path / ".bashrc"
    profile.write_bytes(b"export OK=1\n")
    monkeypatch.setattr(manager, "config_dir", lambda: config)
    monkeypatch.setattr(
        unix,
        "profile",
        lambda shell: profile if shell == "bash" else tmp_path / f".{shell}rc",
    )
    monkeypatch.setattr(
        powershell,
        "details",
        lambda shell: (_ for _ in ()).throw(ValueError(f"{shell} is unavailable")),
    )
    if os.name == "nt":
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        monkeypatch.setattr(windows, "owns_autorun", lambda script: False)
    assert (
        main(["startup", "install", "--text", "ASCX", "--shell", "bash", "--apply"])
        == 0
    )
    capsys.readouterr()
    (config / "startup" / "bash" / "large.ansi").write_bytes(b"\x1b[2Jbad\n")
    assert main(["startup", "status"]) == 0
    out = capsys.readouterr().out
    assert "bash: 8/9 cached files / shell profile / incomplete installation" in out

    profile.write_text("# >>> ASCXConv managed startup >>>\n", encoding="utf-8")
    assert main(["startup", "status"]) == 0
    assert "profile check failed" in capsys.readouterr().out


@pytest.mark.parametrize(
    "original",
    [
        b"",
        codecs.BOM_UTF8,
        codecs.BOM_UTF16_LE,
        codecs.BOM_UTF16_BE,
        codecs.BOM_UTF32_LE,
        codecs.BOM_UTF32_BE,
        b"export A=1\nexport B=2\r\nexport C=3",
        b"export A=1\n\n\nexport B=2\n\n",
        codecs.BOM_UTF8 + "echo 'سلام دنیا \U0001d11e'\n".encode(),
        codecs.BOM_UTF16_LE + "Write-Host 'سلام \U0001d11e'\r\n".encode("utf-16-le"),
        codecs.BOM_UTF16_BE + "Write-Host 'سلام \U0001d11e'\r\n".encode("utf-16-be"),
        codecs.BOM_UTF32_LE + "echo 'سلام \U0001d11e'\n".encode("utf-32-le"),
        codecs.BOM_UTF32_BE + "echo 'سلام \U0001d11e'\r\n".encode("utf-32-be"),
        b"echo '# >>> ASCXConv managed startup >>>' # unrelated text\n",
        b"raw invalid utf8 byte \x80\xff preserved\n",
    ],
)
def test_profile_encoding_exact_byte_roundtrip(tmp_path, original):
    path = tmp_path / "profile space \U0001d11e.sh"
    path.write_bytes(original)
    first = profile_change(path, "# hook line 1\n# hook line 2")
    update_profile(first, True, report=False)
    reinstall = profile_change(path, "# hook line 1\n# hook line 2")
    assert reinstall.original == reinstall.updated
    update_profile(profile_change(path, None), True, report=False)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "encoding,sample",
    [
        ("cp1252", "Write-Host 'café résumé'\r\n"),
        ("cp1256", "Write-Host 'مرحبا سلام'\r\n"),
    ],
)
def test_windows_ps_legacy_codepage_roundtrip(tmp_path, monkeypatch, encoding, sample):
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)
    path = tmp_path / "Microsoft.PowerShell_profile.ps1"
    original = sample.encode(encoding)
    path.write_bytes(original)
    cache = tmp_path / "پوشه کش \U0001d11e"
    hook = powershell.hook(cache)
    update_profile(profile_change(path, hook, windows_ps=True), True, report=False)
    update_profile(profile_change(path, None, windows_ps=True), True, report=False)
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "bad_bytes",
    [
        codecs.BOM_UTF16_LE + b"A",
        codecs.BOM_UTF16_BE + b"A",
        codecs.BOM_UTF32_LE + b"AB",
        b"line1\rline2\n",
        b"line1\r",
    ],
)
def test_refuses_corrupt_encoding_or_bare_cr(tmp_path, bad_bytes):
    path = tmp_path / "profile"
    path.write_bytes(bad_bytes)
    with pytest.raises(ValueError):
        profile_change(path, "# hook")
    assert path.read_bytes() == bad_bytes


@pytest.mark.parametrize(
    "malformed",
    [
        f"{START}\n# hook\n",
        f"# hook\n{END}\n",
        f"{END}\n# hook\n{START}\n",
        f"{START}\n{START}\n# hook\n{END}\n{END}\n",
        f"{START}\n# a\n{END}\n{START}\n# b\n{END}\n",
    ],
)
def test_refuses_malformed_or_duplicate_markers(tmp_path, malformed):
    path = tmp_path / "profile"
    raw = malformed.encode("utf-8")
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="markers"):
        profile_change(path, "# new")
    assert path.read_bytes() == raw


def test_end_marker_at_eof_without_trailing_newline(tmp_path):
    path = tmp_path / "profile"
    path.write_bytes(f"export USER=1\n\n{START}\n# old\n{END}".encode())
    update_profile(profile_change(path, None), True, report=False)
    assert path.read_bytes() == b"export USER=1\n"


def test_hook_quoting_handles_special_and_unicode_paths(tmp_path):
    tricky = tmp_path / "dir with 'quotes' $HOME `id` ; سلام \U0001d11e"
    for shell in ("bash", "zsh", "fish"):
        rendered = unix.hook(shell, tricky)
        assert "$(id)" not in rendered
    expr = powershell.directory_expression(tricky)
    assert expr.startswith("-join ([char[]](")
    assert "'" not in expr and "$" not in expr


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console viewer")
@pytest.mark.parametrize(
    "label,payload",
    [
        ("osc52", b"\x1b]52;c;QUJD\x07CORRUPT-SENTINEL\n"),
        ("csi_clear", b"\x1b[2JCORRUPT-SENTINEL\n"),
        ("bad_sgr", b"\x1b[38;5;300mCORRUPT-SENTINEL\n"),
        ("unterminated_esc", b"\x1b[31CORRUPT-SENTINEL\n"),
        ("c1_csi", "CORRUPT-SENTINEL\x9b2J\n".encode()),
        ("bidi_format", "CORRUPT-SENTINEL\u202e\n".encode()),
        ("utf8_bom", b"\xef\xbb\xbfCORRUPT-SENTINEL\n"),
        ("lone_cr", b"CORRUPT-SENTINEL\rX\n"),
        ("nul_byte", b"CORRUPT-SENTINEL\x00X\n"),
        ("invalid_utf8", b"CORRUPT-SENTINEL\xff\xfe\n"),
        ("oversized", b"CORRUPT-SENTINEL\n" + b"A" * MAX_CACHE_BYTES),
    ],
)
def test_windows_viewer_blocks_corrupted_cache_and_falls_back(tmp_path, label, payload):
    cmd = shutil.which("cmd.exe")
    if not cmd:
        pytest.skip("cmd.exe unavailable")
    cache = tmp_path / f"cache-{label}"
    cache.mkdir()
    (cache / "console.exe").write_bytes(windows.viewer_bytes())
    (cache / "large.ansi").write_bytes(payload)
    (cache / "large.txt").write_bytes(b"SAFE-FALLBACK-TEXT\n")
    result = capture_windows(
        [cmd, "/d", "/q"],
        cache,
        "console.exe\recho EXIT=%ERRORLEVEL%\recho DONE\rexit\r",
        environment(WT_SESSION="test"),
        (24, 80),
    )
    assert "DONE" in result
    assert "CORRUPT-SENTINEL" not in result
    assert "SAFE-FALLBACK-TEXT" in result
    assert "EXIT=0" in result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console viewer")
def test_windows_viewer_fails_closed_when_txt_also_corrupted(tmp_path):
    cmd = shutil.which("cmd.exe")
    if not cmd:
        pytest.skip("cmd.exe unavailable")
    cache = tmp_path / "cache-both-bad"
    cache.mkdir()
    (cache / "console.exe").write_bytes(windows.viewer_bytes())
    (cache / "large.ansi").write_bytes(b"\x1b[2JCORRUPT-ANSI\n")
    (cache / "large.txt").write_bytes(b"\x1b[31mCORRUPT-TXT\x1b[0m\n")
    result = capture_windows(
        [cmd, "/d", "/q"],
        cache,
        "console.exe\recho EXIT=%ERRORLEVEL%\recho DONE\rexit\r",
        environment(WT_SESSION="test"),
        (24, 80),
    )
    assert "DONE" in result
    assert "CORRUPT-ANSI" not in result
    assert "CORRUPT-TXT" not in result
    assert "EXIT=1" in result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows console viewer")
def test_windows_viewer_handles_surrogate_chunk_boundary(tmp_path):
    cmd = shutil.which("cmd.exe")
    if not cmd:
        pytest.skip("cmd.exe unavailable")
    cache = tmp_path / "cache-surrogate"
    cache.mkdir()
    (cache / "console.exe").write_bytes(windows.viewer_bytes())
    payload = ("\x1b[31m" + "A" * 4090 + "\U0001d11e" + "SURROGATE-OK\n").encode(
        "utf-8"
    )
    (cache / "large.ansi").write_bytes(payload)
    result = capture_windows(
        [cmd, "/d", "/q"],
        cache,
        "console.exe\recho EXIT=%ERRORLEVEL%\recho DONE\rexit\r",
        environment(WT_SESSION="test"),
        (24, 80),
    )
    assert "DONE" in result
    assert "SURROGATE-OK" in result
    assert "EXIT=0" in result
    assert "\ufffd" not in result


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell check")
def test_non_windows_powershell_validator_parity(tmp_path, monkeypatch):
    ps = shutil.which("powershell.exe")
    if not ps:
        pytest.skip("powershell.exe unavailable")
    monkeypatch.setattr(os, "name", "posix")
    hook_code = powershell.hook(tmp_path)
    start = hook_code.index("$simple =")
    end = hook_code.index("$loaded = $null")
    validator = hook_code[start:end]
    valid_ansi = tmp_path / "ok.ansi"
    valid_ansi.write_bytes("\x1b[38;2;10;20;30m▀\x1b[0m\n".encode())
    bad_csi = tmp_path / "bad.ansi"
    bad_csi.write_bytes(b"\x1b[2Jbad\n")
    bad_utf8 = tmp_path / "bad_utf8.ansi"
    bad_utf8.write_bytes(b"\xff\xfe\n")
    bad_txt = tmp_path / "bad.txt"
    bad_txt.write_bytes(b"\x1b[31mno\x1b[0m\n")
    script = (
        validator
        + "\n"
        + f"$r1 = & $readSafe '{valid_ansi}' $false\n"
        + f"$r2 = & $readSafe '{bad_csi}' $false\n"
        + f"$r3 = & $readSafe '{bad_utf8}' $false\n"
        + f"$r4 = & $readSafe '{bad_txt}' $true\n"
        + 'Write-Output ("R1=" + ($null -ne $r1) + ";R2=" + ($null -eq $r2) + ";R3=" + ($null -eq $r3) + ";R4=" + ($null -eq $r4))\n'
    )
    res = subprocess.run(
        [ps, "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "R1=True;R2=True;R3=True;R4=True" in res.stdout


def test_hooks_validate_cached_files(tmp_path, monkeypatch):
    for shell in ("bash", "zsh", "fish"):
        hook = unix.hook(shell, tmp_path)
        assert "command cat" not in hook
        assert "262145" in hook
    monkeypatch.setattr(os, "name", "posix")
    ps_hook = powershell.hook(tmp_path)
    assert "ReadAllText" not in ps_hook
    assert "262144" in ps_hook


def test_validate_cache_bytes_policy():
    validate_cache_bytes(b"ASCII\n", plain_only=True)
    validate_cache_bytes("\x1b[38;2;1;2;3m▀\x1b[0m\n".encode(), plain_only=False)
    for bad in (
        b"",
        b"A" * (MAX_CACHE_BYTES + 1),
        b"\x1b[2J",
        b"\xff",
        b"\xef\xbb\xbfhi\n",
        b"hi\rthere\n",
    ):
        with pytest.raises(ValueError):
            validate_cache_bytes(bad, plain_only=False)
    with pytest.raises(ValueError):
        validate_cache_bytes(b"\x1b[31mhi\x1b[0m\n", plain_only=True)


def test_atomic_write_no_overwrite_refuses_existing(tmp_path):
    path = tmp_path / "existing.txt"
    path.write_bytes(b"keep-me")
    with pytest.raises(FileExistsError):
        atomic_write(path, b"clobber", overwrite=False)
    assert path.read_bytes() == b"keep-me"


def test_profile_backup_avoids_same_timestamp_collision(tmp_path, monkeypatch):
    monkeypatch.setattr(manager.time, "time_ns", lambda: 123456789)
    path = tmp_path / "profile"
    path.write_bytes(b"export A=1\n")
    first = update_profile(profile_change(path, "# hook"), True, report=False)
    second = update_profile(profile_change(path, None), True, report=False)
    assert first is not None and second is not None and first != second
    assert first.is_file() and second.is_file()
    assert path.read_bytes() == b"export A=1\n"
