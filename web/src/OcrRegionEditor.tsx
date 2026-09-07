import {EditableCombobox} from './EditableCombobox';
import {CandidateValidationEditor} from './CandidateValidationEditor';

export function OcrRegionEditor({node,raw,onChange}:{node:any,raw:any,onChange:(node:any)=>void}){
 const region=node.region,mode=region?.match?'match':region?'fixed':'full';
 const set=(next:any)=>onChange({...node,region:next});
 return <section className="ocr-region-editor"><label>识别区域来源<select aria-label="识别区域来源" value={mode} onChange={event=>{const value=event.target.value;if(value==='match')onChange({...node,region:{match:''}});else{const copy={...node};delete copy.candidate_validation;delete copy.candidate_relocalize_radius_pixels;copy.region=value==='full'?undefined:{x:0,y:0,width:720,height:1280};onChange(copy)}}}><option value="full">整张屏幕</option><option value="fixed">固定区域</option><option value="match">Match 候选</option></select></label>
 {mode==='match'&&<><label>候选 Match<EditableCombobox label="候选 Match" value={region.match||''} options={Object.entries(raw.variables||{}).filter(([,spec]:any)=>spec.type==='match').map(([name])=>name)} onChange={match=>set({match})} emptyHint="当前作用域暂无 Match 变量。"/><small>使用候选 Template 的完整匹配矩形。</small></label><CandidateValidationEditor node={node} onChange={onChange}/></>}
 {mode==='fixed'&&<div className="compact-field-row">{(['x','y','width','height'] as const).map(key=><label key={key}>{key}<input aria-label={'OCR '+key} type="number" min={key==='x'||key==='y'?0:1} value={region?.[key]??0} onChange={event=>set({...region,[key]:Number(event.target.value)})}/></label>)}</div>}
 </section>;
}
