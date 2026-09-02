import {useMemo,useState} from 'react';

export type PopupOption={id:string;name?:string;runnable?:boolean;reason?:string|null;draft?:boolean;legacy?:boolean;error?:string|null};

export function PopupSelector({label,options,value,onChange,selectAllLabel='全选全部',onRefresh}:{label:string;options:PopupOption[];value:string[];onChange:(ids:string[])=>void;selectAllLabel?:string;onRefresh?:()=>void}){
 const [search,setSearch]=useState('');
 const runnable=(item:PopupOption)=>item.runnable??(!item.draft&&!item.legacy&&!item.error);
 const available=options.filter(runnable),shown=useMemo(()=>{const query=search.trim().toLowerCase();return query?options.filter(item=>(item.id+' '+(item.name||'')).toLowerCase().includes(query)):options},[options,search]);
 const selected=new Set(value);
 const toggle=(id:string,checked:boolean)=>onChange(checked?[...new Set([...value,id])]:value.filter(item=>item!==id));
 return <details className="popup-selector"><summary>{label} <small>已选 {value.length} / 可选 {available.length}</small></summary><div className="popup-selector-body">
  <div className="popup-selector-tools"><input aria-label={'搜索'+label} placeholder="搜索名称或 ID" value={search} onChange={event=>setSearch(event.target.value)}/><button type="button" onClick={()=>onChange(available.map(item=>item.id))}>{selectAllLabel}</button><button type="button" onClick={()=>onChange([])}>清空</button>{onRefresh&&<button type="button" onClick={onRefresh}>刷新弹窗列表</button>}</div>
  {!shown.length&&<small>{options.length?'没有匹配的弹窗':'暂无弹窗任务'}</small>}
  <div className="popup-options">{shown.map(item=>{const disabled=!runnable(item),reason=item.reason||item.error||(disabled?'弹窗尚未完成配置':'');return <label className={disabled?'popup-option is-disabled':'popup-option'} key={item.id}><input type="checkbox" checked={selected.has(item.id)} disabled={disabled} onChange={event=>toggle(item.id,event.target.checked)}/><span><b>{item.name||item.id}</b><small>{item.id}{reason?' · '+reason:''}</small></span></label>})}</div>
 </div></details>;
}
