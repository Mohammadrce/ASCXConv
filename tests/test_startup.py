import codecs
import json
import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from PIL import Image

from ascxconv.cli import main
from ascxconv.startup import windows
from ascxconv.startup.manager import (
    cached_count,
    profile_change,
    update_cache,
    update_profile,
)


def test_cmd_autorun_only_edits_its_own_entry(tmp_path, monkeypatch):
    entries = {}

    def query(key, name):
        if name not in entries:
            raise FileNotFoundError(name)
        return entries[name]

    def store(key, name, reserved, kind, value):
        entries[name] = (value, kind)

    registry = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        KEY_QUERY_VALUE=1,
        KEY_SET_VALUE=2,
        REG_SZ=1,
        OpenKey=lambda *args: nullcontext(),
        CreateKeyEx=lambda *args: nullcontext(),
        QueryValueEx=query,
        SetValueEx=store,
        DeleteValue=lambda key, name: entries.pop(name),
    )
    monkeypatch.setitem(sys.modules, "winreg", registry)
    script = tmp_path / "cache with spaces" / "startup.cmd"
    windows.autorun(script, install=True, apply=False)
    assert not entries
    windows.autorun(script, install=True, apply=True)
    assert windows.owns_autorun(script)
    windows.autorun(script, install=False, apply=True)
    assert not entries
    entries["AutoRun"] = ("echo existing hook", registry.REG_SZ)
    for install in (True, False):
        with pytest.raises(ValueError, match="another tool or user"):
            windows.autorun(script, install=install, apply=True)
    assert entries["AutoRun"] == ("echo existing hook", registry.REG_SZ)


@pytest.mark.parametrize(
    "original",
    [
        b"export X=1",
        b"export X=1\n",
        b"export X=1\r\n\r\n",
        codecs.BOM_UTF8 + "echo سلام\r\n".encode(),
        "Write-Host 'سلام'\r\n".encode("utf-16"),
        codecs.BOM_UTF16_BE + "Write-Host 'سلام'\r\n".encode("utf-16-be"),
    ],
)
def test_profile_roundtrip(tmp_path, original):
    path = tmp_path / "profile with spaces"
    path.write_bytes(original)
    first = profile_change(path, "# hook")
    update_profile(first, True)
    assert profile_change(path, "# hook").updated == first.updated
    assert next(iter(tmp_path.glob("*.bak"))).read_bytes() == original
    update_profile(profile_change(path, None), True)
    assert path.read_bytes() == original


def test_startup_cli(tmp_path, monkeypatch, capsys):
    config = tmp_path / "data with spaces"
    profile = tmp_path / ".bashrc"
    profile.write_bytes(b"export CUSTOM=1\n")
    image = tmp_path / "test art.png"
    Image.new("RGBA", (20, 20), "red").save(image)
    monkeypatch.setattr("ascxconv.startup.manager.config_dir", lambda: config)
    monkeypatch.setattr("ascxconv.startup.unix.profile", lambda shell: profile)
    install = ["startup", "install", str(image), "--shell", "bash"]
    assert main(install) == 0
    assert "Dry run" in capsys.readouterr().out
    assert not config.exists()
    assert main([*install, "--apply"]) == 0
    assert len(list(config.rglob("*.ansi"))) == 3
    assert len(list(config.rglob("*.txt"))) == 3
    assert main([*install, "--apply"]) == 0
    assert profile.read_bytes().count(b">>> ASCXConv") == 1
    assert main(["startup", "uninstall", "--shell", "bash", "--apply"]) == 0
    assert profile.read_bytes() == b"export CUSTOM=1\n"
    assert not list(config.rglob("*.ansi"))


def test_refuse_partial_markers(tmp_path):
    path = tmp_path / "profile"
    path.write_text("# >>> ASCXConv managed startup >>>\n")
    with pytest.raises(ValueError):
        profile_change(path, "hook")


