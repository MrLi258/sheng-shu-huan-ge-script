from __future__ import annotations

import ast
import operator
from typing import Any, Callable

from .values import VariableStore


class ExpressionError(ValueError): pass


def _boolean(value: Any) -> bool:
    if isinstance(value, bool): return value
    if isinstance(value, int) and value in {0, 1}: return bool(value)
    if isinstance(value, str) and value.lower() in {"true", "false"}: return value.lower() == "true"
    raise ExpressionError(f"无法转换为 boolean: {value!r}")


class ExpressionEvaluator:
    _binary = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
    _compare = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le}

    @staticmethod
    def variable_names(source: Any) -> set[str]:
        if not isinstance(source, str): return set()
        tree=ast.parse(source,mode="eval");functions={id(node.func) for node in ast.walk(tree) if isinstance(node,ast.Call)}
        return {node.id for node in ast.walk(tree) if isinstance(node,ast.Name) and id(node) not in functions and node.id not in {"true","false","null"}}

    @classmethod
    def result_types(cls, source: Any, variables: dict) -> set[str]:
        """Infer DSL result types without evaluating expressions or observing a device."""
        def literal(value):
            return {bool:'boolean', int:'integer', float:'float', str:'string', type(None):'null'}.get(type(value),'unknown')
        if not isinstance(source, str):return {literal(source)}
        def infer(node):
            if isinstance(node, ast.Constant):return {literal(node.value)}
            if isinstance(node, ast.Name):
                if node.id in {'true','false'}:return {'boolean'}
                if node.id=='null':return {'null'}
                return {variables[node.id].type.value}
            if isinstance(node, ast.Compare):return {'boolean'}
            if isinstance(node, ast.UnaryOp):return {'boolean'} if isinstance(node.op,ast.Not) else infer(node.operand)
            if isinstance(node, ast.BoolOp):return set.union(*(infer(v) for v in node.values))
            if isinstance(node, ast.BinOp):
                operands=infer(node.left)|infer(node.right)
                if isinstance(node.op,ast.Div):return {'float'}
                if operands <= {'integer','float'}:return {'float' if 'float' in operands else 'integer'}
                return operands
            if isinstance(node, ast.Call):
                fixed={'int':'integer','float':'float','string':'string','boolean':'boolean','len':'integer','count':'integer','matches':'boolean','contains':'boolean'}
                if node.func.id in fixed:return {fixed[node.func.id]}
                return set.union(*(infer(v) for v in node.args)) if node.args else {'unknown'}
            if isinstance(node,ast.Subscript):
                return {'match'}
            return {'unknown'}
        return infer(ast.parse(source,mode='eval').body)

    @classmethod
    def validate(cls, source: Any, variables: set[str] | dict[str, Any], templates: set[str] | None = None) -> None:
        """检查语法与引用，不执行 OCR、截图、运算或用户代码。"""
        if not isinstance(source, str):
            if isinstance(source, (int, float, bool)) or source is None:return
            raise ExpressionError("表达式必须是字符串或基本值")
        try:tree=ast.parse(source,mode="eval")
        except SyntaxError as exc:raise ExpressionError(f"表达式语法错误: {exc.msg}") from exc
        functions={"int","float","string","boolean","min","max","abs","len","matches","count","contains"}
        names=set(variables)
        def variable_type(name: str) -> str | None:
            if not isinstance(variables,dict) or name not in variables:return None
            value=variables[name]
            return getattr(getattr(value,"type",None),"value",getattr(value,"type",value))
        def index(node):
            if isinstance(node,ast.Constant) and type(node.value) is int:return
            if isinstance(node,ast.UnaryOp) and isinstance(node.op,ast.USub) and isinstance(node.operand,ast.Constant) and type(node.operand.value) is int:return
            if isinstance(node,ast.Name):
                if node.id not in names:raise ExpressionError(f"未声明变量: {node.id}")
                if variable_type(node.id) not in {None,"integer"}:raise ExpressionError("列表索引必须为 integer 变量")
                return
            raise ExpressionError("列表索引只支持整数常量或 integer 变量")
        def visit(node):
            if isinstance(node,ast.Constant) and isinstance(node.value,(str,int,float,bool,type(None))):return
            if isinstance(node,ast.Name):
                if node.id not in names|{"true","false","null"}:raise ExpressionError(f"未声明变量: {node.id}")
                return
            if isinstance(node,ast.BinOp) and type(node.op) in cls._binary:visit(node.left);visit(node.right);return
            if isinstance(node,ast.UnaryOp) and isinstance(node.op,(ast.Not,ast.USub,ast.UAdd)):visit(node.operand);return
            if isinstance(node,ast.BoolOp) and isinstance(node.op,(ast.And,ast.Or)):
                for value in node.values:visit(value)
                return
            if isinstance(node,ast.Compare) and all(type(op) in cls._compare for op in node.ops):
                visit(node.left)
                for value in node.comparators:visit(value)
                return
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in functions and not node.keywords:
                if node.func.id in {"matches","count","contains"} and len(node.args)!=1:raise ExpressionError("视觉函数必须提供一个 ID 参数")
                if node.func.id in {"matches","count"} and templates is not None and node.args and isinstance(node.args[0],ast.Constant) and node.args[0].value not in templates:raise ExpressionError(f"未知模板: {node.args[0].value}")
                for arg in node.args:visit(arg)
                return
            if isinstance(node,ast.Subscript) and isinstance(node.value,ast.Name):
                if node.value.id not in names:raise ExpressionError(f"未声明变量: {node.value.id}")
                if variable_type(node.value.id) not in {None,"match-list"}:raise ExpressionError("下标访问仅支持 match-list 变量")
                index(node.slice);return
            raise ExpressionError(f"禁止的表达式结构: {type(node).__name__}")
        visit(tree.body)

    def __init__(self, variables: VariableStore, visual: dict[str, Callable[..., Any]] | None = None):
        self.variables = variables
        self.functions: dict[str, Callable[..., Any]] = {
            "int": int, "float": float, "string": str, "boolean": _boolean,
            "min": min, "max": max, "abs": abs, "len": len,
        }
        self.functions.update(visual or {})

    def evaluate(self, source: Any) -> Any:
        if not isinstance(source, str): return source
        try: tree = ast.parse(source, mode="eval")
        except SyntaxError as exc: raise ExpressionError(f"表达式语法错误: {exc.msg}") from exc
        return self._visit(tree.body)

    def _visit(self, node: ast.AST) -> Any:
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, int, float, bool, type(None))): return node.value
        if isinstance(node, ast.Name):
            if node.id in {"true","false","null"}:return {"true":True,"false":False,"null":None}[node.id]
            return self.variables.get(node.id)
        if isinstance(node, ast.BinOp) and type(node.op) in self._binary:
            try: return self._binary[type(node.op)](self._visit(node.left), self._visit(node.right))
            except Exception as exc: raise ExpressionError(str(exc)) from exc
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Not, ast.USub, ast.UAdd)):
            value = self._visit(node.operand)
            return (not value) if isinstance(node.op, ast.Not) else (-value if isinstance(node.op, ast.USub) else +value)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.And):
            result: Any = True
            for item in node.values:
                result = self._visit(item)
                if not result: return result
            return result
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            result: Any = False
            for item in node.values:
                result = self._visit(item)
                if result: return result
            return result
        if isinstance(node, ast.Compare):
            left = self._visit(node.left)
            for op, item in zip(node.ops, node.comparators):
                if type(op) not in self._compare: raise ExpressionError("不支持的比较操作")
                right = self._visit(item)
                if not self._compare[type(op)](left, right): return False
                left = right
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.functions and not node.keywords:
            try: return self.functions[node.func.id](*(self._visit(arg) for arg in node.args))
            except Exception as exc: raise ExpressionError(f"{node.func.id} 调用失败: {exc}") from exc
        if isinstance(node,ast.Subscript):
            values=self._visit(node.value); index=self._visit(node.slice)
            if not isinstance(values,(list,tuple)) or type(index) is not int:raise ExpressionError("下标访问需要 match-list 和整数索引")
            try:return values[index]
            except IndexError as exc:raise ExpressionError(f"列表索引越界: {index}/{len(values)}") from exc
        raise ExpressionError(f"禁止的表达式结构: {type(node).__name__}")
