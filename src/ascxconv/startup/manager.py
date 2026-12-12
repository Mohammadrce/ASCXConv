import difflib
import locale
import os
import re
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from ..config import atomic_write, config_dir, startup_lock

START = "# >>> ASCXConv managed startup >>>"
END = "# <<< ASCXConv managed startup <<<"
BLOCK = re.compile(
    r"(?:\r?\n)?^" + re.escape(START) + r"\r?\n.*?^" + re.escape(END) + r"\r?\n",
    re.MULTILINE | re.DOTALL,
)
VARIANTS = {"small": (36, 11), "medium": (56, 16), "large": (74, 21)}
FORMATS = (".txt", ".ansi", ".ansi256")
TITLES = {
    "cmd": "Command Prompt",
    "powershell": "Windows PowerShell",
    "pwsh": "PowerShell",
    "bash": "Bash",
    "zsh": "Zsh",
    "fish": "Fish",
}


@dataclass(frozen=True)
class Profile:
    path: Path
    original: bytes
    updated: bytes
    before: str
    after: str
    existed: bool


def profile_change(path, hook, *, windows_ps=False):
    path = path.resolve()
    try:
        original = path.read_bytes()
        existed = True
    except FileNotFoundError:
        original = b""
        existed = False
    if original.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        encoding = "utf-32"
    elif original.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16-be" if original.startswith(b"\xfe\xff") else "utf-16-le"
    elif original.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif windows_ps:
        encoding = locale.getencoding()
    else:
        encoding = "utf-8"
    errors = (
        "strict" if encoding.startswith(("utf-16", "utf-32")) else "surrogateescape"
    )
    if encoding == "utf-32":
        encoding = "utf-32-le" if original.startswith(b"\xff\xfe") else "utf-32-be"
    before = original.decode(encoding, errors)
    bom = "\ufeff" if before.startswith("\ufeff") else ""
    contents = before.removeprefix(bom)
    matches = list(BLOCK.finditer(contents))
    starts = re.findall("^" + re.escape(START) + r"\r?$", contents, re.MULTILINE)
    ends = re.findall("^" + re.escape(END) + r"\r?$", contents, re.MULTILINE)
    if len(matches) != len(starts) or len(matches) != len(ends) or len(matches) > 1:
        raise ValueError(
            "Startup profile has incomplete or duplicated ASCXConv markers"
        )
    newline = "\r\n" if "\r\n" in contents or (not contents and windows_ps) else "\n"
    section = newline.join([START, *(hook or "").splitlines(), END, ""])
    if matches:
        match = matches[0]
        prefix = contents[: match.start()]
        suffix = contents[match.end() :]
        if hook:
            after = prefix + (newline if prefix else "") + section + suffix
        else:
            if suffix and prefix and not prefix.endswith(("\n", "\r")):
                prefix += newline
            after = prefix + suffix
    elif hook:
        after = contents + (newline if contents else "") + section
    else:
        after = contents
    after = bom + after
    return Profile(
        path, original, after.encode(encoding, errors), before, after, existed
    )


def update_profile(change, apply, *, report=True):
    if report:
        print(ascii(str(change.path)))
    if change.original == change.updated:
        if report:
            print("  No profile changes.")
        return
    if report:
        for line in difflib.unified_diff(
            change.before.splitlines(),
            change.after.splitlines(),
            fromfile="current",
            tofile="proposed",
            lineterm="",
        ):
            print(line.encode("unicode_escape").decode("ascii"))
    if apply:
        change.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            current = change.path.read_bytes()
        except FileNotFoundError:
            current = None
        if current != (change.original if change.existed else None):
            raise ValueError("The shell profile changed after planning; retry")
        if change.existed:
            backup = change.path.with_name(
                f"{change.path.name}.ascxconv-{time.time_ns()}.bak"
            )
            atomic_write(backup, change.original, overwrite=False)
        atomic_write(change.path, change.updated, overwrite=change.existed)


