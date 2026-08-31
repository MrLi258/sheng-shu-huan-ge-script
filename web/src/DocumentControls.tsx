import {ConfirmationPanel} from './ConfirmationPanel';
import {useEffect,useRef,useState} from 'react';
import type {Api} from './Modules';
export type DocumentKind='task'|'scene';
export const documentPath=(id:string,kind:DocumentKind='task')=>kind==='scene'?'/scenes/'+id+'/document':'/tasks/'+id;
export function CreateDocument({api,duplicate,onClose,onCreated}:{api:Api,duplicate?:string,onClose:()=>void,onCreated:(kind:DocumentKind,id:string)=>void}){
  const [kind,setKind]=useState<DocumentKind>('task'),[id,setId]=useState(''),[name,setName]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const dialog=useRef<HTMLDialogElement>(null);
  useEffect(()=>{dialog.current?.showModal()},[]);
  return <dialog ref={dialog} onCancel={onClose} className="document-dialog"><form onSubmit={async e=>{e.preventDefault();setBusy(true);try{await api(kind==='scene'?'/scenes/'+id+'/document':duplicate?'/tasks/'+duplicate+'/duplicate':'/tasks',{method:'POST',body:JSON.stringify({id,name})});onCreated(kind,id)}catch(e:any){setError(e.message)}finally{setBusy(false)}}}>
    <h2>{duplicate?'复制普通任务':'创建工作流文档'}</h2><label>文档类型<select disabled={!!duplicate} value={kind} onChange={e=>setKind(e.target.value as DocumentKind)}><option value="task">普通任务</option><option value="scene">Scene</option></select></label>
    <label>ID（创建后不可修改）<input autoFocus required value={id} pattern={kind==='scene'?'scene(\\.[a-z0-9][a-z0-9-]*)+':'[a-z0-9][a-z0-9-]*'} placeholder={kind==='scene'?'scene.home.daily':'daily-experience'} onChange={e=>setId(e.target.value)}/></label><label>中文名称<input required maxLength={120} value={name} onChange={e=>setName(e.target.value)}/></label>
    {kind==='scene'&&<p>可先创建草稿，再采集并绑定锚点、选择父场景及返回流程；完整性校验通过后才用于正式自动化。</p>}<p role="alert">{error}</p><div className="actions"><button className="primary" disabled={busy}>创建</button><button type="button" onClick={onClose}>取消</button></div>
  </form></dialog>
}
export function SceneSettings({api,id,workflows,onDirty,onSaved,saveRef,active=true}:{api:Api,id:string,workflows:string[],onDirty:(dirty:boolean)=>void,onSaved:()=>void,saveRef:React.MutableRefObject<(()=>Promise<void>)|undefined>,active?:boolean}){
  const [current,setCurrent]=useState<any>(),[raw,setRaw]=useState<any>(),[scenes,setScenes]=useState<any[]>([]),[assets,setAssets]=useState<any[]>([]),[error,setError]=useState(''),[notice,setNotice]=useState(''),[preview,setPreview]=useState<any>();
  const dirty=!!current&&JSON.stringify(current.raw)!==JSON.stringify(raw);
  async function refresh(){try{const [p,s,a]=await Promise.all([api<any>('/scenes/'+id+'/properties'),api<any[]>('/scenes'),api<any>('/assets/scene/'+id)]);setCurrent(p);setRaw(p.raw);setScenes(s);setAssets(a.items);setPreview(undefined)}catch(e:any){setError(e.message)}}
  useEffect(()=>()=>{onDirty(false);saveRef.current=undefined},[id]);
  useEffect(()=>{if(active&&!dirty)refresh()},[id,active]);
  useEffect(()=>{onDirty(dirty)},[dirty]);
  function edit(value:any){onDirty(JSON.stringify(current.raw)!==JSON.stringify(value));setRaw(value);setPreview(undefined)}
  async function prepare(){const p=await api<any>('/scenes/'+id+'/properties/preview',{method:'POST',body:JSON.stringify({source_revision:current.revision,raw})});setPreview(p);return p}
  async function save(p?:any){if(!dirty)return;const proposed=p||await prepare();const saved=await api<any>('/scenes/'+id+'/properties',{method:'PUT',body:JSON.stringify({source_revision:current.revision,raw:proposed.raw,preview_token:proposed.preview_token,confirmed:true})});setCurrent(saved);setRaw(saved.raw);setPreview(undefined);onDirty(false);onSaved()}
  saveRef.current=()=>save();
  if(!raw)return <p role="status">{error||'加载 Scene 设置…'}</p>;
  function descendant(other:string){const visited=new Set<string>();let value=other;while(value&&!visited.has(value)){if(value===id)return true;visited.add(value);value=scenes.find(s=>s.id===value)?.parent}return false}
  const missing=[!raw.anchors?.length&&'缺少识别锚点',id!=='scene.home'&&!raw.parent&&'缺少父 Scene',id!=='scene.home'&&!raw.return_workflow&&'缺少返回工作流'].filter(Boolean);
  return <details className="scene-settings" id="scene-settings"><summary><strong>Scene 设置</strong><span>{raw.name} · 已绑定 {raw.anchors?.length||0} 张锚点</span><small>{dirty?'未保存':'已保存'}{missing.length?' · 草稿：'+missing.join('；'):' · 基础配置已填写'}{error?' · 操作失败，请展开查看':''}</small></summary><div className="scene-settings-body" hidden={!!preview}><div className="scene-fields"><label>Scene ID<input readOnly value={id}/></label><label>中文名称<input value={raw.name} onChange={e=>edit({...raw,name:e.target.value})}/></label><label>父 Scene<select aria-label="父 Scene" disabled={id==='scene.home'} value={raw.parent||''} onChange={e=>edit({...raw,parent:e.target.value||null})}><option value="">未配置（草稿）</option>{scenes.filter(s=>!descendant(s.id)).map(s=><option key={s.id} value={s.id}>{s.name} · {s.id}</option>)}</select></label><label>返回工作流<select aria-label="返回工作流" disabled={id==='scene.home'} value={raw.return_workflow||''} onChange={e=>edit({...raw,return_workflow:e.target.value||null})}><option value="">清空绑定（草稿）</option>{workflows.map(w=><option key={w}>{w}</option>)}</select></label></div>
    <h3>识别锚点 · 已绑定 {raw.anchors?.length||0} 张（同时匹配）</h3><p>采集素材不会自动绑定；添加锚点前请确认它代表当前场景。移除最后一个锚点后成为草稿。</p><div className="anchor-list">{assets.filter(a=>a.file.endsWith('.png')).map(a=>{const bound=raw.anchors?.find((b:any)=>b.file===a.file);const spec=bound||a.templates[0]||a.metadata;return <label className="anchor-card" key={a.file}><input type="checkbox" checked={!!bound} onChange={e=>edit({...raw,anchors:e.target.checked?[...(raw.anchors||[]),{file:a.file,threshold:spec.threshold??.86,...(spec.region?{region:spec.region}:{})}]:(raw.anchors||[]).filter((b:any)=>b.file!==a.file)})}/><img alt={a.name} src={'/api/v1/scenes/'+id+'/asset?file='+encodeURIComponent(a.file)+'&token='+encodeURIComponent(sessionStorage.getItem('workbench-token')||'')}/><span>{a.name}<small>{a.file} · 阈值 {spec.threshold??.86} · {spec.region?JSON.stringify(spec.region):'全屏'}</small></span></label>})}</div>
    <p role="status">{missing.length?'草稿：'+missing.join('；'):'基础配置已填写；仍需校验返回路线与流程内容。'}{id==='scene.home'?' 主页不配置父节点或返回流程。':''}</p><p role="status">{notice}</p></div><p role="alert">{error}</p><div className="actions scene-settings-actions" hidden={!!preview}><button disabled={!dirty} onClick={()=>prepare().catch(e=>setError(e.message))}>预览 Scene 设置</button><button onClick={()=>api<any>('/scenes/validate-routes',{method:'POST'}).then(x=>{setError('');setNotice(x.message)}).catch(e=>{setNotice('');setError(e.message)})}>校验返回路径</button></div>
    {preview&&<ConfirmationPanel label="Scene 设置保存预览" actions={<><button onClick={()=>save(preview).catch(e=>setError(e.message))}>确认保存 Scene 设置</button><button onClick={()=>setPreview(undefined)}>取消</button></>}> <pre>{JSON.stringify({before:current.raw,after:preview.raw},null,2)}</pre></ConfirmationPanel>}
  </details>
}
