import math
import warnings
from collections import deque
from functools import lru_cache
from io import BytesIO

import numpy as np
from PIL import Image, ImageCms, ImageEnhance, ImageOps

FORMATS = ("JPEG", "PNG", "WEBP", "BMP", "TIFF", "GIF")
MAX_PIXELS = 24_000_000


def load_image(path):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path, formats=FORMATS) as source:
                if max(source.size) > 32768 or min(source.size) < 1:
                    raise ValueError(
                        "Source dimensions must be between 1 and 32,768 pixels"
                    )
                if source.width * source.height > MAX_PIXELS:
                    raise ValueError("Image exceeds the 24-megapixel limit")
                image = ImageOps.exif_transpose(source)
                if profile := image.info.get("icc_profile"):
                    try:
                        base = (
                            image
                            if image.mode in ("RGB", "CMYK", "LAB", "L")
                            else image.convert("RGB")
                        )
                        rgb = ImageCms.profileToProfile(
                            base,
                            ImageCms.ImageCmsProfile(BytesIO(profile)),
                            ImageCms.createProfile("sRGB"),
                            outputMode="RGB",
                        )
                        if image.mode == "LAB":
                            return rgb.convert("RGBA")
                        rgb.putalpha(image.convert("RGBA").getchannel("A"))
                        return rgb
                    except (ImageCms.PyCMSError, OSError, ValueError):
                        warnings.warn(
                            "Ignoring an incompatible or damaged ICC profile",
                            RuntimeWarning,
                            stacklevel=2,
                        )
                if image.mode == "LAB":
                    rgb = ImageCms.profileToProfile(
                        image,
                        ImageCms.createProfile("LAB"),
                        ImageCms.createProfile("sRGB"),
                        outputMode="RGB",
                    )
                    return rgb.convert("RGBA")
                return image.convert("RGBA")
    except (
        OSError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        ImageCms.PyCMSError,
    ) as exc:
        raise ValueError(f"Cannot read image {str(path)!r}: {exc}") from exc


def remove_border(image, tolerance, *, color=None):
    if not 0 <= tolerance <= 255:
        raise ValueError("Background tolerance must be between 0 and 255")
    pixels = np.array(image)
    h, w = pixels.shape[:2]
    if color is None:
        corners = pixels[[0, 0, -1, -1], [0, -1, 0, -1]]
        candidates = corners[corners[:, 3] != 0, :3]
        if not len(candidates):
            return image
        distances = np.abs(candidates[:, None].astype(np.int16) - candidates)
        color = candidates[np.argmax((distances.max(axis=-1) <= tolerance).sum(axis=1))]
    mask = np.ones((h, w), dtype=bool)
    for channel, component in enumerate(color):
        samples = pixels[:, :, channel]
        low, high = (
            max(0, int(component) - tolerance),
            min(255, int(component) + tolerance),
        )
        mask &= (samples >= low) & (samples <= high)
    mask |= pixels[:, :, 3] == 0
    _clear_connected_runs(mask, pixels[:, :, 3])
    return Image.fromarray(pixels)


def _clear_connected_runs(mask, alpha):
    h = mask.shape[0]
    if mask.all():
        alpha[:] = 0
        return

    @lru_cache(maxsize=64)
    def runs(y):
        boundaries = np.flatnonzero(np.diff(mask[y], prepend=False, append=False))
        return boundaries[::2], boundaries[1::2]

    visited = np.zeros_like(mask)
    pending = deque()

    def visit(y, start, end):
        if not visited[y, start]:
            visited[y, start] = True
            pending.append((y, start, end))

    for y in range(h):
        if y in (0, h - 1) or mask[y, 0] or mask[y, -1]:
            starts, ends = runs(y)
            if y in (0, h - 1):
                for start, end in zip(starts, ends):
                    visit(y, start, end)
            else:
                if mask[y, 0]:
                    visit(y, starts[0], ends[0])
                if mask[y, -1]:
                    visit(y, starts[-1], ends[-1])

    # بازه‌های دو ردیف فقط وقتی وصلن که ستون مشترک داشته باشن.
    while pending:
        y, start, end = pending.popleft()
        alpha[y, start:end] = 0
        for adjacent in (y - 1, y + 1):
            if 0 <= adjacent < h:
                starts, ends = runs(adjacent)
                lo = ends.searchsorted(start, side="right")
                hi = starts.searchsorted(end)
                for left, right in zip(starts[lo:hi], ends[lo:hi]):
                    visit(adjacent, left, right)


def prepare(
    image,
    *,
    crop=None,
    remove_bg=False,
    tolerance=20,
    brightness=1,
    contrast=1,
    gamma=1,
    sharpen=0,
):
    if any(
        not math.isfinite(v) or not 0 < v <= 10 for v in (brightness, contrast, gamma)
    ):
        raise ValueError(
            "Brightness, contrast, and gamma must be positive and at most 10"
        )
    if not math.isfinite(sharpen) or not 0 <= sharpen <= 10:
        raise ValueError("Sharpen must be between 0 and 10")
    if crop is not None:
        x, y, w, h = crop
        if (
            min(x, y) < 0
            or min(w, h) <= 0
            or x + w > image.width
            or y + h > image.height
        ):
            raise ValueError("Crop must lie inside the image")
        image = image.crop((x, y, x + w, y + h))
    if remove_bg:
        image = remove_border(image, tolerance)
    if (brightness, contrast, gamma, sharpen) == (1, 1, 1, 0):
        return image
    rgb = image.convert("RGB")
    if brightness != 1:
        rgb = ImageEnhance.Brightness(rgb).enhance(brightness)
    if contrast != 1:
        rgb = ImageEnhance.Contrast(rgb).enhance(contrast)
    if gamma != 1:
        rgb = rgb.point([round(255 * (i / 255) ** (1 / gamma)) for i in range(256)] * 3)
    if sharpen:
        rgb = ImageEnhance.Sharpness(rgb).enhance(1 + sharpen)
    rgb.putalpha(image.getchannel("A"))
    return rgb


def sample(image, size, bg):
    rgba = image.resize(size, Image.Resampling.LANCZOS)
    canvas = Image.new("RGBA", size, (*bg, 255))
    canvas.alpha_composite(rgba)
    return np.asarray(canvas)[:, :, :3], np.asarray(rgba)[:, :, 3]
