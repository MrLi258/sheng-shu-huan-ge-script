from __future__ import annotations

from dataclasses import dataclass
from math import ceil, floor


@dataclass(frozen=True)
class Point:
    x: int = 0
    y: int = 0


@dataclass(frozen=True)
class NormalizedRegion:
    x1: float
    y1: float
    x2: float
    y2: float

    def pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        values = (self.x1, self.y1, self.x2, self.y2)
        if not all(0 <= value <= 1 for value in values) or self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError(f"Invalid normalized region: {values}")
        # Keep the normalized rectangle inclusive of its requested pixel area:
        # floating-point conversion must never shrink its right or bottom edge.
        return floor(self.x1 * width), floor(self.y1 * height), ceil(self.x2 * width), ceil(self.y2 * height)


@dataclass(frozen=True)
class PixelRegion:
    x: int
    y: int
    width: int
    height: int

    def validate(self, screen_width: int, screen_height: int) -> None:
        if self.x < 0 or self.y < 0 or self.width <= 0 or self.height <= 0:
            raise ValueError("区域原点必须非负且宽高必须为正数")
        if self.x + self.width > screen_width or self.y + self.height > screen_height:
            raise ValueError(f"区域超出 {screen_width}x{screen_height} 屏幕")

    def contains(self, point: Point) -> bool:
        return self.x <= point.x <= self.x + self.width and self.y <= point.y <= self.y + self.height
