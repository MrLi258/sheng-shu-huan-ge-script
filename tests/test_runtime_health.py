from types import SimpleNamespace

from fastapi.testclient import TestClient

from shengshu_bot.config import AppConfig
from shengshu_bot.frame import FrameSourceStats, StreamHealth
from shengshu_bot.runtime import RunMode
from shengshu_bot.touch import TouchHealth, TouchStats
from shengshu_bot.workbench.runtime_health import describe_runtime, touch_backend
from shengshu_bot.workbench.server import create_app


def _config(tmp_path):
    return AppConfig("fake", "unused", 720, 1280, "fake.game", None, RunMode.DRY_RUN, .1, .9,
                     tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [],
                     accounts_path=tmp_path / "accounts.yaml")


# -- 纯函数 ----------------------------------------------------------------

def test_describe_none_returns_none():
    assert describe_runtime(None) is None


def test_describe_full_stream_and_touch():
    fs = SimpleNamespace(
        stats=lambda: FrameSourceStats(captures=3, reuses=2, last_frame_age_ms=20.0),
        health=lambda: StreamHealth(state="healthy", frames_received=100, bad_frames=0))
    backend = SimpleNamespace(
        health=lambda: TouchHealth(state="healthy", connected=True, last_command_at=1.23),
        stats=lambda: TouchStats(command_count=50, fallback_count=0))
    ctx = SimpleNamespace(frame_source=fs, device=SimpleNamespace(backend=backend))

    out = describe_runtime(ctx)
    assert out["frame"]["kind"] == "SimpleNamespace"
    assert out["frame"]["stats"] == {"captures": 3, "reuses": 2, "capture_ms_p50": 0.0,
                                    "capture_ms_p95": 0.0, "last_frame_age_ms": 20.0}
    assert out["frame"]["health"]["state"] == "healthy"
    assert out["frame"]["health"]["frames_received"] == 100
    assert out["touch"]["kind"] == "SimpleNamespace"
    assert out["touch"]["health"]["state"] == "healthy"
    assert out["touch"]["health"]["connected"] is True
    assert out["touch"]["stats"]["command_count"] == 50


def test_describe_ondemand_has_no_health_block():
    fs = SimpleNamespace(stats=lambda: FrameSourceStats(captures=1))
    ctx = SimpleNamespace(frame_source=fs, device=SimpleNamespace())  # 无常驻触控
    out = describe_runtime(ctx)
    assert "health" not in out["frame"]
    assert "touch" not in out


def test_touch_backend_unwraps_synchronized_chain():
    backend = SimpleNamespace()
    fast = SimpleNamespace(backend=backend)
    synced = SimpleNamespace(device=fast)  # SynchronizedDevice 无 backend 属性
    assert touch_backend(SimpleNamespace(device=synced)) is backend


def test_touch_backend_none_when_absent():
    assert touch_backend(SimpleNamespace(device=SimpleNamespace())) is None
    assert touch_backend(SimpleNamespace()) is None


# -- HTTP 端点 -------------------------------------------------------------

def test_health_empty_when_idle(tmp_path):
    with TestClient(create_app(_config(tmp_path), token="test"),
                    headers={"X-Workbench-Token": "test"}) as client:
        resp = client.get("/api/v1/runtime/health")
        assert resp.status_code == 200
        assert resp.json() == {"runtimes": []}


def test_health_requires_token(tmp_path):
    with TestClient(create_app(_config(tmp_path), token="test")) as client:
        resp = client.get("/api/v1/runtime/health")
        assert resp.status_code == 401
