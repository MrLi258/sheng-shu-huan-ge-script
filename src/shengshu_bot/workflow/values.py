from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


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


class VariableError(ValueError): pass


class VariableStore:
    def __init__(self, definitions: dict[str, VariableDefinition]):
        self.definitions = definitions
        self._values: dict[str, Any] = {}
        for name, definition in definitions.items():
            self.set(name, definition.default)

    @staticmethod
    def _valid(value: Any, kind: ValueType) -> bool:
        if value is None: return kind in {ValueType.POINT, ValueType.RECTANGLE, ValueType.MATCH, ValueType.MATCH_LIST}
        if kind == ValueType.BOOLEAN: return isinstance(value, bool)
        if kind == ValueType.INTEGER: return isinstance(value, int) and not isinstance(value, bool)
        if kind == ValueType.FLOAT: return isinstance(value, float)
        if kind == ValueType.STRING: return isinstance(value, str)
        if kind == ValueType.POINT: return isinstance(value, ScreenPoint)
        if kind == ValueType.MATCH_LIST: return isinstance(value, (list, tuple))
        return True

    def set(self, name: str, value: Any) -> None:
        if name not in self.definitions: raise VariableError(f"变量未声明: {name}")
        kind = self.definitions[name].type
        if not self._valid(value, kind): raise VariableError(f"变量 {name} 需要 {kind.value}，实际为 {type(value).__name__}")
        self._values[name] = value

    def get(self, name: str) -> Any:
        if name not in self._values: raise VariableError(f"变量不存在: {name}")
        return self._values[name]

    def snapshot(self) -> dict[str, Any]: return dict(self._values)

