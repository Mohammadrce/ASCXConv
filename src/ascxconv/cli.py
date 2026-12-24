import argparse
import sys
from pathlib import Path

from . import __version__

COLORS = ("auto", "none", "truecolor", "256", "16")
SHELLS = ("powershell", "pwsh", "cmd", "bash", "zsh", "fish")


def render_options(parser, *, text=False):
    parser.add_argument(
        "--width",
        type=int,
        help="Columns (80 by default for redirected output and files)",
    )
    parser.add_argument("--height", type=int, help="Maximum rows")
    parser.add_argument(
        "--fit",
        choices=["contain"],
        default="contain",
        help="Resize fit mode (contain)",
    )
    parser.add_argument(
        "--cell-aspect",
        type=float,
        default=0.5,
        help="Physical cell width divided by height",
    )
    parser.add_argument("--background", default="dark", help="dark, light, or #RRGGBB")
    parser.add_argument("--layout", choices=["art", "card"], default="art")
    parser.add_argument(
        "--matte",
        choices=["auto", "keep"],
        help="Blend a flat backdrop into the terminal (image/card)",
    )
    parser.add_argument(
        "--title",
        help="Optional card title (card layout; up to 40 printable ASCII characters)",
    )
    parser.add_argument("--color", choices=COLORS, default="auto")
    parser.add_argument(
        "--foreground", help="Fixed classic or text ink in #RRGGBB format"
    )
    parser.add_argument("--mode", choices=["classic", "fidelity"], default="fidelity")
    parser.add_argument(
        "--quality", choices=["fast", "balanced", "high"], default="balanced"
    )
    parser.add_argument(
        "--ramp",
        default="classic",
        help="Classic mode ramp: minimal, classic, dense, or custom printable ASCII",
    )
    parser.add_argument(
        "--invert", action="store_true", help="Invert brightness mapping (classic mode)"
    )
    parser.add_argument(
        "--source-color",
        action="store_true",
        help="Color classic glyphs using source RGB (classic mode)",
    )
    parser.add_argument(
        "--dither",
        choices=["none", "ordered", "floyd-steinberg"],
        default="none",
        help="Classic mode dithering",
    )
    if not text:
        parser.add_argument("--crop", type=int, nargs=4, metavar=("X", "Y", "W", "H"))
        parser.add_argument("--remove-bg", choices=["auto"])
        parser.add_argument("--tolerance", type=int, default=20)
        for setting, default in (
            ("brightness", 1),
            ("contrast", 1),
            ("gamma", 1),
            ("sharpen", 0),
        ):
            parser.add_argument("--" + setting, type=float, default=default)


def text_options(parser):
    parser.add_argument("--font", default="slant")
    parser.add_argument("--align", choices=["left", "center", "right"], default="left")
    parser.add_argument(
        "--font-file",
        type=Path,
        help="Rasterize using a local font, with shaping when available",
    )


def output_options(parser):
    parser.add_argument(
        "-o", "--output", type=Path, help="Export as .txt, .ansi, .html, .png, or .svg"
    )
    parser.add_argument(
        "--force", action="store_true", help="Replace an existing export"
    )


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, allow_abbrev=False, **kwargs)


