import re
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ascxconv.cli import main
from ascxconv.colors import LINEAR, srgb
from ascxconv.export import FORMATS, _fit_raster_font, html, raster, save, svg
from ascxconv.render import Cell
from ascxconv.render.classic import RAMPS
from ascxconv.render.glyphs import QUADRANTS, mask_for


def _ink_mask(tile, bg=(0, 0, 0)):
    arr = np.asarray(tile)
    return (arr != np.array(bg, dtype=np.uint8)).any(axis=-1)


@pytest.mark.parametrize("aspect", [0.25, 0.5, 0.75, 1.0])
def test_png_printable_ascii_fits_without_clipping_and_shares_baseline(aspect):
    cell_width = 8
    cell_height = max(2, round(cell_width / aspect))
    font, baseline = _fit_raster_font(cell_width, cell_height)
    chars = sorted(
        {ch for ramp in RAMPS.values() for ch in ramp if ch != " "}
        | {"@", "W", "M", "#", "g", "j", "_", "^", "."}
    )
    for ch in chars:
        box = font.getbbox(ch, anchor="ls")
        assert box is not None
        assert (box[2] - box[0]) <= cell_width
        assert (baseline + box[1]) >= 0
        assert (baseline + box[3]) <= cell_height

    row = [
        Cell(ch, (255, 255, 255), (0, 0, 0))
        for ch in ("^", "A", ".", "_", "@", "W", "g")
    ]
    img = raster([row], (0, 0, 0), (255, 255, 255), cell_aspect=aspect)
    assert img.size == (len(row) * cell_width, cell_height)
    centers_y = {}
    for idx, cell in enumerate(row):
        tile = img.crop((idx * cell_width, 0, (idx + 1) * cell_width, cell_height))
        ink = _ink_mask(tile)
        assert ink.any()
        centers_y[cell.char] = float(np.nonzero(ink)[0].mean())
    assert centers_y["^"] < centers_y["A"] < centers_y["."]
    assert centers_y["A"] < centers_y["_"]
    assert centers_y["A"] < centers_y["g"]


def test_png_mask_and_braille_linear_mixing():
    bg = (12, 34, 56)
    fg = (240, 180, 40)
    chars = [*QUADRANTS, "▎", "\u2801", "\u283f", "\u28ff"]
    row = [Cell(ch, fg, bg) for ch in chars]
    img = raster([row], (0, 0, 0), (255, 255, 255), cell_aspect=0.5)
    assert img.size == (len(chars) * 8, 16)
    arr = np.asarray(img)
    base_lin = LINEAR[list(bg)]
    front_lin = LINEAR[list(fg)]
    for idx, ch in enumerate(chars):
        actual = arr[:, idx * 8 : (idx + 1) * 8]
        if ch == " ":
            expected = np.full((16, 8, 3), bg, dtype=np.uint8)
        else:
            cov = mask_for(ch)
            resized = np.asarray(
                Image.fromarray(cov).resize((8, 16), Image.Resampling.NEAREST)
            )[..., None]
            expected = np.rint(
                srgb(base_lin + resized * (front_lin - base_lin)) * 255
            ).astype(np.uint8)
        np.testing.assert_array_equal(actual, expected)


def test_png_ragged_rows_empty_and_pixel_limit():
    drawing = [
        [Cell("A", (255, 0, 0), (10, 20, 30))],
        [Cell("B", (0, 255, 0), (10, 20, 30)), Cell("C", (0, 0, 255), (40, 50, 60))],
        [],
    ]
    img = raster(drawing, (5, 6, 7), (255, 255, 255), cell_aspect=0.5)
    assert img.size == (16, 48)
    assert img.getpixel((12, 8)) == (5, 6, 7)
    assert img.getpixel((4, 40)) == (5, 6, 7)

    empty_img = raster([], (5, 6, 7), (255, 255, 255), cell_aspect=0.5)
    assert empty_img.size == (8, 16)
    assert empty_img.getpixel((0, 0)) == (5, 6, 7)

    huge = [[Cell(" ")] * 2000 for _ in range(1500)]
    with pytest.raises(ValueError, match="30-megapixel"):
        raster(huge, (0, 0, 0), (255, 255, 255), cell_aspect=0.5)


class _PreCellParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_style = False
        self.in_pre = False
        self.in_span = False
        self.css_text = []
        self.rows = [[]]
        self._cur_attrs = {}
        self._cur_text = []

    def handle_starttag(self, tag, attrs):
        attr_map = dict(attrs)
        if tag == "style":
            self.in_style = True
        elif tag == "pre":
            self.in_pre = True
        elif tag == "span" and self.in_pre:
            self.in_span = True
            self._cur_attrs = attr_map
            self._cur_text = []

    def handle_endtag(self, tag):
        if tag == "style":
            self.in_style = False
        elif tag == "pre":
            self.in_pre = False
        elif tag == "span" and self.in_span:
            self.in_span = False
            self.rows[-1].append(("".join(self._cur_text), self._cur_attrs))

    def handle_data(self, data):
        if self.in_style:
            self.css_text.append(data)
        elif self.in_span:
            self._cur_text.append(data)
        elif self.in_pre:
            for ch in data:
                if ch == "\n":
                    self.rows.append([])


def _norm_hex(value):
    value = value.strip().lower()
    if len(value) == 4 and value.startswith("#"):
        return "#" + "".join(c * 2 for c in value[1:])
    return value


