from html import escape
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .colors import LINEAR, LUMA, srgb
from .config import atomic_write
from .render import Cell
from .render.ansi import ANSI16, ANSI256, quantize, serialize
from .render.glyphs import mask_for

FORMATS = {".txt", ".ansi", ".html", ".png"}


def ink_for(bg):
    return (0, 0, 0) if LINEAR[list(bg)] @ LUMA >= 0.5 else (255, 255, 255)


def _hex(rgb):
    return "#" + bytes(rgb).hex()


def html(drawing, bg, ink, cell_aspect):
    rows = []
    for row in drawing:
        parts = []
        for cell in row:
            fg, back = _hex(cell.fg or ink), _hex(cell.bg or bg)
            parts.append(
                f'<span style="color:{fg};background:{back}">{escape(cell.char)}</span>'
            )
        rows.append("".join(parts))
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>ASCXConv artwork</title>'
        f"<style>pre{{font:16px/16px monospace;white-space:pre}}"
        f"pre span{{display:inline-block;width:{16 * cell_aspect:g}px;text-align:center}}</style>"
        f'<body style="background:{_hex(bg)}"><pre dir="ltr">'
        + "\n".join(rows)
        + "</pre></body></html>\n"
    )


def raster(drawing, bg, ink, cell_aspect=0.5):
    cell_width = 8
    cell_height = max(2, round(cell_width / cell_aspect))
    width = max((len(row) for row in drawing), default=1) * cell_width
    height = max(1, len(drawing)) * cell_height
    if width * height > 30_000_000:
        raise ValueError("PNG exceeds the 30-megapixel preview limit")
    image = Image.new("RGB", (max(1, width), height), bg)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=min(12, cell_height))
    masks = {}
    for y, row in enumerate(drawing):
        for x, cell in enumerate(row):
            pos = x * cell_width, y * cell_height
            base, front = cell.bg or bg, cell.fg or ink
            draw.rectangle(
                (*pos, pos[0] + cell_width - 1, pos[1] + cell_height - 1), fill=base
            )
            if cell.char == " ":
                continue
            coverage = mask_for(cell.char)
            if coverage is not None:
                if cell.char not in masks:
                    masks[cell.char] = np.asarray(
                        Image.fromarray(coverage).resize(
                            (cell_width, cell_height), Image.Resampling.NEAREST
                        )
                    )[..., None]
                base_rgb, front_rgb = LINEAR[list(base)], LINEAR[list(front)]
                tile = srgb(base_rgb + masks[cell.char] * (front_rgb - base_rgb))
                image.paste(Image.fromarray(np.rint(tile * 255).astype(np.uint8)), pos)
            else:
                tile = Image.new("RGB", (cell_width, cell_height), base)
                ImageDraw.Draw(tile).text(
                    (cell_width // 2, cell_height // 2),
                    cell.char,
                    font=font,
                    anchor="mm",
                    fill=front,
                )
                image.paste(tile, pos)
    return image


def save(path, drawing, bg, mode, *, cell_aspect=0.5, force=False):
    extension = path.suffix.lower()
    if extension not in FORMATS:
        raise ValueError("Choose a .txt, .ansi, .html, or .png output file")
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
        else:
            buffer = BytesIO()
            raster(drawing, bg, ink, cell_aspect).save(buffer, format="PNG")
            data = buffer.getvalue()
    atomic_write(path, data, overwrite=force)
