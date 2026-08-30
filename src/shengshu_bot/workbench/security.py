from threading import Lock
from urllib.parse import urlsplit


def local_origin(origin: str | None, host: str) -> bool:
    if origin is None:
        return True  # CLI clients still need the session token.
    parsed = urlsplit(origin)
    return (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.netloc == host and not parsed.path and not parsed.query
            and not parsed.fragment and parsed.username is None)


class DeviceLease:
    """Whole-job exclusion in addition to individual device-operation locks."""

    def __init__(self):
        self._lock = Lock()
        self.owner = None

    def acquire(self, owner):
        with self._lock:
            if self.owner is not None:
                raise RuntimeError(f"设备正在由 {self.owner} 使用，请先安全停止或暂停")
            self.owner = owner

    def release(self, owner):
        with self._lock:
            if self.owner == owner:
                self.owner = None
