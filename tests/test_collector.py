from pathlib import Path

import numpy as np
import cv2
import pytest
import yaml

from shengshu_bot.collector import (
    CaptureWriter,
    ManifestEditor,
    OcrRegionCapture,
    SceneAnchorCapture,
    SearchRegionMode,
    TaskTemplateCapture,
    expanded_pixel_region,
    region_for,
    safe_relative_directory,
    scene_id_to_relative_directory,
)
from shengshu_bot.scenes import SceneLoader
from shengshu_bot.workflow import TaskDefinitionLoader
from shengshu_bot.cli import _capture_screen, parser


def editor(tmp_path):
    return ManifestEditor(tmp_path / "tasks", tmp_path / "scenes", tmp_path / "captures")


def screen():
    value = np.zeros((1280, 720, 3), dtype=np.uint8)
    value[20:60, 10:40] = (20, 100, 240)
    return value


def test_search_regions_are_pixel_based():
    assert expanded_pixel_region((10, 20, 100, 200), 80, 720, 1280) == (0, 0, 180, 280)
    assert region_for(SearchRegionMode.FULL_SCREEN, (10, 20, 40, 60), 80, None, 720, 1280) is None
    assert region_for(SearchRegionMode.MANUAL, (10, 20, 40, 60), 80, (0, 0, 100, 100), 720, 1280) == {
        "x": 0, "y": 0, "width": 100, "height": 100,
    }


@pytest.mark.parametrize("value", ["../outside", "/absolute", "states/../actions", "bad folder"])
def test_relative_directory_cannot_escape(value):
    with pytest.raises(ValueError):
        safe_relative_directory(value)


def test_scene_id_maps_to_nested_directory():
    assert scene_id_to_relative_directory("scene.boss.national.heavenly") == Path("boss/national/heavenly")


def test_task_template_creates_loadable_schema_v2_manifest(tmp_path):
    service = editor(tmp_path)
    capture = TaskTemplateCapture(
        "boss-entry", "boss/national/actions", (10, 20, 40, 60),
        SearchRegionMode.PADDING, 10, threshold=.91, offset_y=6, task_name="魔王挑战",
    )
    diff = service.preview_task_template(screen(), "boss-challenge", capture)
    assert not diff.manifest_path.exists()
    result = service.commit(diff)
    task = TaskDefinitionLoader().load(tmp_path / "tasks" / "boss-challenge")
    template = task.templates["boss-entry"]
    assert template.region.x == 0 and template.region.y == 10
    assert template.offset.y == 6
    assert result.full_path.exists()


def test_overwrite_creates_timestamped_history(tmp_path):
    service = editor(tmp_path)
    first = TaskTemplateCapture("marker", "states", (10, 20, 40, 60), threshold=.8)
    service.commit(service.preview_task_template(screen(), "demo", first))
    second = TaskTemplateCapture("marker", "states", (10, 20, 40, 60), threshold=.95)
    result = service.commit(service.preview_task_template(screen(), "demo", second))
    assert result.backup_directory is not None
    assert (result.backup_directory / "task.yaml").exists()
    assert (result.backup_directory / "marker.png").exists()


def test_manifest_update_preserves_existing_yaml_comments(tmp_path):
    service = editor(tmp_path)
    root = tmp_path / "tasks" / "commented"
    root.mkdir(parents=True)
    (root / "task.yaml").write_text(
        "schema_version: 2\nid: commented\nname: 注释任务\nscreen: {width: 720, height: 1280}\n"
        "variables: {}\ntemplates: {} # 保留模板注释\nworkflows:\n  main:\n    steps: []\n",
        encoding="utf-8",
    )
    capture = TaskTemplateCapture("marker", "states", (10,20,40,60))
    service.commit(service.preview_task_template(screen(), "commented", capture))
    assert "# 保留模板注释" in (root / "task.yaml").read_text(encoding="utf-8")


def test_failed_loader_validation_rolls_back_manifest_and_image(tmp_path):
    service = editor(tmp_path)
    root = tmp_path / "tasks" / "broken"
    (root / "states").mkdir(parents=True)
    manifest = root / "task.yaml"
    manifest.write_text("schema_version: 1\nid: broken\n", encoding="utf-8")
    image = root / "states" / "marker.png"
    image.write_bytes(b"old-image")
    capture = TaskTemplateCapture("marker", "states", (10,20,40,60))
    diff = service.preview_task_template(screen(), "broken", capture)
    with pytest.raises(Exception):
        service.commit(diff)
    assert manifest.read_text(encoding="utf-8") == "schema_version: 1\nid: broken\n"
    assert image.read_bytes() == b"old-image"