def test_uninstall_preserves_lines_added_after_hook(tmp_path):
    path = tmp_path / "profile"
    path.write_bytes(b"first command")
    update_profile(profile_change(path, "# hook"), True)
    with path.open("ab") as profile:
        profile.write(b"second command\n")
    update_profile(profile_change(path, None), True)
    assert path.read_bytes() == b"first command\nsecond command\n"


@pytest.mark.parametrize("existed", [False, True])
def test_profile_appearance_or_removal_during_install(tmp_path, existed):
    path = tmp_path / "profile"
    if existed:
        path.write_bytes(b"")
    plan = profile_change(path, "# hook")
    if existed:
        path.unlink()
    else:
        path.write_bytes(b"")
    with pytest.raises(ValueError, match="changed after planning"):
        update_profile(plan, True)


def test_cache_rolls_back_if_profile_update_fails(tmp_path):
    path = tmp_path / "cache"
    path.mkdir()
    (path / "old.ansi").write_bytes(b"old")
    with (
        pytest.raises(OSError, match="profile locked"),
        update_cache(path, {"old.ansi": b"new", "added.ansi": b"new"}),
    ):
        raise OSError("profile locked")
    assert (path / "old.ansi").read_bytes() == b"old"
    assert not (path / "added.ansi").exists()


def test_cache_count_rejects_empty_and_invalid_files(tmp_path):
    (tmp_path / "small.txt").write_bytes(b"ASCX\n")
    (tmp_path / "small.ansi").write_bytes(b"\x1b[31mASCX\x1b[0m\n")
    (tmp_path / "medium.ansi").write_bytes(b"\x1b[2J")
    (tmp_path / "large.ansi").write_bytes(b"")
    (tmp_path / "large.txt").write_bytes(b"\x1b[31mASCX\x1b[0m\n")
    assert cached_count(tmp_path) == 2


@pytest.mark.skipif(os.name != "nt", reason="Windows Terminal fragment")
def test_cmd_profile_in_temp(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("ascxconv.startup.manager.config_dir", lambda: tmp_path / "app")
    monkeypatch.setattr(windows, "owns_autorun", lambda path: False)
    args = ["startup", "install", "--text", "ASCX", "--shell", "cmd", "--apply"]
    assert main(args) == 0
    assert 'wt.exe -w new new-tab -p "ASCXConv CMD"' in capsys.readouterr().out
    fragment = next(tmp_path.rglob("cmd.json"))
    assert json.loads(fragment.read_bytes())["profiles"][0]["commandline"].startswith(
        "cmd.exe /d"
    )
    assert main(["startup", "uninstall", "--shell", "cmd", "--apply"]) == 0
    assert not fragment.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows PowerShell execution policy")
@pytest.mark.parametrize("policy", ["Restricted", "RemoteSigned"])
def test_protected_powershell_uses_fragment(tmp_path, monkeypatch, policy):
    profile = tmp_path / "existing.ps1"
    original = b"# existing Windows PowerShell profile\r\n"
    if policy == "RemoteSigned":
        original += b"# SIG # Begin signature block\r\n"
    profile.write_bytes(original)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr("ascxconv.startup.manager.config_dir", lambda: tmp_path / "app")
    monkeypatch.setattr(
        "ascxconv.startup.powershell.details", lambda _: (profile, policy)
    )
    cmd = ["startup", "install", "--text", "ASCX", "--shell", "powershell"]
    assert main(cmd) == 0
    assert not list(tmp_path.rglob("powershell.json"))
    assert main([*cmd, "--apply"]) == 0
    fragment = next(tmp_path.rglob("powershell.json"))
    command = json.loads(fragment.read_bytes())["profiles"][0]["commandline"]
    assert command.startswith(
        "powershell.exe -NoLogo -NoProfile -NoExit -EncodedCommand "
    )
    assert profile.read_bytes() == original
    assert main(["startup", "uninstall", "--shell", "powershell", "--apply"]) == 0
    assert not fragment.exists()
    assert profile.read_bytes() == original
