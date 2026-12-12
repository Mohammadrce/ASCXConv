import pytest
from PIL import Image

from ascxconv.render import Cell
from ascxconv.render.ansi import limit_colors, quantize, serialize, validate
from ascxconv.render.fidelity import render
from ascxconv.render.glyphs import QUADRANTS, mask_for
from ascxconv.terminal import color_mode, unicode_output


@pytest.mark.parametrize("bits,char", list(enumerate(" ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█")))
def test_masks(bits, char):
    assert QUADRANTS[bits] == char
    im = Image.new("RGBA", (2, 2))
    im.putdata(
        [(255, 0, 0, 255) if bits & (1 << i) else (0, 0, 255, 255) for i in range(4)]
    )
    cell = render(im, (1, 1), (0, 0, 0))[0][0]
    fg, bg = cell.fg, cell.bg
    assert bg is not None
    for i, rgb in enumerate(im.tobytes()[i : i + 4] for i in range(0, 16, 4)):
        assert (fg if mask_for(cell.char)[(i // 2) * 4, (i % 2) * 2] else bg) == tuple(
            rgb[:3]
        )


@pytest.mark.parametrize("quality", ["fast", "balanced", "high"])
def test_solid_and_alpha(quality):
    im = Image.new("RGBA", (2, 2), (23, 35, 100, 255))
    assert render(im, (1, 1), (0, 0, 0), quality=quality) == [
        [Cell(" ", bg=(23, 35, 100))]
    ]
    im.putalpha(0)
    assert render(im, (1, 1), (0, 0, 0), quality=quality) == [[Cell(" ")]]


def test_ansi():
    a = Cell("A", (1, 2, 3))
    assert (
        serialize([[a, a], [Cell("B")]], "truecolor")
        == "\x1b[38;2;1;2;3mAA\x1b[0m\nB\n"
    )
    assert quantize((255, 0, 0), "16") == 9
    assert quantize((255, 0, 0), "256") == 196
    assert validate("\x1b[31mred\x1b[0m")[1] == "red"


@pytest.mark.parametrize(
    "sequence", ["\x1b]52;x", "\x1b[2J", "\x1b[38;5;300m", "\r", "\x9b", "\u202e"]
)
def test_unsafe_ansi(sequence):
    with pytest.raises(ValueError):
        validate(sequence)


def test_terminal():
    class Stream:
        encoding = "ascii"

        def isatty(self):
            return True

    assert not unicode_output(Stream())
    assert (
        color_mode(stream=Stream(), environ={"NO_COLOR": "", "COLORTERM": "truecolor"})
        == "none"
    )
    assert color_mode(stream=Stream(), environ={"TERM": "xterm-256color"}) == "256"
    assert color_mode(stream=Stream(), environ={"TERM": "dumb"}) == "none"
    assert color_mode("truecolor", Stream(), {"NO_COLOR": ""}) == "truecolor"


@pytest.mark.parametrize("quality", ["fast", "balanced", "high"])
def test_neutral_checkerboard_and_gradient(quality):
    image = Image.new("RGBA", (16, 16))
    for y in range(16):
        for x in range(16):
            level = (255 if (x + y) % 2 else 0) if x < 8 else y * 17
            image.putpixel((x, y), (level, level, level, 255))
    cells = [
        cell
        for row in render(image, (8, 4), (0, 0, 0), quality=quality)
        for cell in row
    ]
    assert len({cell.bg for cell in cells}) > 1
    for cell in cells:
        assert all(rgb is None or len(set(rgb)) == 1 for rgb in (cell.fg, cell.bg))


def test_equivalent_palette_colors_share_sgr():
    assert serialize([[Cell("A", (255, 0, 0)), Cell("B", (254, 0, 0))]], "16") == (
        "\x1b[91mAB\x1b[0m\n"
    )


def test_imported_extended_colors_can_be_downgraded():
    styled = "\x1b[1;38;2;255;0;0;48;5;21mX\x1b[0m"
    assert limit_colors(styled, "16") == "\x1b[1;91;104mX\x1b[0m"
    assert limit_colors(styled, "256") == "\x1b[1;38;5;196;48;5;21mX\x1b[0m"
