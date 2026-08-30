# 实施计划：原子化工作流语言与场景路由

**日期**：2026-08-29 | **规格**：[spec.md](spec.md)

## Summary

以 schema v2 的强类型解释器替换旧状态机：安全 AST 表达式、递归原子节点、纯 OCR、独立 regex、任务级视觉函数、多目标匹配、层级场景路由以及只解释 main 返回值的调度器。

## Technical Context

**语言**：Python 3.12  
**依赖**：PyYAML、OpenCV、NumPy、RapidOCR/ONNX Runtime  
**测试**：pytest、FakeDevice、FakeClock、合成图像  
**平台**：Windows、标准 ADB、720×1280 Android 模拟器  
**约束**：单设备串行操作；离线识别；无 eval；不兼容 schema v1

## Constitution Check

- 视觉确认后行动：通过视觉验证债务和屏幕版本坐标保证。
- 安全边界：所有 click/swipe 仍经过统一禁区和运行模式。
- 设备解耦：视觉函数不获得 AndroidDevice，执行器只用统一接口。
- 分层测试：契约、单元、集成、CLI 和真实 confirm 验收齐备。
- 可诊断：节点失败保存截图、节点 ID、变量快照和原因。

设计后复核：全部通过，无宪章例外。

## Project Structure

~~~text
src/shengshu_bot/
├─ workflow/       # schema v2 模型、加载、表达式和解释器
├─ ocr/            # 纯 OCR 引擎
├─ extensions/
│  └─ tasks/       # 用户可新增的任务级视觉函数
├─ scenes/         # 场景加载、识别、排名
├─ orchestration/  # main 返回值调度、抢占与弹窗
├─ vision.py
└─ runtime.py
assets/scenes/
assets/tasks/
tests/{unit,contract,integration}/
~~~

**结构决定**：单 Python CLI 项目；工作流层不依赖调度层，视觉扩展不依赖设备层。

