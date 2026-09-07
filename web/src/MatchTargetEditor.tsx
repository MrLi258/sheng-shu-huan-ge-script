import {EditableCombobox} from './EditableCombobox';
import {CandidateValidationEditor} from './CandidateValidationEditor';

const orders=['confidence-desc','top-to-bottom','bottom-to-top','left-to-right','right-to-left'];
export function MatchTargetEditor({node,raw,onChange,onMode}:{node:any,raw:any,onChange:(node:any)=>void,onMode:(type:'match'|'match-list')=>void}){
 const target=node.target||{},type=raw.variables?.[node.output]?.type==='match-list'?'match-list':'match';
 const update=(next:any)=>onChange({...node,target:next});
 const selection=target.selection||{};
 return <section className="match-target-editor">
  <label>模板 ID<EditableCombobox label="模板 ID" value={target.template||''} options={Object.keys(raw.templates||{})} onChange={template=>update({...target,template})} emptyHint="当前文档暂无 Template，请先采集模板素材。"/></label>
  <label>搜索范围<select aria-label="搜索范围" value={target.within?.match?'match':'full'} onChange={event=>{if(event.target.value==='match')update({...target,within:{match:''}});else{const copy={...node,target:Object.fromEntries(Object.entries(target).filter(([key])=>key!=='within'))};delete copy.candidate_validation;delete copy.candidate_relocalize_radius_pixels;onChange(copy)}}}><option value="full">Template 保存的搜索区域</option><option value="match">限定在 Match 候选内</option></select></label>
  {target.within?.match!==undefined&&<><label>父候选 Match<EditableCombobox label="父候选 Match" value={target.within.match||''} options={Object.entries(raw.variables||{}).filter(([,spec]:any)=>spec.type==='match').map(([name])=>name)} onChange={match=>update({...target,within:{match}})} emptyHint="当前作用域暂无 Match 变量。"/></label><CandidateValidationEditor node={node} onChange={onChange}/></>}
  <label>候选排序<select aria-label="候选排序" value={selection.order||'confidence-desc'} onChange={event=>update({...target,selection:{...selection,order:event.target.value}})}>{orders.map(order=><option key={order}>{order}</option>)}</select></label>
  <label>结果模式<select aria-label="结果模式" value={type} onChange={event=>onMode(event.target.value as 'match'|'match-list')}><option value="match">单个候选</option><option value="match-list">全部候选</option></select></label>
  {type==='match'?<label>候选序号<input aria-label="候选序号" type="number" min="0" step="1" value={selection.index??0} onChange={event=>update({...target,selection:{...selection,index:Number(event.target.value)}})}/></label>:<small>返回全部达到阈值的候选；顺序由候选排序决定。</small>}
 </section>;
}
