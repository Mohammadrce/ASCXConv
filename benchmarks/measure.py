"""زمان سه حالت Fidelity رو روی fire.png بگیر."""

import tracemalloc
from pathlib import Path
from statistics import median
from time import perf_counter

import numpy as np

from ascxconv.colors import LINEAR, srgb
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


def main():
    image = load_image(SOURCE)
    print("| Columns | Quality | Median ms | ANSI bytes | Peak MiB | RGB RMSE |")
    print("| ---: | --- | ---: | ---: | ---: | ---: |")
    for width in (80, 120, 160):
        size = dimensions(image.size, width)
        reference, _ = sample(image, (size[0] * 4, size[1] * 8), BLACK)
        for quality in ("fast", "balanced", "high"):
            render(image, size, BLACK, quality=quality)
            elapsed = []
            for _ in range(3):
                start = perf_counter()
                drawing = render(image, size, BLACK, quality=quality)
                elapsed.append(perf_counter() - start)
            tracemalloc.start()
            render(image, size, BLACK, quality=quality)
            _, peak = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            rmse = np.sqrt(np.mean((reference - reconstruction(drawing)) ** 2))
            count = len(serialize(drawing, "truecolor").encode("utf-8"))
            print(
                f"| {width} | {quality} | {median(elapsed) * 1000:.1f} | {count} | {peak / 2**20:.2f} | {rmse:.2f} |"
            )


if __name__ == "__main__":
    main()
