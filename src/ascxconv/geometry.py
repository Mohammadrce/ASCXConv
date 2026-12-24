import math

MAX_SIDE = 2000
MAX_CELLS = 100_000


def validate_bounds(width, height, cell_aspect):
    if not math.isfinite(cell_aspect) or not 0.05 <= cell_aspect <= 4:
        raise ValueError("Cell aspect must be between 0.05 and 4")
    for value in (width, height):
        if value is not None and (
            isinstance(value, bool) or not 1 <= value <= MAX_SIDE
        ):
            raise ValueError("Width and height must be between 1 and 2000")


def validate_grid(cols, rows):
    if (
        cols < 1
        or rows < 1
        or cols > MAX_SIDE
        or rows > MAX_SIDE
        or cols * rows > MAX_CELLS
    ):
        raise ValueError(
            "Output exceeds 2,000 cells per side or 100,000 total; specify smaller bounds"
        )


def validate_drawing(drawing, *, max_width=None, max_height=None):
    rows = len(drawing)
    cols = max((len(row) for row in drawing), default=0)
    if rows == 0 or cols == 0:
        return
    validate_grid(cols, rows)
    if max_width is not None and cols > max_width:
        raise ValueError("Output exceeds the requested width")
    if max_height is not None and rows > max_height:
        raise ValueError("Output exceeds the requested height")


def dimensions(size, width=None, height=None, cell_aspect=0.5):
    validate_bounds(width, height, cell_aspect)
    w, h = size
    if w < 1 or h < 1:
        raise ValueError("Source dimensions must be positive")
    ratio = h / w * cell_aspect
    if width is None:
        width = 80 if height is None else max(1, round(height / ratio))
    if height is not None and round(width * ratio) > height:
        width = max(1, round(height / ratio))
    rows = max(1, round(width * ratio))
    if height is not None:
        rows = min(rows, height)
    validate_grid(width, rows)
    return width, rows
