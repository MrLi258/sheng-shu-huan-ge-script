from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Callable
from ..vision import MatchResult


class ValueType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    POINT = "point"
    RECTANGLE = "rectangle"
    MATCH = "match"
    MATCH_LIST = "match-list"


@dataclass(frozen=True)
class ScreenPoint:
    x: int
    y: int
    screen_revision: int


@dataclass(frozen=True)
class VariableDefinition:
    name: str
    type: ValueType
    default: Any = None
    static: bool = False
    has_default: bool = True


class VariableError(ValueError): pass


class VariableStore:
    def __init__(self, definitions: dict[str, VariableDefinition], initial: dict[str, Any] | None = None,
                 on_set: Callable[[str, Any], None] | None = None):
        self.definitions = definitions
        self._values: dict[str, Any] = {}
        for name, definition in definitions.items():
            if definition.has_default:self.set(name, definition.default)
        for name, value in (initial or {}).items():self.set(name, value)
        self._on_set = on_set

    @staticmethod
    def _valid(value: Any, kind: ValueType) -> bool:
        if value is None: return kind in {ValueType.POINT, ValueType.RECTANGLE, ValueType.MATCH, ValueType.MATCH_LIST}
        if kind == ValueType.BOOLEAN: return isinstance(value, bool)
        if kind == ValueType.INTEGER: return isinstance(value, int) and not isinstance(value, bool)
        if kind == ValueType.FLOAT: return isinstance(value, float)
        if kind == ValueType.STRING: return isinstance(value, str)
        if kind == ValueType.POINT: return isinstance(value, ScreenPoint)
        if kind == ValueType.MATCH: return isinstance(value, MatchResult)
        if kind == ValueType.MATCH_LIST: return isinstance(value, (list, tuple)) and all(isinstance(item, MatchResult) for item in value)
        return False

    def set(self, name: str, value: Any) -> None:
        if name not in self.definitions: raise VariableError(f"变量未声明: {name}")
        kind = self.definitions[name].type
        if not self._valid(value, kind): raise VariableError(f"变量 {name} 需要 {kind.value}，实际为 {type(value).__name__}")
        self._values[name] = value
        callback=getattr(self,"_on_set",None)
        if callback:callback(name,value)

    def get(self, name: str) -> Any:
        if name in self.definitions and name not in self._values:raise VariableError(f"变量未初始化: {name}")
        if name not in self._values: raise VariableError(f"变量不存在: {name}")
        return self._values[name]

    def snapshot(self) -> dict[str, Any]: return dict(self._values)
