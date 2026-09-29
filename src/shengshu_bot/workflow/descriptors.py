from __future__ import annotations
from dataclasses import asdict, dataclass, field, replace
from typing import Any
import math
MISSING = "__NO_DEFAULT__"

@dataclass(frozen=True)
class FieldDescriptor:
    name: str
    label: str
    type: str
    required: bool = False
    default: Any = MISSING
    description: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str, ...] = ()
    reference: str | None = None
    variable_types: tuple[str, ...] = ()
    schema: dict[str, Any] = field(default_factory=dict)
    def public(self) -> dict[str, Any]:
        data=asdict(self); data["has_default"]=self.default != MISSING
        if not data["has_default"]: data.pop("default")
        return data

@dataclass(frozen=True)
class NodeDescriptor:
    type: str
    label: str
    category: str
    description: str
    fields: tuple[FieldDescriptor, ...] = ()
    children: tuple[str, ...] = ()
    scope: str = "workflow"
    example: dict[str, Any] = field(default_factory=dict)
    def public(self) -> dict[str, Any]:
        return {"type":self.type,"label":self.label,"category":self.category,"description":self.description,
                "fields":[x.public() for x in self.fields],"children":list(self.children),"scope":self.scope,"example":self.example}

def f(name:str,label:str,kind:str,**kwargs:Any)->FieldDescriptor: return FieldDescriptor(name,label,kind,**kwargs)
TARGET=f("target","目标","target",required=True,description="Template、OCR 配方、point 或 Match 变量；所有嵌套参数见 schema",schema={"template":{"type":"template","required":False},"ocr":{"type":"ocr-recipe","required":False},"variable":{"type":"variable","required":False},"within.match":{"type":"variable","required":False,"variable_types":["match"]},"selection.order":{"type":"enum","default":"confidence-desc","choices":["confidence-desc","top-to-bottom","bottom-to-top","left-to-right","right-to-left"]},"selection.index":{"type":"integer","default":0,"minimum":0}})
CONDITION=f("condition","条件","expression",required=True,description="安全表达式 DSL")

