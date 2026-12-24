"""تست فازی محدود و قابل‌تکرار برای پارسرها، دیکدر تصویر و خروجی‌ها."""

import argparse
import os
import random
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from ascxconv.cli import main as cli_main
from ascxconv.export import html, raster, svg
from ascxconv.render import Cell
from ascxconv.render.ansi import limit_colors, validate
from ascxconv.startup.manager import END, START, profile_change

MAX_INPUT_BYTES = 4096

ANSI_REGRESSION_CORPUS = [
    "",
    "\x1b",
    "\x1b[",
    "\x1b[m",
    "\x1b[0m",
    "\x1b[38;2;255;0;0mX\x1b[0m",
    "\x1b[38;5;256mX",
    "\x1b[38;2;1;2mX",
    "\x1b[;m",
    "\x1b[1;;2m",
    "\x1b[" + "0" * 80 + "m",
    "\x1b[" + "0" * 81 + "m",
    "\x1b]52;c;QUJD\x07",
    "\x1b[2J",
    "\x9b2J",
    "a\rb\n",
    "a\r\nb\n",
    "\u202eabc",
    "\ufeffabc",
    "\x00",
]

PROFILE_REGRESSION_CORPUS = [
    b"",
    b"\xef\xbb\xbf",
    b"\xff\xfe",
    b"\xff\xfeA",
    b"\xfe\xffA",
    b"\xff\xfe\x00\x00A",
    b"line1\rline2\n",
    f"{START}\n# partial\n".encode(),
    f"{END}\n{START}\n".encode(),
    f"{START}\n# ok\n{END}".encode(),
    b"\x80\x81\xff\n",
]


def _rand_bytes(rng, max_len=256):
    n = rng.randint(0, min(max_len, MAX_INPUT_BYTES))
    return bytes(rng.getrandbits(8) for _ in range(n))


def _rand_ansi(rng):
    tokens = [
        "\x1b[",
        "\x1b]",
        "\x1b",
        "0",
        "1",
        "31",
        "38",
        "48",
        "2",
        "5",
        "255",
        "256",
        "999",
        ";",
        "m",
        "J",
        "\x07",
        "\r",
        "\n",
        "\t",
        "\x00",
        "\x9b",
        "\u202e",
        "\ufeff",
        "A",
        "▀",
        "⠿",
        "\U0001d11e",
    ]
    return "".join(rng.choices(tokens, k=rng.randint(0, 60)))


def fuzz_ansi(rng, cases):
    inputs = list(ANSI_REGRESSION_CORPUS) + [_rand_ansi(rng) for _ in range(cases)]
    accepted = rejected = 0
    for text in inputs:
        try:
            styled, plain = validate(text)
            accepted += 1
            for mode in ("16", "256"):
                downgraded = limit_colors(styled, mode)
                _, p2 = validate(downgraded)
                assert p2 == plain
        except ValueError:
            rejected += 1
    return {"cases": len(inputs), "accepted": accepted, "rejected": rejected}


