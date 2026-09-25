import base64
import io
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import threading
import time

import cv2
import numpy as np
import pytest
import yaml

from test_workbench_capture import client_image
from test_asset_management import change
from shengshu_bot.device import FakeDevice
from shengshu_bot.workbench.security import DeviceLease
from shengshu_bot.workbench.swipes import AdbRecording, SwipeTests, parameters, jpeg_frames
from shengshu_bot.workbench.documents import TaskDocumentService

VALUES={'start':{'x':350,'y':1000},'end':{'x':350,'y':300},'duration_ms':200}


class MovingRecording:
    def __init__(self,device):self.stopped=threading.Event()
    def frames(self):
        n=0
        while not self.stopped.wait(.04):
            image=np.zeros((1280,720,3),dtype=np.uint8)
            cv2.rectangle(image,(100,100+n%800),(200,200+n%800),(0,255,0),-1)
            n+=20
            yield cv2.imencode('.jpg',image)[1].tobytes()
    def close(self):self.stopped.set()


class TimedDevice(FakeDevice):
    serial='test-device'
    def swipe(self,*args):
        super().swipe(*args)
        time.sleep(args[-1]/1000)


def test_recording_during_swipe_and_lease_release(tmp_path):
    client,_=client_image(tmp_path)
    lease=DeviceLease();device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    tests=SwipeTests(device,lease,client.app.state.assets,MovingRecording)
    body={**VALUES,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True,'observe_seconds':1}
    try:
        result=tests.start(body)
        with pytest.raises(Exception,match='设备正在'):tests.start(body)
        while not result['finished']:
            time.sleep(.05);result=tests.state(result['id'],heartbeat=True)
        assert result['status']=='completed',result
        assert len(device.actions)==1
        assert any(result['action_start']<t<result['action_end'] for t in result['times'])
        assert result['times'][-1]-result['action_end']>=.9
        assert lease.owner is None
        assert tests.evidence(result['id'],'task','demo',VALUES)['status']=='completed'
        with pytest.raises(ValueError):tests.evidence(result['id'],'task','demo',{**VALUES,'duration_ms':500})
        assert jpeg_frames
    finally:tests.close()


def test_unavailable_recording_never_sends_action(tmp_path):
    client,_=client_image(tmp_path);lease=DeviceLease()
    device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    def missing(_):raise ValueError('FFmpeg missing')
    tests=SwipeTests(device,lease,client.app.state.assets,missing)
    try:
        s=tests.start({**VALUES,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True})
        tests.sessions[s['id']]['thread'].join(2)
        assert tests.state(s['id'])['status']=='failed'
        assert not device.actions and lease.owner is None
    finally:tests.close()


