import {useMemo,useState} from 'react';

export type PopupOption={id:string;name?:string;runnable?:boolean;reason?:string|null;draft?:boolean;legacy?:boolean;error?:string|null;public_parameters?:Record<string,any>};

export function PopupSelector({label,options,value,onChange,selectAllLabel='全选全部',onRefresh,inputs={},onInputsChange}:{label:string;options:PopupOption[];value:string[];onChange:(ids:string[])=>void;selectAllLabel?:string;onRefresh?:()=>void;inputs?:Record<string,any>;onInputsChange?:(value:Record<string,any>)=>void}){
 const [search,setSearch]=useState('');
 const runnable=(item:PopupOption)=>item.runnable??(!item.draft&&!item.legacy&&!item.error);
 const available=options.filter(runnable),shown=useMemo(()=>{const query=search.trim().toLowerCase();return query?options.filter(item=>(item.id+' '+(item.name||'')).toLowerCase().includes(query)):options},[options,search]);
 const selected=new Set(value);
 const toggle=(id:string,checked:boolean)=>onChange(checked?[...new Set([...value,id])]:value.filter(item=>item!==id));
 return <details className="popup-selector"><summary>{label} <small>已选 {value.length} / 可选 {available.length}</small></summary><div className="popup-selector-body">
  <div className="popup-selector-tools"><input aria-label={'搜索'+label} placeholder="搜索名称或 ID" value={search} onChange={event=>setSearch(event.target.value)}/><button type="button" onClick={()=>onChange(available.map(item=>item.id))}>{selectAllLabel}</button><button type="button" onClick={()=>onChange([])}>清空</button>{onRefresh&&<button type="button" onClick={onRefresh}>刷新弹窗列表</button>}</div>
  {!shown.length&&<small>{options.length?'没有匹配的弹窗':'暂无弹窗任务'}</small>}
  <div className="popup-options">{shown.map(item=>{const disabled=!runnable(item),reason=item.reason||item.error||(disabled?'弹窗尚未完成配置':'');return <div className={disabled?'popup-option is-disabled':'popup-option'} key={item.id}><label><input type="checkbox" checked={selected.has(item.id)} disabled={disabled} onChange={event=>toggle(item.id,event.target.checked)}/><span><b>{item.name||item.id}</b><small>{item.id}{reason?' · '+reason:''}</small></span></label>{selected.has(item.id)&&onInputsChange&&Object.keys(item.public_parameters||{}).length>0&&<div className="popup-parameters">{Object.entries(item.public_parameters||{}).map(([name,spec]:any)=>{const current=inputs[item.id]?.[name]??spec.default??'';return <label key={name}>{spec.label||name}{spec.choices?.length?<select value={JSON.stringify(current)} onChange={event=>onInputsChange({...inputs,[item.id]:{...(inputs[item.id]||{}),[name]:JSON.parse(event.target.value)}})}>{spec.choices.map((choice:any)=><option key={JSON.stringify(choice)} value={JSON.stringify(choice)}>{String(choice)}</option>)}</select>:<input type={['integer','float'].includes(spec.type)?'number':'text'} value={current} onChange={event=>onInputsChange({...inputs,[item.id]:{...(inputs[item.id]||{}),[name]:['integer','float'].includes(spec.type)?Number(event.target.value):event.target.value}})}/>}</label>})}</div>}</div>})}</div>
 </div></details>;
}
