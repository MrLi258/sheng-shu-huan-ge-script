"""Swipe presets and bounded, device-exclusive gesture experiments.

Frame times are decoder receipt times (not Android presentation timestamps).
Replay uses those same times; it never invents a fixed playback frame rate.
"""
import base64
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid

import cv2
import yaml

from ..yaml_validation import strict_load
from ..device import validate_swipe_release
from .documents import ConflictError


def parameters(raw):
    if not isinstance(raw, dict):
        raise ValueError('滑动参数必须为对象')
    validate_swipe_release(raw)
    result = {}
    for key in ('start', 'end'):
        point = raw.get(key)
        if not isinstance(point, dict) or set(point) != {'x', 'y'}:
            raise ValueError('起终点必须含 x、y')
        if any(type(point[k]) is not int or not 0 <= point[k] < limit for k, limit in (('x', 720), ('y', 1280))):
            raise ValueError('坐标必须为整数，X 为 0～719，Y 为 0～1279')
        result[key] = dict(point)
    duration = raw.get('duration_ms', 500)
    if type(duration) is not int or not 1 <= duration <= 10000:
        raise ValueError('采集时长必须为 1～10000 毫秒')
    if result['start'] == result['end']:
        raise ValueError('起点和终点不能相同')
    tap = raw.get('tap_at_end', False)
    if type(tap) is not bool:
        raise ValueError('滑动后点击终点必须为布尔值')
    hold = raw.get('end_hold_ms', 0)
    if type(hold) is not int or not 0 <= hold <= 10000:
        raise ValueError('终点按住时长必须为 0～10000 毫秒整数，0 为普通点击')
    # Omit false to retain old preset hashes and test snapshots.
    return {**result, 'duration_ms': duration, **({'tap_at_end': True} if tap else {}), **({'end_hold_ms': hold} if hold else {}), **({'release_point':dict(raw['release_point']),'release_duration_ms':raw.get('release_duration_ms',500)} if 'release_point' in raw else {})}


def validate_preset(raw):
    if not isinstance(raw, dict) or raw.get('schema_version') != 1 or raw.get('kind') != 'swipe':
        raise ValueError('滑动素材格式无效')
    if not isinstance(raw.get('id'), str) or not re.fullmatch('[a-z0-9][a-z0-9-]*', raw['id']):
        raise ValueError('滑动素材 ID 无效')
    if raw.get('resolution') != {'width': 720, 'height': 1280}:
        raise ValueError('滑动素材仅支持 720×1280')
    if not re.fullmatch(r'swipes/[a-z0-9][a-z0-9-]*\.png', str(raw.get('background', ''))):
        raise ValueError('滑动背景路径无效')
    parameters(raw)
    return raw


def preset_version(raw):
    return hashlib.sha256(json.dumps(parameters(raw), sort_keys=True).encode()).hexdigest()


def jpeg_frames(stream):
    """Parse image2pipe incrementally, including JPEG markers across reads."""
    buffer = bytearray()
    read = getattr(stream, 'read1', stream.read)
    while chunk := read(4096):
        buffer.extend(chunk)
        if len(buffer) > 4 * 1024 * 1024:
            raise ValueError('录屏帧超过大小限制')
        while True:
            start = buffer.find(b'\xff\xd8')
            end = buffer.find(b'\xff\xd9', max(0, start + 2))
            if start < 0 or end < 0:
                break
            yield bytes(buffer[start:end + 2])
            del buffer[:end + 2]


