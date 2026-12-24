"""زمان سه حالت Fidelity رو روی fire.png و ورودی‌های نمونه بگیر."""

import argparse
import csv
import json
import os
import platform
import subprocess
import sys
import tracemalloc
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np
from PIL import Image, ImageDraw

from ascxconv import __version__
from ascxconv.colors import LINEAR, LUMA, srgb
from ascxconv.geometry import dimensions
from ascxconv.image import load_image, sample
from ascxconv.render.ansi import serialize
from ascxconv.render.fidelity import render
from ascxconv.render.glyphs import mask_for

SOURCE = Path(__file__).resolve().parents[1] / "examples" / "fire.png"
BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


def reconstruction(drawing):
    rows = []
    for row in drawing:
        blocks = []
        for cell in row:
            bg = LINEAR[list(cell.bg or BLACK)]
            fg = LINEAR[list(cell.fg or WHITE)]
            mask = mask_for(cell.char)[..., None]
            blocks.append(srgb(bg + mask * (fg - bg)) * 255)
        rows.append(np.concatenate(blocks, axis=1))
    return np.concatenate(rows)


def linear_weighted_rmse(reference_u8, drawing):
    ref_lin = LINEAR[reference_u8]
    rows = []
    for row in drawing:
        blocks = []
        for cell in row:
            bg = LINEAR[list(cell.bg or BLACK)]
            fg = LINEAR[list(cell.fg or WHITE)]
            mask = mask_for(cell.char)[..., None]
            blocks.append(bg + mask * (fg - bg))
        rows.append(np.concatenate(blocks, axis=1))
    rec_lin = np.concatenate(rows)
    diff_sq = (ref_lin - rec_lin) ** 2 @ LUMA
    return float(np.sqrt(np.mean(diff_sq)))


def peak_rss_mib():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
            wintypes.DWORD,
        ]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            return counters.PeakWorkingSetSize / (2**20)
        return None
    try:
        import resource

        usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return usage / (2**20 if sys.platform == "darwin" else 2**10)
    except (ImportError, OSError):
        return None


def environment_info():
    commit = "unknown"
    try:
        commit = (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=Path(__file__).resolve().parents[1],
                stderr=subprocess.DEVNULL,
                text=True,
            ).strip()
            or "unknown"
        )
    except (OSError, subprocess.SubprocessError):
        pass
    blas_info = "unknown"
    try:
        cfg = np.__config__.show(mode="dicts")
        blas = cfg.get("Build Dependencies", {}).get("blas", {})
        blas_info = f"{blas.get('name', 'unknown')} {blas.get('version', '')}".strip()
    except (AttributeError, KeyError, TypeError, ValueError):
        blas_info = "unknown"
    import PIL

    return {
        "ascxconv": __version__,
        "commit": commit,
        "os": platform.platform(),
        "cpu": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python": sys.version.split()[0],
        "numpy": np.__version__,
        "pillow": PIL.__version__,
        "blas": blas_info,
        "openblas_num_threads": os.environ.get("OPENBLAS_NUM_THREADS", "default"),
        "omp_num_threads": os.environ.get("OMP_NUM_THREADS", "default"),
        "rss_unit": "PeakWorkingSetSize_MiB" if os.name == "nt" else "ru_maxrss_MiB",
    }