def _parse_html_cells(html_text, default_bg, default_ink):
    p = _PreCellParser()
    p.feed(html_text)
    css = "".join(p.css_text)
    class_styles = {}
    for m in re.finditer(r"\.([a-zA-Z0-9_-]+)\{([^}]*)\}", css):
        decls = {}
        for item in m.group(2).split(";"):
            if ":" in item:
                k, v = item.split(":", 1)
                decls[k.strip()] = v.strip()
        class_styles[m.group(1)] = decls

    logical = []
    for row in p.rows:
        cells = []
        for text, attrs in row:
            style = {}
            for cls in attrs.get("class", "").split():
                style.update(class_styles.get(cls, {}))
            for item in attrs.get("style", "").split(";"):
                if ":" in item:
                    k, v = item.split(":", 1)
                    style[k.strip()] = v.strip()
            fg = _norm_hex(style.get("color", default_ink))
            bg = _norm_hex(style.get("background", default_bg))
            for ch in text:
                cells.append((ch, fg, bg))
        logical.append(cells)
    return logical


def test_html_compact_size_and_logical_parity():
    same_default = [
        [Cell("A", (255, 255, 255), (0, 0, 0)) for _ in range(160)] for _ in range(100)
    ]
    out_default = html(same_default, (0, 0, 0), (255, 255, 255), 0.5)
    assert len(out_default.encode("utf-8")) < 440_000
    logical = _parse_html_cells(out_default, "#000000", "#ffffff")
    assert len(logical) == 100 and all(len(r) == 160 for r in logical)
    assert logical[0][0] == ("A", "#ffffff", "#000000")

    same_custom = [
        [Cell("A", (10, 20, 30), (40, 50, 60)) for _ in range(160)] for _ in range(100)
    ]
    out_custom = html(same_custom, (0, 0, 0), (255, 255, 255), 0.5)
    assert len(out_custom.encode("utf-8")) < 440_000
    logical_c = _parse_html_cells(out_custom, "#000000", "#ffffff")
    assert logical_c[50][80] == ("A", "#0a141e", "#28323c")


def test_html_escapes_markup_preserves_spaces_and_ragged_rows():
    drawing = [
        [
            Cell("<", (255, 0, 0), (0, 0, 0)),
            Cell("&", (255, 0, 0), (0, 0, 0)),
            Cell(">", (255, 0, 0), (0, 0, 0)),
            Cell('"', (0, 255, 0), (1, 2, 3)),
        ],
        [Cell(" ", None, (10, 20, 30))] * 12
        + [Cell("▀", (200, 100, 50), (10, 20, 30))],
        [Cell(" ", None, (0, 0, 0))] * 6,
    ]
    out = html(drawing, (0, 0, 0), (255, 255, 255), 0.5)
    assert "<script" not in out.lower()
    assert "http://" not in out and "https://" not in out
    assert "&lt;" in out and "&amp;" in out and "&gt;" in out
    logical = _parse_html_cells(out, "#000000", "#ffffff")
    assert [c[0] for c in logical[0]] == ["<", "&", ">", '"']
    assert logical[1][:12] == [(" ", "#ffffff", "#0a141e")] * 12
    assert logical[1][12] == ("▀", "#c86432", "#0a141e")
    assert len(logical[2]) == 6


def test_svg_standalone_xml_and_overwrite_guard(tmp_path):
    assert ".svg" in FORMATS
    bg = (16, 24, 32)
    fg = (240, 180, 40)
    drawing = [
        [Cell(ch, fg, bg) for ch in (*QUADRANTS[:6], "▎", "\u283f", "<", "&", " ")],
        [Cell(" ", None, (80, 90, 100))] * 5,
    ]
    xml_text = svg(drawing, (0, 0, 0), (255, 255, 255), cell_aspect=0.5)
    assert xml_text.startswith("<?xml ")
    for forbidden in (
        "<script",
        "foreignObject",
        "<!DOCTYPE",
        "<!ENTITY",
        "href=",
        "http://",
        "https://",
        "data:image/png",
    ):
        if forbidden == "http://":
            stripped = xml_text.replace("http://www.w3.org/2000/svg", "")
            assert "http://" not in stripped
        else:
            assert forbidden.lower() not in xml_text.lower()
    root = ET.fromstring(xml_text.encode("utf-8"))
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    assert root.attrib["viewBox"] == "0 0 88 32"
    assert root.attrib["width"] == "88"
    assert root.attrib["height"] == "32"

    out_file = tmp_path / "art.svg"
    save(out_file, drawing, (0, 0, 0), "truecolor", cell_aspect=0.5, force=False)
    assert out_file.is_file()
    with pytest.raises(FileExistsError):
        save(out_file, drawing, (0, 0, 0), "truecolor", cell_aspect=0.5, force=False)
    save(out_file, drawing, (0, 0, 0), "16", cell_aspect=0.5, force=True)
    ET.fromstring(out_file.read_bytes())


def test_svg_cli_convert_logo_text_and_startup_preview(tmp_path):
    img = tmp_path / "sample.png"
    im = Image.new("RGBA", (60, 40), (10, 20, 30, 255))
    ImageDraw.Draw(im).rectangle((10, 10, 50, 30), fill=(255, 80, 40, 255))
    im.save(img)

    for argv in (
        ["convert", str(img), "--width", "20", "-o", str(tmp_path / "c.svg")],
        ["logo", str(img), "--width", "20", "-o", str(tmp_path / "l.svg")],
        ["text", "SVG", "--font", "slant", "-o", str(tmp_path / "t.svg")],
        [
            "startup",
            "preview",
            str(img),
            "--shell",
            "bash",
            "--size",
            "small",
            "-o",
            str(tmp_path / "s.svg"),
        ],
    ):
        assert main(argv) == 0
        out_path = Path(argv[-1])
        root = ET.fromstring(out_path.read_bytes())
        assert root.tag == "{http://www.w3.org/2000/svg}svg"
        assert main(argv) == 1
        assert main([*argv, "--force"]) == 0
