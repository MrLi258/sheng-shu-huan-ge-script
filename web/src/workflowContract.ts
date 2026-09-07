import {uniqueId,walkNodes} from './editorModel';

export function visibleVariables(raw:any,workflow:string){const signature=raw.workflows?.[workflow]?.interface||{};return {...(workflow==='main'?raw.variables:{}),...signature.inputs,...signature.locals}}
export function localVariables(raw:any,workflow:string){if(workflow==='main')return raw.variables??={};const w=raw.workflows[workflow];w.interface??={};return w.interface.locals??={}}
export function variableOwner(raw:any,workflow:string,name:string){const s=raw.workflows[workflow].interface||{};return Object.hasOwn(s.inputs||{},name)?s.inputs:Object.hasOwn(s.locals||{},name)?s.locals:localVariables(raw,workflow)}
export function pathOutcomes(steps:any[]):Set<string>{
 const result=new Set(['fallthrough']);
 for(const node of steps||[]){if(!result.delete('fallthrough'))break;
  const next=node.type==='if'?new Set([...pathOutcomes(node.then||[]),...pathOutcomes(node.else||[])]):['while','for-each-match'].includes(node.type)?new Set(['fallthrough',...[...pathOutcomes(node.body||[])].filter(x=>['return','fail'].includes(x))]):new Set([['return','fail','break','continue'].includes(node.type)?node.type:'fallthrough']);
  next.forEach(x=>result.add(x));
 }return result;
}
export function applyInterface(raw:any,workflow:string,signature:any){
 const next=structuredClone(raw),w=next.workflows[workflow];w.interface=structuredClone(signature);
 const fields=Object.keys(signature.outputs||{}),paths=pathOutcomes(w.steps);
 if(fields.length&&!paths.has('return')&&!paths.has('fallthrough'))throw Error('所有路径已经终止，请先调整可达返回位置');
 if(fields.length&&paths.has('fallthrough'))w.steps.push({id:uniqueId(next,'return'),type:'return',value:{status:'success'}});
 for(const entry of walkNodes(next).filter(x=>x.workflow===workflow&&x.node.type==='return')){
  const old=entry.node.value||{};entry.node.value={...old,outputs:Object.fromEntries(fields.map(key=>[key,old.outputs?.[key]??'']))};
 }
 return next;
}
