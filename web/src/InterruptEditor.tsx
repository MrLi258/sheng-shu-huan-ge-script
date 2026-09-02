import {useEffect,useState} from 'react';
import type {Api} from './Modules';

export function InterruptEditor({api,onDebug,initialId}:{api:Api,initialId?:string,onDebug?:(popup:string,workflow:string)=>void}){
  const [items,setItems]=useState<any[]>([]),[error,setError]=useState('');
  const refresh=()=>api<any[]>('/popups').then(setItems).catch(e=>setError(e.message));
  useEffect(()=>{refresh()},[]);
  return <details id="interrupt-settings" open={!!initialId}><summary>弹窗文档与处理流程</summary><p>素材、Anchor 和处理工作流统一在“任务与素材”及“工作流编辑器”维护；这里仅提供运行前检查和调试入口。</p><button onClick={refresh}>刷新弹窗列表</button>{items.map(item=><article className="declaration-card" key={item.id}><b>{item.name} · {item.id}</b><p>{item.error||item.draft?'草稿或配置错误，不能加入有效白名单':'配置完整'}</p>{item.error&&<p role="alert">{item.error}</p>}<button disabled={item.draft||!item.workflow} onClick={()=>onDebug?.(item.id,item.workflow)}>进入处理流程调试</button></article>)}<p role="alert">{error}</p></details>;
}
