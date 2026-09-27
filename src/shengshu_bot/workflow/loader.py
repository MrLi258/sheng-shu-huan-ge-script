from __future__ import annotations

import re
import math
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
        cached_ocr_requirements: dict[str, tuple[str, set[str]]] = {}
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
                mark_start = len(errors)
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
                            try:ExpressionEvaluator.validate(item[field.name],variables,set(templates))
                            except ExpressionError as exc:errors.append(f"节点 {node_id}.{field.name}: {exc}")
                        if field.name in item and field.type=="integer" and (type(item[field.name]) is not int):
                            errors.append(f"节点 {node_id}.{field.name} 必须是整数")
                        if field.name in item and (field.minimum is not None or field.maximum is not None):
                            try: numeric = float(item[field.name])
                            except (TypeError, ValueError): errors.append(f"节点 {node_id}.{field.name} 必须是数字"); continue
                            if field.minimum is not None and numeric < field.minimum: errors.append(f"节点 {node_id}.{field.name} 不得小于 {field.minimum}")
                            if field.maximum is not None and numeric > field.maximum: errors.append(f"节点 {node_id}.{field.name} 不得大于 {field.maximum}")
                    retry=item.get("retry")
                    if retry is not None:
                        retry=mapping(retry,f"节点 {node_id}.retry")
                        if kind not in {"click","match","regex","ocr-search"}:errors.append(f"节点 {node_id}.retry 不适用于 {kind}")
                        allowed_retry={"max_retries","interval_seconds","until"} if kind=="regex" else {"max_retries","interval_seconds"}
                        if kind=="click": allowed_retry.add("success_condition")
                        if set(retry)-allowed_retry:errors.append(f"节点 {node_id}.retry 包含未知参数")
                        maximum,interval=retry.get("max_retries"),retry.get("interval_seconds")
                        if type(maximum) is not int or not 1<=maximum<=200:errors.append(f"节点 {node_id}.retry.max_retries 必须是 1 至 200 的整数")
                        if type(interval) not in {int,float} or not math.isfinite(interval) or not .05<=interval<=60:errors.append(f"节点 {node_id}.retry.interval_seconds 必须是 0.05 至 60 的数字")
                        if kind=="regex":
                            previous=items[index-1] if index else None
                            if not isinstance(previous,dict) or previous.get("type")!="ocr":errors.append(f"节点 {node_id} 开启联合重试时必须紧邻在 OCR 节点之后")
                            until=retry.get("until")
                            pair_outputs=set()
                            if isinstance(previous,dict):pair_outputs.update(str(previous.get(key,"")) for key in ("output","confidence_output","accepted_output"))
                            pair_outputs.add(str(item.get("matched_output","")));pair_outputs.update(str(spec.get("output","")) for spec in (item.get("groups") or {}).values() if isinstance(spec,dict))
                            try:
                                ExpressionEvaluator.validate(until,variables,set(templates))
                                if ExpressionEvaluator.result_types(until,variables)!={"boolean"}:errors.append(f"节点 {node_id}.retry.until 必须返回 boolean")
                                if not ExpressionEvaluator.variable_names(until)&(pair_outputs-{""}):errors.append(f"节点 {node_id}.retry.until 必须引用本对 OCR/Regex 的输出变量")
                            except (ExpressionError,KeyError,SyntaxError,AttributeError) as exc:errors.append(f"节点 {node_id}.retry.until: {exc}")
                        if kind=="click" and "success_condition" in retry:
                            try:
                                ExpressionEvaluator.validate(retry["success_condition"],variables,set(templates))
                                if ExpressionEvaluator.result_types(retry["success_condition"],variables)!={"boolean"}:errors.append(f"节点 {node_id}.retry.success_condition 必须返回 boolean")
                            except (ExpressionError,KeyError,SyntaxError,AttributeError) as exc:errors.append(f"节点 {node_id}.retry.success_condition: {exc}")
                data = {key: value for key, value in item.items() if key not in {"id", "type", "then", "else", "body"}}
                children: dict[str, tuple[NodeDefinition, ...]] = {}
                if kind == "set": require_var(item.get("variable"), f"节点 {node_id}.variable")
                elif kind == "ocr":
                    require_var(item.get("output"), f"节点 {node_id}.output", ValueType.STRING)
                    require_var(item.get("confidence_output"), f"节点 {node_id}.confidence_output", ValueType.FLOAT)
                    require_var(item.get("accepted_output"), f"节点 {node_id}.accepted_output", ValueType.BOOLEAN)
                    raw_region=item.get("region")
                    if isinstance(raw_region,dict) and "match" in raw_region:
                        if set(raw_region)!={"match"}:errors.append(f"节点 {node_id}.region 使用 match 时不能同时配置固定坐标")
                        require_var(raw_region.get("match"),f"节点 {node_id}.region.match",ValueType.MATCH)
                        data["region"]={"match":str(raw_region.get("match",""))}
                    else:data["region"] = region(raw_region, f"节点 {node_id}.region")
                elif kind == "regex":
                    require_var(item.get("matched_output"), f"节点 {node_id}.matched_output", ValueType.BOOLEAN)
                    pattern=item.get("pattern")
                    if not isinstance(pattern,str) or not pattern.strip():
                        compiled=None;errors.append(f"节点 {node_id}.pattern 不能为空")
                    else:
                        try: compiled = re.compile(pattern)
                        except re.error as exc: compiled = None; errors.append(f"节点 {node_id}.pattern 无效: {exc}")
                    for group, spec in mapping(item.get("groups"),f"节点 {node_id}.groups").items():
                        spec = mapping(spec,f"捕获组 {group}"); require_var(spec.get("output"), f"节点 {node_id}.groups.{group}.output", ValueType.STRING)
                        if "default" in spec and not isinstance(spec["default"],str):errors.append(f"节点 {node_id}.groups.{group}.default 必须是字符串")
                        if compiled is not None and group not in compiled.groupindex: errors.append(f"节点 {node_id} 正则缺少命名组: {group}")
                elif kind == "ocr-search":
                    require_var(item.get("output"), f"节点 {node_id}.output")
                    require_var(item.get("matched_output"), f"节点 {node_id}.matched_output", ValueType.BOOLEAN)
                    data["search_region"] = region(item.get("search_region"), f"节点 {node_id}.search_region")
                    recipe_id = str(item.get("recipe", ""))
                    recipe_path = (root/"ocr"/f"{recipe_id}.yaml").resolve()
                    compiled = None
                    if not _ID.fullmatch(recipe_id) or recipe_path.parent != (root/"ocr").resolve() or (not recipe_path.is_file() and recipe_path not in pending_files):
                        errors.append(f"节点 {node_id} 引用未知 OCR 配方: {recipe_id}")
                    else:
                        try: recipe = TaskDefinitionLoader().load_file(recipe_path)
                        except TaskValidationError as exc: errors.append(f"节点 {node_id} OCR 配方无效: {exc}")
                        else:
                            rsteps = recipe.workflows["main"].steps
                            recipe_ocr = next((n for n in rsteps if n.type=="ocr"), None)
                            recipe_regex = next((n for n in rsteps if n.type=="regex"), None)
                            if recipe_ocr is None or recipe_regex is None:
                                errors.append(f"节点 {node_id} OCR 配方必须同时包含 OCR 与 Regex 节点")
                            else:
                                try: compiled = re.compile(str(recipe_regex.data.get("pattern", "")))
                                except re.error as exc: errors.append(f"节点 {node_id} OCR 配方正则无效: {exc}")
                    for group, spec in mapping(item.get("groups"), f"节点 {node_id}.groups").items():
                        spec = mapping(spec, f"捕获组 {group}")
                        require_var(spec.get("output"), f"节点 {node_id}.groups.{group}.output", ValueType.STRING)
                        if "default" in spec and not isinstance(spec["default"], str): errors.append(f"节点 {node_id}.groups.{group}.default 必须是字符串")
                        if compiled is not None and group not in compiled.groupindex: errors.append(f"节点 {node_id} 正则缺少命名组: {group}")
                elif kind in {"match", "click"}:
                    target = mapping(item.get("target"),f"节点 {node_id}.target")
                    choices=("template","variable") if kind=="match" else ("template","variable","ocr")
                    if sum(key in target for key in choices)!=1:errors.append(f"节点 {node_id}.target 必须且只能选择 {'、'.join(choices)} 之一")
                    if kind=="match" and "template" not in target:errors.append(f"节点 {node_id}.target 必须指定 template")
                    selection=mapping(target.get("selection"),f"节点 {node_id}.target.selection")
                    if type(selection.get("index",0)) is not int or selection.get("index",0)<0:errors.append(f"节点 {node_id} 匹配 index 必须是非负整数")
                    if selection.get("order","confidence-desc") not in {"confidence-desc","top-to-bottom","bottom-to-top","left-to-right","right-to-left"}:errors.append(f"节点 {node_id} 匹配 order 无效")
                    if "template" in target and str(target["template"]) not in templates: errors.append(f"节点 {node_id} 引用未知模板")
                    if "variable" in target:
                        expected=ValueType.POINT if kind=="match" else None
                        name=require_var(target["variable"], f"节点 {node_id}.target.variable",expected)
                        if kind=="click" and name in variables and variables[name].type not in {ValueType.POINT,ValueType.MATCH}:
                            errors.append(f"节点 {node_id}.target.variable 必须引用 point 或 match 变量")
                    within=mapping(target.get("within"),f"节点 {node_id}.target.within")
                    if within:
                        if kind!="match":errors.append(f"节点 {node_id}.target.within 仅适用于 match")
                        if set(within)!={"match"}:errors.append(f"节点 {node_id}.target.within 只能包含 match")
                        require_var(within.get("match"),f"节点 {node_id}.target.within.match",ValueType.MATCH)
                    if "ocr" in target:
                        recipe=None;ocr_nodes=[]
                        recipe_id=str(target["ocr"])
                        recipe_path=(root/"ocr"/f"{recipe_id}.yaml").resolve()
                        if not _ID.fullmatch(recipe_id) or recipe_path.parent!=(root/"ocr").resolve() or (not recipe_path.is_file() and recipe_path not in pending_files):
                            errors.append(f"节点 {node_id} 引用未知 OCR 配方: {recipe_id}")
                        else:
                            try: recipe=TaskDefinitionLoader().load_file(recipe_path)
                            except TaskValidationError as exc:errors.append(f"节点 {node_id} OCR 配方无效: {exc}")
                            else:
                                ocr_nodes=[n for n in recipe.workflows["main"].steps if n.type=="ocr"]
                                if len(ocr_nodes)!=1 or ocr_nodes[0].data.get("region") is None:errors.append(f"节点 {node_id} OCR 配方必须包含一个固定识别区域")
                        recheck=item.get("recheck_ocr",True)
                        if type(recheck) is not bool:errors.append(f"节点 {node_id}.recheck_ocr 必须是布尔值")
                        condition=item.get("condition","accepted and matched")
                        try:
                            if recheck:
                                condition_variables={"accepted":VariableDefinition("accepted",ValueType.BOOLEAN,False),"matched":VariableDefinition("matched",ValueType.BOOLEAN,False)}
                                ExpressionEvaluator.validate(condition,condition_variables)
                            else:
                                if "condition" not in item:raise ExpressionError("关闭点击前重检时 condition 必填")
                                ExpressionEvaluator.validate(condition,variables,set(templates))
                                recipe_outputs=set()
                                if recipe is not None:
                                    for recipe_node in recipe.workflows["main"].steps:
                                        if recipe_node.type=="ocr":recipe_outputs.update(str(recipe_node.data.get(key,"")) for key in ("output","confidence_output","accepted_output"))
                                        elif recipe_node.type=="regex":
                                            recipe_outputs.add(str(recipe_node.data.get("matched_output","")))
                                            recipe_outputs.update(str(spec.get("output","")) for spec in (recipe_node.data.get("groups") or {}).values())
                                referenced=ExpressionEvaluator.variable_names(condition)
                                if not referenced&recipe_outputs:raise ExpressionError("必须引用所选 OCR 配方的至少一个输出变量")
                                accepted_output=str(ocr_nodes[0].data.get("accepted_output","")) if ocr_nodes else ""
                                cached_ocr_requirements[node_id]=(recipe_id,({accepted_output}|(referenced&recipe_outputs))-{""})
                                condition_variables=variables
                            if ExpressionEvaluator.result_types(condition,condition_variables)!={"boolean"}:errors.append(f"节点 {node_id}.condition 必须返回 boolean")
                        except (ExpressionError,KeyError,SyntaxError,AttributeError) as exc:errors.append(f"节点 {node_id}.condition: {exc}")
                    else:
                        if "condition" in item:errors.append(f"节点 {node_id}.condition 仅适用于 OCR 点击目标")
                        if "recheck_ocr" in item:errors.append(f"节点 {node_id}.recheck_ocr 仅适用于 OCR 点击目标")
                    if kind=="click" and item.get("retry") is not None:
                        if "variable" in target and item.get("candidate_validation","recheck")=="none":errors.append(f"节点 {node_id}.retry 不能用于不验证候选的 Click")
                        if "variable" in target and target.get("variable") in variables and variables[target["variable"]].type==ValueType.POINT:errors.append(f"节点 {node_id}.retry 不能用于 point 点击")
                        if "ocr" in target and not item.get("recheck_ocr",True):errors.append(f"节点 {node_id}.retry 不能用于关闭 OCR 重检的 Click")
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
                elif kind == "for-each-match":
                    require_var(item.get("items"),f"节点 {node_id}.items",ValueType.MATCH_LIST)
                    require_var(item.get("item"),f"节点 {node_id}.item",ValueType.MATCH)
                    require_var(item.get("index"),f"节点 {node_id}.index",ValueType.INTEGER)
                    if "max_iterations" not in item or "max_duration_seconds" not in item:errors.append(f"节点 {node_id} 必须配置双上限")
                    else:
                        try:
                            if int(item["max_iterations"])<=0 or float(item["max_duration_seconds"])<=0:raise ValueError
                        except (TypeError,ValueError):errors.append(f"节点 {node_id} 上限必须为正数")
                    children["body"] = parse_nodes(item.get("body") or [], f"{here}.body", workflow, depth + 1, loop_depth + 1)
                elif kind in {"break", "continue"} and loop_depth == 0: errors.append(f"节点 {node_id} 只能用于循环内")
                elif kind == "call-workflow":
                    target = str(item.get("workflow", ""))
                    if not item.get('task'): call_edges.setdefault(workflow, set()).add(target)
                    else:
                        document_kind=item.get('document_kind','task')
                        pattern=r'scene(?:\.[a-z0-9][a-z0-9-]*)+' if document_kind=='scene' else _ID.pattern
                        if document_kind not in {'task','scene','popup'}:errors.append(f'节点 {node_id}.document_kind 无效')
                        elif not re.fullmatch(pattern,str(item['task'])): errors.append(f'节点 {node_id}.task 无效')
                    if not item.get('task') and 'document_kind' in item:errors.append(f'节点 {node_id}.document_kind 仅适用于跨文档调用')
                    for value in mapping(item.get('outputs'),f'{node_id}.outputs').values(): require_var(value,f'{node_id}.outputs')
                    for value in mapping(item.get('inputs'),f'{node_id}.inputs').values():
                        try: ExpressionEvaluator.validate(value,variables,set(templates))
                        except ExpressionError as exc: errors.append(str(exc))
                elif kind == "call":
                    for value in mapping(item.get("outputs"),f"节点 {node_id}.outputs").values(): require_var(value, f"节点 {node_id}.outputs")
                    for value in mapping(item.get("inputs"),f"节点 {node_id}.inputs").values():
                        try:ExpressionEvaluator.validate(value,variables,set(templates))
                        except ExpressionError as exc:errors.append(f"节点 {node_id}.inputs: {exc}")
                elif kind == "return":
                    value=mapping(item.get("value"),f"节点 {node_id}.value")
                    for expression in mapping(value.get('outputs'),f'{node_id}.outputs').values():
                        try: ExpressionEvaluator.validate(expression,variables,set(templates))
                        except ExpressionError as exc: errors.append(str(exc))
                    if value.get("status","success") not in {"success","completed","waiting","skipped","failed"}:errors.append(f"节点 {node_id}.value.status 无效")
                    if "retry_after_seconds" in value:
                        try:ExpressionEvaluator.validate(value["retry_after_seconds"],variables,set(templates))
                        except ExpressionError as exc:errors.append(f"节点 {node_id}.value.retry_after_seconds: {exc}")
                loc = f"任务「{task_id}」工作流「{workflow}」节点「{node_id}」"
                for i in range(mark_start, len(errors)):
                    message = errors[i]
                    if message.startswith("任务「"):
                        continue
                    token = f"节点 {node_id}"
                    if node_id and message.startswith(token):
                        message = message[len(token):].lstrip(".:： ")
                    errors[i] = f"{loc}: {message}"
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

        def check_cached_ocr(steps, assigned: set[str]):
            current=set(assigned);falls=True
            for node in steps:
                if not falls:break
                if node.id in cached_ocr_requirements:
                    recipe_id,required=cached_ocr_requirements[node.id];missing=sorted(required-current)
                    if missing:errors.append(f"节点 {node.id} 使用 OCR 配方 {recipe_id} 的已有结果，但前序没有产生所需输出: {', '.join(missing)}")
                if node.type=="ocr":current.update(str(node.data.get(key,"")) for key in ("output","confidence_output","accepted_output"))
                elif node.type=="regex":
                    current.add(str(node.data.get("matched_output","")))
                    current.update(str(spec.get("output","")) for spec in (node.data.get("groups") or {}).values())
                elif node.type=="if":
                    branch=[]
                    for name in ("then","else"):
                        state,branch_falls=check_cached_ocr(node.children.get(name,()),current)
                        if branch_falls:branch.append(state)
                    if not branch:falls=False
                    else:current.update(*branch)
                elif node.type in {"while","for-each-match"}:
                    # Static validation only needs a preceding producer. Runtime
                    # records whether that branch/loop actually executed.
                    body,_=check_cached_ocr(node.children.get("body",()),current)
                    current.update(body)
                elif node.type in {"return","fail","break","continue"}:falls=False
            return current,falls

        for definition in workflows.values():check_cached_ocr(definition.steps,set())
        variables=task_variables

        # expected_popups：任务作用域局域弹窗（仅模板锚点；passive 不主动抢占，弹窗链终检排空）
        expected_definitions: dict[str, Any] = {}
        expected_raw = raw.get("expected_popups")
        if expected_raw is not None:
            from ..geometry import NormalizedRegion
            from ..vision import TemplateSpec, load_pixel_probe
            from ..orchestration.interrupts import PopupDefinition
            expected_map = mapping(expected_raw, "expected_popups")
            for popup_key, popup_value in expected_map.items():
                popup_key = str(popup_key); here = f"expected_popups.{popup_key}"; popup_errors: list[str] = []
                if not _ID.fullmatch(popup_key): popup_errors.append(f"{here}: id 必须为 kebab-case")
                if popup_key in expected_definitions: popup_errors.append(f"{here}: 局域弹窗 id 重复")
                item = mapping(popup_value, here)
                anchors=[]; template_probes=[]; anchor_regions=[]
                for index, anchor_item in enumerate(item.get("anchors") or []):
                    anchor_item = mapping(anchor_item, f"{here}.anchors[{index}]"); ah = f"{here}.anchors[{index}]"
                    if anchor_item.get("ocr"):
                        popup_errors.append(f"{ah}: 局域弹窗暂不支持 OCR 锚点"); continue
                    relative = Path(str(anchor_item.get("file", ""))); resolved = (root / relative).resolve()
                    if relative.is_absolute() or not relative.name:
                        popup_errors.append(f"{ah}.file 无效")
                    else:
                        try: resolved.relative_to(root)
                        except ValueError: popup_errors.append(f"{ah}.file 越出任务目录")
                        if not resolved.is_file() and resolved not in pending_files:
                            popup_errors.append(f"{ah}.file 不存在: {relative}")
                    try: threshold = float(anchor_item.get("threshold", .9))
                    except (TypeError, ValueError): threshold = -1.0
                    if not 0 < threshold <= 1: popup_errors.append(f"{ah}.threshold 必须在 0..1")
                    anchor_region = NormalizedRegion(0, 0, 1, 1)
                    if anchor_item.get("region"):
                        pixel = region(anchor_item.get("region"), f"{ah}.region")
                        if pixel is not None:
                            anchor_region = NormalizedRegion(pixel.x/720, pixel.y/1280, (pixel.x+pixel.width)/720, (pixel.y+pixel.height)/1280)
                    anchors.append(TemplateSpec(f"{popup_key}:{index}", resolved, popup_key, anchor_region, threshold))
                    try: template_probes.append(load_pixel_probe(resolved))
                    except Exception: template_probes.append(None)
                    anchor_regions.append(anchor_region)
                if not anchors: popup_errors.append(f"{here}: anchors 不能为空")
                anchor_mode = str(item.get("anchor_mode", "all")).lower()
                if anchor_mode not in {"all", "any"}: popup_errors.append(f"{here}.anchor_mode 必须为 all 或 any")
                dismiss_workflow = str(item.get("dismiss_workflow", ""))
                if not dismiss_workflow: popup_errors.append(f"{here}.dismiss_workflow 必填")
                elif not _ID.fullmatch(dismiss_workflow) or dismiss_workflow not in workflows:
                    popup_errors.append(f"{here}.dismiss_workflow 必须引用本任务已声明的工作流")
                stable = item.get("stable_hits", 1)
                if type(stable) is not int or not 1 <= stable <= 100: popup_errors.append(f"{here}.stable_hits 必须为 1..100 的整数")
                priority = item.get("priority", 100)
                if type(priority) is not int: popup_errors.append(f"{here}.priority 必须为整数")
                cooldown = item.get("cooldown_seconds", 1)
                if type(cooldown) not in (int, float) or not math.isfinite(cooldown) or cooldown < 0:
                    popup_errors.append(f"{here}.cooldown_seconds 必须为 >=0 的数字")
                timeout = item.get("timeout_seconds", 30)
                if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
                    popup_errors.append(f"{here}.timeout_seconds 必须为 >0 的数字")
                if popup_errors:
                    errors.extend(popup_errors); continue
                expected_definitions[popup_key] = PopupDefinition(
                    popup_key, int(priority), task_id, dismiss_workflow, anchors[0],
                    0.5, int(stable), float(cooldown), float(timeout), 8, 180.0,
                    tuple(anchors), anchor_mode, None, False, tuple(template_probes), tuple(anchor_regions), False,
                    scope='task', passive=True,
                )

        if "main" not in workflows: errors.append("workflows.main 必填")
        for source, targets in call_edges.items():
            for target in targets:
                if target not in workflows: errors.append(f"工作流 {source} 引用未知工作流: {target}")
        def visit(name: str, stack: tuple[str, ...] = ()) -> None:
            if name in stack: errors.append("工作流递归调用: " + " -> ".join((*stack, name))); return
            for target in call_edges.get(name, ()): visit(target, (*stack, name))
        for workflow_name in workflows: visit(workflow_name)
        forbidden = tuple(item for i, value in enumerate(raw.get("forbidden_regions") or []) if (item := region(value, f"forbidden_regions[{i}]")) is not None)

        def finalize_errors() -> list[str]:
            task_prefix = f"任务「{task_id}」"
            return [message if message.startswith("任务「") else f"{task_prefix}: {message}"
                    for message in errors]

        if errors: raise TaskValidationError(finalize_errors())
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
        completion_metric=raw.get('completion_metric')
        if completion_metric is not None:
            completion_metric=mapping(completion_metric,'completion_metric')
            allowed={'variable','label','cast','operator'}
            context = f'Task「{name}」（{task_id}）的 completion_metric'
            if set(completion_metric)-allowed:errors.append(f'{context} 仅支持 variable/label/cast/operator')
            metric_variable=completion_metric.get('variable')
            metric_label=completion_metric.get('label')
            metric_cast=completion_metric.get('cast')
            metric_operator=completion_metric.get('operator')
            metric_spec = variables.get(metric_variable) if isinstance(metric_variable, str) else None
            if metric_spec is None:
                errors.append(f'{context}.variable「{metric_variable}」未声明，必须引用 static integer 或 float 数值标量')
            elif not metric_spec.static:
                errors.append(f'{context}.variable「{metric_variable}」不是 static 变量，必须引用 static integer 或 float 数值标量')
            elif metric_spec.type.value not in {'string','integer','float'}:
                errors.append(f'{context}.variable「{metric_variable}」类型为 {metric_spec.type.value}，必须是 static string、integer 或 float 数值标量')
            if not isinstance(metric_label,str) or not metric_label.strip():errors.append(f'{context}.label 必须是非空字符串')
            if metric_cast not in {'integer','float'}:errors.append(f'{context}.cast 必须为 integer 或 float')
            if metric_operator not in {'lte','gte','eq'}:errors.append(f'{context}.operator 必须为 lte、gte 或 eq')
            completion_metric={'variable':metric_variable,'label':metric_label.strip() if isinstance(metric_label,str) else '',
                               'cast':metric_cast,'operator':metric_operator}
        if errors:raise TaskValidationError(finalize_errors())
        task=TaskDefinition(task_id, name, width, height, variables, templates, workflows, forbidden, root,user_parameters,completion_metric,expected_definitions)
        try: user_values(task,validate_only=True)
        except (ValueError,TypeError) as exc: raise TaskValidationError([f"任务「{task_id}」: {exc}"]) from exc
        return task








