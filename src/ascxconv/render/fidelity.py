from functools import lru_cache

import numpy as np

from ..colors import LINEAR, LUMA, is_light, srgb
from ..image import sample
from . import Cell
from .glyphs import HIGH_PATTERNS, QUADRANTS, coverage

_CHUNK_SIZE = 256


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
    mean = masks.mean(axis=1).astype(np.float32)
    centered = (masks - mean[:, None]).astype(np.float32)
    centered_t = np.ascontiguousarray(centered.T)
    masks_t = np.ascontiguousarray(masks.T)
    variance = (centered**2).sum(axis=1).astype(np.float32)
    inverse = (1.0 / np.where(variance == 0, 1.0, variance)).astype(np.float32)
    fg_square = (masks**2).sum(axis=1).astype(np.float32)
    bg_square = ((1.0 - masks) ** 2).sum(axis=1).astype(np.float32)
    count = np.float32(masks.shape[1])
    overlap = (count * mean - fg_square).astype(np.float32)
    inv_fg_square = (1.0 / np.maximum(fg_square, np.float32(1e-8))).astype(np.float32)
    inv_bg_square = (1.0 / np.maximum(bg_square, np.float32(1e-8))).astype(np.float32)
    return (
        mean,
        centered_t,
        masks_t,
        variance,
        inverse,
        fg_square,
        overlap,
        inv_fg_square,
        inv_bg_square,
    )


