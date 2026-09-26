from __future__ import annotations
from .scenes.loader import scene_manifest_paths

import argparse
import importlib.util
import logging
import os
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np

from .collector import CaptureWriter, ManifestEditor
from .collector_ui import OcrRegionCollector, SceneAnchorCollector, TaskTemplateCollector, confirm_manifest_diff
from .config import AppConfig, load_config
from .device import AdbDevice, AndroidDevice, DeviceError, FastTouchDevice, SynchronizedDevice
from .extensions import VisionFunctionRegistry
from .ocr import RapidOcrService
from .orchestration.task_runner import TaskRunner
from .runtime import RunMode, TaskContext, TaskStatus
from .scenes import SceneError, SceneLoader, SceneRecognizer
from .vision import VisionEngine, VisionError
from .workflow import TaskDefinitionLoader, TaskValidationError, WorkflowExecutor


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="shengshu-bot", description="圣树唤歌原子化自动化框架")
    root.add_argument("--config", type=Path, default=Path("config/config.yaml"))
    root.add_argument("--serial", help="覆盖配置中的 ADB serial")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查环境和设备")
    recognize = commands.add_parser("recognize", help="匹配任务的全部模板，不执行动作")
    recognize.add_argument("--task", required=True)
    capture = commands.add_parser("capture-ui", help="打开 schema v2 可视化采集器")
    capture_modes = capture.add_subparsers(dest="capture_mode", required=True)
    task_template = capture_modes.add_parser("task-template", help="采集任务 templates 图片")
    task_template.add_argument("--task", required=True)
    task_template.add_argument("--image", type=Path, help="从本地图片采集，不连接 ADB")
    scene_anchor = capture_modes.add_parser("scene-anchor", help="创建场景或追加场景锚点")
    scene_anchor.add_argument("--scene", required=True, help="完整场景 ID，例如 scene.boss.national")
    scene_anchor.add_argument("--image", type=Path, help="从本地图片采集，不连接 ADB")
    scene_template = capture_modes.add_parser("scene-template", help="采集场景返回路线使用的模板")
    scene_template.add_argument("--scene", required=True, help="完整场景 ID")
    scene_template.add_argument("--image", type=Path, help="从本地图片采集，不连接 ADB")
    ocr_region = capture_modes.add_parser("ocr-region", help="实时调试 OCR 和正则")
    ocr_region.add_argument("--task", required=True)
    ocr_region.add_argument("--image", type=Path, help="从本地图片采集，不连接 ADB")
    run = commands.add_parser("run", help="执行任务 main 工作流")
    run.add_argument("task")
    run.add_argument("--mode", choices=[item.value for item in RunMode])
    for editor_command in ("workbench", "workflow-editor"):
        editor = commands.add_parser(editor_command, help="启动本地可视化开发与运行工作台")
        editor.add_argument("--task")
        editor.add_argument("--port", type=int, default=0)
        editor.add_argument("--no-open", action="store_true")
    daemon = commands.add_parser("daemon", help="持续调度普通任务、定时任务和弹窗")
    daemon.add_argument("--profile", default="default")
    daemon.add_argument("--mode", choices=[item.value for item in RunMode])
    return root


def _device(config: AppConfig, serial: str | None) -> AndroidDevice:
    target = serial or config.serial
    adb = AdbDevice(target, config.adb_path)
    backend = None
    if config.touch_source in ("maatouch", "minitouch"):
        from .touch import MaaTouchBackend
        backend = MaaTouchBackend(
            target, config.adb_path, width=config.width, height=config.height,
            assets_dir=config.touch_assets_path)
    return SynchronizedDevice(FastTouchDevice(adb, backend,
                                              allow_fallback=config.allow_runtime_fallback))


def _fast(device: AndroidDevice) -> FastTouchDevice | None:
    inner = getattr(device, "device", None)
    return inner if isinstance(inner, FastTouchDevice) else None


def _start_touch(device: AndroidDevice) -> None:
    fast = _fast(device)
    if fast is None or fast.backend is None:
        return
    try:
        fast.start()
    except DeviceError as exc:
        if not getattr(fast, "allow_fallback", False):
            # 不接受降级：常驻触控部署/握手失败直接上抛，不静默回退 adb input
            raise
        # 常驻触控部署/握手失败：降级为纯 adb input，不阻断使用
        print(f"[WARN] 常驻触控启动失败，回退 adb input: {exc}")
        fast.backend = None


def _close_touch(device: AndroidDevice) -> None:
    fast = _fast(device)
    if fast is None or fast.backend is None:
        return
    try:
        fast.close()
    except DeviceError:
        pass


