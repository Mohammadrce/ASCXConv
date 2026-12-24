import difflib
import hashlib
import json
import locale
import os
import re
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from ..config import atomic_write, config_dir, startup_locks

START = "# >>> ASCXConv managed startup >>>"
END = "# <<< ASCXConv managed startup <<<"
BLOCK = re.compile(
    r"(?:\r?\n)?^" + re.escape(START) + r"\r?\n.*?^" + re.escape(END) + r"(?:\r?\n|$)",
    re.MULTILINE | re.DOTALL,
)
VARIANTS = {"small": (36, 11), "medium": (56, 16), "large": (74, 21)}
FORMATS = (".txt", ".ansi", ".ansi256")
MAX_CACHE_BYTES = 262_144
STATE_FILE = ".state.json"
TITLES = {
    "cmd": "Command Prompt",
    "powershell": "Windows PowerShell",
    "pwsh": "PowerShell",
    "bash": "Bash",
    "zsh": "Zsh",
    "fish": "Fish",
}


class RollbackConflictError(OSError):
    pass


@dataclass(frozen=True)
class Profile:
    path: Path
    original: bytes
    updated: bytes
    before: str
    after: str
    existed: bool
    mode: int | None = None


def _read_snapshot(path):
    try:
        st = os.stat(path)
        return Path(path).read_bytes(), st.st_mode & 0o777
    except FileNotFoundError:
        return None, None


def _restore_file(path, original, original_mode, intended, *, label=None):
    current, _ = _read_snapshot(path)
    if current != intended:
        raise RollbackConflictError(
            f"{label or path} was modified externally during rollback; left untouched"
        )
    if original is None:
        Path(path).unlink(missing_ok=True)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        atomic_write(
            path,
            original,
            overwrite=current is not None,
            mode=original_mode,
        )


def _state_read(cache):
    path = cache / STATE_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _same_path(first, second):
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def _profile_lock_path(root, profile_path):
    canonical = os.path.normcase(str(profile_path.resolve()))
    digest = hashlib.sha256(canonical.encode("utf-8", "surrogateescape")).hexdigest()[
        :16
    ]
    return root / f".profile-{digest}.lock"


def profile_change(path, hook, *, windows_ps=False):
    path = path.resolve()
    original, mode = _read_snapshot(path)
    if original is None:
        original = b""
        existed = False
    else:
        existed = True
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
    try:
        before = original.decode(encoding, errors)
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"Startup profile {str(path)!r} cannot be decoded safely as {encoding}"
        ) from exc
    bom = "\ufeff" if before.startswith("\ufeff") else ""
    contents = before.removeprefix(bom)
    if "\r" in contents.replace("\r\n", ""):
        raise ValueError(
            f"Startup profile {str(path)!r} contains unsupported bare CR line endings"
        )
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
    try:
        encoded = after.encode(encoding, errors)
    except UnicodeEncodeError as exc:
        raise ValueError(
            f"Startup profile {str(path)!r} cannot encode the managed block as {encoding}"
        ) from exc
    return Profile(path, original, encoded, before, after, existed, mode)


def update_profile(change, apply, *, report=True):
    if report:
        print(ascii(str(change.path)))
    if change.original == change.updated:
        if report:
            print("  No profile changes.")
        return None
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
        backup = None
        if change.existed:
            stamp = time.time_ns()
            for suffix in range(100):
                tag = f"{stamp}" if suffix == 0 else f"{stamp}-{suffix}"
                candidate = change.path.with_name(
                    f"{change.path.name}.ascxconv-{tag}.bak"
                )
                try:
                    atomic_write(
                        candidate, change.original, overwrite=False, mode=0o600
                    )
                    backup = candidate
                    break
                except FileExistsError:
                    if suffix == 99:
                        raise
        atomic_write(
            change.path,
            change.updated,
            overwrite=change.existed,
            mode=change.mode if change.existed else None,
        )
        return backup
    return None


def validate_cache_bytes(data, *, plain_only=False):
    from ..render.ansi import validate

    if not 0 < len(data) <= MAX_CACHE_BYTES:
        raise ValueError(
            f"Cached artwork must be between 1 and {MAX_CACHE_BYTES} bytes"
        )
    text = data.decode("ascii" if plain_only else "utf-8")
    styled, plain = validate(text)
    if plain_only and plain != styled:
        raise ValueError("Plain cached artwork must not contain escape sequences")
    return styled, plain


def resolve_quality(args):
    from ..cli import resolve_quality as _resolve_quality

    return _resolve_quality(args)


