import math

MAX_CELLS = 100_000


def validate_bounds(width, height, cell_aspect):
    if not math.isfinite(cell_aspect) or not 0.05 <= cell_aspect <= 4:
        raise ValueError("Cell aspect must be between 0.05 and 4")
    for value in (width, height):
        if value is not None and not 1 <= value <= 2000:
            raise ValueError("Width and height must be between 1 and 2000")


def dimensions(size, width=None, height=None, cell_aspect=0.5):
    validate_bounds(width, height, cell_aspect)
    w, h = size
    ratio = h / w * cell_aspect
    if width is None:
        width = 80 if height is None else max(1, round(height / ratio))
    if height is not None and round(width * ratio) > height:
        width = max(1, round(height / ratio))
    rows = max(1, round(width * ratio))
    if height is not None:
        rows = min(rows, height)
    if width > 2000 or rows > 2000 or width * rows > MAX_CELLS:
        raise ValueError(
            "Output exceeds 2,000 cells per side or 100,000 total; specify smaller bounds"
        )
    return width, rows
