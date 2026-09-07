import {useEffect,useState} from 'react';
export type CandidateValidation='recheck'|'relocalize'|'none';
export function CandidateValidationEditor({node,onChange,label='候选使用验证'}:{node:any;onChange:(node:any)=>void;label?:string}){
 const value=(node.candidate_validation||'recheck') as CandidateValidation;
 const [radius,setRadius]=useState(Number(node.candidate_relocalize_radius_pixels??24));
 useEffect(()=>setRadius(Number(node.candidate_relocalize_radius_pixels??24)),[node.id,node.candidate_relocalize_radius_pixels]);
 return <fieldset className="candidate-validation"><legend>{label}</legend><label>使用前验证<select aria-label={label} value={value} onChange={e=>{const next=e.target.value as CandidateValidation;const copy={...node,candidate_validation:next};if(next!=='relocalize')delete copy.candidate_relocalize_radius_pixels;else copy.candidate_relocalize_radius_pixels=radius;onChange(copy)}}><option value="recheck">原位复验（必要时截图）</option><option value="relocalize">重新定位候选</option><option value="none">直接使用原候选坐标</option></select></label>{value==='relocalize'&&<label>重新定位半径（像素）<input aria-label="重新定位半径（像素）" type="number" min="0" max="200" step="1" value={radius} onChange={e=>{const next=Math.max(0,Math.min(200,Number(e.target.value)||0));setRadius(next);onChange({...node,candidate_validation:'relocalize',candidate_relocalize_radius_pixels:next})}}/></label>}<small>只影响候选 Match 的使用方式，不改变 Match 列表本身。</small></fieldset>;
}