def fuzz_profile(rng, cases):
    inputs = list(PROFILE_REGRESSION_CORPUS)
    prefixes = [b"", b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff", b"\xff\xfe\x00\x00"]
    for _ in range(cases):
        inputs.append(rng.choice(prefixes) + _rand_bytes(rng, 180))
    accepted = rejected = 0
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "fuzz_profile"
        for data in inputs:
            path.write_bytes(data)
            try:
                plan = profile_change(path, "# fuzz hook")
                accepted += 1
                assert plan.original == data
            except ValueError:
                rejected += 1
            assert path.read_bytes() == data
    return {"cases": len(inputs), "accepted": accepted, "rejected": rejected}


def fuzz_image_decode(rng, cases, timeout_s=5.0):
    headers = [
        b"\x89PNG\r\n\x1a\n",
        b"\xff\xd8\xff\xe0",
        b"GIF89a",
        b"BM",
        b"RIFF\x10\x00\x00\x00WEBP",
        b"II*\x00",
        b"",
    ]
    payloads = [rng.choice(headers) + _rand_bytes(rng, 256) for _ in range(cases)]
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for idx, blob in enumerate(payloads):
            (root / f"f_{idx:04d}.bin").write_bytes(blob)
        script = (
            "from pathlib import Path\n"
            "from ascxconv.image import load_image\n"
            f"root = Path({str(root)!r})\n"
            "ok = rej = 0\n"
            "for p in sorted(root.iterdir()):\n"
            "    try:\n"
            "        load_image(p)\n"
            "        ok += 1\n"
            "    except ValueError:\n"
            "        rej += 1\n"
            "print(f'{ok},{rej}')\n"
        )
        env = os.environ.copy()
        res = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=True,
        )
        ok_str, rej_str = res.stdout.strip().splitlines()[-1].split(",")
    return {"cases": len(payloads), "accepted": int(ok_str), "rejected": int(rej_str)}


def fuzz_export_and_cli(rng, cases):
    glyphs = [" ", "A", "<", "&", ">", '"', "▀", "▎", "\u28ff", "\U0001d11e"]
    exported = 0
    for _ in range(cases):
        rows = rng.randint(0, 4)
        drawing = [
            [
                Cell(
                    rng.choice(glyphs),
                    (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
                    if rng.random() > 0.3
                    else None,
                    (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
                    if rng.random() > 0.3
                    else None,
                )
                for _ in range(rng.randint(0, 6))
            ]
            for _ in range(rows)
        ]
        bg = (rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255))
        ink = (255, 255, 255)
        aspect = rng.uniform(0.2, 2.0)
        h = html(drawing, bg, ink, aspect)
        assert "<script" not in h.lower()
        s = svg(drawing, bg, ink, aspect)
        ET.fromstring(s.encode("utf-8"))
        im = raster(drawing, bg, ink, aspect)
        assert im.width >= 8 and im.height >= 2
        exported += 1

    cli_checked = 0
    bad_argvs = [
        ["convert", "missing.png", "--width", "-1"],
        ["convert", "missing.png", "--background", "not-a-color"],
        ["convert", "missing.png", "--cell-aspect", "nan"],
        ["batch", "missing_dir", "--output-dir", "out", "--format", "svg"],
        ["text", "\x00bad"],
        ["show", "missing.ansi"],
    ]
    for argv in bad_argvs:
        try:
            rc = cli_main(argv)
            assert rc in (0, 1)
        except SystemExit as exc:
            assert exc.code in (0, 2)
        cli_checked += 1
    return {"exported": exported, "cli_checked": cli_checked}


def run_fuzz(*, seed=2026, cases=100, target="all", timeout_s=10.0):
    rng = random.Random(seed)
    report = {}
    if target in ("all", "ansi"):
        report["ansi"] = fuzz_ansi(rng, cases)
    if target in ("all", "profile"):
        report["profile"] = fuzz_profile(rng, cases)
    if target in ("all", "image"):
        report["image"] = fuzz_image_decode(rng, min(cases, 100), timeout_s=timeout_s)
    if target in ("all", "export", "cli"):
        report["export_cli"] = fuzz_export_and_cli(rng, min(cases, 100))
    return report


def main(argv=None):
    p = argparse.ArgumentParser(
        description="Bounded reproducible ASCXConv fuzz harness"
    )
    p.add_argument("--seed", type=int, default=2026)
    p.add_argument("--cases", type=int, default=150)
    p.add_argument(
        "--target",
        choices=["all", "ansi", "profile", "image", "export", "cli"],
        default="all",
    )
    p.add_argument("--timeout", type=float, default=15.0)
    args = p.parse_args(argv)
    report = run_fuzz(
        seed=args.seed, cases=args.cases, target=args.target, timeout_s=args.timeout
    )
    for name, stats in report.items():
        print(f"{name}: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
