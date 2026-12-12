from dataclasses import dataclass

RGB = tuple[int, int, int]


@dataclass(frozen=True, slots=True)
class Cell:
    char: str
    fg: RGB | None = None
    bg: RGB | None = None


Drawing = list[list[Cell]]
