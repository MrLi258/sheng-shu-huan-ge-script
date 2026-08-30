"""仅供浏览器验收：临时任务和 FakeDevice，绝不连接真实 ADB。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import cv2
import numpy as np
import uvicorn
import yaml
from shengshu_bot.config import AppConfig
from shengshu_bot.device import FakeDevice,SynchronizedDevice
from shengshu_bot.ocr import FixedOcrService,OcrResult
from shengshu_bot.runtime import RunMode,TaskContext
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workbench.documents import TaskDocumentService
from shengshu_bot.workbench.server import create_app

if __name__=="__main__":
    with TemporaryDirectory(prefix="shengshu-e2e-") as folder:
        root=Path(folder);service=TaskDocumentService(root/"tasks")
        doc=service.create("demo","仿真演示")
        image=np.zeros((1280,720,3),np.uint8)
        rng=np.random.default_rng(42);image[100:140,100:180]=rng.integers(0,255,(40,80,3),np.uint8)
        cv2.imwrite(str(root/"tasks/demo/entry.png"),image[100:140,100:180])
        raw=doc.raw;raw["templates"]={"entry":{"file":"entry.png","region":{"x":90,"y":90,"width":110,"height":70},"threshold":.9}}
        raw["workflows"]["main"]["steps"]=[{"id":"first","type":"noop"},{"id":"tap","type":"click","target":{"template":"entry"}},{"id":"verify","type":"assert","condition":'matches("entry")'},{"id":"finish","type":"return","value":{"status":"completed"}}]
        service.commit("demo",doc.revision,yaml.safe_dump(raw,allow_unicode=True,sort_keys=False),{})
        large=service.create("large","400行性能测试");large_raw=large.raw
        large_raw["workflows"]["main"]["steps"]=[{"id":f"node-{i}","type":"noop"} for i in range(200)]
        service.commit("large",large.revision,yaml.safe_dump(large_raw,sort_keys=False),{})
        automation=root/"automation.yaml";automation.write_text(yaml.safe_dump({"schema_version":1,"profiles":{"default":{"default_retry_seconds":1,"routine":[{"task":"demo","priority":1}]}}}),encoding="utf-8")
        fake=FakeDevice([image]);device=SynchronizedDevice(fake);device.serial="fake-device"
        config=AppConfig("fake-device","adb-unavailable",720,1280,"fake.game",None,RunMode.CONFIRM,.01,.86,root/"tasks",root/"logs",root/"failures",[],automation_path=automation,scenes_path=root/"scenes",interrupts_path=root/"interrupts")
        def context(mode=RunMode.CONFIRM):
            return TaskContext(device,VisionEngine(),mode,720,1280,.01,[],root/"failures",ocr_service=FixedOcrService(OcrResult("剩余次数：2/2",.99)))
        app=create_app(config,token="e2e-secret",context_factory=context)
        @app.get("/api/v1/testing/actions")
        def actions():return fake.actions
        uvicorn.run(app,host="127.0.0.1",port=8765,log_level="warning")
