export type Scope={nodeId:string;child:string}[];
export type EditorSnapshot={raw:any;layout:any;workflow?:string;scope?:Scope;selectedIds?:string[]};
const reservedVariableNames=new Set(['false','none','true','and','as','assert','async','await','break','class','continue','def','del','elif','else','except','finally','for','from','global','if','import','in','is','lambda','nonlocal','not','or','pass','raise','return','try','while','with','yield','null']);
export function variableNameError(name:string){const value=name.trim();if(!value)return '变量名不能为空';if(!/^[A-Za-z_][A-Za-z0-9_]*$/.test(value))return '变量名只能包含英文字母、数字和下划线，且不能以数字开头（例如 if_smelt）';if(reservedVariableNames.has(value.toLowerCase()))return `变量名不能使用保留字：${value}`;return ''}
export function workflowNameError(name:string){const value=name.trim();if(!value)return '工作流名称不能为空';if(!/^[a-z0-9][a-z0-9-]*$/.test(value))return '工作流名称只能使用小写字母、数字和连字符（例如 purchase-boss-go-times）';return ''}
export function renameWorkflow(raw:any,oldName:string,newName:string){
 const error=workflowNameError(newName);if(error)throw Error(error);if(oldName==='main')throw Error('main 工作流不能重命名');if(raw.workflows[newName])throw Error('工作流已存在：'+newName);
 const next=structuredClone(raw),renamed:any={};for(const [name,value] of Object.entries(next.workflows))renamed[name===oldName?newName:name]=value;next.workflows=renamed;
 for(const {node}of walkNodes(next))if(node.type==='call-workflow'&&(!node.task||node.task===next.id)&&node.workflow===oldName)node.workflow=newName;
 return next;
}
export function deleteWorkflow(raw:any,name:string){
 if(name==='main')throw Error('main 工作流不能删除');
 const references=walkNodes(raw).filter(({node})=>node.type==='call-workflow'&&(!node.task||node.task===raw.id)&&node.workflow===name).map(x=>x.workflow+' / '+x.node.id);
 if(references.length)throw Error('工作流仍被以下节点引用：'+references.join('、'));
 const next=structuredClone(raw);delete next.workflows[name];return next;
}
export function scopeSteps(raw:any,workflow:string,scope:Scope,create=false):any[]{let steps=raw.workflows?.[workflow]?.steps;if(!steps)throw Error('工作流不存在');for(const part of scope){const owner=steps.find((x:any)=>x.id===part.nodeId),children=owner?.type==='if'?['then','else']:['while','for-each-match'].includes(owner?.type)?['body']:[];if(create&&owner&&owner[part.child]===undefined&&children.includes(part.child))owner[part.child]=[];if(!owner||!Array.isArray(owner[part.child]))throw Error('子画布不存在');steps=owner[part.child]}return steps}
export function walkNodes(raw:any){const out:{node:any;workflow:string;scope:Scope;loop:boolean}[]=[];function visit(steps:any[],workflow:string,scope:Scope,loop:boolean){for(const node of steps||[]){out.push({node,workflow,scope,loop});for(const child of ['then','else','body'])if(node[child])visit(node[child],workflow,[...scope,{nodeId:node.id,child}],loop||['while','for-each-match'].includes(node.type))}}for(const [name,w]of Object.entries(raw.workflows||{}))visit((w as any).steps,name,[],false);return out}
export function uniqueId(raw:any,base:string){const ids=new Set(walkNodes(raw).map(x=>x.node.id));let id=base,i=1;while(ids.has(id))id=base+'-'+(++i);return id}
export function removeNodes(raw:any,ids:string[]){const next=structuredClone(raw);function visit(items:any[]):any[]{return items.filter(n=>!ids.includes(n.id)).map(n=>{for(const c of ['then','else','body'])if(n[c])n[c]=visit(n[c]);return n})}for(const w of Object.values(next.workflows)as any[])w.steps=visit(w.steps);return next}
export function copyNodes(raw:any,workflow:string,scope:Scope,ids:string[]){const next=structuredClone(raw),steps=scopeSteps(next,workflow,scope);const selected=steps.filter(n=>ids.includes(n.id));const used=new Set(walkNodes(next).map(x=>x.node.id));function clone(n:any):any{const item=structuredClone(n);let id=n.id+'-copy',i=1;while(used.has(id))id=n.id+'-copy-'+(++i);item.id=id;used.add(id);for(const c of ['then','else','body'])if(item[c])item[c]=item[c].map(clone);return item}steps.push(...selected.map(clone));return next}
export function moveNodes(raw:any,fromWorkflow:string,fromScope:Scope,ids:string[],toWorkflow:string,toScope:Scope){const next=structuredClone(raw),source=scopeSteps(next,fromWorkflow,fromScope);const moving=source.filter(n=>ids.includes(n.id));const nested=walkNodes({workflows:{main:{steps:moving}}}).map(x=>x.node.id);if(toScope.some(x=>nested.includes(x.nodeId)))throw Error('不能移动到自身子画布');if(fromWorkflow!==toWorkflow){const signature=next.workflows[toWorkflow].interface||{};const visible={...(toWorkflow==='main'?next.variables:{}),...signature.inputs,...signature.locals};const missing=walkNodes({workflows:{main:{steps:moving}}}).flatMap(x=>[...nodeVariables(x.node)]).filter(name=>!visible[name]);if(missing.length)throw Error('目标作用域未声明：'+[...new Set(missing)].join('、')+'；请先配置参数或局部变量')}const destination=scopeSteps(next,toWorkflow,toScope);source.splice(0,source.length,...source.filter(n=>!ids.includes(n.id)));destination.push(...moving);assertLoopPlacement(next,new Set(nested));return next}
export function validateStructure(raw:any):string[]{const errors:string[]=[],ids=new Set<string>();for(const name of Object.keys(raw.workflows||{})){const error=workflowNameError(name);if(error)errors.push(name+': '+error)}for(const {node,scope,loop}of walkNodes(raw)){if(!/^[a-z0-9][a-z0-9-]*$/.test(node.id))errors.push(node.id+': ID 格式错误');if(ids.has(node.id))errors.push(node.id+': ID 重复');ids.add(node.id);if(scope.length>16)errors.push(node.id+': 嵌套超过16层');if(['break','continue'].includes(node.type)&&!loop)errors.push(node.id+': break/continue 只能放在循环内')}validateExpectedPopups(raw,errors);return errors}
function validateExpectedPopups(raw:any,errors:string[]){
 const expected=raw.expected_popups;
 if(expected===undefined)return;
 if(typeof expected!=='object'||expected===null||Array.isArray(expected)){errors.push('expected_popups: 必须是映射');return}
 for(const key of Object.keys(expected)){
  const here='expected_popups.'+key,spec=expected[key];
  if(!/^[a-z0-9][a-z0-9-]*$/.test(key))errors.push(here+': id 必须为 kebab-case');
  const anchors=Array.isArray(spec?.anchors)?spec.anchors:[];
  if(!anchors.length)errors.push(here+': anchors 不能为空');
  else anchors.forEach((a:any,i:number)=>{if(!a?.file)errors.push(`${here}.anchors[${i}].file 不能为空`)});
  const wf=spec?.dismiss_workflow;
  if(!wf)errors.push(here+': dismiss_workflow 必填');
  else if(!raw.workflows?.[wf])errors.push(here+': dismiss_workflow 必须引用本任务已声明的工作流');
 }
}
export function nodeVariables(node:any){
 const names=new Set<string>();const add=(v:any)=>{if(typeof v==='string'&&v)names.add(v)};
 const expression=(v:any)=>{if(typeof v!=='string')return;const tokens=v.replace(/"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'/g,' ').matchAll(/\b([A-Za-z_][A-Za-z0-9_]*)\b(\s*\()?/g);for(const m of tokens)if(!m[2]&&!['true','false','and','or','not'].includes(m[1]))add(m[1])};
 if(node.type==='set'){add(node.variable);expression(node.value)}
 if(node.type==='ocr')['output','confidence_output','accepted_output'].forEach(k=>add(node[k]));
 if(node.type==='regex'){add(node.matched_output);expression(node.input);Object.values(node.groups||{}).forEach((s:any)=>add(s.output))}
 if(node.type==='match')add(node.output);
 if(node.type==='for-each-match')['items','item','index'].forEach(k=>add(node[k]));
 add(node.target?.variable);expression(node.condition);
 if(['call','call-workflow'].includes(node.type)){Object.values(node.inputs||{}).forEach(expression);Object.values(node.outputs||{}).forEach(add)}
 if(node.type==='return'){Object.values(node.value?.outputs||{}).forEach(expression);expression(node.value?.retry_after_seconds)}
 return names;
}
export function variableReferences(raw:any,name:string){return walkNodes(raw).filter(x=>nodeVariables(x.node).has(name)).map(x=>x.workflow+'/'+x.node.id)}
export function insertNodes(raw:any,workflow:string,ids:string[],toScope:Scope,index:number){
  const entries=walkNodes(raw).filter(x=>x.workflow===workflow&&ids.includes(x.node.id)&&!x.scope.some(p=>ids.includes(p.nodeId)));
  if(!entries.length)return raw;
  if(toScope.some(p=>entries.some(x=>x.node.id===p.nodeId)))throw Error('不能移动到自身子画布');
  const next=structuredClone(raw),original=scopeSteps(next,workflow,toScope,true),moving=new Set(entries.map(x=>x.node.id));
  const before=original.slice(index).find(n=>!moving.has(n.id));
  for(const entry of entries){const source=scopeSteps(next,workflow,entry.scope);source.splice(source.findIndex(n=>n.id===entry.node.id),1)}
  const destination=scopeSteps(next,workflow,toScope),at=before?destination.findIndex(n=>n.id===before.id):destination.length;
  destination.splice(at,0,...entries.map(x=>structuredClone(x.node)));
  assertLoopPlacement(next,new Set(walkNodes({workflows:{main:{steps:entries.map(x=>x.node)}}}).map(x=>x.node.id)));
  return next;
}

function assertLoopPlacement(raw:any,ids:Set<string>){if(walkNodes(raw).some(x=>ids.has(x.node.id)&&['break','continue'].includes(x.node.type)&&!x.loop))throw Error('break/continue 只能放在循环内')}