def test_scene_anchor_creates_parent_and_child_loadable_manifests(tmp_path):
    service = editor(tmp_path)
    home = SceneAnchorCapture("scene.home", "主页", None, "home-title", (10,20,40,60), SearchRegionMode.FULL_SCREEN)
    service.commit(service.preview_scene_anchor(screen(), home))
    boss = SceneAnchorCapture("scene.boss", "魔王", None, "boss-title", (10,20,40,60), return_workflow="recover-boss")
    service.commit(service.preview_scene_anchor(screen(), boss))
    child = SceneAnchorCapture("scene.boss.national", "本国魔王", "scene.boss", "national-tab", (10,20,40,60))
    result = service.commit(service.preview_scene_anchor(screen(), child))
    assert result.manifest_path == tmp_path / "scenes" / "boss" / "national" / "scene.yaml"
    catalog = SceneLoader().load(tmp_path / "scenes")
    assert catalog.scenes["scene.boss.national"].parent == "scene.boss"


def test_scene_template_creates_shared_route_manifest(tmp_path):
    service = editor(tmp_path)
    scene = SceneAnchorCapture(
        "scene.boss", "魔王", None, "boss-title", (10,20,40,60),
        return_workflow="recover-home",
    )
    service.commit(service.preview_scene_anchor(screen(), scene))
    capture = TaskTemplateCapture("boss-close", "actions", (10,20,40,60), threshold=.9)
    result = service.commit(service.preview_scene_template(screen(), "scene.boss", capture))
    route = TaskDefinitionLoader().load_file(result.manifest_path)
    assert "boss-close" in route.templates
    assert "recover-home" in route.workflows


def test_scene_parent_must_exist(tmp_path):
    service = editor(tmp_path)
    capture = SceneAnchorCapture("scene.boss.national", "本国魔王", "scene.boss", "tab", (10,20,40,60))
    with pytest.raises(ValueError, match="父场景不存在"):
        service.preview_scene_anchor(screen(), capture)


def test_ocr_recipe_is_complete_and_merges_into_task(tmp_path):
    service = editor(tmp_path)
    writer = CaptureWriter(service)
    capture = OcrRegionCapture(
        "refresh-time", (10,20,100,60), .8,
        {"grayscale": True, "scale": 2, "threshold": "otsu", "invert": False},
        r"(?P<hours>\d+)", {"hours": "0"}, "12", .95, True, {"hours": "12"}, "魔王",
    )
    result = writer.write_ocr_recipe("boss", capture, screen())
    recipe = yaml.safe_load(result.recipe_manifest_path.read_text(encoding="utf-8"))
    task = yaml.safe_load((tmp_path/"tasks"/"boss"/"task.yaml").read_text(encoding="utf-8"))
    assert recipe["schema_version"] == 2
    assert recipe["capture_sample"]["groups"]["hours"] == "12"
    assert recipe["workflows"]["main"]["steps"][0]["type"] == "ocr"
    assert recipe["workflows"]["main"]["steps"][1]["type"] == "regex"
    assert task["variables"]["refresh_time_hours_text"]["default"] == "0"
    assert [item["id"] for item in task["workflows"]["main"]["steps"]] == [
        "read-refresh-time", "extract-refresh-time",
    ]
    TaskDefinitionLoader().load(tmp_path/"tasks"/"boss")
    TaskDefinitionLoader().load_file(result.recipe_manifest_path)

    second = writer.write_ocr_recipe("boss", capture, screen())
    task = yaml.safe_load((tmp_path/"tasks"/"boss"/"task.yaml").read_text(encoding="utf-8"))
    assert len(task["workflows"]["main"]["steps"]) == 2
    assert second.backup_directory is not None


def test_cli_capture_modes_accept_local_image_and_reject_old_role():
    command = parser()
    image = Path("瞬时页面.png")
    cases = [
        ["capture-ui", "task-template", "--task", "demo", "--image", str(image)],
        ["capture-ui", "scene-anchor", "--scene", "scene.home", "--image", str(image)],
        ["capture-ui", "scene-template", "--scene", "scene.home", "--image", str(image)],
        ["capture-ui", "ocr-region", "--task", "demo", "--image", str(image)],
    ]
    for arguments in cases:
        parsed = command.parse_args(arguments)
        assert parsed.image == image
    with pytest.raises(SystemExit):
        command.parse_args(["capture-ui", "--task", "demo", "--role", "page-anchor"])


def test_capture_screen_loads_unicode_local_image_without_device(tmp_path):
    source = tmp_path / "瞬时活动页面.png"
    expected = screen()
    ok, encoded = cv2.imencode(".png", expected)
    assert ok
    encoded.tofile(source)

    actual = _capture_screen(None, source)

    assert np.array_equal(actual, expected)


def test_capture_screen_reports_invalid_local_image(tmp_path):
    source = tmp_path / "损坏.png"
    source.write_bytes(b"not-an-image")

    with pytest.raises(ValueError, match="无法解码"):
        _capture_screen(None, source)
