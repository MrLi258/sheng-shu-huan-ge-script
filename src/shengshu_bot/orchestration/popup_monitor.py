from __future__ import annotations

import time
from datetime import datetime
from threading import Event, Thread
from typing import Callable

from ..device import AndroidDevice, DeviceError
from ..frame import FrameDiffer
from ..vision import VisionError
from .arbiter import InterruptRequest, InterruptSource, RuntimeArbiter
from .interrupts import PopupDefinition, PopupRecognizer

# US4：监测线程异常韧性（T032）
MONITOR_MAX_DEVICE_FAILURES = 6      # 设备/帧源连续失败多少次后 fail-closed 停止
MONITOR_ERROR_BACKOFF_CAP = 0.5      # 异常退避上限（秒）


class PopupMonitor:
    """Only screenshots and submits evidence; this thread has no action API."""

    def __init__(self, device: AndroidDevice, recognizer: PopupRecognizer, definitions: dict[str, PopupDefinition], enabled: Callable[[], tuple[str, ...]], arbiter: RuntimeArbiter | None = None, observe=None, on_error=None, frame_source=None, differ=None, sustain_provider=None):
        self.device, self.recognizer, self.definitions, self.enabled, self.arbiter = device, recognizer, definitions, enabled, arbiter
        # 共享帧源（spec 007）：优先消费工作线程拍下的最新帧，帧龄超龄才自取；None 时自行截图
        self.frame_source = frame_source
        # 静止帧差只属于 monitor 线程（data-model §11）：静止帧整轮跳过、非静止按锚点分区跳过
        self.differ = differ or FrameDiffer()
        # 返回"已命中未稳定"候选 id，静止帧对其做廉价在场维持，避免静态弹窗漏检
        self.sustain_provider = sustain_provider
        self._stop = Event(); self._thread: Thread | None = None
        self.observe=observe
        self.on_error=on_error

    def start(self) -> None:
        if self._thread and self._thread.is_alive(): return
        self._stop.clear(); self._thread = Thread(target=self._run, name="popup-monitor", daemon=True); self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread: self._thread.join(timeout=2)

    def _run(self) -> None:
        # 固定节拍：周期目标为最小轮询间隔，本轮检测耗时从等待里扣除，避免"检测+等待"累积漂移；
        # 检测超过周期则等待 0 立即进入下一轮（背压），保证动作密集时仍按最快节拍采样。
        period = min((item.poll_interval_seconds for item in self.definitions.values()), default=.5)
        deadline = time.monotonic()
        device_failures = 0
        while not self._stop.is_set():
            deadline += period
            try:
                frame_revision=-1
                if self.frame_source is not None:
                    snapshot=self.frame_source.latest(max_age=period)
                    screen,frame_revision=snapshot.screen,snapshot.revision
                else:
                    screen=self.device.screenshot()
                sustain=tuple(self.sustain_provider()) if self.sustain_provider else ()
                found,skipped=self.recognizer.detect_tracks(screen,self.definitions,self.enabled(),frame_revision=frame_revision,differ=self.differ,sustain_ids=sustain)
                stable = self.observe(found, skipped) if self.observe else found
                if self.arbiter and not self.observe:
                    for definition,match in stable:
                        request=InterruptRequest(definition.id, InterruptSource.POPUP, definition.priority, datetime.now().astimezone(), evidence=match)
                        self.arbiter.submit(request,preempt=False)
                device_failures=0
            except DeviceError as exc:
                # 设备/帧源级故障：有限退避重试并上报；连续超限才 fail-closed 停止（等人工/重启）
                device_failures+=1
                if self.on_error:self.on_error(str(exc))
                elif self.arbiter:self.arbiter.token.request('popup-monitor-failed: '+str(exc),1000000)
                if device_failures>=MONITOR_MAX_DEVICE_FAILURES:
                    return
                self._stop.wait(min(0.2*device_failures,MONITOR_ERROR_BACKOFF_CAP))
                continue
            except Exception as exc:
                # 识别级/未预期错误：识别已在 recognizer 内逐弹窗隔离，这里属意外，不杀线程
                if self.on_error:self.on_error(str(exc))
                self._stop.wait(MONITOR_ERROR_BACKOFF_CAP)
                continue
            self._stop.wait(max(0.0, deadline - time.monotonic()))
