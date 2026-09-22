"""FrameDiffer 静止帧差门控测试（spec 007 US3 / data-model §4）。

口径：720×1280 画面切成 12×20 网格（每格 60×64）；
- 单格内前后帧灰度差 >25 的像素占比 >2% 判该格变化；
- 全局变化格占比 <3% 判静止（is_idle=True，整轮检测跳过）；
- 首帧一律非静止，避免启动漏检。
"""
from __future__ import annotations

import numpy as np

from shengshu_bot.frame import (
    FrameDiffer,
    FRAME_DIFF_CELL_CHANGED_RATIO,
    FRAME_DIFF_CELL_GRAY_DELTA,
    FRAME_DIFF_GLOBAL_IDLE_RATIO,
    FRAME_DIFF_GRID_COLS,
    FRAME_DIFF_GRID_ROWS,
)
from shengshu_bot.geometry import NormalizedRegion

WIDTH, HEIGHT = 720, 1280
CELL_W = WIDTH // FRAME_DIFF_GRID_COLS   # 60
CELL_H = HEIGHT // FRAME_DIFF_GRID_ROWS  # 64
CELL_PIXELS = CELL_W * CELL_H            # 3840


def black_screen() -> np.ndarray:
    return np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)


def feed_idle(differ: FrameDiffer) -> None:
    """喂一帧建立基线（首帧非静止），使下一帧可被判静止。"""
    differ.update(black_screen())


def test_first_frame_is_never_idle():
    differ = FrameDiffer()
    diff = differ.update(black_screen())
    assert diff.is_idle is False
    # 首帧视为全画面变化，保证任何锚点区域都会被检测
    assert diff.changed_cells.all()
    assert diff.changed_ratio == 1.0


def test_identical_frames_are_idle():
    differ = FrameDiffer()
    differ.update(black_screen())
    diff = differ.update(black_screen())
    assert diff.is_idle is True
    assert not diff.changed_cells.any()
    assert diff.changed_ratio == 0.0


def test_small_grayscale_jitter_below_delta_keeps_idle():
    """整屏 ±10 灰度噪声（小于像素差阈值 25）不得唤醒检测。"""
    differ = FrameDiffer()
    differ.update(black_screen())
    rng = np.random.RandomState(20260922)
    noise = black_screen()
    noise[:] = rng.randint(0, FRAME_DIFF_CELL_GRAY_DELTA - 15, (HEIGHT, WIDTH, 3))
    assert differ.update(noise).is_idle is True
    # 再来一帧不同的低幅噪声，彼此差值仍 <25，依旧静止
    noise2 = black_screen()
    noise2[:] = rng.randint(0, FRAME_DIFF_CELL_GRAY_DELTA - 15, (HEIGHT, WIDTH, 3))
    assert differ.update(noise2).is_idle is True


def test_local_popup_marks_only_covered_cells():
    """局部贴入一块 >3% 网格的弹窗底板：非静止，且只有覆盖格区域 changed。"""
    differ = FrameDiffer()
    differ.update(black_screen())
    popup = black_screen()
    # 覆盖 col 2..5（x 120..360）× row 3..5（y 192..384）= 12 格（5% > 3%）
    x0, x1 = 2 * CELL_W, 6 * CELL_W
    y0, y1 = 3 * CELL_H, 6 * CELL_H
    popup[y0:y1, x0:x1] = 255
    diff = differ.update(popup)
    assert diff.is_idle is False
    assert diff.changed_cells.sum() == 12
    inside = NormalizedRegion(x0 / WIDTH, y0 / HEIGHT, x1 / WIDTH, y1 / HEIGHT)
    assert diff.region_changed(inside) is True
    # 弹窗内部一个更小的子区域也应判变化
    inner = NormalizedRegion((x0 + 10) / WIDTH, (y0 + 10) / HEIGHT,
                             (x0 + 30) / WIDTH, (y0 + 30) / HEIGHT)
    assert diff.region_changed(inner) is True
    # 右下角远离弹窗的区域无变化
    outside = NormalizedRegion(600 / WIDTH, 1100 / HEIGHT, 700 / WIDTH, 1240 / HEIGHT)
    assert diff.region_changed(outside) is False


def test_full_screen_region_tracks_global_change():
    differ = FrameDiffer()
    differ.update(black_screen())
    full = NormalizedRegion(0.0, 0.0, 1.0, 1.0)
    assert differ.update(black_screen()).region_changed(full) is False
    popup = black_screen()
    popup[3 * CELL_H:6 * CELL_H, 2 * CELL_W:6 * CELL_W] = 200
    assert differ.update(popup).region_changed(full) is True


def test_cell_changed_ratio_boundary():
    """单格判据边界：变化像素占比 >2% 才判该格变化（3840 像素 → 阈值约 77）。"""
    threshold_pixels = int(np.ceil(FRAME_DIFF_CELL_CHANGED_RATIO * CELL_PIXELS))  # 77

    def screen_with_changed_pixels(count: int) -> np.ndarray:
        screen = black_screen()
        # 全部放进左上角第 0 格（宽 60），用多行铺满 count 个像素
        rows = int(np.ceil(count / CELL_W))
        screen[0:rows, 0:CELL_W] = 255
        placed = rows * CELL_W
        if placed > count:  # 最后一行多余像素改回黑色，精确控制数量
            screen[rows - 1, count - (rows - 1) * CELL_W:CELL_W] = 0
        return screen

    over = FrameDiffer()
    over.update(black_screen())
    diff_over = over.update(screen_with_changed_pixels(threshold_pixels))
    assert diff_over.changed_cells[0, 0] is np.bool_(True)

    under = FrameDiffer()
    under.update(black_screen())
    diff_under = under.update(screen_with_changed_pixels(threshold_pixels - 8))
    assert diff_under.changed_cells[0, 0] is np.bool_(False)


def test_idle_threshold_requires_three_percent_of_cells():
    """变化格占比恰好低于 3% 仍判静止（噪声/微小动画不唤醒）。"""
    total = FRAME_DIFF_GRID_COLS * FRAME_DIFF_GRID_ROWS
    needed = int(np.ceil(FRAME_DIFF_GLOBAL_IDLE_RATIO * total))  # 8 格达 3%
    assert needed == 8

    def screen_with_changed_cells(cells: int) -> np.ndarray:
        screen = black_screen()
        for index in range(cells):
            col = index % FRAME_DIFF_GRID_COLS
            row = index // FRAME_DIFF_GRID_COLS
            screen[row * CELL_H:(row + 1) * CELL_H,
                   col * CELL_W:(col + 1) * CELL_W] = 255
        return screen

    few = FrameDiffer()
    few.update(black_screen())
    assert few.update(screen_with_changed_cells(needed - 1)).is_idle is True  # 7 格

    enough = FrameDiffer()
    enough.update(black_screen())
    assert enough.update(screen_with_changed_cells(needed)).is_idle is False  # 8 格


def test_dimension_change_is_treated_as_first_frame():
    differ = FrameDiffer(cols=6, rows=10)
    small = np.zeros((200, 120, 3), dtype=np.uint8)
    assert differ.update(small).is_idle is False
    assert differ.update(small).is_idle is True
    standard = black_screen()
    # 切换到不同尺寸不应崩溃，且按首帧处理（非静止）
    diff = differ.update(standard)
    assert diff.is_idle is False
