import {useEffect,useMemo,useRef,useState} from 'react';
import {ConfirmationPanel} from './ConfirmationPanel';
import type {DocumentKind} from './DocumentControls';
import type {Api} from './Modules';
import type {TaskItem} from './types';

type TrashItem={trash_id:string;kind:DocumentKind;id:string;name:string;deleted_at:string;file_count:number;bytes:number};

export function DocumentManager({api,documents,current,dirty,onClose,onChanged,initialCurrent=false}:{api:Api;documents:TaskItem[];current?:{kind:DocumentKind,id:string};dirty:boolean;onClose:()=>void;onChanged:(operation:string,items:any[])=>Promise<void>;initialCurrent?:boolean}){
 const dialog=useRef<HTMLDialogElement>(null),[tab,setTab]=useState<'active'|'trash'>('active'),[kind,setKind]=useState<DocumentKind>(current?.kind||'task'),[search,setSearch]=useState(''),[selected,setSelected]=useState(new Set<string>()),[trash,setTrash]=useState<TrashItem[]>([]),[preview,setPreview]=useState<any>(),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const key=(item:{kind:string,id?:string;trash_id?:string})=>tab==='active'?item.kind+':'+item.id:item.trash_id!;
 const refreshTrash=()=>api<TrashItem[]>('/documents/trash').then(setTrash);
 useEffect(()=>{dialog.current?.showModal?.();refreshTrash().catch(e=>setError(e.message));if(initialCurrent&&current)setSelected(new Set([current.kind+':'+current.id]))},[]);
 const source=tab==='active'?documents:trash;
 const visible=useMemo(()=>source.filter((item:any)=>item.kind===kind&&(!search||`${item.name} ${item.id}`.toLowerCase().includes(search.toLowerCase()))),[source,kind,search]);
 function toggle(value:string,checked:boolean){setSelected(values=>{const next=new Set(values);checked?next.add(value):next.delete(value);return next});setPreview(undefined)}
 async function prepare(operation:'delete'|'restore'|'purge',allTrash=false){
  setBusy(true);setError('');try{
   const body:any={operation};
   if(operation==='delete')body.documents=documents.filter(item=>selected.has((item.kind||'task')+':'+item.id)).map(item=>({kind:item.kind||'task',id:item.id}));
   else body.trash_ids=(allTrash?trash:trash.filter(item=>selected.has(item.trash_id))).map(item=>item.trash_id);
   const result=await api<any>('/documents/operations/preview',{method:'POST',body:JSON.stringify(body)});setPreview(result);
  }catch(e:any){setError(e.message)}finally{setBusy(false)}
 }
 async function commit(){setBusy(true);setError('');try{const items=preview.items;await api('/documents/operations/commit',{method:'POST',body:JSON.stringify({confirmed:true,preview_token:preview.preview_token})});await refreshTrash();setSelected(new Set());setPreview(undefined);await onChanged(preview.operation,items)}catch(e:any){setError(e.message)}finally{setBusy(false)}}
 const currentSelected=!!current&&selected.has(current.kind+':'+current.id),blockedByDraft=tab==='active'&&currentSelected&&dirty;
 return <dialog ref={dialog} className="document-dialog document-manager" aria-label="文档管理" onCancel={onClose}>
  <header><h2>文档管理与回收站</h2><button type="button" aria-label="关闭文档管理" onClick={onClose}>×</button></header>
  <nav className="actions"><button aria-pressed={tab==='active'} onClick={()=>{setTab('active');setSelected(new Set());setPreview(undefined)}}>现有文档</button><button aria-pressed={tab==='trash'} onClick={()=>{setTab('trash');setSelected(new Set());setPreview(undefined)}}>回收站（{trash.length}）</button></nav>
  <div className="document-manager-filters"><label>类型<select value={kind} onChange={e=>{setKind(e.target.value as DocumentKind);setSelected(new Set());setPreview(undefined)}}><option value="task">普通任务</option><option value="scene">Scene</option><option value="popup">Popup 弹窗</option></select></label><label>搜索<input value={search} onChange={e=>setSearch(e.target.value)} placeholder="名称或 ID"/></label></div>
  <div className="document-manager-list" role="group" aria-label={tab==='active'?'现有文档列表':'回收站列表'}>{visible.map((item:any)=><label className="document-manager-item" key={key(item)}><input type="checkbox" checked={selected.has(key(item))} onChange={e=>toggle(key(item),e.target.checked)}/><span><strong>{item.name||item.id}</strong><code>{item.id}</code><small>{tab==='trash'?`${new Date(item.deleted_at).toLocaleString()} · ${item.file_count} 个文件 · ${formatBytes(item.bytes)}`:(item.error?'配置错误：'+item.error:item.draft?'草稿':'配置可读取')}</small></span></label>)}{!visible.length&&<p>当前没有项目。</p>}</div>
  <div className="actions"><button onClick={()=>visible.forEach((item:any)=>toggle(key(item),true))} disabled={!visible.length}>全选当前结果</button><button onClick={()=>setSelected(new Set())} disabled={!selected.size}>清除选择</button>{tab==='active'?<button className="danger" disabled={!selected.size||busy||blockedByDraft} onClick={()=>prepare('delete')}>删除所选（{selected.size}）</button>:<><button disabled={!selected.size||busy} onClick={()=>prepare('restore')}>恢复所选</button><button className="danger" disabled={!selected.size||busy} onClick={()=>prepare('purge')}>永久删除所选</button><button className="danger" disabled={!trash.length||busy} onClick={()=>prepare('purge',true)}>清空回收站</button></>}</div>
  {blockedByDraft&&<p role="alert">当前选中文档有未保存草稿、自动保存或接口配置待确认，请先处理后再删除。</p>}<p role="alert">{error}</p>
  {preview&&<ConfirmationPanel label="文档操作预览" actions={<><button className={preview.operation==='purge'?'danger':'primary'} disabled={!preview.can_commit||busy} onClick={commit}>{preview.operation==='delete'?'确认移入回收站':preview.operation==='restore'?'确认恢复':'确认永久删除'}</button><button onClick={()=>setPreview(undefined)}>取消</button></>}><h3>{preview.operation==='delete'?'删除预览':preview.operation==='restore'?'恢复预览':'永久删除预览'}</h3><ul>{preview.items.map((item:any)=><li key={item.trash_id||item.kind+item.id}>{item.kind} / {item.id} · {item.file_count} 个文件 · {formatBytes(item.bytes)}</li>)}</ul>{preview.blockers?.length>0&&<><h4>当前不能执行</h4><ul>{preview.blockers.map((item:any,index:number)=><li key={index}>{item.source}{item.location?' / '+item.location:''}：{item.message||item.kind}{item.target?' → '+item.target:''}</li>)}</ul></>}</ConfirmationPanel>}
 </dialog>
}

function formatBytes(value:number){if(value<1024)return value+' B';if(value<1024*1024)return (value/1024).toFixed(1)+' KiB';return (value/1024/1024).toFixed(1)+' MiB'}