def artwork_source(args):
    from ..cli import image_for
    from ..colors import background
    from ..geometry import validate_bounds

    if bool(args.input) == (args.content is not None):
        raise ValueError("Specify one image path or --text")
    if args.logo and args.content is not None:
        raise ValueError("--logo requires an image path")
    args.quality = args.quality or "balanced"
    if args.title is None:
        args.title = TITLES[args.shell]
    validate_bounds(args.width, args.height, args.cell_aspect)
    bg = background(args.background)
    fg = background(args.foreground) if args.foreground else None
    image = image_for(args, bg, fg) if args.input or args.font_file else None
    return bg, image


def art_for(args, bg, image, mode, size):
    from ..cli import drawing_for

    cols, rows = size
    cols = min(args.width, cols) if args.width is not None else cols
    rows = min(args.height, rows) if args.height is not None else rows
    art = drawing_for(args, bg, mode, cols, rows, fallback=mode == "none", image=image)
    if len(art) > rows or any(len(row) > cols for row in art):
        raise ValueError("Startup artwork exceeds its available space")
    return art


def artworks(args):
    from ..render.ansi import serialize

    bg, image = artwork_source(args)
    color = "truecolor" if args.color == "auto" else args.color
    files = {}
    for name, size in VARIANTS.items():
        plain = art_for(args, bg, image, "none", size)
        art = plain if color == "none" else art_for(args, bg, image, color, size)
        files[name + ".txt"] = serialize(plain).encode("ascii")
        files[name + ".ansi"] = serialize(art, color).encode("utf-8")
        files[name + ".ansi256"] = serialize(
            art, "256" if color == "truecolor" else color
        ).encode("utf-8")
    return files


def preview(args):
    import sys

    from ..cli import check_output_path
    from ..export import save
    from ..render.ansi import serialize
    from ..terminal import bounds, color_mode, unicode_output, virtual_terminal

    if args.output:
        check_output_path(args)
    bg, image = artwork_source(args)
    tty = sys.stdout.isatty() and not args.output
    width, height = bounds(reserve_rows=3) if tty else VARIANTS["large"]
    name = "medium" if args.size == "auto" else args.size
    if tty and args.size == "auto":
        for variant, (cols, rows) in reversed(VARIANTS.items()):
            if cols <= width and rows <= height:
                name = variant
                break
        else:
            cols, rows = VARIANTS["small"]
            print(
                f"Startup artwork needs at least {cols + 1} columns and {rows + 3} rows."
            )
            return
    cols, rows = VARIANTS[name]
    size = min(cols, width), min(rows, height)
    with virtual_terminal() as vt:
        if args.output:
            color = "none" if args.output.suffix.lower() == ".txt" else args.color
            color = "truecolor" if color == "auto" else color
        else:
            color = (
                color_mode("auto" if tty else args.color)
                if vt and unicode_output()
                else "none"
            )
            if tty and color == "16":
                color = (
                    "256"
                    if os.name == "nt" and args.shell in ("cmd", "powershell", "pwsh")
                    else "none"
                )
            if tty and args.color != "auto":
                depths = ("none", "16", "256", "truecolor")
                color = depths[min(depths.index(color), depths.index(args.color))]
        art = art_for(args, bg, image, color, size)
        if args.output:
            save(
                args.output,
                art,
                bg,
                color,
                cell_aspect=args.cell_aspect,
                force=args.force,
            )
        else:
            sys.stdout.write(serialize(art, color))


def fragment_change(path, data, install, apply):
    existing = path.read_bytes() if path.is_file() else None
    if existing is not None and existing != data:
        raise ValueError(f"Unexpected Windows Terminal fragment contents in {path}")
    if not apply:
        print(f"{'Write' if install else 'Remove'} {str(path)!a}")
        if install:
            print(data.decode("utf-8"))
    elif install and existing is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, data, overwrite=False)
    elif not install and existing is not None:
        path.unlink()


