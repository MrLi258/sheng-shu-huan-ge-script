import {useEffect,useRef,useState,type CSSProperties} from 'react';
import {createPortal} from 'react-dom';
import type {NodeDescriptor} from './types';
import {categoryIcons,nodeColor} from './workflowAppearance';

export function NodePicker({catalog,colors,context,inLoop,onChoose,onClose}:{catalog:NodeDescriptor[];colors:Record<string,string>;context:string;inLoop:boolean;onChoose:(d:NodeDescriptor)=>void;onClose:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null),[search,setSearch]=useState(''),[category,setCategory]=useState('');
  useEffect(()=>{const previous=document.activeElement as HTMLElement|null,el=dialog.current!,anchor=previous?.getBoundingClientRect();
    el.showModal();if(anchor&&window.innerWidth>700){el.style.left=Math.max(12,Math.min(anchor.right+12,window.innerWidth-452))+'px';el.style.top=Math.max(12,Math.min(anchor.top,window.innerHeight-el.offsetHeight-12))+'px'}
    return()=>{el.close();if(previous?.isConnected)previous.focus()};
  },[]);
  const items=catalog.filter(d=>(!category||d.category===category)&&(d.label+d.type+d.description).toLowerCase().includes(search.toLowerCase()));
  return createPortal(<dialog ref={dialog} className="node-picker" aria-labelledby="node-picker-title" onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>{if(e.target===e.currentTarget){const r=e.currentTarget.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)onClose()}}} onKeyDown={e=>{
    if(e.key!=='ArrowDown'&&e.key!=='ArrowUp')return;
    const options=[...dialog.current!.querySelectorAll<HTMLButtonElement>('.node-choice:not(:disabled)')];if(!options.length)return;
    e.preventDefault();const i=options.indexOf(document.activeElement as HTMLButtonElement);options[(i+(e.key==='ArrowDown'?1:options.length-1)+options.length)%options.length].focus();
  }}>
    <div className="picker-heading"><div><h3 id="node-picker-title">添加节点</h3><p title={context}>{context}</p></div><button aria-label="关闭节点选择" onClick={onClose}>×</button></div>
    <div className="picker-search"><input autoFocus aria-label="搜索新增节点" placeholder="搜索名称、类型或用途…" value={search} onChange={e=>setSearch(e.target.value)}/><select aria-label="节点分类" value={category} onChange={e=>setCategory(e.target.value)}><option value="">全部分类</option>{[...new Set(catalog.map(d=>d.category))].map(c=><option key={c}>{c}</option>)}</select></div>
    <div className="picker-list">{items.map(d=>{const disabled=d.scope==='loop'&&!inLoop;return <button className="node-choice" key={d.type} disabled={disabled} style={{'--node-accent':nodeColor(d.category,colors)} as CSSProperties} onClick={()=>onChoose(d)}><i aria-hidden="true">{categoryIcons[d.category]||'·'}</i><span><b>{d.label} <code>{d.type}</code></b><small>{disabled?'仅可添加到循环内部':d.type==='ocr'?'同时添加 OCR 与 Regex 两个节点':d.description}</small></span></button>})}{!items.length&&<p className="picker-empty">未找到节点，试试名称或类型。</p>}</div>
    <footer>↑ ↓ 选择 · Enter 添加 · Esc 取消</footer>
  </dialog>,document.body);
}
