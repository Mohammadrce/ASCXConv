"""زمان نمایش عکس کش‌شده رو توی CMD بگیر."""

import os
import shutil
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

from ascxconv.cli import parser
from ascxconv.startup.manager import artworks
from ascxconv.startup.windows import viewer_bytes


def main():
    if os.name != "nt":
        raise SystemExit("This benchmark requires Windows CMD")
    try:
        from winpty import PtyProcess
    except ImportError as exc:
        raise SystemExit(
            "Install the .[terminal-test] extra for Windows ConPTY"
        ) from exc

    env = os.environ.copy()
    for name in ("ASCXCONV_SHOWN", "NO_COLOR"):
        env.pop(name, None)
    env.update(
        TERM="xterm-256color", WT_SESSION="benchmark", ASCXCONV_BENCH="ASCX-DISPLAYED"
    )
    source = Path(__file__).resolve().parents[1] / "examples" / "fire.png"
    args = parser().parse_args(["startup", "install", str(source), "--shell", "cmd"])
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        for name, data in artworks(args).items():
            (folder / name).write_bytes(data)
        (folder / "console.exe").write_bytes(viewer_bytes())
        proc = PtyProcess.spawn(
            [shutil.which("cmd.exe"), "/d", "/q"],
            cwd=directory,
            env=env,
            dimensions=(26, 90),
        )
        proc.fileobj.settimeout(8)
        samples = {"baseline": [], "cached": []}
        try:
            proc.read(65536)
            for _ in range(21):
                for label, command in (
                    ("baseline", ""),
                    ("cached", ".\\console.exe & "),
                ):
                    started = perf_counter()
                    proc.write(command + "echo %ASCXCONV_BENCH%\r")
                    output = ""
                    while "ASCX-DISPLAYED\r\n" not in output:
                        output += proc.read(65536)
                    samples[label].append((perf_counter() - started) * 1000)
                    if label == "cached" and "Command Prompt" not in output:
                        raise RuntimeError(
                            f"Cached artwork was not displayed: {output[-400:]!r}"
                        )
        finally:
            proc.write("exit\r")
            proc.close(force=True)
    medians = {label: median(values[1:]) for label, values in samples.items()}
    for label, value in medians.items():
        print(f"{label}: {value:.2f} ms")
    print(f"difference: {medians['cached'] - medians['baseline']:.2f} ms")


if __name__ == "__main__":
    main()