def fragment_contents(shell, cache):
    from . import powershell, windows

    if shell == "cmd":
        return windows.fragment_bytes(cache / "startup.cmd")
    guid = {
        "powershell": "{846d710e-1f91-4da0-8aa2-a184df4b51ce}",
        "pwsh": "{99827424-05a2-4047-92fa-a62092ba06fc}",
    }[shell]
    return windows.terminal_fragment(
        "ASCXConv " + TITLES[shell], guid, powershell.terminal_command(shell, cache)
    )


@contextmanager
def update_cache(cache, files):
    cache.mkdir(parents=True, exist_ok=True)
    changed = {}
    try:
        for name, data in files.items():
            path = cache / name
            try:
                previous = path.read_bytes()
            except FileNotFoundError:
                previous = None
            if previous != data:
                atomic_write(path, data, overwrite=previous is not None)
                changed[path] = previous
        yield
    except BaseException as exc:
        failed = []
        for path, data in reversed(changed.items()):
            try:
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, data)
            except OSError:
                failed.append(path.name)
        if failed:
            raise OSError(
                f"{exc}. Could not restore these cached files: {', '.join(failed)}"
            ) from exc
        raise


def cached_count(cache):
    from ..render.ansi import validate

    count = 0
    for variant in VARIANTS:
        for ext in FORMATS:
            path = cache / (variant + ext)
            try:
                with path.open("rb") as file:
                    contents = file.read(262_145)
                if 0 < len(contents) <= 262_144:
                    text = contents.decode("ascii" if ext == ".txt" else "utf-8")
                    styled, plain = validate(text)
                    count += ext != ".txt" or plain == styled
            except (OSError, ValueError):
                continue
    return count


def startup_status(root):
    from . import powershell, unix, windows

    windows_host = os.name == "nt"
    expected_count = len(VARIANTS) * len(FORMATS)
    for shell in TITLES:
        cache = root / shell
        count = cached_count(cache)
        integrations = []
        native_viewer = windows_host and shell in ("cmd", "powershell", "pwsh")
        if native_viewer:
            try:
                fragment = windows.fragment_path(shell).read_bytes()
                if fragment == fragment_contents(shell, cache):
                    integrations.append("Windows Terminal profile")
                else:
                    integrations.append("Windows Terminal profile has changed")
            except FileNotFoundError:
                pass
            except OSError as exc:
                integrations.append(
                    f"Windows Terminal profile check failed ({str(exc)!a})"
                )
        if shell == "cmd":
            try:
                if windows_host and windows.owns_autorun(cache / "startup.cmd"):
                    integrations.append("AutoRun")
            except OSError as exc:
                integrations.append(f"AutoRun check failed ({str(exc)!a})")
        else:
            try:
                if shell in ("powershell", "pwsh"):
                    profile, _ = powershell.details(shell)
                else:
                    profile = unix.profile(shell)
                plan = profile_change(
                    profile, None, windows_ps=windows_host and shell == "powershell"
                )
                if plan.original != plan.updated:
                    integrations.append("shell profile")
            except (OSError, ValueError) as exc:
                if count or integrations or "unavailable" not in str(exc):
                    integrations.append(f"profile check failed ({str(exc)!a})")
        state = ", ".join(integrations) or (
            "cached only" if count else "not configured"
        )
        if integrations and (
            count != expected_count
            or native_viewer
            and not (cache / "console.exe").is_file()
            or shell == "cmd"
            and not (cache / "startup.cmd").is_file()
        ):
            state += " / incomplete installation"
        print(f"{shell}: {count}/{expected_count} cached files / {state}")


def dispatch(args):
    root = config_dir() / "startup"
    if args.action == "preview":
        preview(args)
        return
    if args.action == "status":
        startup_status(root)
        return
    lock = startup_lock(root / f".{args.shell}.lock") if args.apply else nullcontext()
    with lock:
        change_startup(args, root / args.shell)


