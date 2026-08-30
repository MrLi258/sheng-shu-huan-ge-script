from __future__ import annotations

import re
from threading import Thread
from typing import Any

import cv2
import numpy as np

from .collector import (
    OcrRegionCapture,
    SceneAnchorCapture,
    SearchRegionMode,
    TaskTemplateCapture,
    safe_relative_directory,
    validate_id,
    validate_rect,
    validate_scene_id,
)
from .geometry import PixelRegion
from .ocr import OcrService


class _CanvasCollector:
    def __init__(self, screen: np.ndarray, title: str):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.screen = screen
        self.height, self.width = screen.shape[:2]
        self.result = None
        self.root = tk.Tk()
        self.root.title(title)
        available_height = max(500, self.root.winfo_screenheight() - 160)
        available_width = max(400, self.root.winfo_screenwidth() - 520)
        self.scale = min(1.0, available_height / self.height, available_width / self.width)
        self.display_width, self.display_height = round(self.width*self.scale), round(self.height*self.scale)
        resized = cv2.resize(screen, (self.display_width, self.display_height), interpolation=cv2.INTER_AREA)
        ok, encoded = cv2.imencode(".ppm", resized)
        if not ok:
            raise RuntimeError("无法准备采集器截图")
        self.photo = tk.PhotoImage(data=encoded.tobytes())
        self.outer = ttk.Frame(self.root, padding=10)
        self.outer.grid(sticky="nsew")
        self.canvas = tk.Canvas(self.outer, width=self.display_width, height=self.display_height, cursor="crosshair")
        self.canvas.grid(row=0, column=0, rowspan=40, padx=(0, 14), sticky="n")
        self.canvas.create_image(0, 0, anchor="nw", image=self.photo)
        self.canvas.bind("<ButtonPress-1>", self._start)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._end)
        self.mode = "primary"
        self.primary_rect = None
        self.search_rect = None
        self.drag_start = None
        self.rect_ids: dict[str, int] = {}
        self.coords_var = tk.StringVar(value="尚未框选")
        self.error_var = tk.StringVar()

    def _canvas_point(self, event):
        return max(0, min(self.display_width, event.x)), max(0, min(self.display_height, event.y))

    def _start(self, event):
        self.drag_start = self._canvas_point(event)
        old = self.rect_ids.get(self.mode)
        if old is not None:
            self.canvas.delete(old)
        color = "#ff3030" if self.mode == "primary" else "#2080ff"
        x, y = self.drag_start
        self.rect_ids[self.mode] = self.canvas.create_rectangle(x, y, x, y, outline=color, width=2)

    def _drag(self, event):
        if self.drag_start is not None:
            self.canvas.coords(self.rect_ids[self.mode], *self.drag_start, *self._canvas_point(event))

    def _end(self, event):
        if self.drag_start is None:
            return
        end = self._canvas_point(event)
        x1, x2 = sorted((self.drag_start[0], end[0]))
        y1, y2 = sorted((self.drag_start[1], end[1]))
        rect = (
            max(0, round(x1/self.scale)), max(0, round(y1/self.scale)),
            min(self.width, round(x2/self.scale)), min(self.height, round(y2/self.scale)),
        )
        if self.mode == "primary":
            self.primary_rect = rect
        else:
            self.search_rect = rect
            self.mode = "primary"
        self.drag_start = None
        self._selection_changed()

    def _selection_changed(self):
        parts = []
        if self.primary_rect:
            x1,y1,x2,y2 = self.primary_rect
            parts.append(f"模板/文字区域: {self.primary_rect}，尺寸 {x2-x1}×{y2-y1}")
        if self.search_rect:
            parts.append(f"手动搜索区域: {self.search_rect}")
        self.coords_var.set("\n".join(parts) or "尚未框选")

    def _manual_search(self):
        self.mode = "search"
        self.coords_var.set("请在左侧二次框选搜索区域（蓝框）")

    def run(self):
        self.root.mainloop()
        return self.result


