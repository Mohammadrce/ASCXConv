from collections import deque

import numpy as np
import pytest
from PIL import Image, ImageCms

from ascxconv.geometry import dimensions
from ascxconv.image import load_image, remove_border
from ascxconv.render.classic import render


def test_exif(tmp_path):
    p = tmp_path / "تصویر with spaces.jpg"
    exif = Image.Exif()
    exif[274] = 6
    Image.new("RGB", (4, 8)).save(p, exif=exif)
    assert load_image(p).size == (8, 4)


def test_invalid_image(tmp_path):
    p = tmp_path / "bad.png"
    with pytest.raises(ValueError):
        load_image(p)
    p.write_bytes(b"bad")
    with pytest.raises(ValueError):
        load_image(p)


@pytest.mark.parametrize("extension", ["png", "jpg", "webp", "bmp", "tiff"])
def test_supported_image_formats(tmp_path, extension):
    p = tmp_path / f"sample.{extension}"
    Image.new("RGB", (18, 12), (176, 21, 76)).save(p)
    loaded = load_image(p)
    assert loaded.size == (18, 12)
    assert loaded.mode == "RGBA"


def test_gif_uses_first_frame(tmp_path):
    p = tmp_path / "animated.gif"
    first = Image.new("RGB", (4, 4), "red")
    second = Image.new("RGB", (4, 4), "blue")
    first.save(p, save_all=True, append_images=[second])
    assert load_image(p).getpixel((0, 0)) == (255, 0, 0, 255)


@pytest.mark.parametrize("with_profile", [True, False])
def test_lab_tiff(tmp_path, with_profile):
    p = tmp_path / "lab.tiff"
    image = Image.new("LAB", (3, 5), (128, 128, 128))
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()
    image.save(p, **({"icc_profile": profile} if with_profile else {}))
    assert load_image(p).size == (3, 5)
    assert load_image(p).getpixel((0, 0))[3] == 255


def test_invalid_profile_warns_and_preserves_alpha(tmp_path):
    p = tmp_path / "broken-profile.png"
    Image.new("RGBA", (1, 1), (12, 34, 56, 70)).save(p, icc_profile=b"invalid")
    with pytest.warns(RuntimeWarning, match="ICC profile"):
        assert load_image(p).getpixel((0, 0)) == (12, 34, 56, 70)


def test_geometry():
    assert dimensions((100, 50), 80) == (80, 20)
    assert dimensions((50, 100), 80, 10) == (10, 10)
    assert dimensions((1, 200), 3, 2) == (1, 2)
    assert dimensions((200, 1), 80) == (80, 1)


def test_classic():
    im = Image.new("RGBA", (3, 1))
    im.putdata([(0, 0, 0, 255), (255, 255, 255, 255), (0, 0, 0, 0)])
    for bg, expected in [((0, 0, 0), " @ "), ((255, 255, 255), "@  ")]:
        assert "".join(c.char for c in render(im, (3, 1), bg)[0]) == expected
    with pytest.raises(ValueError):
        render(im, (3, 1), (0, 0, 0), ramp=" \x1b")


def test_border_only():
    im = Image.new("RGBA", (5, 5), "white")
    im.paste("black", (1, 1, 4, 4))
    im.putpixel((2, 2), (255, 255, 255, 255))
    result = remove_border(im, 0)
    assert result.getpixel((0, 0))[3] == 0
    assert result.getpixel((2, 2))[3] == 255


@pytest.mark.parametrize("w,h", [(1, 25), (25, 1), (24, 21)])
def test_border_runs_match_four_way_connectivity(w, h):
    rng = np.random.default_rng(42)
    removable = rng.random((h, w)) < 0.6
    pixels = np.full((h, w, 4), 255, dtype=np.uint8)
    pixels[~removable, :3] = 0
    pending = deque(
        (x, y) for y in range(h) for x in range(w) if x in (0, w - 1) or y in (0, h - 1)
    )
    expected = pixels[:, :, 3].copy()
    while pending:
        x, y = pending.popleft()
        if 0 <= x < w and 0 <= y < h and removable[y, x] and expected[y, x]:
            expected[y, x] = 0
            pending.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    result = remove_border(Image.fromarray(pixels), 0, color=(255, 255, 255))
    np.testing.assert_array_equal(np.asarray(result)[:, :, 3], expected)


def test_degenerate_and_invalid_dimensions_rejected():
    for bad in ((0, 10), (10, 0), (-5, 10)):
        with pytest.raises(ValueError):
            dimensions(bad, 10)
    with pytest.raises(ValueError):
        dimensions((10, 10), width=10, cell_aspect=float("inf"))
    with pytest.raises(ValueError):
        dimensions((10, 10), width=10, cell_aspect=float("nan"))


def test_mid_gray_ink_uses_contrast():
    from ascxconv.export import ink_for

    assert ink_for((0, 0, 0)) == (255, 255, 255)
    assert ink_for((255, 255, 255)) == (0, 0, 0)
    assert ink_for((0x80, 0x80, 0x80)) == (0, 0, 0)
    assert ink_for((0x40, 0x40, 0x40)) == (255, 255, 255)


@pytest.mark.parametrize(
    "bg_hex",
    ["#000000", "#FFFFFF", "#808080", "#404040", "#C0C0C0", "#336699"],
)
def test_matching_background_is_blank_in_classic_and_fidelity_mono(bg_hex):
    from ascxconv.colors import background
    from ascxconv.render import fidelity

    bg = background(bg_hex)
    img = Image.new("RGBA", (8, 8), (*bg, 255))
    c_out = render(img, (4, 2), bg)
    f_out = fidelity.render(img, (4, 2), bg, monochrome=True)
    assert "".join(c.char for row in c_out for c in row) == " " * 8
    assert "".join(c.char for row in f_out for c in row) == " " * 8


def test_classic_custom_bg_source_color_preserves_chromatic_contrast():
    bg = (0x80, 0x80, 0x80)
    red = Image.new("RGBA", (4, 4), (255, 0, 0, 255))
    out = render(red, (2, 1), bg, source_color=True)
    assert all(cell.char != " " and cell.fg == (255, 0, 0) for cell in out[0])
    gray = Image.new("RGBA", (4, 4), (*bg, 255))
    out_gray = render(gray, (2, 1), bg, source_color=True)
    assert all(cell.char == " " for cell in out_gray[0])
