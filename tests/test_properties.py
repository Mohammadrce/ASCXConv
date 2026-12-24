import codecs
import os
import tempfile
import xml.etree.ElementTree as ET
from collections import deque
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

hypothesis = pytest.importorskip("hypothesis")
from hypothesis import given, settings
from hypothesis import strategies as st

from ascxconv.cli import drawing_for, main, parser
from ascxconv.colors import ink_for
from ascxconv.export import html, raster, save, svg
from ascxconv.geometry import MAX_CELLS, MAX_SIDE, dimensions
from ascxconv.image import prepare, remove_border
from ascxconv.render import Cell, classic, fidelity
from ascxconv.render.ansi import (
    _PALETTES,
    ANSI16,
    ANSI256,
    limit_colors,
    quantize,
    serialize,
    validate,
)
from ascxconv.render.glyphs import HIGH_PATTERNS
from ascxconv.startup.manager import END, START, profile_change, update_profile

settings.register_profile("ci", max_examples=25, derandomize=True, deadline=None)
settings.register_profile("deep", max_examples=200, derandomize=False, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))

RGB_ST = st.tuples(st.integers(0, 255), st.integers(0, 255), st.integers(0, 255))
ASPECT_ST = st.floats(
    min_value=0.05, max_value=4.0, allow_nan=False, allow_infinity=False
)
SAFE_GLYPHS = (
    [chr(c) for c in range(32, 127)] + list(HIGH_PATTERNS)[:24] + ["▎", "\u28ff"]
)


@st.composite
def small_rgba_images(draw, min_side=1, max_side=12):
    w = draw(st.integers(min_side, max_side))
    h = draw(st.integers(min_side, max_side))
    seed = draw(st.integers(0, 2**32 - 1))
    rng = np.random.default_rng(seed)
    arr = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    return Image.fromarray(arr, mode="RGBA")


@st.composite
def small_drawings(draw, max_rows=5, max_cols=8, allow_ragged=True):
    rows = draw(st.integers(1, max_rows))
    base_cols = draw(st.integers(1, max_cols))
    result = []
    for _ in range(rows):
        ncols = draw(st.integers(0, max_cols)) if allow_ragged else base_cols
        row = []
        for _ in range(ncols):
            ch = draw(st.sampled_from(SAFE_GLYPHS))
            fg = draw(st.none() | RGB_ST)
            bg = draw(st.none() | RGB_ST)
            row.append(Cell(ch, fg, bg))
        result.append(row)
    return result


@given(
    src_w=st.integers(1, 5000),
    src_h=st.integers(1, 5000),
    width=st.none() | st.integers(1, 2000),
    height=st.none() | st.integers(1, 2000),
    aspect=ASPECT_ST,
)
def test_prop_geometry_dimensions_invariants(src_w, src_h, width, height, aspect):
    try:
        cols, rows = dimensions((src_w, src_h), width, height, aspect)
    except ValueError:
        return
    assert 1 <= cols <= MAX_SIDE
    assert 1 <= rows <= MAX_SIDE
    assert cols * rows <= MAX_CELLS
    if width is not None:
        assert cols <= width
    if height is not None:
        assert rows <= height


@given(
    aspect=st.one_of(
        st.just(float("nan")),
        st.just(float("inf")),
        st.just(float("-inf")),
        st.floats(max_value=0.049, allow_nan=False, allow_infinity=False),
        st.floats(min_value=4.001, allow_nan=False, allow_infinity=False),
    )
)
def test_prop_geometry_invalid_aspect_rejected(aspect):
    with pytest.raises(ValueError):
        dimensions((100, 100), 40, 20, aspect)


@given(
    src_w=st.integers(20, 600),
    src_h=st.integers(20, 600),
    width=st.integers(15, 600),
    height=st.integers(5, 400),
)
def test_prop_geometry_card_respects_final_budget(src_w, src_h, width, height):
    img = Image.new("RGBA", (src_w, src_h), (80, 120, 160, 255))
    args = parser().parse_args(
        [
            "convert",
            "dummy.png",
            "--width",
            str(width),
            "--height",
            str(height),
            "--layout",
            "card",
            "--mode",
            "classic",
        ]
    )
    try:
        art = drawing_for(args, (0, 0, 0), "none", width, height, image=img)
    except ValueError:
        return
    rows = len(art)
    cols = max(len(r) for r in art)
    assert cols <= min(width, MAX_SIDE)
    assert rows <= min(height, MAX_SIDE)
    assert cols * rows <= MAX_CELLS