class _TemplateFields(_CanvasCollector):
    def __init__(self, screen, title, default_threshold):
        super().__init__(screen, title)
        tk, ttk = self.tk, self.ttk
        self.name_var = tk.StringVar()
        self.threshold_var = tk.DoubleVar(value=default_threshold)
        self.region_mode_var = tk.StringVar(value=SearchRegionMode.PADDING.value)
        self.padding_var = tk.IntVar(value=80)
        row = 0
        ttk.Label(self.outer, text="在左侧拖动框选模板（红框）").grid(row=row,column=1,sticky="w"); row += 1
        ttk.Label(self.outer,text="名称 / ID").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Entry(self.outer,textvariable=self.name_var,width=38).grid(row=row,column=1,sticky="ew"); row += 1
        ttk.Label(self.outer,text="搜索区域模式").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Combobox(self.outer,textvariable=self.region_mode_var,state="readonly",values=[x.value for x in SearchRegionMode],width=35).grid(row=row,column=1,sticky="ew"); row += 1
        ttk.Label(self.outer,text="外扩像素（padding 模式）").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Spinbox(self.outer,from_=0,to=1000,textvariable=self.padding_var,width=36).grid(row=row,column=1,sticky="ew"); row += 1
        ttk.Button(self.outer,text="二次框选搜索区域",command=self._manual_search).grid(row=row,column=1,sticky="ew",pady=(6,0)); row += 1
        ttk.Label(self.outer,text="匹配阈值").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Spinbox(self.outer,from_=.5,to=1,increment=.01,textvariable=self.threshold_var,width=36).grid(row=row,column=1,sticky="ew"); row += 1
        ttk.Label(self.outer,textvariable=self.coords_var,wraplength=340).grid(row=row,column=1,sticky="w",pady=(10,0)); row += 1
        ttk.Label(self.outer,textvariable=self.error_var,foreground="#b00020",wraplength=340).grid(row=row,column=1,sticky="w"); row += 1
        self.next_row = row

    def _common(self):
        if self.primary_rect is None:
            raise ValueError("请先框选模板")
        validate_rect(self.primary_rect, self.width, self.height)
        mode = SearchRegionMode(self.region_mode_var.get())
        if mode == SearchRegionMode.MANUAL and self.search_rect is None:
            raise ValueError("manual 模式必须点击按钮并二次框选搜索区域")
        threshold = float(self.threshold_var.get())
        if not 0 < threshold <= 1:
            raise ValueError("阈值必须在 (0,1] 范围")
        return self.name_var.get().strip(), mode, int(self.padding_var.get()), threshold


class TaskTemplateCollector(_TemplateFields):
    def __init__(self, screen: np.ndarray, task_id: str, default_threshold: float = .86,
                 default_directory: str = "states", title: str | None = None):
        super().__init__(screen, title or f"采集任务模板 · {task_id}", default_threshold)
        tk, ttk, row = self.tk, self.ttk, self.next_row
        self.directory_var = tk.StringVar(value=default_directory)
        self.task_name_var = tk.StringVar()
        self.offset_x_var, self.offset_y_var = tk.IntVar(value=0), tk.IntVar(value=0)
        ttk.Label(self.outer,text="任务中文名称（新任务时使用）").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Entry(self.outer,textvariable=self.task_name_var,width=38).grid(row=row,column=1,sticky="ew"); row += 1
        ttk.Label(self.outer,text="任务内相对目录").grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
        ttk.Entry(self.outer,textvariable=self.directory_var,width=38).grid(row=row,column=1,sticky="ew"); row += 1
        offsets=ttk.Frame(self.outer); offsets.grid(row=row,column=1,sticky="ew",pady=(8,0)); row += 1
        ttk.Label(offsets,text="点击偏移 x/y").pack(side="left")
        ttk.Spinbox(offsets,from_=-720,to=720,textvariable=self.offset_x_var,width=7).pack(side="left",padx=4)
        ttk.Spinbox(offsets,from_=-1280,to=1280,textvariable=self.offset_y_var,width=7).pack(side="left")
        self._buttons(row, self._save)

    def _buttons(self,row,command):
        box=self.ttk.Frame(self.outer); box.grid(row=row,column=1,sticky="e",pady=(14,0))
        self.ttk.Button(box,text="取消",command=self.root.destroy).pack(side="right")
        self.ttk.Button(box,text="预览保存",command=command).pack(side="right",padx=6)

    def _save(self):
        try:
            name,mode,padding,threshold=self._common()
            validate_id(name,"模板 ID")
            safe_relative_directory(self.directory_var.get())
            self.result=TaskTemplateCapture(name,self.directory_var.get(),self.primary_rect,mode,padding,self.search_rect,threshold,int(self.offset_x_var.get()),int(self.offset_y_var.get()),self.task_name_var.get())
            self.root.destroy()
        except (ValueError,self.tk.TclError) as exc:
            self.error_var.set(str(exc))