def test_swipe_asset_copy_rename_references_and_rollback(tmp_path,monkeypatch):
    client,image=client_image(tmp_path)
    body={**VALUES,'id':'scroll-up','image':image,'name':'向上滑动'}
    url='/api/v1/swipe-assets/task/demo'
    p=client.post(url+'/preview',json=body);assert p.status_code==200,p.text
    r=client.post(url+'/commit',json={'confirmed':True,'preview_token':p.json()['preview_token']})
    assert r.status_code==200,r.text
    asset=next(a for a in r.json()['items'] if a['kind']=='swipe')
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo')
    doc.raw['workflows']['main']['steps']=[{'id':'scroll','type':'swipe',**VALUES}]
    layout={'nodes':{'scroll':{'swipe_source':{'file':asset['file'],'version':asset['swipe']['version']}}}}
    service.commit('demo',doc.revision,yaml.safe_dump(doc.raw),layout)
    original=(tmp_path/'tasks/demo/task.yaml').read_bytes()
    refs=client.get('/api/v1/assets/task/demo').json()['items']
    assert next(a for a in refs if a['kind']=='swipe')['references'][0]['node_id']=='scroll'
    for operation in ('parameters','delete'):
        assert change(client,{'file':asset['file'],'operation':operation,'parameters':VALUES}).status_code==422
    assert client.post(url+'/preview',json=body).status_code==422
    copied=change(client,{'file':asset['file'],'operation':'save-as','new_id':'copy'})
    assert copied.status_code==200,copied.text
    assert (tmp_path/'tasks/demo/swipes/copy.png').exists()
    assert change(client,{'file':asset['file'],'operation':'rename','new_id':'renamed'}).status_code==200
    assert (tmp_path/'tasks/demo/task.yaml').read_bytes()==original
    from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
    from shengshu_bot.vision import VisionEngine
    from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
    fake=FakeDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    context=TaskContext(fake,VisionEngine(),RunMode.EXECUTE,720,1280,.01,[],tmp_path/'failures')
    result=WorkflowExecutor().run(TaskDefinitionLoader().load(tmp_path/'tasks/demo'),context)
    assert fake.actions==[('swipe',350,1000,350,300,200)]
    assert result.status==TaskStatus.SUCCESS
    assert change(client,{'file':'swipes/copy.yaml','operation':'parameters','parameters':{**VALUES,'duration_ms':500}}).status_code==200
    assert change(client,{'file':'swipes/copy.yaml','operation':'delete'}).status_code==200
    assert not (tmp_path/'tasks/demo/swipes/copy.png').exists()
    stale=client.post(url+'/preview',json={**body,'id':'stale'}).json()
    (tmp_path/'tasks/demo/assets.metadata.json').write_text('{}')
    assert client.post(url+'/commit',json={'confirmed':True,'preview_token':stale['preview_token']}).status_code==409
    assert not (tmp_path/'tasks/demo/swipes/stale.yaml').exists()
    from shengshu_bot.workbench import swipes
    p=client.post(url+'/preview',json={**body,'id':'rollback'}).json()
    original_validator=swipes.validate_preset
    calls=0
    def fail_after_preview(value):
        nonlocal calls
        calls+=1
        if calls>1:raise ValueError('disk validation failure')
        return original_validator(value)
    monkeypatch.setattr(swipes,'validate_preset',fail_after_preview)
    assert client.post(url+'/commit',json={'confirmed':True,'preview_token':p['preview_token']}).status_code==422
    assert not (tmp_path/'tasks/demo/swipes/rollback.yaml').exists()
    assert not (tmp_path/'tasks/demo/swipes/rollback.png').exists()


def test_swipe_commit_is_idempotent_on_duplicate_submit(tmp_path):
    client,image=client_image(tmp_path)
    url='/api/v1/swipe-assets/task/demo'
    body={**VALUES,'id':'scroll-up','image':image,'name':'向上滑动'}
    preview=client.post(url+'/preview',json=body)
    assert preview.status_code==200,preview.text
    token=preview.json()['preview_token']
    first=client.post(url+'/commit',json={'confirmed':True,'preview_token':token})
    assert first.status_code==200,first.text
    # 双击/网络重发同一 token：幂等返回成功，不报“保存预览已过期”
    second=client.post(url+'/commit',json={'confirmed':True,'preview_token':token})
    assert second.status_code==200,second.text


@pytest.mark.parametrize('values',[{**VALUES,'duration_ms':0},{**VALUES,'start':{'x':720,'y':1}},{**VALUES,'end':VALUES['start']},{**VALUES,'duration_ms':True},*[{**VALUES,'end_hold_ms':v} for v in [-1,10001,True,1.5,'200']]])
def test_invalid_coordinates(values):
    with pytest.raises(ValueError):parameters(values)


@pytest.mark.parametrize('extra',[
    {'release_point':{'x':40,'y':500},'tap_at_end':True},
    {'release_point':VALUES['end']}, {'release_point':{'x':720,'y':10}},
    {'release_point':{'x':True,'y':10}}, {'release_point':None},
    {'release_point':{'x':40,'y':500},'release_duration_ms':0},
    {'release_point':{'x':40,'y':500},'release_duration_ms':10001},
])
def test_release_constraints_apply_to_presets_and_workflows(tmp_path,extra):
    from shengshu_bot.workflow import TaskDefinitionLoader
    with pytest.raises(ValueError):parameters({**VALUES,**extra})
    service=TaskDocumentService(tmp_path/'tasks');doc=service.create('release-demo','释放测试')
    doc.raw['workflows']['main']['steps']=[{'id':'scroll','type':'swipe',**VALUES,**extra}]
    with pytest.raises(ValueError):TaskDefinitionLoader().load_raw(doc.raw,tmp_path/'tasks/release-demo')


