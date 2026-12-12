import numpy as np

# ترتیب بیت‌ها: بالا چپ، بالا راست، پایین چپ، پایین راست.
QUADRANTS = " ▘▝▀▖▌▞▛▗▚▐▜▄▙▟█"
BRAILLE_BITS = (0, 3, 1, 4, 2, 5, 6, 7)


def coverage(bits, count):
    return ((bits >> np.arange(count)) & 1).astype(np.float32)


def _patterns():
    for index, char in enumerate(QUADRANTS):
        mask = coverage(index, 4).reshape(2, 2)
        yield char, mask.repeat(4, axis=0).repeat(2, axis=1)
    # بین نقطه‌های بریل کمی فاصله بذار.
    for index in range(1, 256):
        mask = np.zeros((8, 4), dtype=np.float32)
        for pos, bit in enumerate(BRAILLE_BITS):
            if index & (1 << bit):
                row, col = divmod(pos, 2)
                mask[row * 2, col * 2] = 1
                mask[row * 2, col * 2 + 1] = 0.65
                mask[row * 2 + 1, col * 2] = 0.40
        yield chr(0x2800 + index), mask


HIGH_PATTERNS = dict(_patterns())


def mask_for(char):
    if char == "▎":
        return coverage(1, 4)[None, :].repeat(8, axis=0)
    return HIGH_PATTERNS.get(char)
