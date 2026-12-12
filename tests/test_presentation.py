import numpy as np
from PIL import Image, ImageDraw

from ascxconv.cli import main
from ascxconv.presentation import matte
from ascxconv.render.ansi import validate
from ascxconv.startup.manager import VARIANTS


def flat_background():
    image = Image.new("RGBA", (80, 90), (249, 249, 249, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((18, 12, 62, 82), fill=(51, 51, 51, 255))
    draw.ellipse((33, 40, 47, 53), fill=(249, 249, 249, 255))
    return image


def test_conservative_matte_keeps_internal_highlight():
    source = flat_background()
    cutout = matte(source)
    assert source.getpixel((0, 0))[3] == 255
    assert cutout.getpixel((0, 0))[3] == 0
    assert cutout.getpixel((39, 45)) == (249, 249, 249, 255)
    source.putpixel((0, 0), (0, 0, 0, 0))
    assert matte(source) is source
    flat = Image.new("RGBA", (50, 50), "white")
    assert matte(flat) is flat


def test_small_startup_preview_matches_layout_and_exports(tmp_path, capsys):
    photo = tmp_path / "photo with spaces.png"
    flat_background().save(photo)
    cmd = ["startup", "preview", str(photo), "--shell", "cmd", "--size", "small"]
    assert main([*cmd, "--color", "truecolor"]) == 0
    actual = capsys.readouterr().out
    plain = validate(actual)[1]
    cols, rows = VARIANTS["small"]
    assert "Command Prompt" in plain and "▎" in plain
    assert len(plain.splitlines()) <= rows
    assert max(map(len, plain.splitlines())) <= cols
    auto, keep = tmp_path / "auto.png", tmp_path / "keep.png"
    assert main([*cmd, "-o", str(auto)]) == 0
    assert main([*cmd, "--matte", "keep", "-o", str(keep)]) == 0
    with Image.open(auto) as a, Image.open(keep) as b:
        assert (np.asarray(a).max(axis=-1) == 0).sum() > (
            np.asarray(b).max(axis=-1) == 0
        ).sum()
    assert main([*cmd, "--title", "bad\x1b[2J", "--color", "none"]) == 1


def test_matte_can_clear_a_backdrop_even_when_subject_fills_bottom_corners():
    source = flat_background()
    ImageDraw.Draw(source).polygon(
        [(15, 70), (65, 70), (79, 89), (0, 89)], fill="#222222"
    )
    result = matte(source)
    assert result.getpixel((0, 0))[3] == 0
    assert result.getpixel((0, 89)) == (34, 34, 34, 255)


def test_matte_keeps_full_resolution():
    source = flat_background().resize((960, 1080), Image.Resampling.NEAREST)
    result = matte(source)
    assert result.size == source.size
    assert result.getpixel((0, 0))[3] == 0
    assert result.getpixel((35 * 12, 43 * 12)) == source.getpixel((35 * 12, 43 * 12))
