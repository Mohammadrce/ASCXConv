import re
import unicodedata
from functools import lru_cache

import numpy as np

from ..colors import LINEAR, LUMA

ANSI16 = (
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)
CUBE = (0, 95, 135, 175, 215, 255)
ANSI256 = (
    ANSI16
    + tuple((r, g, b) for r in CUBE for g in CUBE for b in CUBE)
    + tuple((v, v, v) for v in range(8, 239, 10))
)
_PALETTES = {"16": LINEAR[np.array(ANSI16)], "256": LINEAR[np.array(ANSI256[16:])]}


@lru_cache(maxsize=8192)
def quantize(rgb, mode):
    palette = _PALETTES[mode]
    # برای خاکستری، فقط از رنگ‌های خنثی پالت انتخاب کن.
    valid = (palette[:, 0] == palette[:, 1]) & (palette[:, 1] == palette[:, 2])
    if len(set(rgb)) != 1:
        valid[:] = True
    scores = (palette - LINEAR[list(rgb)]) ** 2 @ LUMA
    scores[~valid] = np.inf
    return int(scores.argmin()) + (16 if mode == "256" else 0)


def _code(rgb, field, mode):
    if rgb is None:
        return str(field + 1)
    if mode == "truecolor":
        return f"{field};2;{rgb[0]};{rgb[1]};{rgb[2]}"
    index = quantize(rgb, mode)
    if mode == "256":
        return f"{field};5;{index}"
    return str(field - 8 + index % 8 + (60 if index >= 8 else 0))


def serialize(drawing, mode="none"):
    if mode == "none":
        return "\n".join("".join(cell.char for cell in row) for row in drawing) + "\n"
    rows = []
    for row in drawing:
        parts = []
        prev = (None, None)
        previous_codes = ("39", "49")
        for cell in row:
            colors = (cell.fg, cell.bg)
            if colors != prev:
                encoded = tuple(
                    _code(rgb, field, mode) if rgb != old else code
                    for rgb, old, code, field in zip(
                        colors, prev, previous_codes, (38, 48)
                    )
                )
                changes = [
                    new for new, old in zip(encoded, previous_codes) if new != old
                ]
                if changes:
                    parts.append("\x1b[" + ";".join(changes) + "m")
                previous_codes = encoded
                prev = colors
            parts.append(cell.char)
        if prev != (None, None):
            parts.append("\x1b[0m")
        rows.append("".join(parts))
    return "\n".join(rows) + "\n"


SGR = re.compile(r"\x1b\[([0-9;]{0,80})m")
SIMPLE = (
    {0, 1, 2, 3, 4, 7, 9, 22, 23, 24, 27, 29, 39, 49}
    | set(range(30, 38))
    | set(range(40, 48))
    | set(range(90, 98))
    | set(range(100, 108))
)


def _parameters(sequence):
    try:
        codes = iter(int(item) for item in (sequence or "0").split(";"))
        for code in codes:
            if code in SIMPLE:
                yield code, None, ()
            elif code in (38, 48):
                mode = next(codes)
                if mode not in (2, 5):
                    raise ValueError
                entries = [next(codes) for _ in range(3 if mode == 2 else 1)]
                if any(not 0 <= entry <= 255 for entry in entries):
                    raise ValueError
                yield code, mode, tuple(entries)
            else:
                raise ValueError
    except (ValueError, StopIteration) as exc:
        raise ValueError("Artwork contains unsupported SGR parameters") from exc


def validate(text):
    text = text.replace("\r\n", "\n")
    for match in SGR.finditer(text):
        list(_parameters(match[1]))
    plain = SGR.sub("", text)
    if any(
        ch not in "\n\t" and unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for ch in plain
    ):
        raise ValueError("Artwork contains unsafe terminal control characters")
    return text, plain


def limit_colors(styled, color):
    if color not in ("256", "16"):
        return styled

    def replace(match):
        codes = []
        for field, mode, entries in _parameters(match[1]):
            if mode is None:
                codes.append(str(field))
            elif mode == 5 and color == "256":
                codes.append(f"{field};5;{entries[0]}")
            else:
                rgb = entries if mode == 2 else ANSI256[entries[0]]
                codes.append(_code(rgb, field, color))
        return "\x1b[" + ";".join(codes) + "m"

    return SGR.sub(replace, styled)
