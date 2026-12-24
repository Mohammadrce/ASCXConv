import math
from collections import defaultdict
from functools import lru_cache
from html import escape
from io import BytesIO
from xml.sax.saxutils import escape as xml_escape

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .colors import LINEAR, ink_for, srgb
from .config import atomic_write
from .render import Cell
from .render.ansi import ANSI16, ANSI256, quantize, serialize
from .render.glyphs import mask_for

FORMATS = {".txt", ".ansi", ".html", ".png", ".svg"}
_RASTER_CHUNK = 2048
_PRINTABLE_ASCII = tuple(chr(cp) for cp in range(33, 127))
_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


@lru_cache(maxsize=64)
def _fit_raster_font(cell_width, cell_height):
    for size in range(min(cell_height, 24), 3, -1):
        font = ImageFont.load_default(size=size)
        min_top, max_bot, max_w = 10**9, -(10**9), 0
        for ch in _PRINTABLE_ASCII:
            box = font.getbbox(ch, anchor="ls")
            if box is None:
                continue
            max_w = max(max_w, box[2] - box[0])
            min_top = min(min_top, box[1])
            max_bot = max(max_bot, box[3])
        if max_w <= cell_width and (max_bot - min_top) <= cell_height:
            baseline = (cell_height - (min_top + max_bot)) // 2
            return font, baseline
    size = max(4, min(cell_width, cell_height))
    return ImageFont.load_default(size=size), max(1, cell_height - 1)


@lru_cache(maxsize=512)
def _glyph_alpha(char, cell_width, cell_height):
    font, baseline = _fit_raster_font(cell_width, cell_height)
    box = font.getbbox(char, anchor="ls")
    tile = Image.new("L", (cell_width, cell_height), 0)
    if box is not None:
        x = (cell_width - (box[0] + box[2])) // 2
        ImageDraw.Draw(tile).text((x, baseline), char, font=font, anchor="ls", fill=255)
    arr = np.array(tile, dtype=np.uint8, copy=True)
    arr.setflags(write=False)
    return arr


@lru_cache(maxsize=512)
def _mask_levels(char, cell_width, cell_height):
    coverage = mask_for(char)
    if coverage is None:
        return None
    resized = np.asarray(
        Image.fromarray(coverage).resize(
            (cell_width, cell_height), Image.Resampling.NEAREST
        ),
        dtype=np.float32,
    )
    levels, inverse = np.unique(resized, return_inverse=True)
    indices = inverse.reshape(cell_height, cell_width).astype(np.uint8)
    indices.setflags(write=False)
    return tuple(float(lv) for lv in levels), indices


_LIN_LIST = tuple(float(v) for v in LINEAR)


def _srgb_byte(val):
    if val <= 0.0:
        return 0
    if val >= 1.0:
        return 255
    out = val * 12.92 if val <= 0.0031308 else 1.055 * (val ** (1.0 / 2.4)) - 0.055
    return round(out * 255.0)


def _valid_rgb(rgb):
    if len(rgb) != 3:
        raise ValueError(f"Invalid RGB color: {rgb!r}")
    r, g, b = rgb
    if (
        type(r) is not int
        or type(g) is not int
        or type(b) is not int
        or not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255)
    ):
        raise ValueError(f"Invalid RGB color: {rgb!r}")
    return r, g, b


def _valid_aspect(cell_aspect):
    if not math.isfinite(cell_aspect) or not 0.05 <= cell_aspect <= 4:
        raise ValueError("Cell aspect must be between 0.05 and 4")
    return float(cell_aspect)


