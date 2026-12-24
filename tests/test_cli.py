from io import StringIO
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from ascxconv.cli import main
from ascxconv.render.ansi import validate
from ascxconv.terminal import color_mode


@pytest.fixture
def artwork(tmp_path):
    path = tmp_path / "لوگو space.png"
    image = Image.new("RGBA", (90, 30))
    ImageDraw.Draw(image).rectangle((25, 4, 60, 25), fill="red")
    image.save(path)
    return path


@pytest.mark.parametrize("ext", [".txt", ".ansi", ".html", ".png"])
def test_exports(artwork, tmp_path, ext):
    path = tmp_path / ("image art" + ext)
    args = ["logo", str(artwork), "--width", "30", "--output", str(path)]
    assert main(args) == 0
    data = path.read_bytes()
    assert main(args) == 1
    assert path.read_bytes() == data
    if ext == ".txt":
        assert b"\x1b" not in data and len(data.decode().splitlines()) == 5
    elif ext == ".ansi":
        assert b"\x1b[" in data
        validate(data.decode())
    elif ext == ".html":
        assert b"<pre " in data and b"background:#" in data
    else:
        with Image.open(path) as preview:
            assert preview.size == (240, 80)
            assert preview.getpixel((0, 0)) == (0, 0, 0)
            assert preview.getpixel((120, 40)) == (255, 0, 0)


@pytest.mark.parametrize("quality", ["fast", "balanced", "high"])
def test_fire_preview_keeps_warm_colors(tmp_path, quality):
    source = Path(__file__).resolve().parents[1] / "examples" / "fire.png"
    output = tmp_path / "fire.png"
    assert (
        main(
            [
                "convert",
                str(source),
                "--quality",
                quality,
                "--width",
                "32",
                "-o",
                str(output),
            ]
        )
        == 0
    )
    with Image.open(output) as image:
        assert image.size == (256, 256)
        assert any(
            red > 160 and red > green > blue
            for _, (red, green, blue) in image.getcolors(65536)
        )


def test_redirected_and_forced_color(artwork, capsys):
    assert color_mode(stream=StringIO()) == "none"
    assert main(["convert", str(artwork), "--width", "20"]) == 0
    assert "\x1b" not in capsys.readouterr().out
    assert main(["convert", str(artwork), "--width", "20", "--color", "truecolor"]) == 0
    assert "\x1b[" in capsys.readouterr().out


def test_terminal_ascii_fallback(artwork, capsys, monkeypatch):
    monkeypatch.setattr("ascxconv.terminal.unicode_output", lambda: False)
    assert main(["convert", str(artwork), "--width", "20"]) == 0
    assert capsys.readouterr().out.isascii()


def test_show_validation(tmp_path, capsys):
    source = tmp_path / "bad.ansi"
    source.write_text("\x1b]52;evil", encoding="utf-8")
    assert main(["show", str(source)]) == 1
    assert not capsys.readouterr().out


def test_text(capsys):
    assert main(["text", "OLDRCE", "--font", "slant"]) == 0
    output = capsys.readouterr().out
    assert output.isascii() and len(output.splitlines()) > 1
    assert main(["text", "سلام"]) == 1
    assert "font-file" in capsys.readouterr().err


def test_cli_argument_error():
    with pytest.raises(SystemExit) as exc:
        main(["convert", "missing.png", "--width", "wide"])
    assert exc.value.code == 2


def test_interactive_menu(artwork, capsys, monkeypatch):
    responses = iter(["1", str(artwork), "v", "", "6"])
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    from ascxconv.interactive import run

    monkeypatch.setattr("ascxconv.interactive.preferences", dict)
    run()
    output = capsys.readouterr().out
    assert "Convert image" in output and "| ASCXConv" in output


def test_adjustment_cannot_write_files():
    from ascxconv.interactive import adjustment

    with pytest.raises(ValueError, match="unrecognized arguments"):
        adjustment("convert", "--output unwanted.png --force")
    args, layout = adjustment("convert", '--title="A card title" --layout art')
    assert args[0] == "--title=A card title"
    assert layout == "art"


def test_invalid_aspect_fails_for_figlet_and_startup(capsys):
    assert main(["text", "Hello", "--cell-aspect", "nan"]) == 1
    assert main(["startup", "preview", "--text", "Hello", "--cell-aspect", "nan"]) == 1
    assert capsys.readouterr().err.count("Cell aspect") == 2


@pytest.mark.parametrize(
    "args",
    [
        ["convert", "image.png", "--for"],
        ["startup", "uninstall", "--shell", "cmd", "--ap"],
    ],
)
def test_write_options_need_the_full_flag(args):
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2


