"""仅供浏览器验收：临时任务和 FakeDevice，绝不连接真实 ADB。"""
import os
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
from test_swipes import MovingRecording,TimedDevice

if __name__=="__main__":
    with TemporaryDirectory(prefix="shengshu-e2e-") as folder:
        root=Path(folder);service=TaskDocumentService(root/"tasks")
        doc=service.create("demo","仿真演示")
        image=np.zeros((1280,720,3),np.uint8)
        rng=np.random.default_rng(42);image[100:140,100:180]=rng.integers(0,255,(40,80,3),np.uint8)
        cv2.imwrite(str(root/"tasks/demo/entry.png"),image[100:140,100:180])
        raw=doc.raw;raw["templates"]={"entry":{"file":"entry.png","region":{"x":90,"y":90,"width":110,"height":70},"threshold":.9}}
        raw["workflows"]["main"]["interface"]={
            "inputs":{"retry_count":{"type":"integer","default":3}},
            "outputs":{"matched":{"type":"boolean"}},
        }
        raw["workflows"]["main"]["steps"]=[{"id":"first","type":"noop"},{"id":"tap","type":"click","target":{"template":"entry"}},{"id":"verify","type":"assert","condition":'matches("entry")'},{"id":"finish","type":"return","value":{"outputs":{"matched":True}}}]
        service.commit("demo",doc.revision,yaml.safe_dump(raw,allow_unicode=True,sort_keys=False),{})
        accounts=root/"accounts.yaml"
        accounts.write_text(yaml.safe_dump({
            "schema_version":2,
            "field_definitions":{"test_value":{"label":"测试数值","type":"integer","secret":False,"unique":False}},
            "accounts":[{"id":"e2e-account","name":"E2E 测试账号","enabled":True,"order":0,"fields":{"test_value":7},"secret_fields":{}}],
        },allow_unicode=True,sort_keys=False),encoding="utf-8")
        lifecycle=root/"account-lifecycle.yaml"
        lifecycle.write_text(yaml.safe_dump({
            "schema_version":2,"entry":"identity","nodes":{
                "identity":{"kind":"identity-gate","label":"身份核验","task":"demo","workflow":"main","output":"matched","routes":{"true":"plan","false":"fail"}},
                "plan":{"kind":"plan","label":"账号方案","routes":{"success":"exit"}},
                "exit":{"kind":"safe-exit","label":"安全退出","task":"demo","workflow":"main","routes":{"success":"done"}},
                "done":{"kind":"done","label":"完成","routes":{}},
                "fail":{"kind":"fail","label":"失败","routes":{}},
            }
        },allow_unicode=True,sort_keys=False),encoding="utf-8")
        ocr_doc=service.create("ocr-demo","OCR 联动演示");ocr_raw=ocr_doc.raw
        ocr_raw["variables"]={"count_raw":{"type":"string","default":""},"count_confidence":{"type":"float","default":0},"count_accepted":{"type":"boolean","default":False},"count_matched":{"type":"boolean","default":False}}
        ocr_raw["workflows"]["main"]["steps"]=[{"id":"read-count","type":"ocr","output":"count_raw","confidence_output":"count_confidence","accepted_output":"count_accepted"},{"id":"extract-count","type":"regex","input":"count_raw","pattern":"(?P<remain>\\d+)/(?P<total>\\d+)","matched_output":"count_matched","groups":{}}]
        service.commit("ocr-demo",ocr_doc.revision,yaml.safe_dump(ocr_raw,allow_unicode=True,sort_keys=False),{})
        recipe_root=root/"tasks/ocr-demo/ocr";recipe_root.mkdir()
        recipe={"id":"count-recipe","variables":{},"workflows":{"main":{"steps":[{"id":"read","type":"ocr","output":"count_raw","confidence_output":"count_confidence","accepted_output":"count_accepted"},{"id":"extract","type":"regex","input":"count_raw","pattern":"(?P<remain>\\d+)/(?P<total>\\d+)","matched_output":"count_matched","groups":{"remain":{"output":"count_recipe_remain_text","default":"0"},"total":{"output":"count_recipe_total_text","default":"0"}}}]}}}
        (recipe_root/"count-recipe.yaml").write_text(yaml.safe_dump(recipe,allow_unicode=True,sort_keys=False),encoding="utf-8")
        large=service.create("large","400行性能测试");large_raw=large.raw
        large_raw["workflows"]["main"]["steps"]=[{"id":f"node-{i}","type":"noop"} for i in range(200)]
        service.commit("large",large.revision,yaml.safe_dump(large_raw,sort_keys=False),{})
        automation=root/"automation.yaml";automation.write_text(yaml.safe_dump({"schema_version":2,"profiles":{"default":{"default_retry_seconds":1,"routine":[{"task":"demo"}]}}}),encoding="utf-8")
        scene_root=root/'scenes'/'home';scene_root.mkdir(parents=True)
        cv2.imwrite(str(scene_root/'home.png'),image[100:140,100:180])
        (scene_root/'scene.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'scene.home','name':'仿真主页','anchors':[{'file':'home.png','threshold':.9}]}),encoding='utf-8')
        child=scene_root/'dungeon';child.mkdir()
        cv2.imwrite(str(child/'anchor.png'),rng.integers(0,255,(20,20,3),np.uint8))
        (child/'scene.yaml').write_text(yaml.safe_dump({'schema_version':2,'id':'scene.home.dungeon','name':'仿真副本','parent':'scene.home','return_workflow':'back','anchors':[{'file':'anchor.png','threshold':.99}]}),encoding='utf-8')
        from shengshu_bot.workbench.scene_documents import SceneDocumentService
        scene_service=SceneDocumentService(root/'scenes',root/'tasks')
        scene_doc=scene_service.create('scene.home.dungeon');scene_doc.raw['workflows']['back']['steps']=[{'id':'scene-back','type':'noop'}]
        scene_service.commit(scene_doc.task_id,scene_doc.revision,yaml.safe_dump(scene_doc.raw),{})
        shared=service.create('shared','公共副本函数');shared_raw=shared.raw
        shared_raw['workflows']['calculate']={'interface':{'inputs':{'level':{'type':'integer'}},'outputs':{'answer':{'type':'integer'}}},'steps':[{'id':'answer','type':'return','value':{'outputs':{'answer':'level + 1'}}}]}
        service.commit('shared',shared.revision,yaml.safe_dump(shared_raw,allow_unicode=True,sort_keys=False),{})
        caller=service.create('caller','用户参数演示');caller_raw=caller.raw
        caller_raw['variables']={'level':{'type':'integer','default':0},'answer':{'type':'integer','default':0}}
        caller_raw['user_parameters']={'purchase_exp_up_level':{'variable':'level','label':'经验药水等级','choices':[1,2,3],'default':1}}
        caller_raw['workflows']['main']['steps']=[{'id':'shared-call','type':'call-workflow','task':'shared','workflow':'calculate','inputs':{'level':'level'},'outputs':{'answer':'answer'}},{'id':'caller-finish','type':'noop'}]
        service.commit('caller',caller.revision,yaml.safe_dump(caller_raw,allow_unicode=True,sort_keys=False),{})
        fake=TimedDevice([image]);device=SynchronizedDevice(fake);device.serial="fake-device"
        config=AppConfig("fake-device","adb-unavailable",720,1280,"fake.game",None,RunMode.CONFIRM,.01,.86,root/"tasks",root/"logs",root/"failures",[],automation_path=automation,scenes_path=root/"scenes",interrupts_path=root/"interrupts",accounts_path=accounts,account_lifecycle_path=lifecycle)
        def context(mode=RunMode.CONFIRM):
            from shengshu_bot.cli import _context
            result=_context(config,device,mode)
            result.ocr_service=FixedOcrService(OcrResult("剩余次数：2/2",.99))
            return result
        invalid = root / "tasks" / "zz-invalid-yaml"
        invalid.mkdir()
        (invalid / "task.yaml").write_text("id: zz-invalid-yaml\nname: 无效任务\nname: 重复名称\n", encoding="utf-8")
        app=create_app(config,token="e2e-secret",context_factory=context,device=device,swipe_source_factory=MovingRecording)
        @app.get("/api/v1/testing/actions")
        def actions():return fake.actions
        uvicorn.run(app,host="127.0.0.1",port=int(os.environ.get("WORKBENCH_E2E_PORT","8765")),log_level="warning")