def _hex(rgb):
    r, g, b = _valid_rgb(rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _short_hex(rgb):
    r, g, b = _valid_rgb(rgb)
    if r % 17 == 0 and g % 17 == 0 and b % 17 == 0:
        return f"#{r // 17:x}{g // 17:x}{b // 17:x}"
    return f"#{r:02x}{g:02x}{b:02x}"


def _base36(value):
    if value == 0:
        return "0"
    digits = []
    while value:
        value, rem = divmod(value, 36)
        digits.append(_BASE36[rem])
    return "".join(reversed(digits))


def _fmt_num(value):
    if abs(value - round(value)) < 1e-6:
        return str(round(value))
    return f"{value:.4f}".rstrip("0").rstrip(".")


def html(drawing, bg, ink, cell_aspect):
    cell_aspect = _valid_aspect(cell_aspect)
    bg = _valid_rgb(bg)
    ink = _valid_rgb(ink)
    cw = 16.0 * cell_aspect
    cw_str = _fmt_num(cw)
    bg_hex = _short_hex(bg)
    ink_hex = _short_hex(ink)

    hex_cache = {bg: bg_hex, ink: ink_hex}

    def color_hex(rgb):
        cached = hex_cache.get(rgb)
        if cached is None:
            cached = _short_hex(rgb)
            hex_cache[rgb] = cached
        return cached

    style_counts = {}
    has_space_run = False
    for row in drawing:
        i = 0
        n = len(row)
        while i < n:
            cell = row[i]
            base = cell.bg or bg
            if cell.char == " ":
                j = i + 1
                while j < n and row[j].char == " " and (row[j].bg or bg) == base:
                    j += 1
                run = j - i
                if run >= 4 or (run >= 2 and base != bg):
                    has_space_run = True
                elif base != bg:
                    key = (None, base)
                    style_counts[key] = style_counts.get(key, 0) + run
                i = j
                continue
            front = cell.fg or ink
            fg_opt = None if front == ink else front
            bg_opt = None if base == bg else base
            if fg_opt is not None or bg_opt is not None:
                key = (fg_opt, bg_opt)
                style_counts[key] = style_counts.get(key, 0) + 1
            i += 1

    def _decl(fg_opt, bg_opt):
        if fg_opt is not None and bg_opt is not None:
            return f"color:{color_hex(fg_opt)};background:{color_hex(bg_opt)}"
        if fg_opt is not None:
            return f"color:{color_hex(fg_opt)}"
        return f"background:{color_hex(bg_opt)}"

    class_open = {}
    css_rules = []
    repeated = [(freq, key) for key, freq in style_counts.items() if freq >= 2]
    if repeated:
        repeated.sort(
            key=lambda item: (
                -item[0],
                item[1][0] or (-1, -1, -1),
                item[1][1] or (-1, -1, -1),
            )
        )
        next_id = 0
        for freq, key in repeated:
            decl = _decl(key[0], key[1])
            cname = "c" + _base36(next_id)
            inline_cost = freq * (9 + len(decl))
            class_cost = freq * (9 + len(cname)) + (5 + len(cname) + len(decl))
            if class_cost < inline_cost:
                class_open[key] = f'<span class="{cname}">'
                css_rules.append(f".{cname}{{{decl}}}")
                next_id += 1

    rows = []
    for row in drawing:
        parts = []
        i = 0
        n = len(row)
        while i < n:
            cell = row[i]
            base = cell.bg or bg
            ch = cell.char
            if ch == " ":
                j = i + 1
                while j < n and row[j].char == " " and (row[j].bg or bg) == base:
                    j += 1
                run = j - i
                if run >= 4 or (run >= 2 and base != bg):
                    width_str = _fmt_num(run * cw)
                    if base == bg:
                        parts.append(
                            f'<span class="s" style="width:{width_str}px">{" " * run}</span>'
                        )
                    else:
                        parts.append(
                            f'<span class="s" style="width:{width_str}px;background:{color_hex(base)}">{" " * run}</span>'
                        )
                elif base == bg:
                    parts.append("<span> </span>" * run)
                else:
                    tag = (
                        class_open.get((None, base))
                        or f'<span style="background:{color_hex(base)}">'
                    )
                    parts.append(f"{tag} </span>" * run)
                i = j
                continue
            front = cell.fg or ink
            fg_opt = None if front == ink else front
            bg_opt = None if base == bg else base
            if fg_opt is None and bg_opt is None:
                tag = "<span>"
            else:
                key = (fg_opt, bg_opt)
                tag = class_open.get(key)
                if tag is None:
                    tag = f'<span style="{_decl(fg_opt, bg_opt)}">'
            if ch in ("&", "<", ">"):
                ch = escape(ch, quote=False)
            parts.append(f"{tag}{ch}</span>")
            i += 1
        rows.append("".join(parts))

    base_css = (
        f"pre{{font:16px/16px monospace;white-space:pre;color:{ink_hex};background:{bg_hex}}}"
        f"pre span{{display:inline-block;width:{cw_str}px;height:16px;vertical-align:top;text-align:center}}"
    )
    if has_space_run:
        base_css += "pre span.s{font-size:0;overflow:hidden}"
    if css_rules:
        base_css += "".join(css_rules)
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>ASCXConv artwork</title>'
        f"<style>{base_css}</style>"
        f'<body style="background:{bg_hex}"><pre dir="ltr">'
        + "\n".join(rows)
        + "</pre></body></html>\n"
    )