def change_startup(args, cache):
    from . import powershell, unix, windows

    if args.autorun and args.shell != "cmd":
        raise ValueError("--autorun is available only for CMD")
    ps = args.shell in ("powershell", "pwsh")
    windows_ps = ps and os.name == "nt"
    if args.terminal_profile and not windows_ps:
        raise ValueError("--terminal-profile applies to PowerShell on Windows")
    install = args.action == "install"
    if any(ord(char) < 32 for char in str(cache)):
        raise ValueError("The startup cache path contains a control character")
    files = artworks(args) if install else {}
    change = fragment = expected = None
    names = [variant + ext for variant in VARIANTS for ext in FORMATS]
    if args.shell == "cmd":
        fragment, script = windows.locations(cache)
        if args.autorun:
            windows.autorun(script, install=install, apply=False)
            print(
                "  Caches displayed by AutoRun also appear in CMD scripts; use cmd /d to bypass AutoRun."
            )
        else:
            expected = fragment_contents(args.shell, cache)
        if install:
            files[script.name] = windows.script_bytes()
            print(files[script.name].decode("ascii"))
        names.append("startup.cmd")
    elif ps:
        profile, policy = powershell.details(args.shell)
        if windows_ps:
            candidate = windows.fragment_path(args.shell)
            use_terminal = args.terminal_profile or candidate.is_file()
            if install and policy in ("Restricted", "AllSigned", "Unknown"):
                use_terminal = True
                print(
                    f"PowerShell policy is {policy}. A dedicated Windows Terminal profile will run the viewer."
                )
            if install and not use_terminal:
                change = profile_change(
                    profile,
                    powershell.hook(cache),
                    windows_ps=args.shell == "powershell",
                )
                if "# SIG # Begin signature block" in change.before:
                    print(
                        "PowerShell profile is signed. A dedicated Windows Terminal profile will run the viewer."
                    )
                    use_terminal, change = True, None
            if use_terminal:
                fragment = candidate
                expected = fragment_contents(args.shell, cache)
        if change is None and (fragment is None or not install):
            change = profile_change(
                profile,
                powershell.hook(cache) if install else None,
                windows_ps=args.shell == "powershell" and windows_ps,
            )
    else:
        change = profile_change(
            unix.profile(args.shell), unix.hook(args.shell, cache) if install else None
        )

    if expected is not None:
        fragment_change(fragment, expected, install, False)
    if change is not None:
        update_profile(change, False)

    if args.shell == "cmd" or windows_ps:
        names.append("console.exe")
        if install:
            files["console.exe"] = windows.viewer_bytes()
    for name in names:
        action = f"Write {len(files[name])} bytes to" if install else "Remove"
        print(f"{action} {str(cache / name)!a}")
    if not args.apply:
        print("Dry run. Repeat with --apply to make these changes.")
        return
    remove_cache = not install
    with update_cache(cache, files) if install else nullcontext():
        if args.autorun:
            windows.autorun(script, install=install, apply=True)
            remove_cache &= not fragment.exists()
        if expected is not None:
            fragment_change(fragment, expected, install, True)
            if args.shell == "cmd" and not install:
                remove_cache &= not windows.owns_autorun(script)
        if change is not None:
            update_profile(change, True, report=False)
    if remove_cache:
        for name in names:
            (cache / name).unlink(missing_ok=True)
    if install and expected is not None:
        name = (
            "ASCXConv CMD" if args.shell == "cmd" else "ASCXConv " + TITLES[args.shell]
        )
        print(f'Installed. Open the "{name}" profile in the Windows Terminal menu.')
        print(f'Launch it with: wt.exe -w new new-tab -p "{name}"')
        if args.shell == "cmd":
            print("For regular Command Prompt windows, install with --autorun --apply.")