def test_logo_quality_parity_across_direct_and_startup(tmp_path):
    from ascxconv.cli import parser
    from ascxconv.startup import manager
    from ascxconv.startup.manager import artwork_source

    img = tmp_path / "logo.png"
    Image.new("RGBA", (32, 32), (200, 30, 30, 255)).save(img)
    p = parser()
    assert p.parse_args(["logo", str(img)]).quality == "high"

    sp_default = p.parse_args(["startup", "preview", str(img), "--logo"])
    sp_before = sp_default.quality
    artwork_source(sp_default)
    assert sp_default.quality == sp_before
    assert manager.resolve_quality(sp_default) == "high"

    sp_override = p.parse_args(
        ["startup", "preview", str(img), "--logo", "--quality", "fast"]
    )
    assert manager.resolve_quality(sp_override) == "fast"
    assert (
        manager.resolve_quality(p.parse_args(["startup", "preview", str(img)]))
        == "balanced"
    )


def test_interactive_logo_quality_layout_propagation_and_recovery(
    tmp_path, monkeypatch, capsys
):
    from ascxconv import interactive

    img = tmp_path / "my logo.png"
    Image.new("RGBA", (32, 32), (200, 30, 30, 255)).save(img)
    seen_convert = []
    seen_startup = []

    def fake_convert(args):
        if args.width == 9999:
            raise ValueError("Width and height must be between 1 and 2000")
        seen_convert.append((args.command, args.quality, args.layout, args.width))

    def fake_startup(command, *, preview_command=None):
        seen_startup.append((command, preview_command))
        return True

    monkeypatch.setattr(interactive, "preferences", dict)
    monkeypatch.setattr(interactive, "convert", fake_convert)
    monkeypatch.setattr(interactive, "startup", fake_startup)
    responses = iter(
        [str(img), "a", "--width 40", "a", "--width 9999", "v", "t", "bash"]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(responses))
    interactive.artwork("logo")

    assert seen_convert[0] == ("logo", "high", "card", None)
    assert seen_convert[-1] == ("logo", "high", "art", 40)
    assert len(seen_startup) == 1
    install_cmd, preview_cmd = seen_startup[0]
    assert (
        "--layout" in install_cmd and "art" in install_cmd and "--logo" in install_cmd
    )
    assert "--layout" in preview_cmd and "art" in preview_cmd
    assert "Width and height" in capsys.readouterr().err


def test_card_enforces_final_cell_budget():
    from ascxconv.cli import drawing_for, parser
    from ascxconv.geometry import MAX_CELLS, MAX_SIDE

    img = Image.new("RGBA", (400, 500), (100, 100, 100, 255))
    over = parser().parse_args(
        [
            "convert",
            "dummy.png",
            "--width",
            "403",
            "--height",
            "252",
            "--cell-aspect",
            "0.5",
            "--layout",
            "card",
            "--mode",
            "classic",
        ]
    )
    with pytest.raises(ValueError, match="100,000"):
        drawing_for(over, (0, 0, 0), "none", over.width, over.height, image=img)

    within = parser().parse_args(
        [
            "convert",
            "dummy.png",
            "--width",
            "399",
            "--height",
            "250",
            "--cell-aspect",
            "0.5",
            "--layout",
            "card",
            "--mode",
            "classic",
        ]
    )
    drawing = drawing_for(
        within, (0, 0, 0), "none", within.width, within.height, image=img
    )
    rows = len(drawing)
    cols = max(len(r) for r in drawing)
    assert rows <= 250 and cols <= 399
    assert cols <= MAX_SIDE and rows <= MAX_SIDE and cols * rows <= MAX_CELLS


def test_show_handles_utf8_bom_and_ascii_fallback(tmp_path, capsys, monkeypatch):
    import codecs
    import sys

    art = tmp_path / "bom.ansi"
    art.write_bytes(codecs.BOM_UTF8 + "\x1b[31m▀OK\x1b[0m\n".encode())
    assert main(["show", str(art), "--color", "none"]) == 0
    assert "▀OK" in capsys.readouterr().out

    class AsciiOut(StringIO):
        encoding = "ascii"

        def isatty(self):
            return False

    fake_out = AsciiOut()
    monkeypatch.setattr(sys, "stdout", fake_out)
    assert main(["show", str(art), "--color", "none"]) == 0
    assert "OK" in fake_out.getvalue()

    bad = tmp_path / "bad_utf8.ansi"
    bad.write_bytes(b"\xff\xfe\xfa")
    assert main(["show", str(bad)]) == 1
