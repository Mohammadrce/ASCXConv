import json
import os
from pathlib import Path

KEY = r"Software\Microsoft\Command Processor"


def locations(cache):
    if os.name != "nt":
        raise ValueError("CMD integration is available only on Windows")
    script = cache / "startup.cmd"
    if any(c in str(script) for c in '%!&|<>^"()\r\n'):
        raise ValueError(
            "The CMD cache path contains a character unsafe in CMD command lines"
        )
    return fragment_path("cmd"), script


def fragment_path(shell):
    return (
        Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        / "Microsoft"
        / "Windows Terminal"
        / "Fragments"
        / "ASCXConv"
        / f"{shell}.json"
    )


def script_bytes():
    return (
        b"@echo off\r\nif defined ASCXCONV_SHOWN exit /b 0\r\n"
        b'if not exist "%~dp0console.exe" exit /b 0\r\n'
        b'"%~dp0console.exe" && set "ASCXCONV_SHOWN=1"\r\nexit /b 0\r\n'
    )


def viewer_bytes():
    return Path(__file__).with_name("console.exe").read_bytes()


def fragment_bytes(script):
    return terminal_fragment(
        "ASCXConv CMD",
        "{b7047cac-3bc0-402c-8210-89eb45e919ea}",
        f'cmd.exe /d /v:off /k ""{script}""',
    )


def terminal_fragment(name, guid, command):
    return json.dumps(
        {"profiles": [{"guid": guid, "name": name, "commandline": command}]}, indent=2
    ).encode("utf-8")


def _read_autorun(key):
    import winreg

    try:
        return winreg.QueryValueEx(key, "AutoRun")
    except FileNotFoundError:
        return None


def owns_autorun(script):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return _read_autorun(key) == (f'call "{script}"', winreg.REG_SZ)
    except FileNotFoundError:
        return False


def autorun(script, *, install, apply):
    import winreg

    desired = f'call "{script}"'
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            current = _read_autorun(key)
    except FileNotFoundError:
        current = None
    requested = (desired, winreg.REG_SZ)
    if current is not None and current != requested:
        raise ValueError(
            "Existing per-user CMD AutoRun is owned by another tool or user"
        )
    print(
        f"HKCU\\{KEY}\\AutoRun: {current[0] if current else None!a} -> {desired if install else None!a}"
    )
    if not apply or current == (requested if install else None):
        return
    open_key = winreg.CreateKeyEx if install else winreg.OpenKey
    with open_key(
        winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    ) as key:
        if _read_autorun(key) != current:
            raise ValueError("CMD AutoRun changed after planning. Try again.")
        if install:
            winreg.SetValueEx(key, "AutoRun", 0, winreg.REG_SZ, desired)
        else:
            winreg.DeleteValue(key, "AutoRun")
