import argparse
import os
import shlex
import sys

from .cli import convert, doctor, parser, render_options, text_options
from .config import preferences, set_background
from .startup.manager import dispatch
from .terminal import color_mode


def heading(title):
    if color_mode() != "none":
        try:
            from rich.console import Console
            from rich.text import Text

            Console().print(Text(title, style="bold #56dfad"), highlight=False)
            return
        except ImportError:
            pass
    print(title)


def arguments(items):
    try:
        return parser().parse_args(items)
    except SystemExit as exc:
        if exc.code:
            raise ValueError("Check the entered options") from None
        return None


class RenderOptions(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def adjustment(kind, options):
    lexer = shlex.shlex(options, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if os.name == "nt":
        lexer.escape = ""
    tokens = list(lexer)
    settings = RenderOptions(add_help=False, allow_abbrev=False)
    render_options(settings, text=kind == "text")
    if kind == "text":
        text_options(settings)
    settings.set_defaults(layout=None)
    return tokens, settings.parse_args(tokens).layout


def artwork(kind):
    bg = preferences().get("background", "dark")
    source = input("Text: " if kind == "text" else "Image path: ").strip().strip('"')
    if not source:
        return
    settings = ["--background", bg]
    layout = "card"
    needs_render = True
    while True:
        args = arguments([kind, *settings, "--layout", layout, "--", source])
        if args is None:
            return
        if needs_render:
            convert(args)
            needs_render = False
        action = (
            input(
                "[s] Export  [t] Startup  [a] Adjust  [v] Toggle card/full  [Enter] Back: "
            )
            .strip()
            .lower()
        )
        if action == "s":
            path = (
                input("Output path (.txt, .ansi, .html, .png, .svg): ")
                .strip()
                .strip('"')
            )
            if path:
                try:
                    export = arguments(
                        [
                            kind,
                            *settings,
                            "--layout",
                            layout,
                            "--output",
                            path,
                            "--",
                            source,
                        ]
                    )
                    if export:
                        convert(export)
                        print(f"Saved {path!a}")
                except (OSError, ValueError) as exc:
                    print(f"ascx: {str(exc)!r}", file=sys.stderr)
        elif action == "a":
            options = input(
                "Rendering options (e.g. --width 50 --quality high --matte keep): "
            ).strip()
            try:
                tokens, selected_layout = adjustment(kind, options)
                candidate_settings = ["--background", bg, *tokens]
                candidate_layout = selected_layout or layout
                candidate_args = arguments(
                    [
                        kind,
                        *candidate_settings,
                        "--layout",
                        candidate_layout,
                        "--",
                        source,
                    ]
                )
                if candidate_args is None:
                    continue
                convert(candidate_args)
            except (OSError, ValueError) as exc:
                print(f"ascx: {str(exc)!r}", file=sys.stderr)
                continue
            settings = candidate_settings
            layout = candidate_layout
        elif action == "v":
            layout = "art" if args.layout == "card" else "card"
            needs_render = True
        elif action == "t":
            default = "cmd" if os.name == "nt" else "bash"
            shell = (
                input(
                    f"Shell [Enter for {default}; cmd, powershell, pwsh, bash, zsh, fish]: "
                ).strip()
                or default
            )
            command = ["--shell", shell, *settings, "--layout", layout]
            if kind == "logo":
                command.append("--logo")
            command += [f"--text={source}"] if kind == "text" else ["--", source]
            try:
                applied = startup(
                    ["startup", "install", *command],
                    preview_command=["startup", "preview", *command],
                )
            except (OSError, ValueError) as exc:
                print(f"ascx: {str(exc)!r}", file=sys.stderr)
                continue
            if applied:
                return
        else:
            return


def startup(command, *, preview_command=None):
    args = arguments(command)
    if args is None:
        return False
    if preview_command:
        preview = arguments(preview_command)
        if preview is None:
            return False
        dispatch(preview)
    dispatch(args)
    if (
        args.action != "status"
        and input("Apply this change? [y/N]: ").lower().strip() == "y"
    ):
        args.apply = True
        dispatch(args)
        return True
    return False


def startup_menu():
    action = input("[i] Install  [u] Uninstall  [s] Status: ").lower().strip()
    if action == "s":
        startup(["startup", "status"])
    elif action == "i":
        kind = input("[i] Image  [l] Logo  [t] Text: ").strip().lower()
        if kind in {"i", "l", "t"}:
            artwork({"i": "convert", "l": "logo", "t": "text"}[kind])
    elif action == "u":
        shell = input("Shell: ").strip()
        startup(["startup", "uninstall", "--shell", shell])


def run():
    while True:
        heading("ASCXConv")
        print(
            "1. Convert image\n2. Convert logo\n3. Create text art\n4. Startup manager\n"
            "5. Settings and diagnostics\n6. Exit"
        )
        option = input("> ").strip()
        try:
            if option in ("1", "2", "3"):
                artwork({"1": "convert", "2": "logo", "3": "text"}[option])
            elif option == "4":
                startup_menu()
            elif option == "5":
                doctor()
                value = input("Background [dark/light, Enter to keep]: ").strip()
                if value in ("dark", "light"):
                    set_background(value)
            elif option == "6":
                return
        except (OSError, ValueError) as exc:
            print(f"ascx: {str(exc)!r}", file=sys.stderr)
