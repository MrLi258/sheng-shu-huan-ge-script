from __future__ import annotations

from datetime import datetime
from threading import Event, Thread
from typing import Callable

from ..device import AndroidDevice, DeviceError
from ..vision import VisionError
from .arbiter import InterruptRequest, InterruptSource, RuntimeArbiter
from .interrupts import PopupDefinition, PopupRecognizer


class PopupMonitor:
    """Only screenshots and submits evidence; this thread has no action API."""

    def __init__(self, device: AndroidDevice, recognizer: PopupRecognizer, definitions: dict[str, PopupDefinition], enabled: Callable[[], tuple[str, ...]], arbiter: RuntimeArbiter | None = None, observe=None, on_error=None, frame_source=None):
        self.device, self.recognizer, self.definitions, self.enabled, self.arbiter = device, recognizer, definitions, enabled, arbiter
        # 共享帧源（spec 007）：优先消费工作线程拍下的最新帧，帧龄超龄才自取；None 时自行截图
        self.frame_source = frame_source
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
        interval = min((item.poll_interval_seconds for item in self.definitions.values()), default=.5)
        while not self._stop.is_set():
            try:
                frame_revision=-1
                if self.frame_source is not None:
                    snapshot=self.frame_source.latest(max_age=interval)
                    screen,frame_revision=snapshot.screen,snapshot.revision
                else:
                    screen=self.device.screenshot()
                found=self.recognizer.detect(screen,self.definitions,self.enabled(),frame_revision=frame_revision)
                stable = self.observe(found) if self.observe else found
                if self.arbiter and not self.observe:
                    for definition,match in stable:
                        request=InterruptRequest(definition.id, InterruptSource.POPUP, definition.priority, datetime.now().astimezone(), evidence=match)
                        self.arbiter.submit(request,preempt=False)
            except Exception as exc:
                if self.on_error:self.on_error(str(exc))
                elif self.arbiter:self.arbiter.token.request('popup-monitor-failed: '+str(exc),1000000)
                return
            self._stop.wait(interval)