def _cells(pixels, masks, quality, bg, monochrome):
    (
        mean,
        centered_t,
        masks_t,
        variance,
        inverse,
        fg_square,
        overlap,
        inv_fg_square,
        inv_bg_square,
    ) = _fit(quality)
    values = LINEAR[pixels]
    batch, count, _ = values.shape
    average = values.mean(axis=1).clip(np.float32(0.0), np.float32(1.0))
    if monochrome:
        base = LINEAR[list(bg)]
        ink = np.full(3, 0.0 if is_light(bg) else 1.0, dtype=np.float32)
        target = ((values - base) * (ink - base)) @ LUMA
        score = fg_square * ((ink - base) ** 2 @ LUMA) - 2 * target @ masks_t
        return score.argmin(axis=1), None, None

    val_t = np.ascontiguousarray(values.transpose(0, 2, 1)).reshape(batch * 3, count)
    products = (val_t @ centered_t).reshape(batch, 3, -1)

    luma_r, luma_g, luma_b = float(LUMA[0]), float(LUMA[1]), float(LUMA[2])
    p0, p1, p2 = products[:, 0, :], products[:, 1, :], products[:, 2, :]
    lower = (-(luma_r * (p0 * p0) + luma_g * (p1 * p1) + luma_b * (p2 * p2))) * inverse

    # اگه جواب آزاد بهترین کاراکتر داخل بازه [0, 1] باشه، بررسی بقیه لازم نیست.
    chosen = np.round(lower, 7).argmin(axis=1)
    rows_idx = np.arange(batch)
    p_g0 = products[rows_idx, :, chosen]
    s_g0 = p_g0 * inverse[chosen, None]
    out_bg = average - s_g0 * mean[chosen, None]
    out_fg = out_bg + s_g0

    ok_g0 = ((out_bg >= 0.0) & (out_bg <= 1.0) & (out_fg >= 0.0) & (out_fg <= 1.0)).all(
        axis=1
    )
    hard = np.flatnonzero(~ok_g0)

    if len(hard):
        h_count = len(hard)
        h_prod = products[hard]
        h_avg = average[hard]
        h_lower = lower[hard]
        h_slope = h_prod * inverse[None, None, :]
        h_offset = h_avg[:, :, None] - h_slope * mean[None, None, :]
        h_fg = h_offset + h_slope
        in_bounds = (
            (h_offset >= 0.0) & (h_offset <= 1.0) & (h_fg >= 0.0) & (h_fg <= 1.0)
        )
        feasible = in_bounds[:, 0, :] & in_bounds[:, 1, :] & in_bounds[:, 2, :]
        feasible[:, 0] = True
        scores = np.where(feasible, h_lower, np.float32(np.inf))
        upper = scores.min(axis=1, keepdims=True)
        row, glyph = np.nonzero((~feasible) & (h_lower <= upper + np.float32(2e-6)))
        fg_fit = bg_fit = None
        if len(row):
            frac = mean[glyph, None]
            var_g = variance[glyph, None]
            avg = h_avg[row]
            prod = h_prod[row, :, glyph]
            fg_fit = h_fg[row, :, glyph].clip(np.float32(0.0), np.float32(1.0))
            bg_fit = h_offset[row, :, glyph].clip(np.float32(0.0), np.float32(1.0))

            def error(a, b):
                delta = a - b
                return (
                    count * (b + frac * delta - avg) ** 2
                    + var_g * delta * delta
                    - np.float32(2.0) * prod * delta
                )

            score_fit = error(fg_fit, bg_fit)
            if quality == "high":
                ov = overlap[glyph, None]
                inv_f = inv_fg_square[glyph, None]
                inv_b = inv_bg_square[glyph, None]
                fg_dot = prod + count * frac * avg
                bg_dot = count * avg - fg_dot
                for edge in (np.float32(0.0), np.float32(1.0)):
                    fg_edge = ((fg_dot - edge * ov) * inv_f).clip(
                        np.float32(0.0), np.float32(1.0)
                    )
                    bg_edge = ((bg_dot - edge * ov) * inv_b).clip(
                        np.float32(0.0), np.float32(1.0)
                    )
                    for a, b in ((fg_edge, edge), (edge, bg_edge)):
                        score = error(a, b)
                        improved = score < score_fit
                        fg_fit = np.where(improved, a, fg_fit)
                        bg_fit = np.where(improved, b, bg_fit)
                        score_fit = np.minimum(score_fit, score)
            scores[row, glyph] = score_fit @ LUMA

        h_chosen = np.round(scores, 7).argmin(axis=1)
        h_rows = np.arange(h_count)
        h_out_fg = h_fg[h_rows, :, h_chosen]
        h_out_bg = h_offset[h_rows, :, h_chosen]
        if len(row):
            picked_infeasible = ~feasible[h_rows, h_chosen]
            if picked_infeasible.any():
                cand_map = np.full((h_count, masks.shape[0]), -1, dtype=np.intp)
                cand_map[row, glyph] = np.arange(len(row), dtype=np.intp)
                sel = np.flatnonzero(picked_infeasible)
                c_idx = cand_map[sel, h_chosen[sel]]
                h_out_fg[sel] = fg_fit[c_idx]
                h_out_bg[sel] = bg_fit[c_idx]
        chosen[hard] = h_chosen
        out_fg[hard] = h_out_fg
        out_bg[hard] = h_out_bg

    return (
        chosen,
        np.rint(srgb(out_fg) * 255).astype(np.uint8),
        np.rint(srgb(out_bg) * 255).astype(np.uint8),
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
        space = Cell(" ")
        rows = []
        for y in range(h):
            start = y * w
            stop = start + w
            rows.append(
                [
                    space if not vis else _half_list(px[0], px[1])
                    for vis, px in zip(
                        visible[start:stop].tolist(), pixels[start:stop].tolist()
                    )
                ]
            )
        return rows
    space = Cell(" ")
    cells = [space] * len(pixels)
    shown = np.flatnonzero(visible)
    full_idx = chars.index("█")
    for start in range(0, len(shown), _CHUNK_SIZE):
        stop = start + _CHUNK_SIZE
        positions = shown[start:stop]
        chosen, fg, back = _cells(pixels[positions], masks, quality, bg, monochrome)
        pos_list = positions.tolist()
        idx_list = chosen.tolist()
        if monochrome:
            for position, index in zip(pos_list, idx_list):
                cells[position] = Cell(chars[index])
        else:
            for position, index, front_l, base_l in zip(
                pos_list, idx_list, fg.tolist(), back.tolist()
            ):
                front = (front_l[0], front_l[1], front_l[2])
                base = (base_l[0], base_l[1], base_l[2])
                if index == 0 or front == base:
                    cells[position] = Cell(" ", bg=base)
                elif index == full_idx:
                    cells[position] = Cell(" ", bg=front)
                else:
                    cells[position] = Cell(chars[index], front, base)
    return [cells[start : start + w] for start in range(0, len(cells), w)]


def _half_list(top, bottom):
    fg = (top[0], top[1], top[2])
    bg = (bottom[0], bottom[1], bottom[2])
    return Cell(" ", bg=bg) if fg == bg else Cell("▀", fg, bg)
