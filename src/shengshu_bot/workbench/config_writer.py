"""把工作台的运行时设置安全写回 config.yaml（round-trip 保留格式与注释）。

只暴露明确允许在前端修改的少量字段（当前为降级策略），不提供任意键写入，
避免前端误改设备/路径等关键配置。
"""
from __future__ import annotations

from io import StringIO
from pathlib import Path

from ruamel.yaml import YAML


def write_fallback_policy(config_path: Path | str, allow_fallback: bool) -> None:
    """把 device.allow_fallback 写回配置文件，保留其余内容、注释与原换行风格。

    采用 ruamel round-trip：不重排键序、不删除注释；写回前按原文件是否使用 CRLF
    还原换行，并以 newline='' 打开文件，避免 Python 通用换行二次转换。
    """
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在，无法写回: {path}")
    raw = path.read_bytes()
    crlf = b"\r\n" in raw
    yaml = YAML()
    yaml.preserve_quotes = True
    data = yaml.load(raw.decode("utf-8")) or {}
    device = data.setdefault("device", {})
    device["allow_fallback"] = bool(allow_fallback)
    buffer = StringIO()
    yaml.dump(data, buffer)
    text = buffer.getvalue()
    if crlf:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(text)