@pytest.mark.parametrize('enabled,hold,release',[(False,0,None),(True,0,None),(True,200,None),(False,200,None),(False,0,{'x':40,'y':500})])
def test_optional_endpoint_tap_matches_test_and_workflow(tmp_path,enabled,hold,release):
    from shengshu_bot.runtime import RunMode, TaskContext
    from shengshu_bot.vision import VisionEngine
    from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
    client,_=client_image(tmp_path);lease=DeviceLease()
    values={**VALUES,'tap_at_end':enabled,'end_hold_ms':hold,**({'release_point':release,'release_duration_ms':300} if release else {})}
    expected=[('swipe',350,1000,350,300,200)]+([('swipe',350,300,350,300,hold) if hold else ('tap',350,300)] if enabled else [])
    if release:expected.append(('swipe',350,300,40,500,300))
    device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    tests=SwipeTests(device,lease,client.app.state.assets,MovingRecording)
    try:
        s=tests.start({**values,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True,'observe_seconds':1})
        tests.sessions[s['id']]['thread'].join(4)
        assert tests.state(s['id'])['status']=='completed'
        assert device.actions==expected
        with pytest.raises(ValueError):tests.evidence(s['id'],'task','demo',parameters({**values,'tap_at_end':not enabled}))
    finally:tests.close()
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo')
    doc.raw['workflows']['main']['steps']=[{'id':'scroll','type':'swipe',**values}]
    service.commit('demo',doc.revision,yaml.safe_dump(doc.raw),{})
    task=TaskDefinitionLoader().load(tmp_path/'tasks/demo')
    device.actions.clear()
    context=TaskContext(device,VisionEngine(),RunMode.EXECUTE,720,1280,.01,[],tmp_path/'failures')
    WorkflowExecutor().run(task,context)
    assert device.actions==expected
    device.actions.clear();context.mode=RunMode.DRY_RUN
    WorkflowExecutor().run(task,context)
    assert not device.actions
    if release:
        from shengshu_bot.geometry import NormalizedRegion
        context.forbidden_regions=[NormalizedRegion(0,.3,.1,.45)]
        context.mode=RunMode.EXECUTE
        result=WorkflowExecutor().run(task,context)
        assert '释放拖动轨迹穿过禁区' in str(result)
        assert not device.actions
    with pytest.raises(ValueError):parameters({**VALUES,'tap_at_end':'false'})


@pytest.mark.parametrize('hold,fail_endpoint',[(0,False),(250,False),(250,True)])
def test_endpoint_reaches_adb_command_boundary(tmp_path,monkeypatch,hold,fail_endpoint):
    """Use production AdbDevice; intercept only OS execution, never touch Android."""
    from shengshu_bot.device import AdbDevice
    from shengshu_bot.runtime import RunMode, TaskContext
    from shengshu_bot.vision import VisionEngine
    from shengshu_bot.workflow import TaskDefinitionLoader, WorkflowExecutor
    client,_=client_image(tmp_path)
    device=AdbDevice('test-device',adb_path='test-adb')
    monkeypatch.setattr(device,'is_online',lambda:True)
    monkeypatch.setattr(device,'display_size',lambda:(720,1280))
    monkeypatch.setattr(device,'screenshot',lambda:np.zeros((1280,720,3),dtype=np.uint8))
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        assert kwargs['check'] is True
        if fail_endpoint and len(calls)==2:
            raise subprocess.CalledProcessError(1,args,stderr='simulated endpoint failure')
        if args[5]=='swipe':time.sleep(int(args[-1])/1000)
        return subprocess.CompletedProcess(args,0,'','')
    monkeypatch.setattr(subprocess,'run',run)
    prefix=['test-adb','-s','test-device','shell','input']
    expected=[prefix+['swipe','350','1000','350','300','200'],
              prefix+(['swipe','350','300','350','300',str(hold)] if hold else ['tap','350','300'])]
    values={**VALUES,'tap_at_end':True,'end_hold_ms':hold}
    tests=SwipeTests(device,DeviceLease(),client.app.state.assets,MovingRecording)
    try:
        s=tests.start({**values,'kind':'task','document_id':'demo','serial':'test-device','confirmed':True,'observe_seconds':1})
        tests.sessions[s['id']]['thread'].join(4)
        state=tests.state(s['id'])
        assert state['status']==('failed' if fail_endpoint else 'completed'),state['error']
        assert calls==expected
        if fail_endpoint:
            assert 'simulated endpoint failure' in state['error']
            assert state['actions'][1]['status']=='failed'
        else:assert [a['status'] for a in state['actions']]==['returned','returned']
    finally:tests.close()
    service=TaskDocumentService(tmp_path/'tasks');doc=service.load('demo')
    doc.raw['workflows']['main']['steps']=[{'id':'scroll','type':'swipe',**values}]
    service.commit('demo',doc.revision,yaml.safe_dump(doc.raw),{})
    task=TaskDefinitionLoader().load(tmp_path/'tasks/demo')
    calls.clear()
    context=TaskContext(device,VisionEngine(),RunMode.EXECUTE,720,1280,.01,[],tmp_path/'failures')
    result=WorkflowExecutor().run(task,context)
    assert calls==expected
    if fail_endpoint:assert 'ADB command failed' in str(result)