class SceneAnchorCollector(_TemplateFields):
    def __init__(self, screen: np.ndarray, scene_id: str, default_threshold: float = .86, existing: dict[str, Any] | None = None):
        super().__init__(screen, f"采集场景锚点 · {scene_id}", default_threshold)
        tk,ttk,row=self.tk,self.ttk,self.next_row
        self.scene_id=scene_id
        existing=existing or {}
        self.scene_name_var=tk.StringVar(value=str(existing.get("name","")))
        parent_default=".".join(scene_id.split(".")[:-1]) if scene_id.count(".")>1 else ""
        self.parent_var=tk.StringVar(value=str(existing.get("parent") or parent_default))
        self.return_var=tk.StringVar(value=str(existing.get("return_workflow") or ""))
        for label,var in (("场景中文名称",self.scene_name_var),("父场景完整 ID（根场景留空）",self.parent_var),("返回工作流（可选）",self.return_var)):
            ttk.Label(self.outer,text=label).grid(row=row,column=1,sticky="w",pady=(8,0)); row += 1
            ttk.Entry(self.outer,textvariable=var,width=38).grid(row=row,column=1,sticky="ew"); row += 1
        box=ttk.Frame(self.outer); box.grid(row=row,column=1,sticky="e",pady=(14,0))
        ttk.Button(box,text="取消",command=self.root.destroy).pack(side="right")
        ttk.Button(box,text="预览保存",command=self._save).pack(side="right",padx=6)

    def _save(self):
        try:
            name,mode,padding,threshold=self._common()
            validate_scene_id(self.scene_id)
            validate_id(name,"锚点 ID")
            self.result=SceneAnchorCapture(self.scene_id,self.scene_name_var.get(),self.parent_var.get().strip() or None,name,self.primary_rect,mode,padding,self.search_rect,threshold,self.return_var.get().strip() or None)
            self.root.destroy()
        except (ValueError,self.tk.TclError) as exc:
            self.error_var.set(str(exc))