def artwork_source(args):
    from ..cli import image_for
    from ..colors import background
    from ..geometry import validate_bounds

    if bool(args.input) == (args.content is not None):
        raise ValueError("Specify one image path or --text")
    if args.logo and args.content is not None:
        raise ValueError("--logo requires an image path")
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
    title = args.title if args.title is not None else TITLES[args.shell]
    art = drawing_for(
        args,
        bg,
        mode,
        cols,
        rows,
        fallback=mode == "none",
        image=image,
        title=title,
    )
    if len(art) > rows or any(len(row) > cols for row in art):
        raise ValueError("Startup artwork exceeds its available space")
    return art


def artworks(args):
    from ..render.ansi import serialize

    bg, image = artwork_source(args)
    color = "truecolor" if args.color == "auto" else args.color
    files = {}
    rendered = {}

    def _render(mode, size):
        cols, rows = size
        eff_cols = min(args.width, cols) if args.width is not None else cols
        eff_rows = min(args.height, rows) if args.height is not None else rows
        key = (mode, eff_cols, eff_rows)
        if key not in rendered:
            rendered[key] = art_for(args, bg, image, mode, (eff_cols, eff_rows))
        return rendered[key]

    for name, size in VARIANTS.items():
        plain = _render("none", size)
        art = plain if color == "none" else _render(color, size)
        txt_bytes = serialize(plain).encode("ascii")
        ansi_bytes = serialize(art, color).encode("utf-8")
        ansi256_bytes = serialize(art, "256" if color == "truecolor" else color).encode(
            "utf-8"
        )
        validate_cache_bytes(txt_bytes, plain_only=True)
        validate_cache_bytes(ansi_bytes, plain_only=False)
        validate_cache_bytes(ansi256_bytes, plain_only=False)
        files[name + ".txt"] = txt_bytes
        files[name + ".ansi"] = ansi_bytes
        files[name + ".ansi256"] = ansi256_bytes
    return files


def preview(args):
    import sys

    from ..cli import check_output_path
    from ..export import FORMATS as EXPORT_FORMATS
    from ..export import save
    from ..render.ansi import serialize
    from ..terminal import bounds, color_mode, unicode_output, virtual_terminal

    if args.output:
        if args.output.suffix.lower() not in EXPORT_FORMATS:
            raise ValueError("Choose a .txt, .ansi, .html, .png, or .svg output file")
        check_output_path(args)
        if not args.force and args.output.exists():
            raise FileExistsError(
                f"Output file already exists: {args.output} (use --force to replace)"
            )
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
    changed = []
    try:
        for name, data in files.items():
            path = cache / name
            previous, mode = _read_snapshot(path)
            if previous != data:
                atomic_write(
                    path,
                    data,
                    overwrite=previous is not None,
                    mode=mode if previous is not None else None,
                )
                changed.append((path, previous, mode, data))
        yield
    except BaseException as exc:
        conflicts = []
        failed = []
        for path, previous, mode, intended in reversed(changed):
            try:
                _restore_file(path, previous, mode, intended, label=path.name)
            except RollbackConflictError:
                conflicts.append(path.name)
            except OSError:
                failed.append(path.name)
        if conflicts or failed:
            parts = [str(exc)]
            if conflicts:
                parts.append(
                    "Modified externally during rollback (left untouched): "
                    + ", ".join(conflicts)
                )
            if failed:
                parts.append(
                    "Could not restore these cached files: " + ", ".join(failed)
                )
            raise OSError(". ".join(parts)) from exc
        raise


def cached_count(cache):
    count = 0
    for variant in VARIANTS:
        for ext in FORMATS:
            path = cache / (variant + ext)
            try:
                with path.open("rb") as file:
                    contents = file.read(MAX_CACHE_BYTES + 1)
                validate_cache_bytes(contents, plain_only=(ext == ".txt"))
                count += 1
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
        viewer_ok = not native_viewer or (
            (cache / "console.exe").is_file()
            and (cache / "console.exe").stat().st_size > 0
        )
        script_ok = True
        if shell == "cmd":
            try:
                script_ok = (
                    cache / "startup.cmd"
                ).read_bytes() == windows.script_bytes()
            except OSError:
                script_ok = False
        if integrations and (count != expected_count or not viewer_ok or not script_ok):
            state += " / incomplete installation"
        print(f"{shell}: {count}/{expected_count} cached files / {state}")


class _StartupTransaction:
    def __init__(self):
        self._undos = []
        self._created_dirs = []

    def ensure_dir(self, directory):
        directory = Path(directory)
        missing = []
        current = directory
        while not current.exists():
            missing.append(current)
            parent = current.parent
            if parent == current:
                break
            current = parent
        if missing:
            directory.mkdir(parents=True, exist_ok=True)
            self._created_dirs.extend(reversed(missing))

    def record_undo(self, undo):
        self._undos.append(undo)

    def rollback(self, exc):
        conflicts = []
        errors = []
        backups = []
        for undo in reversed(self._undos):
            try:
                result = undo()
                if result:
                    backups.append(str(result))
            except RollbackConflictError as conflict:
                conflicts.append(str(conflict))
            except OSError as err:
                errors.append(str(err))
        if not conflicts and not errors:
            for directory in reversed(self._created_dirs):
                try:
                    directory.rmdir()
                except OSError:
                    pass
            return
        details = [str(exc)]
        if conflicts:
            details.append("Rollback conflicts: " + "; ".join(conflicts))
        if errors:
            details.append("Rollback errors: " + "; ".join(errors))
        if backups:
            details.append("Retained backups: " + ", ".join(backups))
        raise OSError(". ".join(details)) from exc