@pytest.mark.parametrize('enabled,hold,ignore_endpoint',[(False,0,False),(True,0,False),(True,250,False),(True,0,True)])
def test_non_draggable_origin_clickable_endpoint_changes_recorded_screen(tmp_path,monkeypatch,enabled,hold,ignore_endpoint):
    """An explicit simulated button oracle, not evidence of Android/game behavior."""
    from shengshu_bot.device import AdbDevice
    client,_=client_image(tmp_path)
    device=AdbDevice('test-device',adb_path='test-adb')
    pressed=False;calls=[]
    def screen():
        image=np.zeros((1280,720,3),dtype=np.uint8)
        if pressed:image[280:320,330:370]=(0,255,0)
        return image
    def run(args,**kwargs):
        nonlocal pressed
        calls.append(args)
        gesture=args[5:]
        if gesture[0]=='swipe':time.sleep(int(gesture[-1])/1000)
        endpoint=(gesture==['tap','350','300'] or gesture[:5]==['swipe','350','300','350','300'])
        if endpoint and not (ignore_endpoint and len(calls)>1):pressed=True
        return subprocess.CompletedProcess(args,0,'','')
    monkeypatch.setattr(subprocess,'run',run)
    monkeypatch.setattr(device,'is_online',lambda:True)
    monkeypatch.setattr(device,'display_size',lambda:(720,1280))
    monkeypatch.setattr(device,'screenshot',screen)
    # Positive control: a standalone click at the exact endpoint changes the button.
    device.tap(350,300)
    assert tuple(screen()[300,350])==(0,255,0)
    pressed=False;calls.clear()
    class ButtonRecording(MovingRecording):
        def frames(self):
            while not self.stopped.wait(.04):yield cv2.imencode('.jpg',screen())[1].tobytes()
    tests=SwipeTests(device,DeviceLease(),client.app.state.assets,ButtonRecording)
    try:
        s=tests.start({**VALUES,'tap_at_end':enabled,'end_hold_ms':hold,'kind':'task','document_id':'demo','serial':'test-device','confirmed':True,'observe_seconds':1})
        tests.sessions[s['id']]['thread'].join(4)
        result=tests.state(s['id'])
        assert result['status']=='completed',result['error']
        frames=tests.sessions[s['id']]['frames']
        before=cv2.imdecode(np.frombuffer(frames[0][1],dtype=np.uint8),cv2.IMREAD_COLOR)
        after=cv2.imdecode(np.frombuffer(frames[-1][1],dtype=np.uint8),cv2.IMREAD_COLOR)
        assert before[300,350,1]<10
        assert bool(after[300,350,1]>200)==(enabled and not ignore_endpoint)
        assert result['actions'][1]['status']==('returned' if enabled else 'disabled')
        if enabled:
            assert result['actions'][1]['started_at']>=result['actions'][0]['ended_at']
            assert result['actions'][1]['ended_at']-result['actions'][1]['started_at']>=hold/1000
        # A returned command with no button change deliberately stays unverified.
        assert len(calls)==(2 if enabled else 1)
    finally:tests.close()


@pytest.mark.parametrize('release',[False,True])
def test_stop_during_action_keeps_device_until_action_returns(tmp_path,release):
    client,_=client_image(tmp_path);lease=DeviceLease()
    entered=threading.Event();release=threading.Event()
    class BlockingDevice(TimedDevice):
        def swipe(self,*args):
            self.actions.append(('swipe',args));entered.set();release.wait(3)
    device=BlockingDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    tests=SwipeTests(device,lease,client.app.state.assets,MovingRecording)
    try:
        after={'release_point':{'x':40,'y':500}} if release else {'tap_at_end':True}
        s=tests.start({**VALUES,**after,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True})
        assert entered.wait(3)
        tests.stop(s['id'])
        assert lease.owner is not None and not tests.state(s['id'])['finished']
        release.set();tests.sessions[s['id']]['thread'].join(3)
        assert tests.state(s['id'])['status']=='cancelled' and lease.owner is None
        assert len(device.actions)==1
        assert tests.state(s['id'])['actions'][1]['status']=='skipped'
    finally:release.set();tests.close()


