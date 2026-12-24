import numpy as np

from ..colors import LINEAR, LUMA, ink_for, is_light, srgb
from ..image import sample
from . import Cell

RAMPS = {
    "minimal": " .+#",
    "classic": " .:-=+*#%@",
    "dense": ' .`^",:;Il!i~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$',
}


def render(
    image,
    size,
    bg,
    *,
    ramp="classic",
    invert=False,
    dither="none",
    source_color=False,
    foreground=None,
):
    ramp = RAMPS.get(ramp, ramp)
    if not 2 <= len(ramp) <= 256 or any(not 32 <= ord(ch) <= 126 for ch in ramp):
        raise ValueError("Ramp must contain 2 to 256 printable ASCII characters")
    rgba, alpha = sample(image, size, bg)
    if bg in ((0, 0, 0), (255, 255, 255)):
        values = srgb(LINEAR[rgba] @ LUMA)
        if is_light(bg) != invert:
            values = 1 - values
    elif source_color and foreground is None:
        base = LINEAR[list(bg)]
        diff = LINEAR[rgba] - base
        max_sq = float((np.maximum(base, 1.0 - base) ** 2) @ LUMA)
        values = srgb(np.sqrt(np.clip((diff**2 @ LUMA) / max(max_sq, 1e-12), 0.0, 1.0)))
        if invert:
            values = 1 - values
    else:
        values = srgb(LINEAR[rgba] @ LUMA)
        base_v = float(srgb(LINEAR[list(bg)] @ LUMA))
        ink_rgb = foreground if foreground is not None else ink_for(bg)
        ink_v = float(srgb(LINEAR[list(ink_rgb)] @ LUMA))
        if abs(ink_v - base_v) < 1e-6:
            ink_v = float(srgb(LINEAR[list(ink_for(bg))] @ LUMA))
        values = np.clip((values - base_v) / (ink_v - base_v), 0.0, 1.0)
        if invert:
            values = 1 - values
    levels = len(ramp) - 1
    values *= levels
    if dither == "ordered":
        pattern = (
            np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]])
            + 0.5
        ) / 16 - 0.5
        w, h = size
        values += pattern[np.arange(h)[:, None] % 4, np.arange(w) % 4]
    elif dither == "floyd-steinberg":
        w, h = size
        for y in range(h):
            for x in range(w):
                if not alpha[y, x]:
                    continue
                value = np.clip(values[y, x], 0, levels)
                error = value - round(value)
                values[y, x] = round(value)
                for dx, dy, weight in ((1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and ny < h and alpha[ny, nx]:
                        values[ny, nx] += error * weight / 16
    indices = np.rint(values).clip(0, levels).astype(np.intp)
    return [
        [
            Cell(
                ramp[i], foreground or (tuple(map(int, rgb)) if source_color else None)
            )
            if a
            else Cell(" ")
            for i, rgb, a in zip(row, colors, opacity)
        ]
        for row, colors, opacity in zip(indices, rgba, alpha)
    ]
