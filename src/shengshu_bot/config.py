from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .geometry import NormalizedRegion
from .runtime import RunMode


@dataclass(frozen=True)
class AppConfig:
    serial: str
    adb_path: str
    width: int
    height: int
    package_name: str
    activity: str | None
    mode: RunMode
    poll_interval_seconds: float
    template_threshold: float
    tasks_path: Path
    logs_path: Path
    failure_path: Path
    forbidden_regions: list[NormalizedRegion]
    automation_path: Path = Path("config/automation.yaml")
    interrupts_path: Path = Path("assets/interrupts")
    scenes_path: Path = Path("assets/scenes")
    ocr_config_path: Path | None = None
    accounts_path: Path = Path("config/accounts.yaml")
    account_lifecycle_path: Path = Path("config/account-lifecycle.yaml")
    # 帧源（spec 007 US5）：on-demand（ADB screencap，默认）| stream（minicap 常驻帧流）
    frame_source: str = "on-demand"
    stream_assets_path: Path = Path("assets/runtime/minicap")
    # 触控注入（spec 008 US1）：adb（input，默认）| maatouch（app_process 常驻触控）
    touch_source: str = "adb"
    touch_assets_path: Path = Path("assets/runtime/maatouch")
    # 是否允许高性能方案（minicap 帧流 / MaaTouch 触控）不可用时自动降级到 ADB。
    # 默认 False：不接受静默降级——高效模式与降级模式下同一工作流结果可能不同，宁可显式失败。
    allow_runtime_fallback: bool = False
    # minicap 推流 JPEG 质量（1-100）。默认 100（近无损）：与 ADB screencap 颜色对齐，
    # 保证依赖颜色的 color_filter / 模板匹配在"模板识别测试"与"实际运行"下结果一致。
    minicap_jpeg_quality: int = 100
    # 配置文件自身路径，用于工作台写回设置（load_config 时注入，不来自 yaml）
    config_path: Path | None = None


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}. Copy config/config.example.yaml first.")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    device = data.get("device", {})
    game = data.get("game", {})
    automation = data.get("automation", {})
    paths = data.get("paths", {})
    safety = data.get("safety", {})
    ocr = data.get("ocr", {})
    minicap_quality = int(device.get("minicap_jpeg_quality", 100))
    if not 1 <= minicap_quality <= 100:
        raise ValueError("device.minicap_jpeg_quality 必须在 1-100 之间")
    required = {"device.serial": device.get("serial")}
    missing = [key for key, value in required.items() if not value or value == "CHANGE_ME"]
    if missing:
        raise ValueError("Missing required config values: " + ", ".join(missing))
    return AppConfig(
        serial=str(device["serial"]), adb_path=str(device.get("adb_path", "adb")),
        width=int(device.get("width", 720)), height=int(device.get("height", 1280)),
        package_name=str(game["package_name"]), activity=game.get("activity"),
        mode=RunMode(automation.get("mode", "confirm")),
        poll_interval_seconds=float(automation.get("poll_interval_seconds", 0.5)),
        template_threshold=float(automation.get("template_threshold", 0.97)),
        tasks_path=Path(paths.get("tasks", "assets/tasks")),
        logs_path=Path(paths.get("logs", "logs")),
        failure_path=Path(paths.get("failure_screenshots", "screenshots/failures")),
        forbidden_regions=[NormalizedRegion(*map(float, item)) for item in safety.get("forbidden_regions", [])],
        automation_path=Path(paths.get("automation", "config/automation.yaml")),
        interrupts_path=Path(paths.get("interrupts", "assets/interrupts")),
        scenes_path=Path(paths.get("scenes", "assets/scenes")),
        ocr_config_path=Path(ocr["config_path"]) if ocr.get("config_path") else None,
        accounts_path=Path(paths.get("accounts", "config/accounts.yaml")),
        account_lifecycle_path=Path(paths.get("account_lifecycle", "config/account-lifecycle.yaml")),
        frame_source=str(device.get("frame_source", "on-demand")),
        stream_assets_path=Path(device.get("stream_assets", "assets/runtime/minicap")),
        touch_source=str(device.get("touch_source", "adb")),
        touch_assets_path=Path(device.get("touch_assets", "assets/runtime/maatouch")),
        allow_runtime_fallback=bool(device.get("allow_fallback", False)),
        minicap_jpeg_quality=minicap_quality,
        config_path=path,
    )