def parser():
    root = Parser(prog="ascx", description="Offline image and text character art")
    root.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = root.add_subparsers(dest="command")
    for name in ("convert", "logo"):
        sub = commands.add_parser(
            name, help=f"Render a local {'image' if name == 'convert' else 'logo'}"
        )
        sub.add_argument("input", type=Path)
        render_options(sub)
        output_options(sub)
        if name == "logo":
            sub.set_defaults(quality="high")
    sub = commands.add_parser(
        "batch", help="Convert multiple images or directories into one output folder"
    )
    sub.add_argument(
        "inputs",
        type=Path,
        nargs="+",
        help="One or more image files or directories",
    )
    sub.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Destination directory for exported files",
    )
    sub.add_argument(
        "--format",
        "-f",
        choices=["txt", "ansi", "html", "png", "svg"],
        required=True,
        help="Output format for all converted files",
    )
    sub.add_argument(
        "--recursive",
        "-r",
        action="store_true",
        help="Recurse into subdirectories (symlinks to directories are not followed)",
    )
    sub.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=1,
        help="Worker threads (1 to 16; default: 1)",
    )
    sub.add_argument(
        "--force", action="store_true", help="Replace existing destination files"
    )
    sub.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and print planned outputs without writing files",
    )
    sub.add_argument(
        "--fail-fast",
        action="store_true",
        help="Stop starting new conversions after the first error",
    )
    render_options(sub)
    sub = commands.add_parser(
        "text", help="Render a FIGlet banner or shaped raster text"
    )
    sub.add_argument("content")
    text_options(sub)
    render_options(sub, text=True)
    output_options(sub)
    sub = commands.add_parser("show", help="Safely display an ANSI artwork file")
    sub.add_argument("input", type=Path)
    sub.add_argument("--color", choices=COLORS, default="auto")
    commands.add_parser("doctor", help="Show terminal capabilities")
    startup = commands.add_parser("startup", help="Manage cached shell artwork")
    actions = startup.add_subparsers(dest="action", required=True)
    install = actions.add_parser("install")
    preview = actions.add_parser("preview", help="Preview or export the startup card")
    for sub in (install, preview):
        sub.add_argument("input", type=Path, nargs="?")
        kind = sub.add_mutually_exclusive_group()
        kind.add_argument("--text", dest="content")
        kind.add_argument("--logo", action="store_true")
        render_options(sub)
        text_options(sub)
        sub.set_defaults(output=None, quality=None, layout="card")
    preview.add_argument(
        "--shell", choices=SHELLS, default="cmd" if sys.platform == "win32" else "bash"
    )
    preview.add_argument(
        "--size", choices=["auto", "small", "medium", "large"], default="auto"
    )
    output_options(preview)
    for sub in (install, actions.add_parser("uninstall")):
        sub.add_argument("--shell", choices=SHELLS, required=True)
        sub.add_argument("--apply", action="store_true")
        sub.add_argument(
            "--autorun",
            action="store_true",
            help="Explicitly opt into per-user CMD AutoRun",
        )
        sub.add_argument(
            "--terminal-profile",
            action="store_true",
            help="Use a dedicated Windows Terminal PowerShell profile",
        )
    actions.add_parser("status")
    return root


def image_for(args, bg, foreground=None):
    from .export import ink_for
    from .image import load_image, prepare
    from .presentation import matte
    from .text import raster_text

    content = getattr(args, "content", None)
    if content is not None:
        return raster_text(
            content, args.font_file, args.align, foreground or ink_for(bg)
        )
    image = prepare(
        load_image(args.input),
        crop=args.crop,
        remove_bg=args.remove_bg == "auto",
        tolerance=args.tolerance,
        brightness=args.brightness,
        contrast=args.contrast,
        gamma=args.gamma,
        sharpen=args.sharpen,
    )
    if getattr(args, "matte", None) == "auto" or (
        args.layout == "card" and args.matte is None
    ):
        return matte(image)
    return image


def resolve_quality(args):
    quality = getattr(args, "quality", None)
    if quality is not None:
        return quality
    if getattr(args, "logo", False) or getattr(args, "command", None) == "logo":
        return "high"
    return "balanced"


def drawing_for(
    args, bg, color, width, height, *, fallback=False, image=None, title=None
):
    from .colors import background
    from .geometry import dimensions, validate_drawing, validate_grid
    from .presentation import HEADER_ROWS, PADDING, card
    from .render import classic, fidelity
    from .text import banner

    req_width, req_height = width, height
    foreground = background(args.foreground) if args.foreground else None
    decorate = (
        args.layout == "card"
        and (width is None or width >= 15)
        and (height is None or height >= 5)
    )
    title_text = title if title is not None else (args.title or "ASCXConv")
    if decorate:
        width = (width if width is not None else 64) - PADDING
        height = (height if height is not None else 21) - HEADER_ROWS
    content = getattr(args, "content", None)
    if content is not None and not args.font_file:
        drawing = banner(
            content,
            args.font,
            args.align,
            width if width is not None else 80,
            foreground if color != "none" else None,
        )
        if height is not None and len(drawing) > height:
            raise ValueError(
                "Text exceeds available rows; choose a smaller font or wider output"
            )
    else:
        if image is None:
            image = image_for(args, bg, foreground)
        size = dimensions(image.size, width, height, args.cell_aspect)
        if decorate:
            final_cols = PADDING + max(size[0], min(len(title_text), width))
            final_rows = size[1] + HEADER_ROWS
            validate_grid(final_cols, final_rows)
        if args.mode == "classic" or fallback:
            drawing = classic.render(
                image,
                size,
                bg,
                ramp=args.ramp,
                invert=args.invert,
                dither=args.dither,
                source_color=color != "none"
                and (args.source_color or decorate and not fallback),
                foreground=foreground if color != "none" else None,
            )
        else:
            drawing = fidelity.render(
                image,
                size,
                bg,
                quality=resolve_quality(args),
                monochrome=color == "none",
            )
    if decorate:
        result = card(
            drawing,
            title_text,
            bg=bg,
            color=color != "none" and not fallback,
            width=width,
        )
        validate_drawing(result, max_width=req_width, max_height=req_height)
        return result
    validate_drawing(drawing, max_width=req_width, max_height=req_height)
    return drawing


