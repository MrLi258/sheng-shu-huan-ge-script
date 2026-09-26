# -*- coding: utf-8 -*-
"""模板登记与 states/actions 下 PNG 双向对账：采集即注册、删图即删注册、自定义项保留。"""
import json
from pathlib import Path

import yaml

from shengshu_bot.workbench.documents import (
    reconcile_template_assets,
    reconcile_templates_raw,
)

_PNG = b"\x89PNG\r\n\x1a\nfake"


def _root(tmp_path: Path, png_rels=()) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    for rel in png_rels:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_PNG)
    return root


def _base_raw() -> dict:
    return {"id": "demo", "templates": {}, "workflows": {"main": {"steps": []}}}


def _yaml(templates: str = "{}") -> str:
    return (
        "id: demo\n"
        "# 顶部注释应保留\n"
        f"templates: {templates}\n"
        "workflows:\n"
        "  main:\n"
        "    steps: []\n"
    )


def test_states_png_auto_registered_without_reference(tmp_path):
    root = _root(tmp_path, ["states/smelt-btn.png"])
    raw = _base_raw()
    changed = reconcile_templates_raw(root, raw)
    assert changed is True
    assert raw["templates"]["smelt-btn"] == {
        "file": "states/smelt-btn.png",
        "threshold": 0.86,
    }


def test_actions_png_auto_registered(tmp_path):
    root = _root(tmp_path, ["actions/close-btn.png"])
    raw = _base_raw()
    reconcile_templates_raw(root, raw)
    assert raw["templates"]["close-btn"]["file"] == "actions/close-btn.png"


def test_registration_removed_when_png_deleted(tmp_path):
    root = _root(tmp_path)  # 不放任何 PNG
    raw = _base_raw()
    raw["templates"]["gone"] = {"file": "states/gone.png", "threshold": 0.9}
    changed = reconcile_templates_raw(root, raw)
    assert changed is True
    assert raw["templates"] == {}


def test_existing_custom_registration_kept(tmp_path):
    root = _root(tmp_path, ["states/smelt-btn.png"])
    raw = _base_raw()
    raw["templates"]["custom-id"] = {
        "file": "states/smelt-btn.png",
        "threshold": 0.95,
        "region": {"x": 1, "y": 2, "width": 3, "height": 4},
    }
    changed = reconcile_templates_raw(root, raw)
    assert changed is False
    assert raw["templates"]["custom-id"]["threshold"] == 0.95


def test_id_collision_gets_suffix(tmp_path):
    root = _root(tmp_path, ["states/keep.png", "actions/smelt-btn.png"])
    raw = _base_raw()
    raw["templates"]["smelt-btn"] = {"file": "states/keep.png", "threshold": 0.9}
    reconcile_templates_raw(root, raw)
    assert raw["templates"]["smelt-btn"]["file"] == "states/keep.png"
    assert raw["templates"]["smelt-btn-2"]["file"] == "actions/smelt-btn.png"


def test_anchors_png_not_registered_as_template(tmp_path):
    root = _root(tmp_path, ["anchors/entry.png"])
    raw = _base_raw()
    changed = reconcile_templates_raw(root, raw)
    assert changed is False
    assert raw["templates"] == {}


def test_registered_entry_uses_metadata_threshold_only(tmp_path):
    root = _root(tmp_path, ["states/smelt-btn.png"])
    (root / "assets.metadata.json").write_text(
        json.dumps({"states/smelt-btn.png": {"threshold": 0.9, "kind": "task-template"}}),
        encoding="utf-8",
    )
    raw = _base_raw()
    reconcile_templates_raw(root, raw)
    assert raw["templates"]["smelt-btn"]["threshold"] == 0.9
    assert "kind" not in raw["templates"]["smelt-btn"]


def test_text_reconcile_preserves_comments(tmp_path):
    root = _root(tmp_path, ["states/smelt-btn.png"])
    out = reconcile_template_assets(root, _yaml())
    assert "# 顶部注释应保留" in out
    data = yaml.safe_load(out)
    assert data["templates"]["smelt-btn"]["file"] == "states/smelt-btn.png"


def test_text_reconcile_no_change_returns_same_text(tmp_path):
    root = _root(tmp_path)
    text = _yaml()
    assert reconcile_template_assets(root, text) == text