def dispatch(args):
    root = config_dir() / "startup"
    if args.action == "preview":
        preview(args)
        return
    if args.action == "status":
        startup_status(root)
        return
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

    script = fragment = None
    profile_path = policy = None
    if args.shell == "cmd":
        fragment, script = windows.locations(cache)
    elif ps:
        profile_path, policy = powershell.details(args.shell)
    else:
        profile_path = unix.profile(args.shell)

    lock_context = nullcontext()
    if args.apply:
        root = cache.parent
        lock_paths = [root / f".{args.shell}.lock"]
        if profile_path is not None:
            lock_paths.append(_profile_lock_path(root, profile_path))
        lock_context = startup_locks(lock_paths)

    with lock_context:
        change = expected = autorun_plan = None
        fragment_snapshot = (None, None)
        other_ps_integration = False
        names = [variant + ext for variant in VARIANTS for ext in FORMATS]
        if args.shell == "cmd":
            if args.autorun:
                autorun_plan = windows.plan_autorun(script, install=install)
            else:
                expected = fragment_contents(args.shell, cache)
                fragment_snapshot = _read_snapshot(fragment)
                if (
                    fragment_snapshot[0] is not None
                    and fragment_snapshot[0] != expected
                ):
                    raise ValueError(
                        f"Unexpected Windows Terminal fragment contents in {fragment}"
                    )
            names.append("startup.cmd")
        elif ps:
            if windows_ps:
                candidate = windows.fragment_path(args.shell)
                if install:
                    use_terminal = args.terminal_profile or candidate.is_file()
                    if policy in ("Restricted", "AllSigned", "Unknown"):
                        use_terminal = True
                        print(
                            f"PowerShell policy is {policy}. A dedicated Windows Terminal profile will run the viewer."
                        )
                    if not use_terminal:
                        change = profile_change(
                            profile_path,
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
                        fragment_snapshot = _read_snapshot(fragment)
                        if (
                            fragment_snapshot[0] is not None
                            and fragment_snapshot[0] != expected
                        ):
                            raise ValueError(
                                f"Unexpected Windows Terminal fragment contents in {fragment}"
                            )
                else:
                    if args.terminal_profile or candidate.is_file():
                        fragment = candidate
                        expected = fragment_contents(args.shell, cache)
                        fragment_snapshot = _read_snapshot(fragment)
                        if (
                            fragment_snapshot[0] is not None
                            and fragment_snapshot[0] != expected
                        ):
                            raise ValueError(
                                f"Unexpected Windows Terminal fragment contents in {fragment}"
                            )
                    if args.terminal_profile:
                        try:
                            probe = profile_change(
                                profile_path,
                                None,
                                windows_ps=args.shell == "powershell",
                            )
                            other_ps_integration = probe.original != probe.updated
                        except (OSError, ValueError):
                            other_ps_integration = False
            if change is None and (
                fragment is None or (not install and not args.terminal_profile)
            ):
                change = profile_change(
                    profile_path,
                    powershell.hook(cache) if install else None,
                    windows_ps=args.shell == "powershell" and windows_ps,
                )
        else:
            change = profile_change(
                profile_path, unix.hook(args.shell, cache) if install else None
            )

        state = _state_read(cache)
        created_profile = state.get("created_profile")
        remove_empty_profile = bool(
            not install
            and change is not None
            and change.existed
            and change.updated == b""
            and isinstance(created_profile, str)
            and _same_path(created_profile, change.path)
        )

        files = artworks(args) if install else {}
        if args.shell == "cmd" and install:
            files[script.name] = windows.script_bytes()
        if args.shell == "cmd" or windows_ps:
            names.append("console.exe")
            if install:
                files["console.exe"] = windows.viewer_bytes()

        state_bytes = None
        if (
            install
            and change is not None
            and (
                not change.existed
                or (
                    isinstance(created_profile, str)
                    and _same_path(created_profile, change.path)
                )
            )
        ):
            state_bytes = json.dumps(
                {"created_profile": str(change.path)}, indent=2
            ).encode("utf-8")

        if autorun_plan is not None:
            desired = (
                autorun_plan.intended[0] if autorun_plan.intended is not None else None
            )
            print(
                f"HKCU\\{windows.KEY}\\AutoRun: "
                f"{autorun_plan.current[0] if autorun_plan.current else None!a} -> {desired!a}"
            )
            print(
                "  Caches displayed by AutoRun also appear in CMD scripts; use cmd /d to bypass AutoRun."
            )
        if args.shell == "cmd" and install:
            print(files[script.name].decode("ascii"))
        if expected is not None:
            fragment_change(fragment, expected, install, False)
        if change is not None:
            if remove_empty_profile:
                print(f"Remove {str(change.path)!a}")
            else:
                update_profile(change, False)
        for name in names:
            action = f"Write {len(files[name])} bytes to" if install else "Remove"
            print(f"{action} {str(cache / name)!a}")
        if not args.apply:
            print("Dry run. Repeat with --apply to make these changes.")
            return

        tx = _StartupTransaction()
        try:
            if install:
                tx.ensure_dir(cache)
                staged = dict(files)
                if state_bytes is not None:
                    staged[STATE_FILE] = state_bytes
                for name, data in staged.items():
                    target = cache / name
                    prev_bytes, prev_mode = _read_snapshot(target)
                    if prev_bytes != data:
                        atomic_write(
                            target,
                            data,
                            overwrite=prev_bytes is not None,
                            mode=prev_mode if prev_bytes is not None else None,
                        )
                        tx.record_undo(
                            lambda p=target, o=prev_bytes, m=prev_mode, d=data: (
                                _restore_file(p, o, m, d, label=p.name)
                            )
                        )

            if autorun_plan is not None and windows.apply_autorun(autorun_plan):
                tx.record_undo(lambda plan=autorun_plan: windows.restore_autorun(plan))

            if expected is not None:
                orig_frag, orig_frag_mode = fragment_snapshot
                current_frag, _ = _read_snapshot(fragment)
                if current_frag != orig_frag:
                    raise ValueError(
                        "The Windows Terminal fragment changed after planning; retry"
                    )
                if install and orig_frag is None:
                    tx.ensure_dir(fragment.parent)
                    fragment_change(fragment, expected, True, True)
                    tx.record_undo(
                        lambda p=fragment, d=expected: _restore_file(
                            p, None, None, d, label=str(p)
                        )
                    )
                elif not install and orig_frag is not None:
                    fragment_change(fragment, expected, False, True)
                    tx.record_undo(
                        lambda p=fragment, o=orig_frag, m=orig_frag_mode: _restore_file(
                            p, o, m, None, label=str(p)
                        )
                    )

            if change is not None:
                if remove_empty_profile:
                    current_prof, _ = _read_snapshot(change.path)
                    if current_prof != change.original:
                        raise ValueError(
                            "The shell profile changed after planning; retry"
                        )
                    change.path.unlink()
                    tx.record_undo(
                        lambda ch=change: _restore_file(
                            ch.path, ch.original, ch.mode, None, label=str(ch.path)
                        )
                    )
                elif change.original != change.updated:
                    if not change.existed:
                        tx.ensure_dir(change.path.parent)
                    backup = update_profile(change, True, report=False)

                    def _undo_profile(ch=change, bak=backup):
                        try:
                            _restore_file(
                                ch.path,
                                ch.original if ch.existed else None,
                                ch.mode,
                                ch.updated,
                                label=str(ch.path),
                            )
                        except (RollbackConflictError, OSError) as undo_exc:
                            if bak is not None:
                                raise type(undo_exc)(
                                    f"{undo_exc} (backup retained at {str(bak)!r})"
                                ) from undo_exc
                            raise
                        if bak is not None:
                            bak.unlink(missing_ok=True)

                    tx.record_undo(_undo_profile)

            if not install:
                remove_cache = True
                if args.autorun:
                    remove_cache &= not fragment.exists()
                elif args.shell == "cmd":
                    remove_cache &= not windows.owns_autorun(script)
                elif windows_ps and args.terminal_profile:
                    remove_cache &= not other_ps_integration
                if remove_cache:
                    for name in (*names, STATE_FILE):
                        target = cache / name
                        prev_bytes, prev_mode = _read_snapshot(target)
                        if prev_bytes is not None:
                            target.unlink()
                            tx.record_undo(
                                lambda p=target, o=prev_bytes, m=prev_mode: (
                                    _restore_file(p, o, m, None, label=p.name)
                                )
                            )
                    try:
                        cache.rmdir()
                    except OSError:
                        pass
        except BaseException as exc:
            tx.rollback(exc)
            raise

    if install and expected is not None:
        name = (
            "ASCXConv CMD" if args.shell == "cmd" else "ASCXConv " + TITLES[args.shell]
        )
        print(f'Installed. Open the "{name}" profile in the Windows Terminal menu.')
        print(f'Launch it with: wt.exe -w new new-tab -p "{name}"')
        if args.shell == "cmd":
            print("For regular Command Prompt windows, install with --autorun --apply.")
