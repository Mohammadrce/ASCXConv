import re

import numpy as np


def background(value):
    aliases = {"dark": "#000000", "light": "#FFFFFF"}
    value = aliases.get(value, value)
    if not re.fullmatch(r"#[a-fA-F0-9]{6}", value):
        raise ValueError("Expected dark, light, or a color in #RRGGBB format")
    return tuple(bytes.fromhex(value[1:]))


def linear(srgb):
    return np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)


def srgb(values):
    values = np.clip(values, 0, 1)
    return np.where(
        values <= 0.0031308, values * 12.92, 1.055 * values ** (1 / 2.4) - 0.055
    )


LINEAR = linear(np.arange(256, dtype=np.float32) / 255)
LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def is_light(bg):
    luma = float(LINEAR[list(bg)] @ LUMA)
    return (luma + 0.05) ** 2 >= 0.0525


def ink_for(bg):
    return (0, 0, 0) if is_light(bg) else (255, 255, 255)