@lru_cache(maxsize=512)
def _svg_mask_rects(char):
    coverage = mask_for(char)
    if coverage is None:
        return None
    levels = [float(lv) for lv in np.unique(coverage) if lv > 0.0]
    groups = []
    for lv in levels:
        active = coverage == lv
        row_runs = []
        for r in range(8):
            runs = []
            c = 0
            while c < 4:
                if active[r, c]:
                    start = c
                    while c < 4 and active[r, c]:
                        c += 1
                    runs.append((start, c - start))
                else:
                    c += 1
            row_runs.append(runs)
        open_rects = {}
        finished = []
        for r, runs in enumerate(row_runs):
            current = set(runs)
            for key in list(open_rects):
                if key not in current:
                    r0, h = open_rects.pop(key)
                    finished.append((key[0], r0, key[1], h))
            for key in runs:
                if key in open_rects:
                    r0, h = open_rects[key]
                    open_rects[key] = (r0, h + 1)
                else:
                    open_rects[key] = (r, 1)
        for key, (r0, h) in open_rects.items():
            finished.append((key[0], r0, key[1], h))
        finished.sort(key=lambda rect: (rect[1], rect[0]))
        groups.append((lv, tuple(finished)))
    return tuple(groups)


def _xml_safe_char(ch):
    cp = ord(ch)
    if cp < 0x20 and ch != "\t":
        raise ValueError("SVG text contains invalid XML control characters")
    if 0xD800 <= cp <= 0xDFFF or cp in (0xFFFE, 0xFFFF):
        raise ValueError("SVG text contains invalid XML Unicode code points")
    return xml_escape(ch)