def convert(args):
    from .colors import background
    from .export import FORMATS, save
    from .geometry import validate_bounds
    from .render.ansi import serialize
    from .terminal import (
        bounds,
        color_mode,
        preview_bounds,
        unicode_output,
        virtual_terminal,
    )

    bg = background(args.background)
    validate_bounds(args.width, args.height, args.cell_aspect)
    if args.output:
        ext = args.output.suffix.lower()
        if ext not in FORMATS:
            raise ValueError("Choose a .txt, .ansi, .html, .png, or .svg output file")
        check_output_path(args)
        if not args.force and args.output.exists():
            raise FileExistsError(
                f"Output file already exists: {args.output} (use --force to replace)"
            )
        color = args.color
        if ext == ".txt":
            color = "none"
        elif color == "auto":
            color = "truecolor"
        drawing = drawing_for(args, bg, color, args.width, args.height)
        save(
            args.output,
            drawing,
            bg,
            color,
            cell_aspect=args.cell_aspect,
            force=args.force,
        )
        return
    tty = sys.stdout.isatty()
    layout_bounds = preview_bounds if args.layout == "card" else bounds
    width, height = layout_bounds() if tty else (None, None)
    if args.width is not None:
        width = min(args.width, width) if tty else args.width
    if args.height is not None:
        height = min(args.height, height) if tty else args.height
    with virtual_terminal() as vt:
        color = color_mode(args.color) if vt else "none"
        drawing = drawing_for(
            args,
            bg,
            color,
            width,
            height,
            fallback=not vt or not unicode_output() or (tty and _dumb()),
        )
        sys.stdout.write(serialize(drawing, color))


def check_output_path(args):
    target = args.output.resolve()
    for source in (getattr(args, "input", None), getattr(args, "font_file", None)):
        if source is not None and source.resolve() == target:
            raise ValueError("The export path must differ from the input path")


def _dumb():
    import os

    return os.environ.get("TERM") == "dumb"


def show(args):
    from .render.ansi import limit_colors, validate
    from .terminal import color_mode, virtual_terminal

    with args.input.open("rb") as source:
        data = source.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("Artwork exceeds the 16 MiB display limit")
    styled, plain = validate(data.decode("utf-8-sig"))
    encoding = sys.stdout.encoding or "ascii"
    with virtual_terminal() as vt:
        mode = color_mode(args.color) if vt else "none"
        use_color = mode != "none"
        output = limit_colors(styled, mode) if use_color else plain
        print(output.encode(encoding, "replace").decode(encoding), end="")
        if use_color and "\x1b" in styled:
            print("\x1b[0m", end="")
        if not output.endswith("\n"):
            print()


def doctor():
    from PIL import features

    from .terminal import bounds, color_mode, unicode_output, virtual_terminal

    with virtual_terminal() as vt:
        print(
            f"ASCXConv {__version__} / Python {sys.version.split()[0]} / {sys.platform}"
        )
        print(
            f"Color: {color_mode() if vt else 'none'} | VT: {vt} | Unicode: {unicode_output()}"
        )
        print(
            f"Preview bounds: {bounds()[0]} x {bounds()[1]} | RTL shaping: {features.check_feature('raqm')}"
        )


def main(argv=None):
    root = parser()
    args = root.parse_args(argv)
    try:
        if args.command in ("convert", "logo", "text"):
            convert(args)
        elif args.command == "batch":
            from .batch import run_batch

            return run_batch(args)
        elif args.command == "show":
            show(args)
        elif args.command == "doctor":
            doctor()
        elif args.command == "startup":
            from .startup.manager import dispatch

            dispatch(args)
        elif sys.stdin.isatty() and sys.stdout.isatty():
            from .interactive import run

            run()
        else:
            root.print_help()
        sys.stdout.flush()
    except BrokenPipeError:
        # لوله بسته شده. موقع خروج دوباره روی stdout ننویس.
        import os

        try:
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 1
    except (OSError, ValueError) as exc:
        print(f"ascx: {str(exc)!r}", file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt):
        return 130
    return 0