def _items()->tuple[NodeDescriptor,...]:
    return (
      NodeDescriptor("set","变量赋值","变量","计算表达式并写入变量",(f("variable","变量","variable",required=True,reference="variable"),f("value","表达式","expression",required=True))),
      NodeDescriptor("ocr","OCR识别","视觉","输出原文、置信度和阈值状态",(f("region","识别区域","region",default=None,description="省略为全图",schema={"x":"integer","y":"integer","width":"positive-integer","height":"positive-integer"}),f("output","文字输出","variable",required=True,reference="variable",variable_types=("string",)),f("confidence_output","置信度输出","variable",required=True,reference="variable",variable_types=("float",)),f("accepted_output","阈值状态","variable",required=True,reference="variable",variable_types=("boolean",)),f("minimum_confidence","最低置信度","float",default=.8,minimum=0,maximum=1),f("preprocess","预处理","ocr-preprocess",default={},schema={"grayscale":{"default":True},"scale":{"default":2,"minimum":0.01},"threshold":{"default":None,"values":["none","otsu","0..255"]},"invert":{"default":False}}))),
      NodeDescriptor("regex","正则提取","变量","提取命名捕获组",(f("input","输入表达式","expression",required=True),f("pattern","Python正则","regex",required=True),f("matched_output","匹配状态","variable",required=True,reference="variable",variable_types=("boolean",)),f("groups","命名组映射","regex-groups",default={},schema={"<group>.output":{"required":True,"type":"string-variable"},"<group>.default":{"required":False,"type":"string"}}))),
      NodeDescriptor("match","模板查找","视觉","查找一个或多个模板结果",(TARGET,f("output","结果变量","variable",required=True,reference="variable",variable_types=("match","match-list")))),
      NodeDescriptor("ocr-search","OCR找字","视觉","在搜索区域内检测多个文字块，逐块用正则匹配并返回命中块",(f("search_region","搜索区域","search-region",default=None,description="省略为整屏；检测与识别只在该区域内进行"),f("recipe","OCR配方","ocr-recipe",required=True,description="提供预处理、最低置信度与正则；配方固定识别区域在搜索模式下不使用"),f("output","命中结果","variable",required=True,reference="variable",variable_types=("match","match-list")),f("matched_output","命中状态","variable",required=True,reference="variable",variable_types=("boolean",)),f("groups","命名组映射","regex-groups",default={},schema={"<group>.output":{"required":True,"type":"string-variable"},"<group>.default":{"required":False,"type":"string"}}),f("selection","选择","selection",default={"order":"confidence-desc","index":0}))),
      NodeDescriptor("click","点击","动作","定位模板、OCR 配方区域或 point 变量并点击",(TARGET,f("recheck_ocr","点击前重新 OCR","boolean",default=True,description="仅 OCR 目标使用；关闭后使用此前 OCR/Regex 节点写入的真实变量。"),f("condition","OCR 点击条件","ocr-condition",default="accepted and matched",description="重新 OCR 时使用 accepted、matched；关闭重检时使用配方真实输出变量。"))),
      NodeDescriptor("input-text","文本输入","动作","向当前已聚焦的 Android 输入框写入文本",(f("value","文本表达式","expression",required=True,description="结果必须为 string；可使用字符串常量或当前作用域 string 变量。"),f("clear_existing","输入前清空","boolean",default=True,description="发送 KEYCODE_CLEAR 后再输入。"),f("submit","输入后提交","string",default="none",choices=("none","enter","tab"),description="输入后不操作，或发送 Enter/Tab。"))),
      NodeDescriptor("swipe","滑动","动作","执行固定像素滑动",(f("start","起点","point",required=True),f("end","终点","point",required=True),f("duration_ms","持续毫秒","integer",default=500,minimum=1),f("tap_at_end","滑动后点击终点","boolean",default=False,description="默认关闭。开启后滑动结束立即追加一次终点点击，尝试打断惯性；可能误触按钮，不能保证无延迟或完全消除惯性。"),f("end_hold_ms","终点按住时长（毫秒）","integer",default=0,minimum=0,maximum=10000,description="仅在滑动后点击终点开启时生效。0 为普通点击；正数为重新按住终点再松开，可能触发游戏长按。"),f("release_point","安全释放点","point",description="第二段从主滑动终点拖至此处释放，与终点点击互斥。"),f("release_duration_ms","释放拖动时长（毫秒）","integer",default=500,minimum=1,maximum=10000))),
      NodeDescriptor("sleep","延时","控制","可中断延时",(f("seconds","秒数","float",default=0,minimum=0),)),
      NodeDescriptor("assert","断言","控制","条件不成立时失败",(CONDITION,f("message","失败消息","string",default="节点动态默认消息",description="省略为包含节点 ID 的默认消息"))),
      NodeDescriptor("wait-until","等待条件","控制","立即观察，未成立则周期性重试直到超时",(CONDITION,f("timeout_seconds","超时秒数","float",default=10,minimum=.01),f("poll_interval_seconds","轮询间隔","float",default=.2,minimum=.01))),
      NodeDescriptor("if","条件分支","控制流","执行 then 或 else",(CONDITION,),("then","else")),
      NodeDescriptor("while","条件循环","控制流","具有迭代和时长双上限",(f("condition","条件","expression",default="true",description="省略等价于 true"),f("max_iterations","最大迭代","integer",required=True,minimum=1),f("max_duration_seconds","最长秒数","float",required=True,minimum=.01)),("body",)),
      NodeDescriptor("for-each-match","遍历候选","控制流","按 Match 列表顺序处理每个候选",(f("items","候选列表","variable",required=True,reference="variable",variable_types=("match-list",)),f("item","当前候选","variable",required=True,reference="variable",variable_types=("match",)),f("index","候选序号","variable",required=True,reference="variable",variable_types=("integer",)),f("on_missing","候选丢失时","string",default="fail",choices=("fail","skip")),f("relocalize_radius_pixels","重新定位半径","integer",default=24,minimum=0,maximum=200),f("max_iterations","最大迭代","integer",required=True,minimum=1),f("max_duration_seconds","最长秒数","float",required=True,minimum=.01)),("body",)),
      NodeDescriptor("break","退出循环","控制流","退出最近循环",scope="loop"),
      NodeDescriptor("continue","继续循环","控制流","继续最近循环",scope="loop"),
      NodeDescriptor("call-workflow","调用工作流","复用","调用本地或跨文档工作流；每次调用使用独立变量作用域",(f("document_kind","目标文档类型","string",default="task",choices=("task","scene","popup"),description="目标任务非空时生效；旧节点默认普通任务"),f("task","目标文档","string",description="省略为当前文档"),f("workflow","工作流","workflow",required=True,reference="workflow"),f("inputs","输入映射","expression-map",default={}),f("outputs","输出映射","variable-map",default={}))),
      NodeDescriptor("call","视觉扩展","视觉","调用注册的只读视觉函数",(f("function","函数","vision-function",required=True,reference="vision-function"),f("inputs","输入映射","expression-map",default={}),f("outputs","输出映射","variable-map",default={}))),
      NodeDescriptor("return","返回","结束","退出当前函数；根工作流返回任务状态",(f("value","返回值","return-value",default={"status":"success"},schema={"status":{"default":"success","choices":["success","completed","waiting","skipped","failed"]},"retry_after_seconds":{"required":False,"type":"expression"},"message":{"required":False,"default":""}}),)),
      NodeDescriptor("fail","失败","结束","主动终止任务",(f("message","失败消息","string",default="节点动态默认消息",description="省略为包含节点 ID 的默认消息"),)),
      NodeDescriptor("noop","空操作","控制","不执行任何操作"),
    )