@given(
    image=small_rgba_images(2, 12),
    brightness=st.floats(0.2, 3.0, allow_nan=False, allow_infinity=False),
    contrast=st.floats(0.2, 3.0, allow_nan=False, allow_infinity=False),
    gamma=st.floats(0.2, 3.0, allow_nan=False, allow_infinity=False),
    sharpen=st.floats(0.0, 3.0, allow_nan=False, allow_infinity=False),
)
def test_prop_prepare_preserves_alpha_and_does_not_mutate_input(
    image, brightness, contrast, gamma, sharpen
):
    before = np.array(image, copy=True)
    x = 0
    y = 0
    cw = max(1, image.width - 1)
    ch = max(1, image.height - 1)
    out = prepare(
        image,
        crop=(x, y, cw, ch),
        brightness=brightness,
        contrast=contrast,
        gamma=gamma,
        sharpen=sharpen,
    )
    assert out.size == (cw, ch)
    assert out.mode == "RGBA"
    np.testing.assert_array_equal(np.asarray(image), before)
    np.testing.assert_array_equal(
        np.asarray(out)[:, :, 3], before[y : y + ch, x : x + cw, 3]
    )


@given(
    w=st.integers(1, 14),
    h=st.integers(1, 14),
    seed=st.integers(0, 2**32 - 1),
    tolerance=st.integers(0, 60),
)
def test_prop_remove_border_matches_bfs_oracle(w, h, seed, tolerance):
    rng = np.random.default_rng(seed)
    pixels = rng.integers(0, 256, size=(h, w, 4), dtype=np.uint8)
    mask_bg = rng.random((h, w)) < 0.55
    bg_color = (200, 180, 160)
    pixels[mask_bg, :3] = bg_color
    pixels[:, :, 3] = np.where(rng.random((h, w)) < 0.1, 0, 255)
    im = Image.fromarray(pixels, mode="RGBA")
    result = remove_border(im, tolerance, color=bg_color)

    removable = (
        np.abs(
            pixels[:, :, :3].astype(np.int16) - np.array(bg_color, dtype=np.int16)
        ).max(axis=-1)
        <= tolerance
    ) | (pixels[:, :, 3] == 0)
    expected_alpha = pixels[:, :, 3].copy()
    visited = np.zeros((h, w), dtype=bool)
    queue = deque()
    for y in range(h):
        for x in range(w):
            if (
                (x in (0, w - 1) or y in (0, h - 1))
                and removable[y, x]
                and not visited[y, x]
            ):
                visited[y, x] = True
                queue.append((x, y))
    while queue:
        cx, cy = queue.popleft()
        expected_alpha[cy, cx] = 0
        for nx, ny in ((cx + 1, cy), (cx - 1, cy), (cx, cy + 1), (cx, cy - 1)):
            if (
                0 <= nx < w
                and 0 <= ny < h
                and removable[ny, nx]
                and not visited[ny, nx]
            ):
                visited[ny, nx] = True
                queue.append((nx, ny))
    np.testing.assert_array_equal(np.asarray(result)[:, :, 3], expected_alpha)


@given(
    image=small_rgba_images(2, 10),
    w=st.integers(1, 6),
    h=st.integers(1, 4),
    bg=RGB_ST,
    quality=st.sampled_from(["fast", "balanced", "high"]),
    monochrome=st.booleans(),
)
def test_prop_fidelity_grid_determinism_and_valid_cells(
    image, w, h, bg, quality, monochrome
):
    first = fidelity.render(image, (w, h), bg, quality=quality, monochrome=monochrome)
    second = fidelity.render(image, (w, h), bg, quality=quality, monochrome=monochrome)
    assert first == second
    assert len(first) == h and all(len(row) == w for row in first)
    allowed = set(HIGH_PATTERNS) | {" ", "▀", "▄", "█"}
    for row in first:
        for cell in row:
            assert cell.char in allowed
            for color in (cell.fg, cell.bg):
                if color is not None:
                    assert len(color) == 3 and all(0 <= c <= 255 for c in color)
            if monochrome:
                assert cell.fg is None and cell.bg is None


@given(
    image=small_rgba_images(2, 10),
    w=st.integers(1, 6),
    h=st.integers(1, 4),
    bg=RGB_ST,
    invert=st.booleans(),
    dither=st.sampled_from(["none", "ordered", "floyd-steinberg"]),
    source_color=st.booleans(),
)
def test_prop_classic_grid_determinism_and_allowed_ramp(
    image, w, h, bg, invert, dither, source_color
):
    ramp = classic.RAMPS["classic"]
    first = classic.render(
        image,
        (w, h),
        bg,
        ramp="classic",
        invert=invert,
        dither=dither,
        source_color=source_color,
    )
    second = classic.render(
        image,
        (w, h),
        bg,
        ramp="classic",
        invert=invert,
        dither=dither,
        source_color=source_color,
    )
    assert first == second
    assert len(first) == h and all(len(row) == w for row in first)
    allowed = set(ramp) | {" "}
    for row in first:
        for cell in row:
            assert cell.char in allowed
            if cell.fg is not None:
                assert all(0 <= c <= 255 for c in cell.fg)