def _preprocess(image: np.ndarray, options: dict[str, Any]) -> np.ndarray:
    output=image
    if options["grayscale"] and output.ndim==3:
        output=cv2.cvtColor(output,cv2.COLOR_BGR2GRAY)
    scale=float(options["scale"])
    if scale != 1:
        output=cv2.resize(output,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
    threshold=options["threshold"]
    if threshold=="otsu":
        if output.ndim==3: output=cv2.cvtColor(output,cv2.COLOR_BGR2GRAY)
        _,output=cv2.threshold(output,0,255,cv2.THRESH_BINARY|cv2.THRESH_OTSU)
    elif threshold not in {"none",""}:
        if output.ndim==3: output=cv2.cvtColor(output,cv2.COLOR_BGR2GRAY)
        _,output=cv2.threshold(output,int(threshold),255,cv2.THRESH_BINARY)
    if options["invert"]: output=cv2.bitwise_not(output)
    return output


class OcrRegionCollector(_CanvasCollector):
    def __init__(self, screen: np.ndarray, task_id: str, ocr_service: OcrService):
        super().__init__(screen, f"OCR 与正则实时调试 · {task_id}")
        tk,ttk=self.tk,self.ttk
        self.ocr_service=ocr_service
        self.generation=0
        self.last_text=""
        self.last_confidence=0.0
        self.last_matched=False
        self.last_groups={}
        self.recipe_var=tk.StringVar()
        self.task_name_var=tk.StringVar()
        self.gray_var=tk.BooleanVar(value=True)
        self.scale_var=tk.DoubleVar(value=2)
        self.threshold_var=tk.StringVar(value="otsu")
        self.invert_var=tk.BooleanVar(value=False)
        self.minimum_var=tk.DoubleVar(value=.8)
        self.pattern_var=tk.StringVar()
        self.defaults_var=tk.StringVar()
        self.ocr_var=tk.StringVar(value="框选后自动识别")
        self.regex_var=tk.StringVar(value="尚未测试正则")
        self.preview_label=None
        self.preview_photo=None
        row=0
        for label,var in (("OCR 配方 ID",self.recipe_var),("任务中文名称（新任务时使用）",self.task_name_var)):
            ttk.Label(self.outer,text=label).grid(row=row,column=1,sticky="w"); row+=1
            ttk.Entry(self.outer,textvariable=var,width=48).grid(row=row,column=1,sticky="ew"); row+=1
        controls=ttk.Frame(self.outer); controls.grid(row=row,column=1,sticky="ew",pady=6); row+=1
        ttk.Checkbutton(controls,text="灰度",variable=self.gray_var,command=self._schedule).pack(side="left")
        ttk.Checkbutton(controls,text="反色",variable=self.invert_var,command=self._schedule).pack(side="left")
        ttk.Label(controls,text="缩放").pack(side="left")
        ttk.Spinbox(controls,from_=1,to=5,increment=.5,textvariable=self.scale_var,width=5,command=self._schedule).pack(side="left")
        ttk.Label(self.outer,text="二值化：none、otsu 或 0-255").grid(row=row,column=1,sticky="w"); row+=1
        threshold_entry=ttk.Entry(self.outer,textvariable=self.threshold_var,width=48); threshold_entry.grid(row=row,column=1,sticky="ew"); row+=1
        ttk.Label(self.outer,text="最低置信度").grid(row=row,column=1,sticky="w"); row+=1
        minimum=ttk.Spinbox(self.outer,from_=0,to=1,increment=.01,textvariable=self.minimum_var,width=47,command=self._schedule)
        minimum.grid(row=row,column=1,sticky="ew"); row+=1
        ttk.Label(self.outer,textvariable=self.coords_var,wraplength=420).grid(row=row,column=1,sticky="w",pady=5); row+=1
        self.preview_label=ttk.Label(self.outer,text="预处理预览")
        self.preview_label.grid(row=row,column=1,sticky="w",pady=5); row+=1
        ttk.Label(self.outer,textvariable=self.ocr_var,wraplength=420).grid(row=row,column=1,sticky="w"); row+=1
        ttk.Label(self.outer,text="Python 正则表达式").grid(row=row,column=1,sticky="w",pady=(8,0)); row+=1
        pattern_entry=ttk.Entry(self.outer,textvariable=self.pattern_var,width=48); pattern_entry.grid(row=row,column=1,sticky="ew"); row+=1
        ttk.Label(self.outer,text="命名组默认值（例：hours=0,minutes=0）").grid(row=row,column=1,sticky="w"); row+=1
        defaults_entry=ttk.Entry(self.outer,textvariable=self.defaults_var,width=48); defaults_entry.grid(row=row,column=1,sticky="ew"); row+=1
        ttk.Label(self.outer,textvariable=self.regex_var,wraplength=420).grid(row=row,column=1,sticky="w",pady=5); row+=1
        ttk.Label(self.outer,textvariable=self.error_var,foreground="#b00020",wraplength=420).grid(row=row,column=1,sticky="w"); row+=1
        box=ttk.Frame(self.outer); box.grid(row=row,column=1,sticky="e",pady=8)
        ttk.Button(box,text="取消",command=self.root.destroy).pack(side="right")
        ttk.Button(box,text="保存配方",command=self._save).pack(side="right",padx=6)
        for widget in (threshold_entry,pattern_entry,defaults_entry,minimum):
            widget.bind("<KeyRelease>",lambda _event:self._schedule())

    def _selection_changed(self):
        super()._selection_changed()
        self._schedule()

    def _options(self):
        threshold=self.threshold_var.get().strip().lower()
        if threshold not in {"none","otsu",""}:
            threshold=int(threshold)
            if not 0 <= threshold <= 255: raise ValueError("固定二值化必须在 0..255")
        return {"grayscale":bool(self.gray_var.get()),"scale":float(self.scale_var.get()),"threshold":threshold or "none","invert":bool(self.invert_var.get())}

    def _schedule(self):
        if not hasattr(self,"threshold_var") or self.primary_rect is None: return
        self.generation+=1
        generation=self.generation
        self.root.after(300,lambda:self._launch(generation))

    def _launch(self,generation):
        if generation!=self.generation or self.primary_rect is None:return
        try: options=self._options()
        except ValueError as exc: self.error_var.set(str(exc)); return
        x1,y1,x2,y2=self.primary_rect
        crop=self.screen[y1:y2,x1:x2].copy()
        self.ocr_var.set("OCR 识别中…")
        def work():
            try:
                prepared=_preprocess(crop,options)
                result=self.ocr_service.recognize(prepared,None,{"grayscale":False,"scale":1,"threshold":None,"invert":False})
                self.root.after(0,lambda:self._accept(generation,result.text,result.confidence,prepared))
            except Exception as exc:
                message=f"OCR 失败: {exc}"
                self.root.after(0,lambda value=message:self.error_var.set(value))
        Thread(target=work,daemon=True).start()

    def _accept(self,generation,text,confidence,prepared):
        if generation!=self.generation:return
        self.last_text,self.last_confidence=text,float(confidence)
        preview=prepared
        if preview.ndim==2:
            preview=cv2.cvtColor(preview,cv2.COLOR_GRAY2BGR)
        scale=min(1.0,400/max(1,preview.shape[1]),160/max(1,preview.shape[0]))
        if scale<1:
            preview=cv2.resize(preview,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
        ok,encoded=cv2.imencode(".ppm",preview)
        if ok:
            self.preview_photo=self.tk.PhotoImage(data=encoded.tobytes())
            self.preview_label.configure(image=self.preview_photo,text="")
        accepted=self.last_confidence>=float(self.minimum_var.get())
        self.ocr_var.set(f"原文：{text!r}\n置信度：{self.last_confidence:.4f}；达到阈值：{accepted}")
        self._test_regex()

    def _defaults(self):
        output={}
        for item in filter(None,(x.strip() for x in self.defaults_var.get().split(","))):
            if "=" not in item: raise ValueError(f"默认值格式错误: {item}")
            key,value=item.split("=",1); output[key.strip()]=value.strip()
        return output

    def _test_regex(self):
        pattern=self.pattern_var.get()
        if not pattern:
            self.last_matched=False; self.last_groups={}; self.regex_var.set("正则为空"); return
        try:
            compiled=re.compile(pattern); match=compiled.search(self.last_text)
            self.last_matched=match is not None
            self.last_groups={name:(match.group(name) if match else self._defaults().get(name)) for name in compiled.groupindex}
            numbered=match.groups() if match else ()
            self.regex_var.set(f"匹配：{self.last_matched}\n命名组：{self.last_groups}\n编号组：{numbered}")
            self.error_var.set("")
        except (re.error,ValueError) as exc:
            self.last_matched=False; self.last_groups={}; self.error_var.set(f"正则错误: {exc}")

    def _save(self):
        try:
            if self.primary_rect is None: raise ValueError("请先框选 OCR 区域")
            validate_id(self.recipe_var.get().strip(),"OCR 配方 ID")
            self._test_regex()
            if self.error_var.get(): raise ValueError(self.error_var.get())
            self.result=OcrRegionCapture(self.recipe_var.get().strip(),self.primary_rect,float(self.minimum_var.get()),self._options(),self.pattern_var.get(),self._defaults(),self.last_text,self.last_confidence,self.last_matched,self.last_groups,self.task_name_var.get())
            self.root.destroy()
        except (ValueError,self.tk.TclError) as exc:
            self.error_var.set(str(exc))


def confirm_manifest_diff(diff) -> bool:
    import tkinter as tk
    from tkinter import ttk
    root=tk.Tk(); root.title("确认写入 schema v2 清单")
    root.geometry("900x700")
    answer={"value":False}
    previews=ttk.Frame(root,padding=8); previews.grid(row=0,column=0,columnspan=2,sticky="ew")
    photos=[]
    def add_preview(label,data,column):
        ttk.Label(previews,text=label).grid(row=0,column=column,sticky="w")
        if data:
            array=np.frombuffer(data,dtype=np.uint8); image=cv2.imdecode(array,cv2.IMREAD_COLOR)
            if image is not None:
                scale=min(1.0,360/max(1,image.shape[1]),180/max(1,image.shape[0]))
                if scale<1: image=cv2.resize(image,None,fx=scale,fy=scale,interpolation=cv2.INTER_AREA)
                ok,encoded=cv2.imencode(".ppm",image)
                if ok:
                    photo=tk.PhotoImage(data=encoded.tobytes()); photos.append(photo)
                    ttk.Label(previews,image=photo).grid(row=1,column=column,padx=(0,12),sticky="w")
                    return
        ttk.Label(previews,text="<无旧图片>").grid(row=1,column=column,sticky="w")
    add_preview("旧 PNG",diff.image_path.read_bytes() if diff.image_path.exists() else None,0)
    add_preview("新 PNG",diff.image_bytes,1)
    text=tk.Text(root,wrap="none")
    y=ttk.Scrollbar(root,orient="vertical",command=text.yview)
    x=ttk.Scrollbar(root,orient="horizontal",command=text.xview)
    text.configure(yscrollcommand=y.set,xscrollcommand=x.set)
    text.grid(row=1,column=0,sticky="nsew"); y.grid(row=1,column=1,sticky="ns"); x.grid(row=2,column=0,sticky="ew")
    text.insert("1.0",diff.summary()); text.configure(state="disabled")
    box=ttk.Frame(root,padding=8); box.grid(row=3,column=0,columnspan=2,sticky="e")
    def accept(): answer["value"]=True; root.destroy()
    ttk.Button(box,text="取消",command=root.destroy).pack(side="right")
    ttk.Button(box,text="确认写入",command=accept).pack(side="right",padx=8)
    root.grid_rowconfigure(1,weight=1); root.grid_columnconfigure(0,weight=1)
    root.mainloop()
    return answer["value"]
