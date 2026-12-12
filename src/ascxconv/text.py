import unicodedata

from PIL import Image, ImageDraw, ImageFont, features

from .geometry import MAX_CELLS
from .render import Cell


def validate_text(content):
    if not 1 <= len(content) <= 500 or not content.strip():
        raise ValueError("Enter 1 to 500 characters of text")
    if any(
        c != "\n"
        and unicodedata.category(c).startswith("C")
        and c not in "\u200c\u200d"
        for c in content
    ):
        raise ValueError("Text contains control characters")
    return any(unicodedata.bidirectional(c) in ("R", "AL") for c in content)


def banner(content, font, align, width, foreground):
    if validate_text(content) or not content.isascii():
        raise ValueError(
            "FIGlet requires ASCII text; supply --font-file for shaped Persian/Arabic"
        )
    if not 10 <= width <= 500:
        raise ValueError("FIGlet width must be between 10 and 500")
    from pyfiglet import Figlet, FigletError

    if not font.isascii() or not all(c.isalnum() or c in "_-" for c in font):
        raise ValueError("Use a bundled FIGlet font name")
    try:
        output = Figlet(font=font, width=width, justify=align).renderText(content)
    except FigletError as exc:
        raise ValueError(str(exc)) from exc
    rows = output.splitlines()
    if not rows or not any(row.strip() for row in rows):
        raise ValueError("The FIGlet font produced no visible text")
    if len(rows) > 2000 or len(rows) * max(map(len, rows)) > MAX_CELLS:
        raise ValueError("The FIGlet banner exceeds the output size limit")
    if any(not 32 <= ord(ch) <= 126 for row in rows for ch in row):
        raise ValueError("The FIGlet font produced non-ASCII characters or controls")
    return [[Cell(c, foreground if c != " " else None) for c in row] for row in rows]


def raster_text(content, font_file, align, foreground):
    rtl = validate_text(content)
    if rtl and not features.check_feature("raqm"):
        raise ValueError(
            "Persian/Arabic shaping requires a Pillow build with libraqm and a compatible font"
        )
    font = ImageFont.truetype(str(font_file), 72)
    direction = {"direction": "rtl"} if rtl else {}
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    box = draw.multiline_textbbox((0, 0), content, font=font, align=align, **direction)
    width, height = max(1, box[2] - box[0] + 8), max(1, box[3] - box[1] + 8)
    if width * height > 8_000_000:
        raise ValueError("Rasterized text exceeds the 8-megapixel limit")
    image = Image.new("RGBA", (width, height))
    ImageDraw.Draw(image).multiline_text(
        (4 - box[0], 4 - box[1]),
        content,
        font=font,
        align=align,
        fill=(*foreground, 255),
        **direction,
    )
    return image
