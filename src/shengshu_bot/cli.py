from __future__ import annotations

import argparse
import logging
import shutil
import sys
from pathlib import Path

import cv2
import yaml

from .config import AppConfig, load_config
from .collector import VisualCollector, save_capture
from .device import AdbDevice, DeviceError
from .models import PageState, Region, RunMode, TaskContext, TaskStatus
from .tasks import DailySigninTask
from .vision import VisionEngine, VisionError, load_templates


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="shengshu-bot", description="圣树唤歌日常自动化框架")
    root.add_argument("--config", type=Path, default=Path("config/config.yaml"))
    root.add_argument("--serial", help="Override configured ADB serial")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Check environment and device")
    capture = commands.add_parser("capture", help="Capture and crop a template")
    capture.add_argument("name")
    capture.add_argument("--state", choices=[item.value for item in PageState], required=True)
    capture.add_argument("--rect", nargs=4, type=int, metavar=("X1", "Y1", "X2", "Y2"), required=True)
    capture.add_argument("--region", nargs=4, type=float, default=(0, 0, 1, 1))
    capture.add_argument("--threshold", type=float)
    commands.add_parser("recognize", help="Recognize the current page without clicking")
    commands.add_parser("capture-ui", help="Open the visual template collector")
    run = commands.add_parser("run", help="Run a task")
    run.add_argument("task", choices=["daily-signin"])
    run.add_argument("--mode", choices=[item.value for item in RunMode])
    return root


def _device(config: AppConfig, serial: str | None) -> AdbDevice:
    return AdbDevice(serial or config.serial, config.adb_path)


def _confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in {"y", "yes"}


def _doctor(config: AppConfig, device: AdbDevice) -> int:
    checks: list[tuple[str, bool, str]] = []
    checks.append(("Python", sys.version_info[:2] == (3, 12), sys.version.split()[0]))
    checks.append(("OpenCV", True, cv2.__version__))
    adb_found = shutil.which(config.adb_path) is not None or Path(config.adb_path).exists()
    checks.append(("ADB", adb_found, config.adb_path))
    online = adb_found and device.is_online()
    checks.append(("Device", online, device.serial))
    if online:
        try:
            size = device.display_size()
            checks.append(("Resolution", size == (config.width, config.height), f"{size[0]}x{size[1]}"))
        except DeviceError as exc:
            checks.append(("Resolution", False, str(exc)))
    package_ok = bool(config.package_name and config.package_name != "CHANGE_ME")
    checks.append(("Package", package_ok, config.package_name))
    for name, ok, detail in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")
    return 0 if all(ok for _, ok, _ in checks) else 1


def _capture(config: AppConfig, device: AdbDevice, args: argparse.Namespace) -> int:
    screen = device.screenshot()
    VisionEngine((config.width, config.height)).validate_screen(screen)
    x1, y1, x2, y2 = args.rect
    if not (0 <= x1 < x2 <= config.width and 0 <= y1 < y2 <= config.height):
        raise ValueError("--rect must be inside the configured screen")
    config.templates_path.mkdir(parents=True, exist_ok=True)
    raw_dir = Path("screenshots/captures")
    raw_dir.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(raw_dir / f"{args.name}-full.png"), screen)
    filename = f"{args.name}.png"
    cv2.imwrite(str(config.templates_path / filename), screen[y1:y2, x1:x2])
    metadata = {
        "name": args.name, "file": filename, "state": args.state,
        "region": list(args.region), "threshold": args.threshold or config.template_threshold,
        "click_offset": [0, 0],
    }
    (config.templates_path / f"{args.name}.yaml").write_text(
        yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    print(f"Captured {args.name} to {config.templates_path}")
    return 0


def _capture_ui(config: AppConfig, device: AdbDevice) -> int:
    screen = device.screenshot()
    VisionEngine((config.width, config.height)).validate_screen(screen)
    selection = VisualCollector(screen, config.template_threshold).run()
    if selection is None:
        print("Capture cancelled")
        return 1
    image, metadata, full = save_capture(
        screen, selection, config.templates_path, Path("screenshots/captures")
    )
    print(f"Template: {image}\nMetadata: {metadata}\nFull screenshot: {full}")
    return 0


def _context(config: AppConfig, device: AdbDevice, mode: RunMode) -> TaskContext:
    return TaskContext(
        device=device, vision=VisionEngine((config.width, config.height)),
        templates=load_templates(config.templates_path, config.template_threshold), mode=mode,
        width=config.width, height=config.height, timeout_seconds=config.timeout_seconds,
        poll_interval_seconds=config.poll_interval_seconds, max_retries=config.max_retries,
        forbidden_regions=config.forbidden_regions, failure_directory=config.failure_path, confirm=_confirm,
    )


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        config = load_config(args.config)
        config.logs_path.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=config.logs_path / "shengshu-bot.log", level=logging.INFO)
        device = _device(config, args.serial)
        if args.command == "doctor": return _doctor(config, device)
        if args.command == "capture": return _capture(config, device, args)
        if args.command == "capture-ui": return _capture_ui(config, device)
        context = _context(config, device, RunMode(getattr(args, "mode", None) or config.mode))
        if not context.templates:
            print("No templates found. Use the capture command first.", file=sys.stderr)
            return 2
        if args.command == "recognize":
            match = context.vision.recognize(device.screenshot(), context.templates)
            print("unknown" if match is None else f"{match.state.value}: {match.template_name} ({match.confidence:.3f})")
            return 1 if match is None else 0
        result = DailySigninTask().run(context)
        print(f"{result.status.value}: {result.message}")
        return 0 if result.status in {TaskStatus.SUCCESS, TaskStatus.ALREADY_DONE, TaskStatus.DRY_RUN} else 1
    except (FileNotFoundError, ValueError, DeviceError, VisionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
