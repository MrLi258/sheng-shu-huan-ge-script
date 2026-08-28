from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from .models import Region, RunMode


@dataclass(frozen=True)
class AppConfig:
    serial: str
    adb_path: str
    width: int
    height: int
    package_name: str
    activity: str | None
    mode: RunMode
    timeout_seconds: float
    poll_interval_seconds: float
    max_retries: int
    template_threshold: float
    templates_path: Path
    logs_path: Path
    failure_path: Path
    forbidden_regions: list[Region]


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        raise FileNotFoundError(f"Config not found: {path}. Copy config/config.example.yaml first.")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    device = data.get("device", {})
    game = data.get("game", {})
    automation = data.get("automation", {})
    paths = data.get("paths", {})
    safety = data.get("safety", {})
    required = {"device.serial": device.get("serial")}
    missing = [key for key, value in required.items() if not value or value == "CHANGE_ME"]
    if missing:
        raise ValueError("Missing required config values: " + ", ".join(missing))
    return AppConfig(
        serial=str(device["serial"]), adb_path=str(device.get("adb_path", "adb")),
        width=int(device.get("width", 720)), height=int(device.get("height", 1280)),
        package_name=str(game["package_name"]), activity=game.get("activity"),
        mode=RunMode(automation.get("mode", "confirm")),
        timeout_seconds=float(automation.get("timeout_seconds", 12)),
        poll_interval_seconds=float(automation.get("poll_interval_seconds", 0.5)),
        max_retries=int(automation.get("max_retries", 2)),
        template_threshold=float(automation.get("template_threshold", 0.86)),
        templates_path=Path(paths.get("templates", "assets/templates")),
        logs_path=Path(paths.get("logs", "logs")),
        failure_path=Path(paths.get("failure_screenshots", "screenshots/failures")),
        forbidden_regions=[Region(*map(float, item)) for item in safety.get("forbidden_regions", [])],
    )
