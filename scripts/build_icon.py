from pathlib import Path

from PIL import Image, ImageDraw

DOCS = Path(__file__).resolve().parents[1] / "docs"
SIZE = 64
SHAPES = (
    (1, 1, 62, 62, 13, "#20795e"),
    (3, 3, 58, 58, 11, "#0e1a1b"),
    (15, 17, 8, 8, 1, "#63edb5"),
    (23, 25, 8, 8, 1, "#63edb5"),
    (15, 33, 8, 8, 1, "#63edb5"),
    (34, 33, 15, 8, 1, "#a3f6d5"),
)


def main():
    rects = [
        f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{radius}" fill="{fill}"/>'
        for x, y, w, h, radius, fill in SHAPES
    ]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-labelledby="title">',
        '  <title id="title">ASCXConv</title>',
        *rects,
        "</svg>",
    ]
    (DOCS / "icon.svg").write_text(
        "\n".join(svg) + "\n", encoding="utf-8", newline="\n"
    )

    scale = 8
    art = Image.new("RGBA", (SIZE * scale, SIZE * scale))
    draw = ImageDraw.Draw(art)
    for x, y, w, h, radius, fill in SHAPES:
        box = (x * scale, y * scale, (x + w) * scale - 1, (y + h) * scale - 1)
        draw.rounded_rectangle(box, radius=radius * scale, fill=fill)
    art = art.resize((256, 256), Image.Resampling.LANCZOS)
    art.save(DOCS / "icon.png", optimize=True)
    art.save(
        DOCS / "icon.ico",
        sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)],
    )


if __name__ == "__main__":
    main()