def make_workloads(seed=42):
    rng = np.random.default_rng(seed)
    items = {"fire": load_image(SOURCE)}

    items["solid"] = Image.new("RGBA", (256, 256), (48, 120, 210, 255))
    items["transparent"] = Image.new("RGBA", (256, 256), (0, 0, 0, 0))

    xs = np.linspace(0, 255, 320, dtype=np.uint8)
    ys = np.linspace(0, 255, 240, dtype=np.uint8)
    gx, gy = np.meshgrid(xs, ys)
    grad = np.stack([gx, gy, 255 - gx, np.full_like(gx, 255)], axis=-1)
    items["gradient"] = Image.fromarray(grad, mode="RGBA")
    semi = grad.copy()
    semi[:, :, 3] = gy
    items["semi_transparent"] = Image.fromarray(semi, mode="RGBA")

    logo = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(logo)
    draw.rounded_rectangle((24, 24, 296, 296), radius=48, fill=(24, 28, 36, 255))
    draw.polygon([(160, 52), (264, 256), (56, 256)], fill=(86, 223, 173, 255))
    draw.ellipse((116, 132, 204, 220), fill=(255, 110, 64, 255))
    items["sharp_logo"] = logo

    noise = np.concatenate(
        [
            rng.integers(0, 256, size=(256, 384, 3), dtype=np.uint8),
            np.full((256, 384, 1), 255, dtype=np.uint8),
        ],
        axis=-1,
    )
    items["noise"] = Image.fromarray(noise, mode="RGBA")

    yy, xx = np.indices((256, 256))
    cb = (((xx // 2 + yy // 2) % 2) * 255).astype(np.uint8)
    checker = np.stack([cb, cb, cb, np.full_like(cb, 255)], axis=-1)
    items["checkerboard"] = Image.fromarray(checker, mode="RGBA")

    pano = np.concatenate(
        [
            rng.integers(0, 256, size=(64, 512, 3), dtype=np.uint8),
            np.full((64, 512, 1), 255, dtype=np.uint8),
        ],
        axis=-1,
    )
    items["wide_aspect"] = Image.fromarray(pano, mode="RGBA")
    return items


def percentile(samples, q):
    ordered = sorted(samples)
    if not ordered:
        return 0.0
    pos = (len(ordered) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def measure_case(
    name,
    image,
    width,
    quality,
    *,
    warmup=1,
    repeats=3,
    monochrome=False,
    color_mode="truecolor",
    compute_rmse=True,
):
    size = dimensions(image.size, width)
    for _ in range(warmup):
        render(image, size, BLACK, quality=quality, monochrome=monochrome)
    elapsed_ms = []
    drawing = None
    for _ in range(repeats):
        start = perf_counter()
        drawing = render(image, size, BLACK, quality=quality, monochrome=monochrome)
        elapsed_ms.append((perf_counter() - start) * 1000.0)

    tracemalloc.start()
    render(image, size, BLACK, quality=quality, monochrome=monochrome)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    ser_mode = "none" if monochrome else color_mode
    t_ser = perf_counter()
    ansi_bytes = len(serialize(drawing, ser_mode).encode("utf-8"))
    serialize_ms = (perf_counter() - t_ser) * 1000.0

    rgb_rmse = None
    lin_rmse = None
    if compute_rmse and not monochrome:
        reference, _ = sample(image, (size[0] * 4, size[1] * 8), BLACK)
        rgb_rmse = float(np.sqrt(np.mean((reference - reconstruction(drawing)) ** 2)))
        lin_rmse = linear_weighted_rmse(reference, drawing)

    med_ms = float(median(elapsed_ms))
    p95_ms = float(percentile(elapsed_ms, 0.95))
    cells = size[0] * size[1]
    return {
        "input": name,
        "width": width,
        "rows": size[1],
        "cells": cells,
        "quality": quality,
        "monochrome": monochrome,
        "color_mode": ser_mode,
        "warmup": warmup,
        "repeats": repeats,
        "median_ms": med_ms,
        "p95_ms": p95_ms,
        "samples_ms": elapsed_ms,
        "cells_per_sec": (cells / (med_ms / 1000.0)) if med_ms > 0 else 0.0,
        "serialize_ms": serialize_ms,
        "ansi_bytes": ansi_bytes,
        "peak_mib": peak / (2**20),
        "peak_rss_mib": peak_rss_mib(),
        "rgb_rmse": rgb_rmse,
        "linear_rmse": lin_rmse,
    }


def measure_cold_start(width=120, quality="high", repeats=3):
    script = (
        "from pathlib import Path; from ascxconv.image import load_image; "
        "from ascxconv.geometry import dimensions; from ascxconv.render.fidelity import render; "
        f"im = load_image(Path({str(SOURCE)!r})); "
        f"render(im, dimensions(im.size, {width}), (0, 0, 0), quality={quality!r})"
    )
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        subprocess.run([sys.executable, "-c", script], check=True)
        samples.append((perf_counter() - start) * 1000.0)
    return {
        "width": width,
        "quality": quality,
        "repeats": repeats,
        "median_ms": float(median(samples)),
        "p95_ms": float(percentile(samples, 0.95)),
        "samples_ms": samples,
    }


def build_parser():
    p = argparse.ArgumentParser(description="Benchmark ASCXConv rendering pipelines")
    p.add_argument(
        "--suite",
        choices=["default", "full"],
        default="default",
        help="default matches historical fire.png table; full runs synthetic workloads too",
    )
    p.add_argument(
        "--widths",
        type=int,
        nargs="+",
        help="Column widths to test (default: 80 120 160)",
    )
    p.add_argument(
        "--qualities",
        choices=["fast", "balanced", "high"],
        nargs="+",
        default=["fast", "balanced", "high"],
    )
    p.add_argument("--warmup", type=int, default=1)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument(
        "--color-mode", choices=["truecolor", "256", "16"], default="truecolor"
    )
    p.add_argument("--include-mono", action="store_true")
    p.add_argument(
        "--cold", action="store_true", help="Also measure cold subprocess starts"
    )
    p.add_argument(
        "--json", type=Path, dest="json_out", help="Write full raw JSON results"
    )
    p.add_argument("--csv", type=Path, dest="csv_out", help="Write flat CSV summary")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    widths = args.widths or (
        [80, 120, 160] if args.suite == "default" else [40, 80, 120, 160, 320]
    )
    workloads = (
        {"fire": load_image(SOURCE)}
        if args.suite == "default"
        else make_workloads(args.seed)
    )
    results = []

    if args.suite == "default" and not args.include_mono:
        print("| Columns | Quality | Median ms | ANSI bytes | Peak MiB | RGB RMSE |")
        print("| ---: | --- | ---: | ---: | ---: | ---: |")
    else:
        print(
            "| Input | Columns | Quality | Mode | Median ms | P95 ms | Cells/s | ANSI bytes | Peak MiB | RGB RMSE |"
        )
        print("| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |")

    for name, image in workloads.items():
        for width in widths:
            try:
                dimensions(image.size, width)
            except ValueError:
                continue
            for quality in args.qualities:
                modes = [(False, args.color_mode)]
                if args.include_mono:
                    modes.append((True, "none"))
                for mono, cmode in modes:
                    row = measure_case(
                        name,
                        image,
                        width,
                        quality,
                        warmup=args.warmup,
                        repeats=args.repeats,
                        monochrome=mono,
                        color_mode=cmode,
                    )
                    results.append(row)
                    rmse_str = (
                        f"{row['rgb_rmse']:.2f}"
                        if row["rgb_rmse"] is not None
                        else "n/a"
                    )
                    if args.suite == "default" and not args.include_mono:
                        print(
                            f"| {row['width']} | {row['quality']} | {row['median_ms']:.1f} "
                            f"| {row['ansi_bytes']} | {row['peak_mib']:.2f} | {rmse_str} |"
                        )
                    else:
                        print(
                            f"| {row['input']} | {row['width']} | {row['quality']} | {row['color_mode']} "
                            f"| {row['median_ms']:.1f} | {row['p95_ms']:.1f} | {row['cells_per_sec']:.0f} "
                            f"| {row['ansi_bytes']} | {row['peak_mib']:.2f} | {rmse_str} |"
                        )

    cold = measure_cold_start() if args.cold else None
    if cold is not None:
        print(
            f"\nCold subprocess (fire w={cold['width']} {cold['quality']}): "
            f"median={cold['median_ms']:.1f} ms, p95={cold['p95_ms']:.1f} ms"
        )

    if args.json_out:
        payload = {"environment": environment_info(), "results": results, "cold": cold}
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    if args.csv_out:
        args.csv_out.parent.mkdir(parents=True, exist_ok=True)
        fields = [
            "input",
            "width",
            "rows",
            "cells",
            "quality",
            "monochrome",
            "color_mode",
            "warmup",
            "repeats",
            "median_ms",
            "p95_ms",
            "cells_per_sec",
            "serialize_ms",
            "ansi_bytes",
            "peak_mib",
            "peak_rss_mib",
            "rgb_rmse",
            "linear_rmse",
        ]
        with args.csv_out.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(results)


if __name__ == "__main__":
    main()
