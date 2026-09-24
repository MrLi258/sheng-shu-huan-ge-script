import {useEffect, useState} from 'react';
import {api} from './App';

type ImageItem = {file: string; url?: string};

/**
 * 任务作用域局域预期弹窗注册（task.yaml expected_popups）。
 * 与本任务强绑定的弹窗在此注册：正常路径仍由任务节点消除、不抢占；
 * 全局弹窗链处理后的终检扫描会自动排空残留的局域弹窗。
 * 写操作复用 App 的 edit(fn)，随现有 YAML 预览/保存链路落盘，无独立后端接口。
 */
export function ExpectedPopupsEditor({taskId, raw, workflowNames, edit}: {
  taskId: string; raw: any; workflowNames: string[]; edit: (fn: (raw: any) => void) => void;
}) {
  const [images, setImages] = useState<ImageItem[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    api<any>('/tasks/' + taskId + '/assets')
      .then(d => { if (alive) setImages((d.images || []).filter((x: ImageItem) => !x.file.startsWith('.history/'))); })
      .catch(() => {});
    return () => { alive = false; };
  }, [taskId]);

  const expected = raw.expected_popups || {};
  const ids = Object.keys(expected);

  function remove(id: string) {
    edit((r: any) => { if (r.expected_popups) delete r.expected_popups[id]; });
  }
  function save(id: string | null, spec: any) {
    edit((r: any) => {
      r.expected_popups = r.expected_popups || {};
      const key = id || spec.id;
      const {id: _omit, ...body} = spec;
      r.expected_popups[key] = id ? {...r.expected_popups[key], ...body} : body;
    });
    setEditing(null);
  }

  return (
    <details className="sidebar-section">
      <summary>局域预期弹窗（{ids.length}） <small>仅本任务执行时临时检测，不加入全局</small></summary>
      <p className="muted">与本任务强绑定的弹窗（如「恭喜领取」）注册在此：正常路径仍由任务节点消除、不抢占；当全局弹窗（如背包已满）先被处理后，终检会自动排空残留的局域弹窗。</p>
      {ids.map(id => {
        const spec = expected[id];
        return (
          <div className="declaration-card" key={id}>
            <b>{spec.name || id}</b>
            <p>{id}</p>
            <small>锚点：{(spec.anchors || []).map((a: any) => a.file).join('、')} · 消除工作流：{spec.dismiss_workflow}</small>
            <div>
              <button onClick={() => setEditing(id)}>编辑</button>
              <button className="danger" onClick={() => remove(id)}>删除</button>
            </div>
          </div>
        );
      })}
      {editing === null && <button onClick={() => setEditing('__new__')}>注册局域弹窗</button>}
      {editing !== null && (
        <ExpectedForm
          key={editing}
          id={editing === '__new__' ? null : editing}
          spec={editing === '__new__' ? null : expected[editing]}
          images={images}
          workflowNames={workflowNames}
          onCancel={() => setEditing(null)}
          onSave={save}
        />
      )}
    </details>
  );
}

function ExpectedForm({id, spec, images, workflowNames, onCancel, onSave}: {
  id: string | null; spec: any; images: ImageItem[]; workflowNames: string[];
  onCancel: () => void; onSave: (id: string | null, spec: any) => void;
}) {
  const [popupId, setPopupId] = useState(id || '');
  const [name, setName] = useState(spec?.name || '');
  const [file, setFile] = useState(spec?.anchors?.[0]?.file || images[0]?.file || '');
  const [threshold, setThreshold] = useState(spec?.anchors?.[0]?.threshold ?? 0.9);
  const [dismiss, setDismiss] = useState(
    spec?.dismiss_workflow || workflowNames.find(w => w !== 'main') || workflowNames[0] || '');
  const [stable, setStable] = useState(spec?.stable_hits ?? 1);
  const [priority, setPriority] = useState(spec?.priority ?? 100);
  const [cooldown, setCooldown] = useState(spec?.cooldown_seconds ?? 1);
  const [timeoutV, setTimeoutV] = useState(spec?.timeout_seconds ?? 30);

  const idError = popupId && !/^[a-z0-9][a-z0-9-]*$/.test(popupId) ? 'ID 必须为 kebab-case（小写字母、数字、连字符）' : '';
  const fileError = !file ? '请先在素材管理中截图，再选择锚点素材' : '';
  const wfError = dismiss && !workflowNames.includes(dismiss) ? '消除工作流必须引用本任务已声明的工作流' : '';

  function submit() {
    if (idError || fileError || wfError || !popupId) return;
    onSave(id, {
      id: popupId,
      ...(name ? {name} : {}),
      anchors: [{file, threshold: Number(threshold)}],
      anchor_mode: spec?.anchor_mode || 'all',
      dismiss_workflow: dismiss,
      stable_hits: Number(stable),
      priority: Number(priority),
      cooldown_seconds: Number(cooldown),
      timeout_seconds: Number(timeoutV),
    });
  }

  return (
    <fieldset className="expected-form">
      <legend>{id ? '编辑局域弹窗' : '注册局域弹窗'}</legend>
      <label>弹窗 ID（kebab-case，任务内唯一）
        <input value={popupId} disabled={!!id} aria-invalid={!!idError} onChange={e => setPopupId(e.target.value)} />
      </label>
      {idError && <p className="error" role="alert">{idError}</p>}
      <label>中文名称<input value={name} onChange={e => setName(e.target.value)} /></label>
      <label>识别锚点素材
        <select value={file} aria-invalid={!!fileError} onChange={e => setFile(e.target.value)}>
          <option value="">请选择素材</option>
          {images.map(x => <option key={x.file} value={x.file}>{x.file}</option>)}
        </select>
      </label>
      {fileError && <p className="error" role="alert">{fileError}</p>}
      <label>匹配阈值 {Number(threshold).toFixed(2)}
        <input type="range" min="0.5" max="1" step="0.01" value={threshold} onChange={e => setThreshold(e.target.value)} />
      </label>
      <label>消除工作流（任务内命名工作流，建议不要指向 main）
        <select value={dismiss} aria-invalid={!!wfError} onChange={e => setDismiss(e.target.value)}>
          {workflowNames.map(w => <option key={w} value={w}>{w}{w === 'main' ? '（建议另建专用工作流）' : ''}</option>)}
        </select>
      </label>
      {wfError && <p className="error" role="alert">{wfError}</p>}
      <details><summary>高级参数</summary>
        <label>稳定次数<input type="number" min={1} max={100} value={stable} onChange={e => setStable(e.target.value)} /></label>
        <label>优先级（低于全局弹窗 1000）<input type="number" value={priority} onChange={e => setPriority(e.target.value)} /></label>
        <label>冷却秒<input type="number" min={0} step="0.1" value={cooldown} onChange={e => setCooldown(e.target.value)} /></label>
        <label>超时秒<input type="number" min={1} value={timeoutV} onChange={e => setTimeoutV(e.target.value)} /></label>
      </details>
      <div>
        <button className="primary" onClick={submit}>保存</button>
        <button onClick={onCancel}>取消</button>
      </div>
    </fieldset>
  );
}
