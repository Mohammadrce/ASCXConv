import os
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from .colors import background
from .export import FORMATS, save
from .geometry import validate_bounds

SUPPORTED_EXTENSIONS = frozenset(
    {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
)
MAX_JOBS = 16


@dataclass(frozen=True)
class BatchItem:
    source: Path
    destination: Path


@dataclass(frozen=True)
class BatchPlan:
    items: tuple[BatchItem, ...]
    output_dir: Path
    extension: str
    bg: tuple[int, int, int]
    color: str


def _same_resolved(first, second):
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def _is_within(child, parent):
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _discover_dir(root, out_root, *, recursive):
    root_resolved = root.resolve()
    found = []

    def _walk(current):
        try:
            entries = list(os.scandir(current))
        except OSError as exc:
            raise ValueError(f"Cannot scan directory {str(current)!r}: {exc}") from exc
        entries.sort(key=lambda e: (e.name.casefold(), e.name))
        subdirs = []
        for entry in entries:
            entry_path = Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                if not recursive:
                    continue
                resolved_dir = entry_path.resolve()
                if _same_resolved(resolved_dir, out_root):
                    continue
                subdirs.append(entry_path)
            elif entry.is_file(follow_symlinks=True):
                if entry_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                    continue
                resolved_file = entry_path.resolve()
                if _is_within(resolved_file, out_root) and not _same_resolved(
                    root_resolved, out_root
                ):
                    continue
                rel = entry_path.relative_to(root)
                found.append((entry_path, rel))
        for sub in subdirs:
            _walk(sub)

    _walk(root)
    return found


def plan_batch(args):
    if isinstance(args.jobs, bool) or not 1 <= args.jobs <= MAX_JOBS:
        raise ValueError(f"--jobs must be between 1 and {MAX_JOBS}")
    ext = "." + args.format.lower().lstrip(".")
    if ext not in FORMATS:
        raise ValueError("Choose txt, ansi, html, png, or svg for --format")
    validate_bounds(args.width, args.height, args.cell_aspect)
    bg = background(args.background)
    if args.foreground:
        background(args.foreground)
    if args.title is not None and (
        not 1 <= len(args.title) <= 40
        or any(not 32 <= ord(ch) <= 126 for ch in args.title)
    ):
        raise ValueError("Card title must contain 1 to 40 printable ASCII characters")
    if not 0 <= args.tolerance <= 255:
        raise ValueError("Background tolerance must be between 0 and 255")

    out_root = args.output_dir.resolve()
    if out_root.exists() and not out_root.is_dir():
        raise ValueError(f"Output directory path is not a directory: {args.output_dir}")

    raw_items = []
    for raw_input in args.inputs:
        if not raw_input.exists():
            raise ValueError(f"Input path does not exist: {raw_input}")
        if raw_input.is_file():
            raw_items.append((raw_input, Path(raw_input.name)))
        elif raw_input.is_dir():
            raw_items.extend(
                _discover_dir(raw_input, out_root, recursive=args.recursive)
            )
        else:
            raise ValueError(f"Unsupported input path: {raw_input}")

    if not raw_items:
        raise ValueError("No supported image files found")

    seen_sources = {}
    seen_destinations = {}
    planned = []
    all_source_keys = set()

    for source, rel in raw_items:
        src_resolved = source.resolve()
        src_key = os.path.normcase(str(src_resolved))
        if src_key in seen_sources:
            raise ValueError(
                f"Duplicate input file {str(source)!r} matches {str(seen_sources[src_key])!r}"
            )
        seen_sources[src_key] = source
        all_source_keys.add(src_key)

        dest = (out_root / rel).with_suffix(ext)
        dest_resolved = dest.resolve()
        if not _is_within(dest_resolved, out_root):
            raise ValueError(
                f"Output path {str(dest)!r} escapes --output-dir {str(out_root)!r}"
            )
        if dest_resolved.is_dir():
            raise ValueError(
                f"Output destination is an existing directory: {str(dest)!r}"
            )
        dest_key = str(dest_resolved).casefold()
        if dest_key in seen_destinations:
            prev_src = seen_destinations[dest_key]
            raise ValueError(
                f"Output collision on {str(dest)!r} between {str(prev_src)!r} and {str(source)!r}"
            )
        seen_destinations[dest_key] = source
        planned.append(BatchItem(source=source, destination=dest))

    for item in planned:
        dest_norm = os.path.normcase(str(item.destination.resolve()))
        if dest_norm in all_source_keys:
            raise ValueError(
                f"Output path {str(item.destination)!r} would overwrite an input file"
            )

    color = args.color
    if ext == ".txt":
        color = "none"
    elif color == "auto":
        color = "truecolor"

    return BatchPlan(
        items=tuple(planned),
        output_dir=out_root,
        extension=ext,
        bg=bg,
        color=color,
    )


def _convert_item(args, plan, item):
    from .cli import drawing_for

    if not args.force and item.destination.exists():
        raise FileExistsError(
            f"Output file already exists: {item.destination} (use --force to replace)"
        )
    item_args = SimpleNamespace(**vars(args))
    item_args.input = item.source
    item_args.output = item.destination
    drawing = drawing_for(item_args, plan.bg, plan.color, args.width, args.height)
    item.destination.parent.mkdir(parents=True, exist_ok=True)
    save(
        item.destination,
        drawing,
        plan.bg,
        plan.color,
        cell_aspect=args.cell_aspect,
        force=args.force,
    )


def run_batch(args):
    plan = plan_batch(args)
    if args.dry_run:
        for item in plan.items:
            note = (
                " [exists; needs --force]"
                if not args.force and item.destination.exists()
                else ""
            )
            print(f"{item.source} -> {item.destination}{note}")
        print(
            f"Dry run: {len(plan.items)} file(s) planned into {str(plan.output_dir)!r}."
        )
        return 0

    succeeded = 0
    failed = 0
    total = len(plan.items)

    if args.jobs == 1:
        for item in plan.items:
            try:
                _convert_item(args, plan, item)
                succeeded += 1
            except (OSError, ValueError) as exc:
                failed += 1
                print(
                    f"ascx batch: failed {str(item.source)!r}: {str(exc)!r}",
                    file=sys.stderr,
                )
                if args.fail_fast:
                    break
    else:
        max_in_flight = args.jobs * 2
        iterator = iter(plan.items)
        in_flight = {}
        stop_submitting = False
        executor = ThreadPoolExecutor(max_workers=args.jobs)
        try:
            while True:
                while not stop_submitting and len(in_flight) < max_in_flight:
                    try:
                        item = next(iterator)
                    except StopIteration:
                        stop_submitting = True
                        break
                    fut = executor.submit(_convert_item, args, plan, item)
                    in_flight[fut] = item
                if not in_flight:
                    break
                done, _ = wait(in_flight, return_when=FIRST_COMPLETED)
                for fut in done:
                    item = in_flight.pop(fut)
                    try:
                        fut.result()
                        succeeded += 1
                    except (OSError, ValueError) as exc:
                        failed += 1
                        print(
                            f"ascx batch: failed {str(item.source)!r}: {str(exc)!r}",
                            file=sys.stderr,
                        )
                        if args.fail_fast:
                            stop_submitting = True
                            for pending in in_flight:
                                pending.cancel()
        except KeyboardInterrupt:
            for pending in in_flight:
                pending.cancel()
            executor.shutdown(wait=True, cancel_futures=True)
            raise
        else:
            executor.shutdown(wait=True)

    print(f"Batch complete: {succeeded} succeeded, {failed} failed ({total} total).")
    return 0 if failed == 0 else 1