def _enrich(node: NodeDescriptor) -> NodeDescriptor:
    descriptions={
        "variable":"接收表达式结果的已声明变量，赋值必须与变量类型一致。", "value":"set 使用 DSL 表达式；return 使用结构化任务结果。",
        "output":"输出变量必须预声明，类型需与当前节点输出一致。", "confidence_output":"保存 OCR 最低置信度，float 类型。",
        "accepted_output":"保存 OCR 是否达到 minimum_confidence，boolean 类型。", "minimum_confidence":"0 到 1；低于阈值仍保留 OCR 原文，由后续 if 决策。",
        "preprocess":"图像预处理，不改变原截图坐标；省略时灰度、2倍缩放、无二值化、不反色。",
        "input":"返回字符串的安全 DSL 表达式，例如 raw_text。", "pattern":"Python re 正则，使用 (?P<name>...) 声明命名组。",
        "matched_output":"保存整个正则是否匹配成功，boolean 类型。", "groups":"捕获组名映射至 string 变量；default 是未匹配时的字符串，未提供且无匹配则失败。",
        "start":"屏幕像素起点，必须在 720×1280 内。", "end":"屏幕像素终点，必须在 720×1280 内。",
        "duration_ms":"滑动持续时间，正整数毫秒。", "seconds":"可中断等待秒数，允许0。",
        "timeout_seconds":"从进入节点开始计算的最大等待秒数；截止时最后检查一次，仍未成立才失败。", "poll_interval_seconds":"首次立即检查；未成立时按此间隔重新检查，最后一次睡眠不超过剩余超时预算。",
        "max_iterations":"循环最大迭代数，达到上限且未退出则失败。", "max_duration_seconds":"循环最大持续秒数，必须与 max_iterations 同时配置。",
        "workflow":"当前任务内命名工作流，不允许递归调用。", "function":"当前任务已注册的只读视觉函数 ID，不接受模块路径或代码。",
        "inputs":"函数输入名对应 DSL 表达式。", "outputs":"函数输出名对应当前作用域内已声明且类型兼容的变量。",
    }
    point={"x":{"type":"integer","required":True,"minimum":0,"maximum":719,"description":"横坐标（像素）"},"y":{"type":"integer","required":True,"minimum":0,"maximum":1279,"description":"纵坐标（像素）"}}
    schemas={
        "point":point,
        "region":{**point,"width":{"type":"integer","required":True,"minimum":1,"maximum":720,"description":"搜索宽度（像素）"},"height":{"type":"integer","required":True,"minimum":1,"maximum":1280,"description":"搜索高度（像素），整体不能越界"},"match":{"type":"variable","variable_types":["match"],"description":"使用 Match 候选的完整矩形"}},
        "search-region":{**point,"width":{"type":"integer","required":True,"minimum":1,"maximum":720,"description":"搜索宽度（像素）"},"height":{"type":"integer","required":True,"minimum":1,"maximum":1280,"description":"搜索高度（像素），整体不能越界"}},
        "selection":{"order":{"type":"string","default":"confidence-desc","choices":["confidence-desc","top-to-bottom","bottom-to-top","left-to-right","right-to-left"],"description":"命中块排序方式"},"index":{"type":"integer","default":0,"minimum":0,"description":"从0开始的选择索引；match-list 不截取"}},
        "ocr-preprocess":{"grayscale":{"type":"boolean","default":True,"description":"转灰度"},"scale":{"type":"float","default":2,"minimum":.01,"maximum":16,"description":"缩放倍率"},"threshold":{"type":"ocr-threshold","default":None,"description":"留空/none、otsu 或0至255整数"},"invert":{"type":"boolean","default":False,"description":"反色"},"color_filter":{"type":"mapping","description":"可选 RGB 颜色过滤；启用时只保留接近目标颜色的像素","schema":{"enabled":{"type":"boolean","default":False},"r":{"type":"integer","minimum":0,"maximum":255},"g":{"type":"integer","minimum":0,"maximum":255},"b":{"type":"integer","minimum":0,"maximum":255},"tolerance":{"type":"integer","default":25,"minimum":0,"maximum":255},"tolerance_r":{"type":"integer","minimum":0,"maximum":255},"tolerance_g":{"type":"integer","minimum":0,"maximum":255},"tolerance_b":{"type":"integer","minimum":0,"maximum":255}}}},
        "target":{"template":{"type":"template","required":node.type=="match","description":"任务 templates 中的模板 ID"},"within.match":{"type":"variable","variable_types":["match"],"description":"可选：只在此候选矩形内查找"},"selection.order":{"type":"string","default":"confidence-desc","choices":["confidence-desc","top-to-bottom","bottom-to-top","left-to-right","right-to-left"],"description":"多结果排序；match-list 返回全部排序结果"},"selection.index":{"type":"integer","default":0,"minimum":0,"description":"从0开始的点击索引；match-list 不截取"}},
        "return-value":{"outputs":{"type":"expression-map","description":"函数返回字段的表达式映射"},"status":{"type":"string","default":"success","choices":["success","completed","waiting","skipped","failed"],"description":"completed 标记完成；waiting 重新排队"},"retry_after_seconds":{"type":"expression","description":"waiting 重试秒数的 DSL 表达式，可省略"},"message":{"type":"string","default":"","description":"结果说明"}},
    }
    if node.type=="click":
        schemas["target"]["variable"]={"type":"variable","variable_types":["point","match"],"description":"point 或 Match 变量，与 template、ocr 三选一；Match 可按节点配置复验、重新定位或直接使用"}
        schemas["target"]["ocr"]={"type":"ocr-recipe","description":"当前文档 OCR 配方 ID；条件成立后点击固定识别区域中心"}
    fields=[]
    for item in node.fields:
        default=item.default
        if item.name=="message":default="断言失败: {node_id}" if node.type=="assert" else "节点 {node_id} 主动失败"
        fields.append(replace(item,default=default,description=item.description or descriptions.get(item.name,item.label),schema=schemas.get(item.type,item.schema)))
    if node.type in {"ocr", "match", "click"}:
        fields.append(f("candidate_validation", "候选使用时验证", "string", default="recheck",
                        choices=("recheck", "relocalize", "none"),
                        description="候选 Match 的使用策略；仅候选区域/候选变量目标生效。"))
        fields.append(f("candidate_relocalize_radius_pixels", "候选重新定位半径", "integer", default=24,
                        minimum=0, maximum=200, description="relocalize 策略允许候选中心移动的像素半径。"))
    if node.type in {"click", "match", "regex", "ocr-search"}:
        schema={"max_retries":{"type":"integer","required":True,"minimum":1,"maximum":200,"description":"首次失败后的额外尝试次数"},
                "interval_seconds":{"type":"float","required":True,"minimum":.05,"maximum":60,"description":"两次尝试之间的等待秒数"}}
        if node.type=="click":schema["success_condition"]={"type":"expression","required":False,"description":"点击后验收条件；省略表示保持旧行为"}
        if node.type=="regex":schema["until"]={"type":"expression","required":True,"description":"OCR 与 Regex 联合重试的停止条件"}
        fields.append(f("retry", "内置抗波动重试", "retry-policy", schema=schema,
                        description="省略表示关闭；开启后按固定次数和间隔重新获取视觉结果。"))
    fields.append(f("on_error", "执行失败处理", "string", default="fail",
                    choices=("fail", "skip-node", "skip-task"),
                    description="节点失败时停止任务、跳过当前节点或跳过当前任务。"))
    examples={
        "set":{"variable":"remaining","value":"int(remaining_text)"},"ocr":{"region":{"x":250,"y":800,"width":160,"height":32},"output":"raw_text","confidence_output":"confidence","accepted_output":"accepted"},
        "regex":{"input":"raw_text","pattern":r'(?P<remaining>\d+)/(?P<total>\d+)',"matched_output":"matched","groups":{"remaining":{"output":"remaining_text","default":"0"}}},
        "match":{"target":{"template":"entry"},"output":"candidates"},"ocr-search":{"search_region":{"x":0,"y":1150,"width":720,"height":130},"recipe":"nav-forge","output":"forge_match","matched_output":"forge_matched","selection":{"order":"top-to-bottom","index":0}},"click":{"target":{"ocr":"failure-confirm"},"recheck_ocr":True,"condition":"accepted and matched"},"input-text":{"value":"account","clear_existing":True,"submit":"tab"},"swipe":{"start":{"x":350,"y":900},"end":{"x":350,"y":300}},
        "sleep":{"seconds":1},"assert":{"condition":'scene_is("scene.home")'},"wait-until":{"condition":'matches("entry")'},"if":{"condition":"remaining > 0","then":[],"else":[]},
        "while":{"max_iterations":60,"max_duration_seconds":900,"body":[]},"for-each-match":{"items":"candidates","item":"current_candidate","index":"candidate_index","max_iterations":100,"max_duration_seconds":60,"body":[]},"call-workflow":{"workflow":"recover-home"},"call":{"function":"locate-target","inputs":{},"outputs":{"point":"target_point"}},"return":{"value":{"status":"waiting","retry_after_seconds":"60"}},"fail":{"message":"任务条件不满足"},
    }
    return replace(node,fields=tuple(fields),example={"id":"example-"+node.type,"type":node.type,**examples.get(node.type,{})})

