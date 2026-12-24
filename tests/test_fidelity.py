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


def _oracle_high_cell(cell_pixels):
    import numpy as np

    from ascxconv.colors import LINEAR, LUMA, srgb
    from ascxconv.render.fidelity import _basis

    chars, masks, _, _ = _basis("high")
    vals = LINEAR[cell_pixels].astype(np.float64)  # (32, 3)
    luma = LUMA.astype(np.float64)
    best_score = float("inf")
    best_idx = 0
    best_fg = np.zeros(3)
    best_bg = np.zeros(3)
    for idx, mask in enumerate(masks):
        m = mask.astype(np.float64)  # (32,)
        m_inv = 1.0 - m
        a11 = float((m * m).sum())
        a22 = float((m_inv * m_inv).sum())
        a12 = float((m * m_inv).sum())
        fg_c = np.empty(3)
        bg_c = np.empty(3)
        err_c = np.empty(3)
        for ch in range(3):
            y = vals[:, ch]
            b1 = float((m * y).sum())
            b2 = float((m_inv * y).sum())
            cands = []
            det = a11 * a22 - a12 * a12
            if det > 1e-12:
                f0 = (a22 * b1 - a12 * b2) / det
                g0 = (a11 * b2 - a12 * b1) / det
                cands.append(
                    (float(np.clip(f0, 0.0, 1.0)), float(np.clip(g0, 0.0, 1.0)))
                )
            else:
                mean_y = float(y.mean())
                cands.append((mean_y, mean_y))
            for edge in (0.0, 1.0):
                if a11 > 1e-12:
                    cands.append(
                        (float(np.clip((b1 - edge * a12) / a11, 0.0, 1.0)), edge)
                    )
                if a22 > 1e-12:
                    cands.append(
                        (edge, float(np.clip((b2 - edge * a12) / a22, 0.0, 1.0)))
                    )
            best_ch_err = float("inf")
            best_pair = (0.0, 0.0)
            for f_v, g_v in cands:
                diff = g_v + m * (f_v - g_v) - y
                e = float((diff * diff).sum())
                if e < best_ch_err:
                    best_ch_err = e
                    best_pair = (f_v, g_v)
            fg_c[ch], bg_c[ch], err_c[ch] = best_pair[0], best_pair[1], best_ch_err
        total = round(float(err_c @ luma), 7)
        if total < best_score:
            best_score = total
            best_idx = idx
            best_fg, best_bg = fg_c, bg_c
    return (
        chars[best_idx],
        tuple(int(v) for v in np.rint(srgb(best_fg) * 255)),
        tuple(int(v) for v in np.rint(srgb(best_bg) * 255)),
        best_score,
    )


def test_high_matches_independent_constrained_least_squares_oracle():
    import numpy as np

    from ascxconv.colors import LINEAR, LUMA

    rng = np.random.default_rng(2026)
    blocks = [
        np.full((8, 4, 3), 0, dtype=np.uint8),
        np.full((8, 4, 3), 255, dtype=np.uint8),
        np.full((8, 4, 3), [12, 128, 240], dtype=np.uint8),
    ]
    edge = np.zeros((8, 4, 3), dtype=np.uint8)
    edge[:4, :2] = (255, 20, 10)
    edge[4:, 2:] = (10, 240, 255)
    blocks.append(edge)
    for _ in range(8):
        blocks.append(rng.integers(0, 256, size=(8, 4, 3), dtype=np.uint8))

    strip = np.concatenate(blocks, axis=1)
    rgba = np.concatenate(
        [strip, np.full((8, strip.shape[1], 1), 255, dtype=np.uint8)], axis=2
    )
    drawing = render(
        Image.fromarray(rgba, mode="RGBA"), (len(blocks), 1), (0, 0, 0), quality="high"
    )
    luma = LUMA.astype(np.float64)
    for idx, block in enumerate(blocks):
        cell = drawing[0][idx]
        _, _, _, oracle_err = _oracle_high_cell(block.reshape(32, 3))
        bg_lin = LINEAR[list(cell.bg or (0, 0, 0))].astype(np.float64)
        fg_lin = LINEAR[list(cell.fg or (255, 255, 255))].astype(np.float64)
        m = mask_for(cell.char).reshape(32, 1).astype(np.float64)
        recon = bg_lin + m * (fg_lin - bg_lin)
        actual_err = float(
            (
                ((recon - LINEAR[block.reshape(32, 3)].astype(np.float64)) ** 2).sum(
                    axis=0
                )
            )
            @ luma
        )
        assert actual_err <= oracle_err + 0.005, (idx, actual_err, oracle_err)