def svg(drawing, bg, ink, cell_aspect=0.5):
    cell_aspect = _valid_aspect(cell_aspect)
    bg = _valid_rgb(bg)
    ink = _valid_rgb(ink)
    cell_width = 8
    cell_height = max(2, round(cell_width / cell_aspect))
    cols = max((len(row) for row in drawing), default=0)
    rows = len(drawing)
    width = max(1, cols) * cell_width
    height = max(1, rows) * cell_height
    bg_hex = _short_hex(bg)
    ink_hex = _short_hex(ink)

    sx = cell_width / 4.0
    sy = cell_height / 8.0
    ch_str = str(cell_height)

    bg_paths = defaultdict(list)
    fg_paths = defaultdict(list)
    text_items = []
    mix_cache = {}

    for y, row in enumerate(drawing):
        y_px = y * cell_height
        n = len(row)
        x = 0
        while x < n:
            cell = row[x]
            base = cell.bg or bg
            front = cell.fg or ink
            fill_rgb = front if cell.char == "█" else base
            j = x + 1
            while j < n:
                nxt = row[j]
                nxt_fill = (nxt.fg or ink) if nxt.char == "█" else (nxt.bg or bg)
                if nxt_fill != fill_rgb:
                    break
                j += 1
            if fill_rgb != bg:
                w_px = (j - x) * cell_width
                bg_paths[_short_hex(fill_rgb)].append(
                    f"M{x * cell_width} {y_px}h{w_px}v{ch_str}h-{w_px}z"
                )
            x = j

        for x, cell in enumerate(row):
            ch = cell.char
            if ch in (" ", "█"):
                continue
            base = cell.bg or bg
            front = cell.fg or ink
            if base == front:
                continue
            rects_by_level = _svg_mask_rects(ch)
            if rects_by_level is not None:
                x_px = x * cell_width
                for lv, rects in rects_by_level:
                    if lv == 1.0:
                        color_hex = _short_hex(front)
                    else:
                        mkey = (base, front, lv)
                        color_hex = mix_cache.get(mkey)
                        if color_hex is None:
                            br, bg_c, bb = base
                            fr, fg_c, fb = front
                            lin = _LIN_LIST
                            mixed = (
                                _srgb_byte(lin[br] + lv * (lin[fr] - lin[br])),
                                _srgb_byte(lin[bg_c] + lv * (lin[fg_c] - lin[bg_c])),
                                _srgb_byte(lin[bb] + lv * (lin[fb] - lin[bb])),
                            )
                            color_hex = _short_hex(mixed)
                            mix_cache[mkey] = color_hex
                    bucket = fg_paths[color_hex]
                    for c0, r0, cw_u, rh_u in rects:
                        rx = _fmt_num(x_px + c0 * sx)
                        ry = _fmt_num(y_px + r0 * sy)
                        rw = _fmt_num(cw_u * sx)
                        rh = _fmt_num(rh_u * sy)
                        bucket.append(f"M{rx} {ry}h{rw}v{rh}h-{rw}z")
            else:
                text_items.append((x, y, ch, front))

    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>\n',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
            f'width="{width}" height="{height}" shape-rendering="crispEdges">'
        ),
        f'<rect width="{width}" height="{height}" fill="{bg_hex}"/>',
    ]
    for color_hex, segments in bg_paths.items():
        parts.append(f'<path fill="{color_hex}" d="{"".join(segments)}"/>')
    for color_hex, segments in fg_paths.items():
        parts.append(f'<path fill="{color_hex}" d="{"".join(segments)}"/>')

    if text_items:
        font_size = min(cell_height * 0.78, cell_width * 1.35)
        baseline_offset = cell_height * 0.72
        parts.append(
            f'<g font-family="monospace" font-size="{_fmt_num(font_size)}" '
            f'text-anchor="middle" fill="{ink_hex}" shape-rendering="auto">'
        )
        for x, y, ch, front in text_items:
            tx = _fmt_num(x * cell_width + cell_width * 0.5)
            ty = _fmt_num(y * cell_height + baseline_offset)
            fill_attr = "" if front == ink else f' fill="{_short_hex(front)}"'
            parts.append(
                f'<text x="{tx}" y="{ty}"{fill_attr}>{_xml_safe_char(ch)}</text>'
            )
        parts.append("</g>")

    parts.append("</svg>\n")
    return "".join(parts)


