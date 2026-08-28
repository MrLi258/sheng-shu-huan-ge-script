from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import yaml

from .models import PageState


@dataclass(frozen=True)
class CaptureSelection:
    name: str
    state: PageState
    rect: tuple[int, int, int, int]
    padding: int = 80
    threshold: float = 0.86


def validate_selection(selection: CaptureSelection, width: int, height: int) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", selection.name):
        raise ValueError("Template name may only contain letters, numbers, '-' and '_'")
    x1, y1, x2, y2 = selection.rect
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError(f"Selection {selection.rect} must be inside {width}x{height}")
    if selection.padding < 0:
        raise ValueError("Search padding cannot be negative")
    if not 0 < selection.threshold <= 1:
        raise ValueError("Threshold must be in the range (0, 1]")


def expanded_region(rect: tuple[int, int, int, int], padding: int, width: int, height: int) -> list[float]:
    x1, y1, x2, y2 = rect
    return [
        max(0, x1 - padding) / width,
        max(0, y1 - padding) / height,
        min(width, x2 + padding) / width,
        min(height, y2 + padding) / height,
    ]


def save_capture(
    screen: np.ndarray,
    selection: CaptureSelection,
    templates_directory: Path,
    captures_directory: Path,
) -> tuple[Path, Path, Path]:
    height, width = screen.shape[:2]
    validate_selection(selection, width, height)
    templates_directory.mkdir(parents=True, exist_ok=True)
    captures_directory.mkdir(parents=True, exist_ok=True)
    x1, y1, x2, y2 = selection.rect
    image_path = templates_directory / f"{selection.name}.png"
    metadata_path = templates_directory / f"{selection.name}.yaml"
    full_path = captures_directory / f"{selection.name}-full.png"
    if not cv2.imwrite(str(image_path), screen[y1:y2, x1:x2]):
        raise OSError(f"Failed to save template: {image_path}")
    if not cv2.imwrite(str(full_path), screen):
        raise OSError(f"Failed to save screenshot: {full_path}")
    metadata = {
        "name": selection.name,
        "file": image_path.name,
        "state": selection.state.value,
        "region": expanded_region(selection.rect, selection.padding, width, height),
        "threshold": selection.threshold,
        "click_offset": [0, 0],
    }
    metadata_path.write_text(yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return image_path, metadata_path, full_path


class VisualCollector:
    def __init__(self, screen: np.ndarray, default_threshold: float = 0.86):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.screen = screen
        self.height, self.width = screen.shape[:2]
        self.selection: CaptureSelection | None = None
        self.root = tk.Tk()
        self.root.title("圣树唤歌 · 可视化模板采集器")
        available_height = max(500, self.root.winfo_screenheight() - 180)
        available_width = max(400, self.root.winfo_screenwidth() - 420)
        self.scale = min(1.0, available_height / self.height, available_width / self.width)
        self.display_width = round(self.width * self.scale)
        self.display_height = round(self.height * self.scale)

        rgb = cv2.cvtColor(screen, cv2.COLOR_BGR2RGB)
        resized = cv2.resize(rgb, (self.display_width, self.display_height), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".ppm", cv2.cvtColor(resized, cv2.COLOR_RGB2BGR))
        if not ok:
            raise RuntimeError("Failed to prepare screenshot for the visual collector")
        self.photo = tk.PhotoImage(data=encoded.tobytes())

        outer = ttk.Frame(self.root, padding=10)
        outer.grid(sticky="nsew")
        self.canvas = tk.Canvas(outer, width=self.display_width, height=self.display_height, cursor="crosshair")
        self.canvas.grid(row=0, column=0, rowspan=12, padx=(0, 14))
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.bind("<ButtonPress-1>", self._start_drag)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._end_drag)

        ttk.Label(outer, text="在左侧拖动鼠标框选按钮或图标", wraplength=270).grid(row=0, column=1, sticky="w")
        ttk.Label(outer, text="模板名称").grid(row=1, column=1, sticky="w", pady=(12, 0))
        self.name_var = tk.StringVar()
        ttk.Entry(outer, textvariable=self.name_var, width=32).grid(row=2, column=1, sticky="ew")
        ttk.Label(outer, text="页面状态").grid(row=3, column=1, sticky="w", pady=(12, 0))
        self.state_var = tk.StringVar(value=PageState.HOME.value)
        ttk.Combobox(outer, textvariable=self.state_var, state="readonly",
                     values=[state.value for state in PageState if state != PageState.UNKNOWN], width=29).grid(row=4, column=1, sticky="ew")
        ttk.Label(outer, text="搜索区域外扩像素").grid(row=5, column=1, sticky="w", pady=(12, 0))
        self.padding_var = tk.IntVar(value=80)
        ttk.Spinbox(outer, from_=0, to=1000, textvariable=self.padding_var, width=30).grid(row=6, column=1, sticky="ew")
        ttk.Label(outer, text="匹配阈值").grid(row=7, column=1, sticky="w", pady=(12, 0))
        self.threshold_var = tk.DoubleVar(value=default_threshold)
        ttk.Spinbox(outer, from_=0.50, to=1.0, increment=0.01, textvariable=self.threshold_var, width=30).grid(row=8, column=1, sticky="ew")
        self.coords_var = tk.StringVar(value="尚未框选")
        ttk.Label(outer, textvariable=self.coords_var, wraplength=270).grid(row=9, column=1, sticky="w", pady=(14, 8))
        self.error_var = tk.StringVar()
        ttk.Label(outer, textvariable=self.error_var, foreground="#b00020", wraplength=270).grid(row=10, column=1, sticky="w")
        buttons = ttk.Frame(outer)
        buttons.grid(row=11, column=1, sticky="sew", pady=(18, 0))
        ttk.Button(buttons, text="取消", command=self.root.destroy).pack(side="right")
        ttk.Button(buttons, text="保存模板", command=self._save).pack(side="right", padx=(0, 8))

        self.drag_start: tuple[int, int] | None = None
        self.rect_id: int | None = None
        self.pixel_rect: tuple[int, int, int, int] | None = None

    def _canvas_point(self, event) -> tuple[int, int]:
        return max(0, min(self.display_width, event.x)), max(0, min(self.display_height, event.y))

    def _start_drag(self, event) -> None:
        self.drag_start = self._canvas_point(event)
        if self.rect_id is not None:
            self.canvas.delete(self.rect_id)
        x, y = self.drag_start
        self.rect_id = self.canvas.create_rectangle(x, y, x, y, outline="#ff3030", width=2)

    def _drag(self, event) -> None:
        if self.drag_start is None or self.rect_id is None:
            return
        x, y = self._canvas_point(event)
        self.canvas.coords(self.rect_id, *self.drag_start, x, y)

    def _end_drag(self, event) -> None:
        if self.drag_start is None:
            return
        end = self._canvas_point(event)
        sx, sy = self.drag_start
        dx1, dx2 = sorted((sx, end[0]))
        dy1, dy2 = sorted((sy, end[1]))
        self.pixel_rect = (
            max(0, round(dx1 / self.scale)), max(0, round(dy1 / self.scale)),
            min(self.width, round(dx2 / self.scale)), min(self.height, round(dy2 / self.scale)),
        )
        self.coords_var.set(f"原图坐标：{self.pixel_rect}\n尺寸：{self.pixel_rect[2]-self.pixel_rect[0]} × {self.pixel_rect[3]-self.pixel_rect[1]}")
        self.drag_start = None

    def _save(self) -> None:
        try:
            if self.pixel_rect is None:
                raise ValueError("请先在截图上拖动鼠标框选模板")
            selection = CaptureSelection(
                self.name_var.get().strip(), PageState(self.state_var.get()), self.pixel_rect,
                int(self.padding_var.get()), float(self.threshold_var.get()),
            )
            validate_selection(selection, self.width, self.height)
            self.selection = selection
            self.root.destroy()
        except (ValueError, self.tk.TclError) as exc:
            self.error_var.set(str(exc))

    def run(self) -> CaptureSelection | None:
        self.root.mainloop()
        return self.selection