def test_disconnected_page_stops_without_sending_action(tmp_path):
    client,_=client_image(tmp_path);lease=DeviceLease()
    device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    tests=SwipeTests(device,lease,client.app.state.assets,MovingRecording)
    try:
        s=tests.start({**VALUES,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True})
        tests.sessions[s['id']]['heartbeat']=time.monotonic()-6
        tests.sessions[s['id']]['thread'].join(3)
        assert tests.state(s['id'])['status']=='cancelled'
        assert not device.actions and lease.owner is None
    finally:tests.close()


def test_sparse_static_recording_does_not_falsely_claim_complete(tmp_path):
    client,_=client_image(tmp_path);lease=DeviceLease()
    device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    class SparseRecording(MovingRecording):
        def frames(self):
            frame=cv2.imencode('.jpg',np.zeros((1280,720,3),dtype=np.uint8))[1].tobytes()
            yield frame
            # A live static surface emits again only after the device action begins.
            while not device.actions and not self.stopped.wait(.01):pass
            if not self.stopped.is_set():yield frame
            self.stopped.wait(4)
    tests=SwipeTests(device,lease,client.app.state.assets,SparseRecording)
    try:
        s=tests.start({**VALUES,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True,'observe_seconds':1})
        tests.sessions[s['id']]['thread'].join(4)
        result=tests.state(s['id'])
        assert len(device.actions)==1  # No false pre-action stale-frame rejection.
        assert result['finished'] and result['status']=='failed'
        assert '画面缺口' in result['error']
        with pytest.raises(ValueError):tests.evidence(s['id'],'task','demo',VALUES)
        assert lease.owner is None
    finally:tests.close()


def test_draft_scene_swipe_is_independent_of_runtime_resources(tmp_path):
    from shengshu_bot.workbench.scene_documents import SceneDocumentService
    client,image=client_image(tmp_path)
    scenes=SceneDocumentService(tmp_path/'scenes',tmp_path/'tasks')
    scenes.create('scene.home','草稿')
    before=(tmp_path/'scenes/home/scene.yaml').read_bytes()
    url='/api/v1/swipe-assets/scene/scene.home'
    p=client.post(url+'/preview',json={**VALUES,'id':'scroll','image':image})
    assert p.status_code==200,p.text
    r=client.post(url+'/commit',json={'confirmed':True,'preview_token':p.json()['preview_token']})
    assert r.status_code==200,r.text
    assert (tmp_path/'scenes/home/swipes/scroll.yaml').is_file()
    assert (tmp_path/'scenes/home/scene.yaml').read_bytes()==before
    assert not (tmp_path/'tasks/demo/swipes/scroll.yaml').exists()


def test_ffmpeg_h264_decoder_streams_before_producer_finishes():
    ffmpeg=shutil.which('ffmpeg')
    if not ffmpeg:pytest.skip('FFmpeg unavailable')
    source=subprocess.Popen([ffmpeg,'-v','error','-re','-f','lavfi','-i','testsrc2=size=720x1280:rate=15','-t','2',
        '-c:v','libx264','-preset','ultrafast','-tune','zerolatency','-f','h264','pipe:1'],stdout=subprocess.PIPE)
    decoder=subprocess.Popen([ffmpeg,'-v','error','-probesize','32','-analyzeduration','0','-f','h264','-i','pipe:0',
        '-fps_mode','passthrough','-f','image2pipe','-vcodec','mjpeg','-flush_packets','1','pipe:1'],stdin=source.stdout,stdout=subprocess.PIPE)
    source.stdout.close()
    try:
        frames=jpeg_frames(decoder.stdout)
        first=next(frames);assert source.poll() is None
        assert cv2.imdecode(np.frombuffer(first,dtype='uint8'),cv2.IMREAD_COLOR).shape==(1280,720,3)
        assert len(list(frames))>=20
        assert source.wait(timeout=5)==decoder.wait(timeout=5)==0
    finally:
        for process in (source,decoder):
            if process.poll() is None:process.kill();process.wait()