def bind_device_events(device: AndroidDevice, event_sink) -> None:
    """事件通道就绪后，把常驻触控后端与共享帧源的状态/回退/重连事件接入（可观测，spec008）。

    触控后端与帧源在设备构建 / 首个 context 阶段就已创建（彼时事件通道尚不存在），
    故需在 context 的 event_sink 就绪后调用本函数补绑；无 sink 时为空操作。
    """
    if event_sink is None:
        return
    # 共享帧源事件：把当前 sink 注册到设备，帧源经设备级转发 sink 动态上报
    try:
        from .frame import _SHARED_FRAME_EVENT_TARGET_ATTR
        setattr(device, _SHARED_FRAME_EVENT_TARGET_ATTR, event_sink)
    except Exception:  # noqa: BLE001
        pass
    # 触控后端事件
    fast = _fast(device)
    backend = getattr(fast, "backend", None) if fast else None
    if backend is None or not hasattr(backend, "_on_event"):
        return

    def _on_touch(event: str, payload: dict) -> None:
        detail = ", ".join(f"{k}={v}" for k, v in (payload or {}).items())
        event_sink.publish(
            "touch-event", stage="touch",
            message=f"触控 {event} {detail}".strip()[:200])

    backend._on_event = _on_touch


def _confirm(prompt: str) -> bool:
    return input(prompt).strip().lower() in {"y", "yes"}


def _context(config: AppConfig, device: AndroidDevice, mode: RunMode) -> TaskContext:
    context = TaskContext(
        device=device,
        vision=VisionEngine((config.width, config.height)),
        mode=mode,
        width=config.width,
        height=config.height,
        poll_interval_seconds=config.poll_interval_seconds,
        forbidden_regions=config.forbidden_regions,
        failure_directory=config.failure_path,
        confirm=_confirm,
        ocr_service=RapidOcrService(config.ocr_config_path),
        extension_registry=VisionFunctionRegistry(),
    )
    if config.scenes_path.exists() and any(scene_manifest_paths(config.scenes_path)):
        context.scene_matcher = SceneRecognizer(context.vision, config.scenes_path, config.width, config.height, context.ocr_service)
    from .frame import get_shared_frame_source
    context.frame_source = get_shared_frame_source(device, config=config)
    return context


def _doctor(config: AppConfig, device: AndroidDevice) -> int:
    checks: list[tuple[str, bool, str]] = [
        ("Python", sys.version_info[:2] == (3, 12), sys.version.split()[0]),
        ("OpenCV", True, cv2.__version__),
    ]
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
    checks.append(("Package", bool(config.package_name and config.package_name != "CHANGE_ME"), config.package_name))
    for label, path in (("Tasks path", config.tasks_path), ("Scenes path", config.scenes_path)):
        probe = path if path.exists() else path.parent
        checks.append((label, probe.exists() and os.access(probe, os.W_OK), str(path)))
    try:
        scene_files = tuple(scene_manifest_paths(config.scenes_path)) if config.scenes_path.exists() else ()
        if scene_files:
            catalog = SceneLoader().load(config.scenes_path)
            checks.append(("Scenes", True, f"{len(catalog.scenes)} scenes"))
        else:
            checks.append(("Scenes", True, "未配置；scene_is() 将不可用"))
    except (SceneError, TaskValidationError) as exc:
        checks.append(("Scenes", False, str(exc)))
    uses_ocr = any("type: ocr" in path.read_text(encoding="utf-8", errors="ignore") for path in config.tasks_path.glob("*/task.yaml"))
    if uses_ocr:
        ok = importlib.util.find_spec("rapidocr") is not None and importlib.util.find_spec("onnxruntime") is not None
        checks.append(("RapidOCR", ok, "installed" if ok else "run: uv sync --extra ocr"))
    for name, ok, detail in checks:
        print(f"[{'OK' if ok else 'FAIL'}] {name}: {detail}")
    return 0 if all(ok for _, ok, _ in checks) else 1


def _capture_screen(device: AndroidDevice | None, image_path: Path | None):
    if image_path is None:
        if device is None:
            raise DeviceError("实时采集需要 ADB 设备")
        return device.screenshot()
    path = image_path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"采集源图片不存在: {path}")
    try:
        encoded = np.fromfile(path, dtype=np.uint8)
        screen = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    except (OSError, ValueError, cv2.error) as exc:
        raise ValueError(f"无法读取采集源图片 {path}: {exc}") from exc
    if screen is None:
        raise ValueError(f"无法解码采集源图片: {path}")
    return screen


