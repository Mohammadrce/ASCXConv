import os
import shutil
import sys
from contextlib import contextmanager


def color_mode(requested="auto", stream=None, environ=None):
    if requested != "auto":
        return requested
    stream = sys.stdout if stream is None else stream
    env = os.environ if environ is None else environ
    if "NO_COLOR" in env or env.get("TERM") == "dumb" or not stream.isatty():
        return "none"
    if env.get("COLORTERM", "").lower() in ("truecolor", "24bit") or env.get(
        "WT_SESSION"
    ):
        return "truecolor"
    return "256" if "256color" in env.get("TERM", "") else "16"


def unicode_output(stream=None):
    stream = sys.stdout if stream is None else stream
    try:
        "▀▞⠿".encode(stream.encoding or "ascii")
    except (UnicodeError, LookupError):
        return False
    return True


def bounds(*, reserve_rows=4):
    try:
        size = os.get_terminal_size(sys.stdout.fileno())
    except (OSError, ValueError, AttributeError):
        size = shutil.get_terminal_size((80, 24))
    return max(1, size.columns - 1), max(1, size.lines - reserve_rows)


def preview_bounds():
    cols, rows = bounds()
    return min(cols, 96), min(rows, max(8, round(rows * 0.63)), 27)


@contextmanager
def virtual_terminal(stream=None):
    stream = sys.stdout if stream is None else stream
    if os.name != "nt" or not stream.isatty():
        yield True
        return
    import ctypes
    import msvcrt
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
    except (OSError, ValueError, AttributeError):
        yield False
        return
    mode = wintypes.DWORD()
    if not kernel.GetConsoleMode(handle, ctypes.byref(mode)):
        yield False
        return
    enabled = bool(kernel.SetConsoleMode(handle, mode.value | 4))
    try:
        yield enabled
        stream.flush()
    finally:
        if enabled:
            kernel.SetConsoleMode(handle, mode.value)