class RecordingProcess:
    def __init__(self, output=b'', error=b'', code=0):
        self.stdout=io.BytesIO(output);self.stderr=io.BytesIO(error);self.code=code
    def poll(self):return self.code


def test_adb_recording_unwraps_nested_device_decorators():
    # spec008 后设备链为 SynchronizedDevice(FastTouchDevice(AdbDevice))；
    # AdbRecording 必须穿透所有仅持有 .device 的装饰器，定位到底层 ADB 设备
    adb_device = type('AdbDevice', (), {'adb_path': 'test-adb', 'serial': 'test-device'})()

    class Decorator:
        def __init__(self, wrapped):
            self.device = wrapped

    recording = AdbRecording(Decorator(Decorator(adb_device)))
    assert recording.device is adb_device


def test_adb_recording_raises_without_adb_channel():
    class BareDevice:
        pass
    with pytest.raises(ValueError, match='没有 Android 录屏通道'):
        AdbRecording(BareDevice())


def test_adb_recording_script_survives_exec_out_escaping(monkeypatch):
    shell=shutil.which('sh')
    if not shell and shutil.which('git'):
        candidate=Path(shutil.which('git')).parent.parent/'usr/bin/sh.exe'
        if candidate.exists():shell=str(candidate)
    if not shell:pytest.skip('Local POSIX shell required for remote-shell quoting regression')
    real_popen=subprocess.Popen
    processes=[]
    jpeg=cv2.imencode('.jpg',np.zeros((1280,720,3),dtype=np.uint8))[1].tobytes()
    def launch(args,**kwargs):
        if args[0]=='test-adb':
            assert args[3:6]==['exec-out','sh','-c']
            # ADB exec-out escapes individual arguments before the remote shell.
            # Replace only screenrecord; this local test never contacts Android.
            script=args[6].replace('exec screenrecord --output-format=h264 --time-limit 60 -','printf VIDEO_PLACEHOLDER')
            remote=shlex.join([shell,'-c',script])
            process=real_popen([shell,'-c',remote],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        else:
            assert args[0]=='test-ffmpeg'
            process=RecordingProcess(jpeg)
        processes.append(process)
        return process
    monkeypatch.setattr(shutil,'which',lambda _: 'test-ffmpeg')
    monkeypatch.setattr(subprocess,'Popen',launch)
    device=type('Device',(),{'adb_path':'test-adb','serial':'test-device'})()
    recording=AdbRecording(device);frames=recording.frames()
    try:
        assert next(frames)==jpeg
        assert recording.pid>0 and len(processes)==2
        processes[0].wait(timeout=3)
    finally:
        recording.close();frames.close()


@pytest.mark.parametrize('handshake',[True,False])
def test_recording_preserves_startup_and_decoder_diagnostics(monkeypatch,tmp_path,handshake):
    client,_=client_image(tmp_path);device=TimedDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    device.adb_path='test-adb'
    launched=[]
    def launch(args,**kwargs):
        launched.append(args)
        if args[0]=='test-adb':
            return RecordingProcess(b'123\n' if handshake else b'',b'' if handshake else b'error: device offline',code=0 if handshake else 1)
        return RecordingProcess(error=b'x'*20000+b'\nDecoder unavailable',code=1)
    monkeypatch.setattr(shutil,'which',lambda _: 'test-ffmpeg')
    monkeypatch.setattr(subprocess,'Popen',launch)
    lease=DeviceLease();tests=SwipeTests(device,lease,client.app.state.assets)
    try:
        session=tests.start({**VALUES,'kind':'task','document_id':'demo','serial':device.serial,'confirmed':True})
        tests.sessions[session['id']]['thread'].join(3)
        state=tests.state(session['id'])
        assert state['finished'] and state['status']=='failed'
        assert ('Decoder unavailable' if handshake else 'device offline') in state['error']
        assert ('FFmpeg 返回码=1' if handshake else 'ADB 返回码=1') in state['error']
        assert '设备不支持' not in state['error']
        assert len(launched)==(2 if handshake else 1)
        assert not device.actions and lease.owner is None
        assert all(len(tail)<=4096 for tail in tests.sessions[session['id']]['source'].errors.values())
    finally:tests.close()
