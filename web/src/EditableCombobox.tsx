import {useId} from 'react';

export type ComboOption=string|{value:string,label?:string};
export function EditableCombobox({label,value,options,onChange,disabled=false,required=false,allowUnknown=false,placeholder='输入或选择已有 ID',emptyHint='暂无可用资源',describedBy}:{label:string,value:string,options:ComboOption[],onChange:(value:string)=>void,disabled?:boolean,required?:boolean,allowUnknown?:boolean,placeholder?:string,emptyHint?:string,describedBy?:string}){
 const id=useId(),items=options.map(item=>typeof item==='string'?{value:item,label:item}:{value:item.value,label:item.label||item.value}),known=allowUnknown||!value||items.some(item=>item.value===value),description=[describedBy,!known||!items.length?id+'-status':''].filter(Boolean).join(' ')||undefined;
 return <span className="editable-combobox"><input aria-label={label} aria-required={required||undefined} aria-invalid={!known||undefined} aria-describedby={description} list={id} disabled={disabled} required={required} placeholder={placeholder} value={value} onChange={event=>onChange(event.target.value)}/><datalist id={id}>{items.map(item=><option key={item.value} value={item.value}>{item.label}</option>)}</datalist>{!items.length?<small id={id+'-status'}>{emptyHint}</small>:!known?<small id={id+'-status'} role="alert">引用不存在，请从候选中选择或输入完整的已有 ID。</small>:null}</span>;
}
