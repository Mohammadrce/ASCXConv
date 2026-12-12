from functools import lru_cache

import numpy as np

from ..colors import LINEAR, LUMA, srgb
from ..image import sample
from . import Cell
from .glyphs import HIGH_PATTERNS, QUADRANTS, coverage


@lru_cache(maxsize=3)
def _basis(quality):
    if quality == "fast":
        return (
            " ▀▄█",
            np.array([[0, 0], [1, 0], [0, 1], [1, 1]], dtype=np.float32),
            1,
            2,
        )
    if quality == "balanced":
        return QUADRANTS, np.array([coverage(bits, 4) for bits in range(16)]), 2, 2
    if quality == "high":
        return (
            tuple(HIGH_PATTERNS),
            np.array(list(HIGH_PATTERNS.values())).reshape(-1, 32),
            4,
            8,
        )
    raise ValueError(f"Unknown quality: {quality!r}")


@lru_cache(maxsize=3)
def _fit(quality):
    _, masks, _, _ = _basis(quality)
    mean = masks.mean(axis=1)
    centered = masks - mean[:, None]
    variance = (centered**2).sum(axis=1)
    inverse = 1 / np.where(variance == 0, 1, variance)
    return mean, centered, variance, inverse


def _cells(pixels, masks, quality, bg, monochrome):
    mean, centered, variance, inverse = _fit(quality)
    values = LINEAR[pixels]
    average = values.mean(axis=1)[:, None, :]
    count = values.shape[1]
    if monochrome:
        base = LINEAR[list(bg)]
        ink = np.full(3, float(base @ LUMA < 0.5), dtype=np.float32)
        target = ((values - base) * (ink - base)) @ LUMA
        score = (masks**2).sum(axis=1) * (
            (ink - base) ** 2 @ LUMA
        ) - 2 * target @ masks.T
        return score.argmin(axis=1), None, None
    products = values.transpose(0, 2, 1) @ centered.T
    products = products.transpose(0, 2, 1)
    slope = products * inverse[None, :, None]
    fraction = mean[None, :, None]
    offset = average - slope * fraction
    foreground = offset + slope

    def error(fg, back, fraction, average, variance, products):
        delta = fg - back
        return (
            count * (back + fraction * delta - average) ** 2
            + variance * delta**2
            - 2 * products * delta
        )

    best_fg = foreground.clip(0, 1)
    best_bg = offset.clip(0, 1)
    var = variance[None, :, None]
    best = error(best_fg, best_bg, fraction, average, var, products)
    if quality == "high":
        # اگه جواب آزاد هم از بهترین خطا بیشتره، بررسی مرز لازم نیست.
        upper = (best @ LUMA).min(axis=1, keepdims=True)
        lower = -(products * slope) @ LUMA
        outside = ((foreground != best_fg) | (offset != best_bg)).any(axis=2)
        row, glyph = np.nonzero(outside & (lower <= upper + 2e-6))
        frac = mean[glyph, None]
        var = variance[glyph, None]
        avg = average[row, 0]
        prod = products[row, glyph]
        fg_square = (masks**2).sum(axis=1)[glyph, None]
        bg_square = ((1 - masks) ** 2).sum(axis=1)[glyph, None]
        overlap = count * frac - fg_square
        fg_dot = prod + count * frac * avg
        bg_dot = count * avg - fg_dot
        fg_fit, bg_fit, score_fit = (
            best_fg[row, glyph],
            best_bg[row, glyph],
            best[row, glyph],
        )
        for edge in (0, 1):
            fg = ((fg_dot - edge * overlap) / np.maximum(fg_square, 1e-8)).clip(0, 1)
            back = ((bg_dot - edge * overlap) / np.maximum(bg_square, 1e-8)).clip(0, 1)
            for a, b in ((fg, edge), (edge, back)):
                score = error(a, b, frac, avg, var, prod)
                improved = score < score_fit
                fg_fit = np.where(improved, a, fg_fit)
                bg_fit = np.where(improved, b, bg_fit)
                score_fit = np.minimum(score_fit, score)
        best_fg[row, glyph], best_bg[row, glyph], best[row, glyph] = (
            fg_fit,
            bg_fit,
            score_fit,
        )
    # وقتی خطا برابره، کاراکتر اول انتخاب می‌شه.
    chosen = np.round(best @ LUMA, 7).argmin(axis=1)
    rows = np.arange(len(chosen))
    return (
        chosen,
        np.rint(srgb(best_fg[rows, chosen]) * 255).astype(np.uint8),
        np.rint(srgb(best_bg[rows, chosen]) * 255).astype(np.uint8),
    )


def render(image, size, bg, *, quality="balanced", monochrome=False):
    chars, masks, sx, sy = _basis(quality)
    w, h = size
    rgb, alpha = sample(image, (w * sx, h * sy), bg)
    pixels = (
        rgb.reshape(h, sy, w, sx, 3).transpose(0, 2, 1, 3, 4).reshape(-1, sx * sy, 3)
    )
    visible = alpha.reshape(h, sy, w, sx).any(axis=(1, 3)).ravel()
    if quality == "fast" and not monochrome:
        return [
            [
                Cell(" ") if not visible[i] else _half(*pixels[i])
                for i in range(y * w, (y + 1) * w)
            ]
            for y in range(h)
        ]
    cells = [Cell(" ")] * len(pixels)
    shown = np.flatnonzero(visible)
    for start in range(0, len(shown), 256):
        stop = start + 256
        positions = shown[start:stop]
        chosen, fg, back = _cells(pixels[positions], masks, quality, bg, monochrome)
        for i, (position, index) in enumerate(zip(positions, chosen)):
            if monochrome:
                cells[position] = Cell(chars[index])
            else:
                front, base = tuple(map(int, fg[i])), tuple(map(int, back[i]))
                if index == 0 or front == base:
                    cells[position] = Cell(" ", bg=base)
                elif chars[index] == "█":
                    cells[position] = Cell(" ", bg=front)
                else:
                    cells[position] = Cell(chars[index], front, base)
    return [cells[start : start + w] for start in range(0, len(cells), w)]


def _half(top, bottom):
    fg, bg = tuple(map(int, top)), tuple(map(int, bottom))
    return Cell(" ", bg=bg) if fg == bg else Cell("▀", fg, bg)