def _capture(config: AppConfig, device: AndroidDevice | None, args: argparse.Namespace) -> int:
    screen = _capture_screen(device, args.image)
    VisionEngine((config.width, config.height)).validate_screen(screen)
    editor = ManifestEditor(config.tasks_path, config.scenes_path, Path("screenshots/captures"))
    writer = CaptureWriter(editor)
    if args.capture_mode == "task-template":
        capture = TaskTemplateCollector(screen, args.task, config.template_threshold).run()
        if capture is None:
            print("采集已取消")
            return 1
        diff = editor.preview_task_template(screen, args.task, capture)
        if not confirm_manifest_diff(diff):
            print("未确认写入；没有修改文件")
            return 1
        result = writer.write_task_template(diff)
        print(f"模板: {result.image_path}\n任务清单: {result.manifest_path}\n完整截图: {result.full_path}")
        if result.backup_directory:
            print(f"旧版本备份: {result.backup_directory}")
        return 0
    if args.capture_mode == "scene-anchor":
        existing = None
        if config.scenes_path.exists():
            for path in scene_manifest_paths(config.scenes_path):
                import yaml
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                if raw.get("id") == args.scene:
                    existing = raw
                    break
        capture = SceneAnchorCollector(screen, args.scene, config.template_threshold, existing).run()
        if capture is None:
            print("采集已取消")
            return 1
        diff = editor.preview_scene_anchor(screen, capture)
        if not confirm_manifest_diff(diff):
            print("未确认写入；没有修改文件")
            return 1
        result = writer.write_scene_anchor(diff)
        print(f"锚点: {result.image_path}\n场景清单: {result.manifest_path}\n完整截图: {result.full_path}")
        if result.backup_directory:
            print(f"旧版本备份: {result.backup_directory}")
        return 0
    if args.capture_mode == "scene-template":
        capture = TaskTemplateCollector(
            screen, args.scene, config.template_threshold,
            default_directory="actions", title=f"采集场景路线模板 · {args.scene}",
        ).run()
        if capture is None:
            print("采集已取消")
            return 1
        diff = editor.preview_scene_template(screen, args.scene, capture)
        if not confirm_manifest_diff(diff):
            print("未确认写入；没有修改文件")
            return 1
        result = writer.write_scene_template(diff)
        print(f"场景模板: {result.image_path}\n路线清单: {result.manifest_path}\n完整截图: {result.full_path}")
        if result.backup_directory:
            print(f"旧版本备份: {result.backup_directory}")
        return 0
    capture = OcrRegionCollector(screen, args.task, RapidOcrService(config.ocr_config_path)).run()
    if capture is None:
        print("采集已取消")
        return 1
    print("\n即将写入的完整 task.yaml：\n" + writer.preview_ocr_recipe(args.task, capture))
    if not _confirm("确认保存完整 OCR 清单并合并到 task.yaml？[y/N] "):
        print("未确认写入；没有修改文件")
        return 1
    result = writer.write_ocr_recipe(args.task, capture, screen)
    print(f"任务清单: {result.task_manifest_path}\n完整 OCR 清单: {result.recipe_manifest_path}")
    if result.full_path:
        print(f"完整截图: {result.full_path}")
    if result.backup_directory:
        print(f"旧版本备份: {result.backup_directory}")
    return 0


def _daemon(config: AppConfig, device: AndroidDevice, args: argparse.Namespace) -> int:
    from .workbench.daemon import DaemonManager
    manager=DaemonManager(config,lambda mode:_context(config,device,mode),confirm=_confirm)
    manager.start(args.profile,RunMode(args.mode or config.mode))
    print(f"daemon 已启动: profile={args.profile}；按 Ctrl+C 停止")
    try:
        while manager._thread and manager._thread.is_alive():
            manager._thread.join(.5)
    except KeyboardInterrupt:
        manager.stop()
    if manager.error:
        print(manager.error)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    device: AndroidDevice | None = None
    workbench_device: AndroidDevice | None = None
    try:
        config = load_config(args.config)
        config.logs_path.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=config.logs_path / "shengshu-bot.log", level=logging.INFO)
        if args.command in {"workbench", "workflow-editor"}:
            from .workbench import run_workbench
            workbench_device = _device(config, args.serial)
            _start_touch(workbench_device)
            run_workbench(config, task_id=args.task, port=args.port, open_browser=not args.no_open, device=workbench_device,
                          context_factory=lambda mode=RunMode.CONFIRM: _context(config, workbench_device, mode))
            return 0
        offline_capture = args.command == "capture-ui" and args.image is not None
        device = None if offline_capture else _device(config, args.serial)
        if args.command == "doctor":
            assert device is not None
            return _doctor(config, device)
        if args.command == "capture-ui":
            from .workbench import run_workbench
            workbench_device = device or _device(config, args.serial)
            _start_touch(workbench_device)
            run_workbench(config, task_id=getattr(args,"task",None), section="assets", device=workbench_device,
                          capture_mode=args.capture_mode, image_path=args.image,
                          scene_id=getattr(args,"scene",None),
                          context_factory=lambda mode=RunMode.CONFIRM: _context(config,workbench_device,mode))
            return 0
        if args.command == "daemon":
            assert device is not None
            _start_touch(device)
            return _daemon(config, device, args)
        assert device is not None
        context = _context(config, device, RunMode(getattr(args, "mode", None) or config.mode))
        task = TaskDefinitionLoader().load(config.tasks_path / args.task)
        if args.command == "recognize":
            screen = context.screenshot()
            for template_id in task.templates:
                matches = WorkflowExecutor().inspect_matches(task, context, screen, template_id)
                print(f"{template_id}: {len(matches)}" + (f", best={matches[0].confidence:.4f}" if matches else ""))
            return 0
        _start_touch(device)
        result = TaskRunner(context).run(task)
        print(f"{result.status.value}: {result.message}")
        return 0 if result.status in {TaskStatus.SUCCESS, TaskStatus.COMPLETED, TaskStatus.DRY_RUN} else 1
    except (FileNotFoundError, ValueError, DeviceError, VisionError, TaskValidationError, SceneError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        for d in (workbench_device, device):
            if d is not None:
                _close_touch(d)


if __name__ == "__main__":
    raise SystemExit(main())