@given(rgb=RGB_ST, mode=st.sampled_from(["16", "256"]))
def test_prop_quantize_valid_and_does_not_mutate_shared_palettes(rgb, mode):
    snap16 = _PALETTES["16"].copy()
    snap256 = _PALETTES["256"].copy()
    idx = quantize(rgb, mode)
    if mode == "16":
        assert 0 <= idx < 16
        chosen = ANSI16[idx]
    else:
        assert 16 <= idx < 256
        chosen = ANSI256[idx]
    if len(set(rgb)) == 1:
        assert len(set(chosen)) == 1
    np.testing.assert_array_equal(_PALETTES["16"], snap16)
    np.testing.assert_array_equal(_PALETTES["256"], snap256)


@given(
    drawing=small_drawings(max_rows=4, max_cols=6, allow_ragged=True),
    mode=st.sampled_from(["none", "16", "256", "truecolor"]),
    target=st.sampled_from(["16", "256", "truecolor"]),
)
def test_prop_ansi_serialize_validate_and_limit_colors(drawing, mode, target):
    expected_plain = "\n".join("".join(c.char for c in row) for row in drawing) + "\n"
    styled = serialize(drawing, mode)
    checked, plain = validate(styled)
    assert plain == expected_plain
    downgraded = limit_colors(checked, target)
    _, downgraded_plain = validate(downgraded)
    assert downgraded_plain == expected_plain


@given(text=st.text(max_size=120))
def test_prop_ansi_validate_never_crashes_or_admits_unsafe_controls(text):
    try:
        _, plain = validate(text)
    except ValueError:
        return
    import unicodedata

    assert all(
        ch in "\n\t" or unicodedata.category(ch) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}
        for ch in plain
    )


@given(
    lines=st.lists(
        st.text(
            alphabet=st.characters(
                blacklist_categories=("Cc", "Cs"),
                blacklist_characters="\r\n\ufeff",
            ),
            max_size=30,
        ).filter(lambda line: line not in (START, END)),
        max_size=6,
    ),
    endings=st.lists(st.sampled_from(["\n", "\r\n"]), min_size=6, max_size=6),
    trailing=st.booleans(),
    encoding=st.sampled_from(
        ["utf-8", "utf-8-sig", "utf-16-le", "utf-16-be", "utf-32-le"]
    ),
)
def test_prop_profile_roundtrip_and_idempotence(lines, endings, trailing, encoding):
    body = "".join(
        line + (end if i < len(lines) - 1 or trailing else "")
        for i, (line, end) in enumerate(zip(lines, endings))
    )
    bom_map = {
        "utf-8": b"",
        "utf-8-sig": codecs.BOM_UTF8,
        "utf-16-le": codecs.BOM_UTF16_LE,
        "utf-16-be": codecs.BOM_UTF16_BE,
        "utf-32-le": codecs.BOM_UTF32_LE,
    }
    raw_enc = "utf-8" if encoding == "utf-8-sig" else encoding
    original = bom_map[encoding] + body.encode(raw_enc)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "profile"
        path.write_bytes(original)
        first = profile_change(path, "# managed hook")
        update_profile(first, True, report=False)
        second = profile_change(path, "# managed hook")
        assert second.original == second.updated
        uninstall = profile_change(path, None)
        update_profile(uninstall, True, report=False)
        assert path.read_bytes() == original


@given(
    drawing=small_drawings(max_rows=4, max_cols=6, allow_ragged=True),
    bg=RGB_ST,
    aspect=st.floats(
        min_value=0.25, max_value=2.0, allow_nan=False, allow_infinity=False
    ),
)
def test_prop_exporters_valid_geometry_xml_and_atomic_save(drawing, bg, aspect):
    ink = ink_for(bg)
    h = html(drawing, bg, ink, aspect)
    assert "<script" not in h.lower()
    assert h.startswith("<!doctype html>")

    s = svg(drawing, bg, ink, aspect)
    root = ET.fromstring(s.encode("utf-8"))
    cols = max((len(r) for r in drawing), default=0)
    rows = len(drawing)
    expected_w = max(1, cols) * 8
    expected_h = max(1, rows) * max(2, round(8 / aspect))
    assert root.attrib["viewBox"] == f"0 0 {expected_w} {expected_h}"
    assert "<script" not in s.lower()

    im = raster(drawing, bg, ink, aspect)
    assert im.size == (expected_w, expected_h)

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "out.svg"
        save(out, drawing, bg, "truecolor", cell_aspect=aspect, force=False)
        first_bytes = out.read_bytes()
        with pytest.raises(FileExistsError):
            save(out, drawing, bg, "16", cell_aspect=aspect, force=False)
        assert out.read_bytes() == first_bytes
        save(out, drawing, bg, "16", cell_aspect=aspect, force=True)
        ET.fromstring(out.read_bytes())


@given(
    flag=st.text(
        alphabet=st.characters(
            whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters="-_"
        ),
        min_size=1,
        max_size=12,
    ),
    value=st.text(max_size=16),
)
def test_prop_cli_malformed_args_never_crash_unhandled(flag, value):
    argv = ["convert", "nonexistent_file_for_prop_test.png", f"--{flag}", value]
    try:
        rc = main(argv)
    except SystemExit as exc:
        assert exc.code in (0, 2)
    else:
        assert rc in (0, 1)