def raster(drawing, bg, ink, cell_aspect=0.5):
    cell_width = 8
    cell_height = max(2, round(cell_width / cell_aspect))
    cols = max((len(row) for row in drawing), default=0)
    rows = len(drawing)
    width = max(1, cols) * cell_width
    height = max(1, rows) * cell_height
    if width * height > 30_000_000:
        raise ValueError("PNG exceeds the 30-megapixel preview limit")
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:, :] = bg
    if rows == 0 or cols == 0:
        return Image.fromarray(canvas, mode="RGB")

    grid = canvas.reshape(rows, cell_height, cols, cell_width, 3).swapaxes(1, 2)
    space_ys, space_xs, space_bg = [], [], []
    mask_groups = {}
    text_ys, text_xs, text_alphas, text_bg, text_fg = [], [], [], [], []
    local_masks = {}
    local_alphas = {}

    for y, row in enumerate(drawing):
        for x, cell in enumerate(row):
            base = cell.bg or bg
            ch = cell.char
            if ch == " ":
                if base != bg:
                    space_ys.append(y)
                    space_xs.append(x)
                    space_bg.append(base)
                continue
            front = cell.fg or ink
            if base == front:
                if base != bg:
                    space_ys.append(y)
                    space_xs.append(x)
                    space_bg.append(base)
                continue
            mask_info = local_masks.get(ch)
            if mask_info is None and ch not in local_masks:
                mask_info = _mask_levels(ch, cell_width, cell_height)
                local_masks[ch] = mask_info
            if mask_info is not None:
                levels, indices = mask_info
                group = mask_groups.get(levels)
                if group is None:
                    group = ([], [], [], [], [])
                    mask_groups[levels] = group
                group[0].append(y)
                group[1].append(x)
                group[2].append(indices)
                group[3].append(base)
                group[4].append(front)
            else:
                alpha = local_alphas.get(ch)
                if alpha is None:
                    alpha = _glyph_alpha(ch, cell_width, cell_height)
                    local_alphas[ch] = alpha
                text_ys.append(y)
                text_xs.append(x)
                text_alphas.append(alpha)
                text_bg.append(base)
                text_fg.append(front)

    if space_ys:
        ys_arr = np.asarray(space_ys, dtype=np.intp)
        xs_arr = np.asarray(space_xs, dtype=np.intp)
        bg_arr = np.asarray(space_bg, dtype=np.uint8)
        grid[ys_arr, xs_arr] = bg_arr[:, None, None, :]

    for levels, (ys, xs, idx_list, bases, fronts) in mask_groups.items():
        n = len(ys)
        need_linear = any(lv not in (0.0, 1.0) for lv in levels)
        for start in range(0, n, _RASTER_CHUNK):
            stop = min(start + _RASTER_CHUNK, n)
            c_ys = np.asarray(ys[start:stop], dtype=np.intp)
            c_xs = np.asarray(xs[start:stop], dtype=np.intp)
            c_idx = np.stack(idx_list[start:stop], axis=0)
            c_bg = np.asarray(bases[start:stop], dtype=np.uint8)
            c_fg = np.asarray(fronts[start:stop], dtype=np.uint8)
            if need_linear:
                b_lin = LINEAR[c_bg]
                diff = LINEAR[c_fg] - b_lin
            palettes = []
            for lv in levels:
                if lv == 0.0:
                    palettes.append(c_bg)
                elif lv == 1.0:
                    palettes.append(c_fg)
                else:
                    mixed = np.rint(srgb(b_lin + lv * diff) * 255).astype(np.uint8)
                    palettes.append(mixed)
            pal_arr = np.stack(palettes, axis=1)
            row_idx = np.arange(stop - start, dtype=np.intp)[:, None, None]
            grid[c_ys, c_xs] = pal_arr[row_idx, c_idx]

    if text_ys:
        n = len(text_ys)
        for start in range(0, n, _RASTER_CHUNK):
            stop = min(start + _RASTER_CHUNK, n)
            c_ys = np.asarray(text_ys[start:stop], dtype=np.intp)
            c_xs = np.asarray(text_xs[start:stop], dtype=np.intp)
            c_alpha = np.stack(text_alphas[start:stop], axis=0)[..., None].astype(
                np.uint16
            )
            c_bg = np.asarray(text_bg[start:stop], dtype=np.uint16)[:, None, None, :]
            c_fg = np.asarray(text_fg[start:stop], dtype=np.uint16)[:, None, None, :]
            tiles = (((255 - c_alpha) * c_bg + c_alpha * c_fg + 127) // 255).astype(
                np.uint8
            )
            grid[c_ys, c_xs] = tiles

    return Image.fromarray(canvas, mode="RGB")


def save(path, drawing, bg, mode, *, cell_aspect=0.5, force=False):
    extension = path.suffix.lower()
    if extension not in FORMATS:
        raise ValueError("Choose a .txt, .ansi, .html, .png, or .svg output file")
    if extension in (".txt", ".ansi"):
        data = serialize(drawing, mode if extension == ".ansi" else "none").encode(
            "utf-8"
        )
    else:
        if mode in ("256", "16"):
            palette = ANSI256 if mode == "256" else ANSI16
            drawing = [
                [
                    Cell(
                        c.char,
                        palette[quantize(c.fg, mode)] if c.fg else None,
                        palette[quantize(c.bg, mode)] if c.bg else None,
                    )
                    for c in row
                ]
                for row in drawing
            ]
        ink = ink_for(bg)
        if extension == ".html":
            data = html(drawing, bg, ink, cell_aspect).encode("utf-8")
        elif extension == ".svg":
            data = svg(drawing, bg, ink, cell_aspect).encode("utf-8")
        else:
            buffer = BytesIO()
            raster(drawing, bg, ink, cell_aspect).save(buffer, format="PNG")
            data = buffer.getvalue()
    atomic_write(path, data, overwrite=force)
