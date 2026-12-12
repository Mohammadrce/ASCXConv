import numpy as np
from PIL import Image

from .colors import LINEAR, LUMA
from .image import remove_border
from .render import Cell

PADDING = 3
HEADER_ROWS = 2


def matte(image):
    """پس‌زمینهٔ یکدست رو پیدا کن و پیکسل‌های اصلی رو نگه دار."""
    if image.getchannel("A").getextrema()[0] < 255:
        return image
    preview = image.copy()
    preview.thumbnail((768, 768), Image.Resampling.LANCZOS)
    px = np.asarray(preview)
    corner = px[[0, 0, -1, -1], [0, -1, 0, -1], :3].astype(np.int16)
    agreement = (np.abs(corner[:, None] - corner).max(axis=-1) <= 12).sum(axis=1)
    rim = np.concatenate((px[0, :, :3], px[-1, :, :3], px[:, 0, :3], px[:, -1, :3]))
    means = corner.mean(axis=1)
    neutral = (np.ptp(corner, axis=1) <= 16) & ((means <= 28) | (means >= 226))
    shares = (np.abs(rim[:, None].astype(np.int16) - corner).max(axis=-1) <= 18).mean(
        axis=0
    )
    suitable = (
        neutral & (agreement >= 2) & (shares >= np.where(agreement == 2, 0.50, 0.40))
    )
    if not suitable.any():
        return image
    reference = corner[np.where(suitable, shares, -1).argmax()]
    cutout = remove_border(preview, 18, color=reference)
    opacity = cutout.getchannel("A")
    removed = (np.asarray(opacity) == 0).mean()
    if not 0.12 <= removed <= 0.92:
        return image
    if cutout.size == image.size:
        return cutout
    result = image.copy()
    result.putalpha(opacity.resize(image.size, Image.Resampling.LANCZOS))
    return result


def card(drawing, title, *, bg, color, width):
    if not 1 <= len(title) <= 40 or any(not 32 <= ord(ch) <= 126 for ch in title):
        raise ValueError("Card title must contain 1 to 40 printable ASCII characters")
    light = LINEAR[list(bg)] @ LUMA > 0.45
    accent = ((0, 104, 78) if light else (86, 223, 173)) if color else None
    rail = Cell("▎" if color else "|", accent)
    inset = [Cell(" "), rail, Cell(" ")]
    header = [Cell(ch, accent) for ch in title[:width]]
    return [inset + header, *(inset + row for row in drawing), [Cell(" ")]]