class NodeTypeRegistry:
    def __init__(self)->None: self._descriptors={item.type:_enrich(item) for item in _items()}
    def get(self,type_id:str)->NodeDescriptor:
        try:return self._descriptors[type_id]
        except KeyError as exc:raise KeyError(f"未知节点类型: {type_id}") from exc
    def list(self)->tuple[NodeDescriptor,...]:return tuple(self._descriptors.values())
    def public(self)->list[dict[str,Any]]:return [item.public() for item in self.list()]
    def validate(self,type_id:str,data:dict,variables:dict[str,str])->list[str]:
        errors=[]
        def check(value,spec,path):
            kind=spec.get("type")
            if kind=="ocr-threshold":
                if value is None or value in ("none","otsu",""):return
                if type(value) is int and 0<=value<=255:return
                if isinstance(value,str) and value.isdecimal() and 0<=int(value)<=255:return
                errors.append(f"{path} 必须为 none、otsu 或0至255整数");return
            if value is None and not spec.get("required") and spec.get("default") is None:return
            if kind=="integer" and type(value) is not int:errors.append(f"{path} 必须为整数");return
            if kind in {"integer","float"}:
                if type(value) not in {int,float} or not math.isfinite(value):errors.append(f"{path} 必须为有限数字");return
                if spec.get("minimum") is not None and value<spec["minimum"]:errors.append(f"{path} 小于最小值 {spec['minimum']}")
                if spec.get("maximum") is not None and value>spec["maximum"]:errors.append(f"{path} 大于最大值 {spec['maximum']}")
            if kind=="boolean" and type(value) is not bool:errors.append(f"{path} 必须为布尔值")
            if kind in {"string","regex","variable","template","workflow","vision-function"} and not isinstance(value,str):errors.append(f"{path} 必须为字符串")
            if spec.get("choices") and value not in spec["choices"]:errors.append(f"{path} 不在允许枚举内")
            if kind=="variable":
                if not isinstance(value,str) or value not in variables:errors.append(f"{path} 引用未声明变量")
                elif spec.get("variable_types") and variables[value] not in spec["variable_types"]:errors.append(f"{path} 变量类型必须为 {'/'.join(spec['variable_types'])}")
            if kind in {"regex-groups","expression-map","variable-map"}:
                if not isinstance(value,dict):errors.append(f"{path} 必须为映射");return
                if kind=="regex-groups":
                    for group,item in value.items():
                        if not isinstance(item,dict):errors.append(f"{path}.{group} 必须为映射");continue
                        if set(item)-{"output","default"}:errors.append(f"{path}.{group} 存在未知参数")
                        if "output" not in item:errors.append(f"{path}.{group}.output 必填")
                return
            schema=spec.get("schema") or {}
            if schema:
                if not isinstance(value,dict):errors.append(f"{path} 必须为映射");return
                roots={key.split('.')[0] for key in schema}
                if set(value)-roots:errors.append(f"{path} 存在未知参数: {set(value)-roots}")
                for key,sub in schema.items():
                    parts=key.split('.');current=value
                    for part in parts:
                        if not isinstance(current,dict):errors.append(f"{path}.{key} 父字段必须为映射");current=MISSING;break
                        current=current.get(part,MISSING)
                        if current==MISSING:break
                    if current==MISSING:
                        if sub.get("required"):errors.append(f"{path}.{key} 必填")
                    else:check(current,sub,path+'.'+key)
                for root in roots:
                    subkeys={key.split('.')[1] for key in schema if key.startswith(root+'.')}
                    if subkeys and isinstance(value.get(root),dict) and set(value[root])-subkeys:errors.append(f"{path}.{root} 存在未知参数")
        for descriptor in self.get(type_id).fields:
            if descriptor.name not in data:continue
            if type_id=="ocr" and descriptor.name=="region" and isinstance(data["region"],dict) and "match" in data["region"]:
                if set(data["region"])!={"match"}:errors.append("region 使用 match 时不能同时配置固定坐标")
                else:check(data["region"]["match"],{"type":"variable","variable_types":["match"]},"region.match")
                continue
            check(data[descriptor.name],descriptor.public(),descriptor.name)
        if type_id=="ocr":
            color=(data.get("preprocess") or {}).get("color_filter") or {}
            if isinstance(color,dict) and color.get("enabled") and any(name not in color for name in ("r","g","b")):
                errors.append("preprocess.color_filter 启用时必须提供 r、g、b")
        return errors
NODE_TYPES=frozenset(item.type for item in NodeTypeRegistry().list())

