from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from ..yaml_validation import strict_load

from ..device import validate_swipe_release
from ..geometry import PixelRegion, Point
from .models import NodeDefinition, TaskDefinition, TemplateDefinition, WorkflowDefinition
from .values import ValueType, VariableDefinition
from .descriptors import NODE_TYPES, NodeTypeRegistry
from .expressions import ExpressionEvaluator, ExpressionError


class TaskValidationError(ValueError):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("任务定义无效：\n- " + "\n- ".join(errors))


_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_TYPES = NODE_TYPES
_VISUAL = {ValueType.POINT, ValueType.RECTANGLE, ValueType.MATCH, ValueType.MATCH_LIST}


class TaskDefinitionLoader:
    def load(self, task_root: Path) -> TaskDefinition:
        root = task_root.resolve()
        return self.load_file(root / "task.yaml")

    def load_file(self, path: Path) -> TaskDefinition:
        path = path.resolve()
        root = path.parent
        if not path.is_file(): raise TaskValidationError([f"缺少任务清单 {path}"])
        try: raw = strict_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc: raise TaskValidationError([f"{path}: {exc}"]) from exc
        return self.load_raw(raw, root,allow_static=path.name=="task.yaml")

    def load_raw(self, raw: dict, root: Path, *, pending_files: frozenset[Path] = frozenset(), allow_static: bool = True) -> TaskDefinition:
        root = root.resolve()
        errors: list[str] = []
        if not isinstance(raw,dict):raise TaskValidationError(["task.yaml 顶层必须是映射"])
        def mapping(value,label):
            if value is None:return {}
            if not isinstance(value,dict):errors.append(f"{label} 必须是映射");return {}
            return value
        if raw.get("schema_version") != 2: errors.append("schema_version 必须为 2；不支持旧配置")
        task_id = str(raw.get("id", ""))
        if not _ID.fullmatch(task_id): errors.append("id 必须为 kebab-case")
        name = str(raw.get("name", "")).strip()
        if not name: errors.append("name 不能为空")
        screen = mapping(raw.get("screen"),"screen")
        try: width, height = int(screen.get("width", 0)), int(screen.get("height", 0))
        except (TypeError, ValueError): width, height = 0, 0
        if (width, height) != (720, 1280): errors.append("screen 必须为 720x1280")

        def region(value: Any, label: str) -> PixelRegion | None:
            if value is None: return None
            try:
                item = PixelRegion(int(value["x"]), int(value["y"]), int(value["width"]), int(value["height"]))
                item.validate(width, height); return item
            except (KeyError, TypeError, ValueError) as exc: errors.append(f"{label} 无效: {exc}"); return None

        variables_raw = raw.get("variables") or {}
        if not isinstance(variables_raw, dict):
            errors.append("variables 必须是映射，不能使用列表")
            variables_raw = {}
        variables: dict[str, VariableDefinition] = {}
        for var_name, item in variables_raw.items():
            item = mapping(item,f"变量 {var_name}"); var_name = str(var_name)
            from .parameters import valid_variable_name
            if not valid_variable_name(var_name): errors.append(f"变量名无效: {var_name}；请使用英文字母、数字和下划线，且不要使用表达式保留字"); continue
            try: kind = ValueType(str(item.get("type")))
            except ValueError: errors.append(f"变量 {var_name}.type 无效"); continue
            static=item.get("static",False)
            if type(static) is not bool:errors.append(f"变量 {var_name}.static 必须是布尔值");static=False
            if static and not allow_static:errors.append(f"变量 {var_name}: Scene/Popup 不支持 static")
            if static and kind.value not in {"string","integer","float","boolean"}:errors.append(f"变量 {var_name}: static 仅支持标量类型")
            has_default="default" in item or not static
            default = item.get("default")
            if default is None and kind not in _VISUAL and not static:
                default = {"string": "", "integer": 0, "float": 0.0, "boolean": False}[kind.value]
            definition = VariableDefinition(var_name, kind, default,static,has_default)
            if kind == ValueType.FLOAT and type(default) is int:
                definition = VariableDefinition(var_name, kind, float(default),static,has_default)
            variables[var_name] = definition
        try:
            from .values import VariableStore
            VariableStore(variables)
        except (TypeError, ValueError) as exc: errors.append(str(exc))

        templates: dict[str, TemplateDefinition] = {}
        for template_id, item in mapping(raw.get("templates"),"templates").items():
            item = mapping(item,f"模板 {template_id}"); tid = str(template_id)
            if not _ID.fullmatch(tid): errors.append(f"模板 ID 无效: {tid}")
            relative = Path(str(item.get("file", ""))); resolved = (root / relative).resolve()
            try: resolved.relative_to(root)
            except ValueError: errors.append(f"模板 {tid}.file 越出任务目录")
            if relative.is_absolute() or not relative.name: errors.append(f"模板 {tid}.file 无效")
            if not resolved.is_file() and resolved not in pending_files: errors.append(f"模板 {tid}.file 不存在: {relative}")
            try: threshold = float(item.get("threshold", .86))
            except (TypeError, ValueError): threshold = -1
            if not 0 <= threshold <= 1: errors.append(f"模板 {tid}.threshold 必须在 0..1")
            off = mapping(item.get("offset"),f"模板 {tid}.offset")
            try: offset = Point(int(off.get("x", 0)), int(off.get("y", 0)))
            except (TypeError, ValueError): offset = Point(); errors.append(f"模板 {tid}.offset 无效")
            templates[tid] = TemplateDefinition(tid, resolved, threshold, region(item.get("region"), f"模板 {tid}.region"), offset)

        seen: set[str] = set()
        call_edges: dict[str, set[str]] = {}
        workflows_raw = mapping(raw.get("workflows"),"workflows")

        def require_var(value: Any, label: str, kind: ValueType | None = None) -> str:
            value = str(value or "")
            if value not in variables: errors.append(f"{label} 引用未声明变量: {value}")
            elif kind is not None and variables[value].type != kind: errors.append(f"{label} 必须引用 {kind.value} 变量")
            return value

        def parse_nodes(items: Any, label: str, workflow: str, depth: int = 0, loop_depth: int = 0) -> tuple[NodeDefinition, ...]:
            if depth > 16: errors.append(f"{label} 嵌套超过 16 层"); return ()
            if not isinstance(items, list): errors.append(f"{label} 必须是列表"); return ()
            output = []
            for index, item in enumerate(items):
                here = f"{label}[{index}]"; item = mapping(item,here); node_id, kind = str(item.get("id", "")), str(item.get("type", ""))
                if not _ID.fullmatch(node_id): errors.append(f"{here}.id 无效")
                if node_id in seen: errors.append(f"节点 ID 重复: {node_id}")
                seen.add(node_id)
                if kind=='swipe':
                    try:validate_swipe_release(item)
                    except ValueError as exc:errors.append(f'节点 {node_id}: {exc}')
                if kind not in _TYPES: errors.append(f"节点 {node_id}.type 无效: {kind}")
                else:
                    descriptor = NodeTypeRegistry().get(kind)
                    errors.extend(f"节点 {node_id}.{error}" for error in NodeTypeRegistry().validate(kind,item,{name:d.type.value for name,d in variables.items()}))
                    allowed = {"id", "type", *descriptor.children, *(field.name for field in descriptor.fields)}
                    unknown = set(item) - allowed
                    if unknown: errors.append(f"节点 {node_id} 包含未知参数: {', '.join(sorted(unknown))}")
                    for field in descriptor.fields:
                        if field.required and field.name not in item:
                            errors.append(f"节点 {node_id}.{field.name} 必填")
                        if field.name in item and field.type=="expression":
                            try:ExpressionEvaluator.validate(item[field.name],set(variables),set(templates))
                            except ExpressionError as exc:errors.append(f"节点 {node_id}.{field.name}: {exc}")
                        if field.name in item and field.type=="integer" and (type(item[field.name]) is not int):
                            errors.append(f"节点 {node_id}.{field.name} 必须是整数")
                        if field.name in item and (field.minimum is not None or field.maximum is not None):
                            try: numeric = float(item[field.name])
                            except (TypeError, ValueError): errors.append(f"节点 {node_id}.{field.name} 必须是数字"); continue
                            if field.minimum is not None and numeric < field.minimum: errors.append(f"节点 {node_id}.{field.name} 不得小于 {field.minimum}")
                            if field.maximum is not None and numeric > field.maximum: errors.append(f"节点 {node_id}.{field.name} 不得大于 {field.maximum}")
                data = {key: value for key, value in item.items() if key not in {"id", "type", "then", "else", "body"}}
                children: dict[str, tuple[NodeDefinition, ...]] = {}
                if kind == "set": require_var(item.get("variable"), f"节点 {node_id}.variable")
                elif kind == "ocr":
                    require_var(item.get("output"), f"节点 {node_id}.output", ValueType.STRING)
                    require_var(item.get("confidence_output"), f"节点 {node_id}.confidence_output", ValueType.FLOAT)
                    require_var(item.get("accepted_output"), f"节点 {node_id}.accepted_output", ValueType.BOOLEAN)
                    data["region"] = region(item.get("region"), f"节点 {node_id}.region")
                elif kind == "regex":
                    require_var(item.get("matched_output"), f"节点 {node_id}.matched_output", ValueType.BOOLEAN)
                    try: compiled = re.compile(str(item.get("pattern", "")))
                    except re.error as exc: compiled = None; errors.append(f"节点 {node_id}.pattern 无效: {exc}")
                    for group, spec in mapping(item.get("groups"),f"节点 {node_id}.groups").items():
                        spec = mapping(spec,f"捕获组 {group}"); require_var(spec.get("output"), f"节点 {node_id}.groups.{group}.output", ValueType.STRING)
                        if "default" in spec and not isinstance(spec["default"],str):errors.append(f"节点 {node_id}.groups.{group}.default 必须是字符串")
                        if compiled is not None and group not in compiled.groupindex: errors.append(f"节点 {node_id} 正则缺少命名组: {group}")
                elif kind in {"match", "click"}:
                    target = mapping(item.get("target"),f"节点 {node_id}.target")
                    if ("template" in target)+("variable" in target)!=1:errors.append(f"节点 {node_id}.target 必须且只能选择 template 或 variable")
                    if kind=="match" and "template" not in target:errors.append(f"节点 {node_id}.target 必须指定 template")
                    selection=mapping(target.get("selection"),f"节点 {node_id}.target.selection")
                    if type(selection.get("index",0)) is not int or selection.get("index",0)<0:errors.append(f"节点 {node_id} 匹配 index 必须是非负整数")
                    if selection.get("order","confidence-desc") not in {"confidence-desc","top-to-bottom","bottom-to-top","left-to-right","right-to-left"}:errors.append(f"节点 {node_id} 匹配 order 无效")
                    if "template" in target and str(target["template"]) not in templates: errors.append(f"节点 {node_id} 引用未知模板")
                    if "variable" in target: require_var(target["variable"], f"节点 {node_id}.target.variable",ValueType.POINT)
                    if kind == "match": require_var(item.get("output"), f"节点 {node_id}.output")
                elif kind == "input-text":
                    try:actual=ExpressionEvaluator.result_types(item.get("value"),variables)
                    except (KeyError,SyntaxError,AttributeError):pass  # Generic expression validation reports the precise error.
                    else:
                        if not actual <= {"string"}:errors.append(f"节点 {node_id}.value 必须返回 string，实际为 {sorted(actual)}")
                elif kind == "if":
                    children["then"] = parse_nodes(item.get("then") or [], f"{here}.then", workflow, depth + 1, loop_depth)
                    children["else"] = parse_nodes(item.get("else") or [], f"{here}.else", workflow, depth + 1, loop_depth)
                elif kind == "while":
                    if "max_iterations" not in item or "max_duration_seconds" not in item: errors.append(f"节点 {node_id} while 必须配置双上限")
                    else:
                        try:
                            if int(item["max_iterations"]) <= 0 or float(item["max_duration_seconds"]) <= 0: raise ValueError
                        except (TypeError, ValueError): errors.append(f"节点 {node_id} while 上限必须为正数")
                    children["body"] = parse_nodes(item.get("body") or [], f"{here}.body", workflow, depth + 1, loop_depth + 1)
                elif kind in {"break", "continue"} and loop_depth == 0: errors.append(f"节点 {node_id} 只能用于 while 内")
                elif kind == "call-workflow":
                    target = str(item.get("workflow", ""))
                    if not item.get('task'): call_edges.setdefault(workflow, set()).add(target)
                    elif not _ID.fullmatch(str(item['task'])): errors.append(f'节点 {node_id}.task 无效')
                    for value in mapping(item.get('outputs'),f'{node_id}.outputs').values(): require_var(value,f'{node_id}.outputs')
                    for value in mapping(item.get('inputs'),f'{node_id}.inputs').values():
                        try: ExpressionEvaluator.validate(value,set(variables),set(templates))
                        except ExpressionError as exc: errors.append(str(exc))
                elif kind == "call":
                    for value in mapping(item.get("outputs"),f"节点 {node_id}.outputs").values(): require_var(value, f"节点 {node_id}.outputs")
                    for value in mapping(item.get("inputs"),f"节点 {node_id}.inputs").values():
                        try:ExpressionEvaluator.validate(value,set(variables),set(templates))
                        except ExpressionError as exc:errors.append(f"节点 {node_id}.inputs: {exc}")
                elif kind == "return":
                    value=mapping(item.get("value"),f"节点 {node_id}.value")
                    for expression in mapping(value.get('outputs'),f'{node_id}.outputs').values():
                        try: ExpressionEvaluator.validate(expression,set(variables),set(templates))
                        except ExpressionError as exc: errors.append(str(exc))
                    if value.get("status","success") not in {"success","completed","waiting","skipped","failed"}:errors.append(f"节点 {node_id}.value.status 无效")
                    if "retry_after_seconds" in value:
                        try:ExpressionEvaluator.validate(value["retry_after_seconds"],set(variables),set(templates))
                        except ExpressionError as exc:errors.append(f"节点 {node_id}.value.retry_after_seconds: {exc}")
                output.append(NodeDefinition(node_id, kind, data, children))
            return tuple(output)

        workflows: dict[str, WorkflowDefinition] = {}
        task_variables = variables
        for workflow_name, item in workflows_raw.items():
            workflow_name = str(workflow_name)
            if not _ID.fullmatch(workflow_name): errors.append(f"工作流名称无效: {workflow_name}")
            item=mapping(item,f'工作流 {workflow_name}');interface=item.get('interface')
            from .parameters import workflow_variables
            variables={}
            try:
                if interface is not None and (not isinstance(interface,dict) or set(interface)-{'inputs','locals','outputs'}):
                    raise ValueError('interface 必须为 inputs / locals / outputs 映射')
                variables=workflow_variables(task_variables,workflow_name,interface)
            except (ValueError,TypeError) as exc:errors.append(f'{workflow_name}: {exc}')
            definition=WorkflowDefinition(workflow_name, parse_nodes(item.get('steps') or [], f'workflows.{workflow_name}.steps', workflow_name),interface)
            workflows[workflow_name]=definition
            from .contracts import return_errors
            if not errors:errors.extend(return_errors(definition,variables))
        variables=task_variables
        if "main" not in workflows: errors.append("workflows.main 必填")
        for source, targets in call_edges.items():
            for target in targets:
                if target not in workflows: errors.append(f"工作流 {source} 引用未知工作流: {target}")
        def visit(name: str, stack: tuple[str, ...] = ()) -> None:
            if name in stack: errors.append("工作流递归调用: " + " -> ".join((*stack, name))); return
            for target in call_edges.get(name, ()): visit(target, (*stack, name))
        for workflow_name in workflows: visit(workflow_name)
        forbidden = tuple(item for i, value in enumerate(raw.get("forbidden_regions") or []) if (item := region(value, f"forbidden_regions[{i}]")) is not None)
        if errors: raise TaskValidationError(errors)
        user_parameters=mapping(raw.get('user_parameters'),'user_parameters')
        bindings=set()
        from .parameters import SCALARS, user_values, valid_variable_name
        for key,spec in user_parameters.items():
            if not valid_variable_name(key) or not isinstance(spec,dict): raise TaskValidationError(['用户参数声明无效'])
            variable=spec.get('variable',key)
            if variable not in variables or variables[variable].type.value not in SCALARS: raise TaskValidationError([f'{key}: 用户参数须绑定已声明标量变量'])
            if variables[variable].static:raise TaskValidationError([f'{key}: static 变量不能作为公开用户参数'])
            if variable in bindings: raise TaskValidationError([f'{key}: 重复绑定变量'])
            bindings.add(variable)
        task=TaskDefinition(task_id, name, width, height, variables, templates, workflows, forbidden, root,user_parameters)
        try: user_values(task,validate_only=True)
        except (ValueError,TypeError) as exc: raise TaskValidationError([str(exc)]) from exc
        return task