class AdbRecording:
    """Only the private screenrecord PID and child decoder are stopped."""
    def __init__(self, device):
        # 穿透 SynchronizedDevice/FastTouchDevice 等装饰器，定位真正持有 adb_path 的 ADB 设备
        current = getattr(device, 'device', device)
        while not hasattr(current, 'adb_path') and hasattr(current, 'device'):
            current = current.device
        self.device = current
        if not hasattr(self.device, 'adb_path'):
            raise ValueError('此设备没有 Android 录屏通道')
        self.ffmpeg = shutil.which(os.environ.get('SHENGSHU_FFMPEG', 'ffmpeg'))
        if not self.ffmpeg:
            raise ValueError('未找到 FFmpeg；请加入 PATH 或设置 SHENGSHU_FFMPEG')
        self.capture = self.decoder = None
        self.pid = None
        self.closed = False
        self.lock = threading.RLock()
        self.errors = {}
        self.error_readers = []

    def _read_errors(self, process, name):
        tail = self.errors[name] = bytearray()
        def drain():
            try:
                while chunk := process.stderr.read1(4096):
                    tail.extend(chunk)
                    del tail[:-4096]
            finally:
                process.stderr.close()
        reader = threading.Thread(target=drain, daemon=True)
        self.error_readers.append(reader)
        reader.start()

    def diagnostic(self):
        # Drain stderr continuously: a full stderr pipe must never stall recording.
        for reader in self.error_readers:
            reader.join(timeout=.1)
        parts = []
        for name, process in (('ADB', self.capture), ('FFmpeg', self.decoder)):
            if process:
                code = process.poll()
                error = bytes(self.errors.get(name, b'')).decode('utf-8', errors='replace').strip()
                parts.append(f'{name} 返回码={code if code is not None else "仍在运行"}' + (f'：{error}' if error else '（没有错误输出）'))
        return '；'.join(parts)

    def frames(self):
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        with self.lock:
            if self.closed:
                return
            # exec-out already escapes each argument. Literal outer quotes would
            # turn this script into a single command name in the inner sh -c.
            self.capture = subprocess.Popen([self.device.adb_path, '-s', self.device.serial,
                'exec-out', 'sh', '-c', 'echo $$; exec screenrecord --output-format=h264 --time-limit 60 -'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
            self._read_errors(self.capture, 'ADB')
        line = self.capture.stdout.readline(256)
        if not re.fullmatch(rb'[1-9][0-9]*\r?\n', line):
            raise ValueError(f'录屏启动握手失败：未收到进程 ID，未执行滑动；首段输出={line!r}；{self.diagnostic()}')
        with self.lock:
            self.pid = int(line)
            if self.closed:
                self._kill_remote()
                return
            self.decoder = subprocess.Popen([self.ffmpeg, '-hide_banner', '-loglevel', 'error',
                '-probesize', '32', '-analyzeduration', '0', '-f', 'h264', '-i', 'pipe:0',
                '-an', '-fps_mode', 'passthrough', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-q:v', '5', '-flush_packets', '1', 'pipe:1'],
                stdin=self.capture.stdout, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)
            self._read_errors(self.decoder, 'FFmpeg')
            self.capture.stdout.close()
        yield from jpeg_frames(self.decoder.stdout)
        if not self.closed:
            raise ValueError('录屏或解码流提前结束：' + self.diagnostic())

    def _kill_remote(self):
        if self.pid and self.capture and self.capture.poll() is None:
            try:
                subprocess.run([self.device.adb_path, '-s', self.device.serial, 'shell', 'kill', '-INT', str(self.pid)],
                    timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            except (OSError, subprocess.SubprocessError):
                pass  # Remote recording also has an absolute 60-second deadline.

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self._kill_remote()
            for process in (self.decoder, self.capture):
                if process and process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=2)
        for reader in self.error_readers:
            reader.join(timeout=1)


class SwipeTests:
    def __init__(self, device, lease, assets, source_factory=None):
        self.device, self.lease, self.assets = device, lease, assets
        self.source_factory = source_factory or AdbRecording
        self.sessions = {}
        self.lock = threading.RLock()
        self.shutdown = threading.Event()
        self.watchdog = None

    def _watch(self):
        while not self.shutdown.wait(.25):
            with self.lock:
                for key, s in list(self.sessions.items()):
                    age = time.monotonic() - s['heartbeat']
                    if not s['done'].is_set() and age > 5:
                        s['error'] = '页面断连或不再观看，测试已停止；已发送的滑动需等待结束'
                        s['stop'].set()
                    if s['done'].is_set() and time.monotonic() - s['created'] > 600:
                        del self.sessions[key]

    def start(self, body):
        values = parameters(body)
        observe = body.get('observe_seconds', 3)
        if type(observe) not in (int, float) or not 1 <= observe <= 10:
            raise ValueError('动作后观察期必须为 1～10 秒')
        if body.get('confirmed') is not True:
            raise ValueError('必须确认真实设备操作')
        if not self.device or body.get('serial') != getattr(self.device, 'serial', self.device.__class__.__name__):
            raise ValueError('设备已变化，请重新获取截图并确认')
        self.assets.owner(body['kind'], body['document_id'])
        key = uuid.uuid4().hex
        with self.lock:
            if self.watchdog is None:
                self.watchdog = threading.Thread(target=self._watch, daemon=True)
                self.watchdog.start()
            if len(self.sessions) >= 8:
                oldest = next((k for k, s in self.sessions.items() if s['done'].is_set()), None)
                if oldest is None:
                    raise ConflictError('测试会话已达上限')
                del self.sessions[oldest]
            try:
                self.lease.acquire('swipe-test-' + key)
            except RuntimeError as exc:
                raise ConflictError(str(exc)) from exc
            s = dict(id=key, parameters=values, kind=body['kind'], document_id=body['document_id'],
                serial=body['serial'], observe_seconds=observe, status='preparing', error='', frames=[], bytes=0,
                created=time.monotonic(), tested_at=time.time(), heartbeat=time.monotonic(),
                stop=threading.Event(), done=threading.Event(), source=None, action_start=None, action_end=None,
                actions=[dict(kind='swipe',status='pending',started_at=None,ended_at=None,error=''),
                         dict(kind='endpoint',status='pending' if values.get('tap_at_end') or values.get('release_point') else 'disabled',started_at=None,ended_at=None,error='')])
            self.sessions[key] = s
            s['thread'] = threading.Thread(target=self._run, args=(s,), daemon=True)
            s['thread'].start()
        return self.state(key)

    def _run(self, s):
        finished = threading.Event()
        reader = None
        def perform(index, call):
            # Times measure host-side device calls, not Android touch delivery.
            step=s['actions'][index]
            with self.lock:
                step.update(status='running',started_at=time.monotonic()-s['created'])
            try:
                call()
                with self.lock:step['status']='returned'
            except Exception as exc:
                with self.lock:step.update(status='failed',error=str(exc))
                raise
            finally:
                with self.lock:step['ended_at']=time.monotonic()-s['created']
        def record():
            try:
                for frame in s['source'].frames():
                    if s['stop'].is_set():
                        break
                    image = cv2.imdecode(__import__('numpy').frombuffer(frame, dtype='uint8'), cv2.IMREAD_COLOR)
                    if image is None or image.shape[:2] != (1280, 720):
                        raise ValueError('录屏画面不是有效的 720×1280 图像')
                    with self.lock:
                        if s['bytes'] + len(frame) > 80 * 1024 * 1024 or len(s['frames']) >= 1800:
                            raise ValueError('录屏超过会话容量，记录不完整')
                        s['frames'].append((time.monotonic() - s['created'], frame))
                        s['bytes'] += len(frame)
            except Exception as exc:
                if not s['stop'].is_set():
                    s['error'] = '录屏失败：' + str(exc)
            finally:
                finished.set()
        def wait_for(seconds):
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                if s['stop'].wait(.05):
                    raise ValueError(s['error'] or '已停止测试')
                if finished.is_set():
                    raise ValueError(s['error'] or '录屏提前结束，记录不完整')
        try:
            if not self.device.is_online() or self.device.display_size() != (720, 1280):
                raise ValueError('设备离线或分辨率不是 720×1280')
            s['source'] = self.source_factory(self.device)
            reader = threading.Thread(target=record, daemon=True)
            reader.start()
            deadline = time.monotonic() + 8
            while not s['frames']:
                wait_for(.1)
                if time.monotonic() > deadline:
                    details = s['source'].diagnostic() if hasattr(s['source'], 'diagnostic') else ''
                    raise ValueError('8 秒内未收到有效录屏画面，未执行滑动；' + details)
            s['status'] = 'before'
            wait_for(1)
            # Static Android surfaces may not emit new frames until the action.
            # wait_for checks channel termination; first-frame receipt gates the action.
            s['status'] = 'swiping'
            s['action_start'] = time.monotonic() - s['created']
            p = s['parameters']
            perform(0,lambda:self.device.swipe(p['start']['x'], p['start']['y'], p['end']['x'], p['end']['y'], p['duration_ms']))
            if p.get('tap_at_end') or p.get('release_point'):
                if s['stop'].is_set() or finished.is_set():
                    raise ValueError(s['error'] or '测试已停止，未追加终点点击')
                hold = p.get('end_hold_ms', 0)
                s['status']='endpoint'
                if p.get('release_point'):
                    perform(1,lambda:self.device.swipe(p['end']['x'],p['end']['y'],p['release_point']['x'],p['release_point']['y'],p.get('release_duration_ms',500)))
                elif hold:
                    perform(1,lambda:self.device.swipe(p['end']['x'], p['end']['y'], p['end']['x'], p['end']['y'], hold))
                else:
                    perform(1,lambda:self.device.tap(p['end']['x'], p['end']['y']))
            s['action_end'] = time.monotonic() - s['created']
            s['status'] = 'observing'
            wait_for(s['observe_seconds'])
            times = [f[0] for f in s['frames']]
            gaps = [b-a for a, b in zip(times, times[1:])]
            if not any(s['action_start'] <= t <= s['action_end'] for t in times):
                raise ValueError('滑动期间没有采集到中间画面，不能确认完整测试')
            if max(gaps, default=0) > 1 or time.monotonic()-s['created']-times[-1] > 1:
                raise ValueError('录屏存在超过一秒的画面缺口（设备静止画面也可能不出帧），无法确认记录完整；可保存为未测试素材')
            s['status'] = 'completed'
        except Exception as exc:
            s['error'] = str(exc)
            s['status'] = 'cancelled' if s['stop'].is_set() else 'failed'
        finally:
            s['stop'].set()
            with self.lock:
                for step in s['actions']:
                    if step['status']=='pending':step.update(status='skipped',error=s['error'] or '测试未到达此动作')
            try:
                if s['source']:
                    s['source'].close()
            except Exception as exc:
                s['status']='failed';s['error']='录屏清理失败：'+str(exc)
            finally:
                if reader:
                    reader.join(timeout=2)
                    if reader.is_alive():
                        s['status']='failed';s['error']='录屏读取线程未及时结束，测试不能确认为完整'
                if s['status']=='completed' and s['error']:
                    s['status']='failed'
                self.lease.release('swipe-test-' + s['id'])
                s['done'].set()

    def state(self, key, heartbeat=False):
        with self.lock:
            s = self.sessions[key]
            if heartbeat:
                s['heartbeat'] = time.monotonic()
            result = {k: s[k] for k in ('id', 'kind', 'document_id', 'serial', 'parameters', 'status', 'error', 'tested_at', 'action_start', 'action_end')}
            result['times'] = [f[0] for f in s['frames']]
            result['actions'] = copy.deepcopy(s['actions'])
            result['finished'] = s['done'].is_set()
            return result

    def frame(self, key, index):
        with self.lock:
            return self.sessions[key]['frames'][index][1]

    def stop(self, key):
        self.sessions[key]['stop'].set()
        return self.state(key)

    def evidence(self, key, kind, id, values):
        s = self.state(key)
        if not s['finished'] or s['status'] != 'completed' or (s['kind'], s['document_id'], s['parameters']) != (kind, id, values):
            raise ValueError('测试未完整完成或参数已改变，请重新测试')
        return {k: s[k] for k in ('serial', 'parameters', 'tested_at', 'status')}

    def close(self):
        self.shutdown.set()
        for s in list(self.sessions.values()):
            s['stop'].set()
        for s in list(self.sessions.values()):
            s['thread'].join(timeout=20)


def capture_preset(assets, kind, id, body, tests):
    _, root = assets.owner(kind, id)
    values = parameters(body)
    name = body.get('id', '')
    if not isinstance(name, str) or not re.fullmatch('[a-z0-9][a-z0-9-]*', name):
        raise ValueError('素材 ID 使用小写字母、数字和短横线')
    file = 'swipes/' + name + '.yaml'
    path = assets.path(kind, id, file)
    if any(p!=path and (strict_load(p.read_text(encoding='utf-8')) or {}).get('id')==name for p in (root/'swipes').glob('*.yaml')):
        raise ValueError('滑动素材 ID 已存在，请选择新 ID')
    if assets.busy(kind, id):
        raise ConflictError('活动会话持有此文档，请先安全停止')
    if path.exists():
        assets.assert_mutable(kind, id, file)
    background = assets.path(kind, id, 'swipes/' + name + '.png')
    if background.exists():
        refs=assets.references(kind,id,background.relative_to(root).as_posix())
        if any(r.get('preset')!=file for r in refs):
            raise ValueError('背景图已被其他素材或节点引用，请另存')
    image_data = body.get('image', '')
    if not isinstance(image_data, str) or len(image_data) > 16 * 1024 * 1024:
        raise ValueError('背景图无效或过大')
    try:
        image = cv2.imdecode(__import__('numpy').frombuffer(base64.b64decode(image_data.split(',')[-1], validate=True), dtype='uint8'), cv2.IMREAD_COLOR)
    except Exception as exc:
        raise ValueError('背景图无法解码') from exc
    if image is None or image.shape[:2] != (1280, 720):
        raise ValueError('背景截图必须为 720×1280')
    raw = dict(schema_version=1, kind='swipe', id=name, resolution={'width':720, 'height':1280},
        background=background.relative_to(root).as_posix(), **values)
    if body.get('test_id'):
        if body.get('satisfied') is not True:
            raise ValueError('请先确认测试满意，或以未测试素材保存')
        raw['test'] = tests.evidence(body['test_id'], kind, id, values)
    validate_preset(raw)
    meta = assets.metadata(root)
    display = body.get('name') or name
    description = body.get('description', '')
    if not isinstance(display, str) or len(display) > 120 or not isinstance(description, str) or len(description) > 2000:
        raise ValueError('名称或说明过长')
    meta[file] = {'kind':'swipe', 'name':display, 'description':description}
    updates = {path:yaml.safe_dump(raw, allow_unicode=True, sort_keys=False).encode(),
        background:cv2.imencode('.png', image)[1].tobytes(),
        root/'assets.metadata.json':json.dumps(meta, ensure_ascii=False, indent=2).encode()}
    return {'revision':assets.fingerprint(), 'changes':[p.relative_to(root).as_posix() for p in updates],
        'raw':raw, 'references':assets.references(kind,id,file) if path.exists() else []}, updates


def asset_operation(assets,kind,id,request):
    _,root=assets.owner(kind,id)
    file=request['file'];path=assets.path(kind,id,file)
    raw=validate_preset(strict_load(path.read_text(encoding='utf-8')))
    meta=assets.metadata(root);refs=assets.references(kind,id,file)
    operation=request['operation'];updates={};deletes=[]
    if operation=='metadata':
        name=request.get('name','');description=request.get('description','')
        if not isinstance(name,str) or not name.strip() or len(name)>120 or not isinstance(description,str) or len(description)>2000:
            raise ValueError('名称或说明无效')
        meta[file]={**meta.get(file,{}),'name':name,'description':description}
    elif operation in ('save-as','rename'):
        new=request.get('new_id','')
        if not isinstance(new,str) or not re.fullmatch('[a-z0-9][a-z0-9-]*',new):raise ValueError('新 ID 无效')
        if assets.busy(kind,id):raise ConflictError('活动会话持有此文档，不能改名或另存')
        if any((strict_load(p.read_text(encoding='utf-8')) or {}).get('id')==new for p in (root/'swipes').glob('*.yaml')):
            raise ValueError('滑动 ID 已存在')
        raw['id']=new
        target=path if operation=='rename' else assets.path(kind,id,'swipes/'+new+'.yaml')
        if operation=='save-as':
            bg=assets.path(kind,id,'swipes/'+new+'.png')
            if target.exists() or bg.exists():raise ValueError('另存目标文件已存在')
            updates[bg]=assets.path(kind,id,raw['background']).read_bytes()
            raw['background']=bg.relative_to(root).as_posix()
        updates[target]=yaml.safe_dump(raw,allow_unicode=True,sort_keys=False).encode()
        meta[target.relative_to(root).as_posix()]={**meta.get(file,{}),'kind':'swipe','name':request.get('name') or new}
    elif operation in ('delete','parameters'):
        assets.assert_mutable(kind,id,file)
        if assets.busy(kind,id):raise ConflictError('活动会话持有此文档，不能修改滑动素材')
        if operation=='parameters':
            spec=request.get('parameters',{})
            if not isinstance(spec,dict) or not {'start','end','duration_ms'}<=set(spec) or set(spec)-{'start','end','duration_ms','tap_at_end','end_hold_ms','release_point','release_duration_ms'}:raise ValueError('仅允许起终点、主滑动时长、终点点击/按住及安全释放点/拖动时长参数')
            raw.pop('tap_at_end',None)
            raw.pop('end_hold_ms',None)
            raw.pop('release_point',None)
            raw.pop('release_duration_ms',None)
            raw.update(parameters(spec));raw.pop('test',None)
            updates[path]=yaml.safe_dump(raw,allow_unicode=True,sort_keys=False).encode()
        else:
            bg=assets.path(kind,id,raw['background'])
            background_refs=assets.references(kind,id,raw['background'])
            if any(r.get('preset')!=file for r in background_refs):raise ValueError('背景图存在其他引用，不能联动删除')
            deletes=[path,bg];meta.pop(file,None);meta.pop(raw['background'],None)
    else:raise ValueError('滑动素材不支持该操作')
    updates[root/'assets.metadata.json']=json.dumps(meta,ensure_ascii=False,indent=2).encode()
    return {'revision':assets.fingerprint(),'references':refs,'changes':[p.relative_to(root).as_posix() for p in [*updates,*deletes]],
        'raw':raw,'diff':yaml.safe_dump(raw,allow_unicode=True)},updates,deletes
