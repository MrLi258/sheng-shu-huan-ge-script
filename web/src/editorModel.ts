export type Scope={nodeId:string;child:string}[];
export type EditorSnapshot={raw:any;layout:any};
export function scopeSteps(raw:any,workflow:string,scope:Scope,create=false):any[]{let steps=raw.workflows?.[workflow]?.steps;if(!steps)throw Error('工作流不存在');for(const part of scope){const owner=steps.find((x:any)=>x.id===part.nodeId);if(create&&owner&&owner[part.child]===undefined&&(owner.type==='if'?['then','else']:owner.type==='while'?['body']:[]).includes(part.child))owner[part.child]=[];if(!owner||!Array.isArray(owner[part.child]))throw Error('子画布不存在');steps=owner[part.child]}return steps}
export function walkNodes(raw:any){const out:{node:any;workflow:string;scope:Scope;loop:boolean}[]=[];function visit(steps:any[],workflow:string,scope:Scope,loop:boolean){for(const node of steps||[]){out.push({node,workflow,scope,loop});for(const child of ['then','else','body'])if(node[child])visit(node[child],workflow,[...scope,{nodeId:node.id,child}],loop||node.type==='while')}}for(const [name,w]of Object.entries(raw.workflows||{}))visit((w as any).steps,name,[],false);return out}
export function uniqueId(raw:any,base:string){const ids=new Set(walkNodes(raw).map(x=>x.node.id));let id=base,i=1;while(ids.has(id))id=base+'-'+(++i);return id}
export function removeNodes(raw:any,ids:string[]){const next=structuredClone(raw);function visit(items:any[]):any[]{return items.filter(n=>!ids.includes(n.id)).map(n=>{for(const c of ['then','else','body'])if(n[c])n[c]=visit(n[c]);return n})}for(const w of Object.values(next.workflows)as any[])w.steps=visit(w.steps);return next}
export function copyNodes(raw:any,workflow:string,scope:Scope,ids:string[]){const next=structuredClone(raw),steps=scopeSteps(next,workflow,scope);const selected=steps.filter(n=>ids.includes(n.id));const used=new Set(walkNodes(next).map(x=>x.node.id));function clone(n:any):any{const item=structuredClone(n);let id=n.id+'-copy',i=1;while(used.has(id))id=n.id+'-copy-'+(++i);item.id=id;used.add(id);for(const c of ['then','else','body'])if(item[c])item[c]=item[c].map(clone);return item}steps.push(...selected.map(clone));return next}
export function moveNodes(raw:any,fromWorkflow:string,fromScope:Scope,ids:string[],toWorkflow:string,toScope:Scope){const next=structuredClone(raw),source=scopeSteps(next,fromWorkflow,fromScope);const moving=source.filter(n=>ids.includes(n.id));const nested=walkNodes({workflows:{main:{steps:moving}}}).map(x=>x.node.id);if(toScope.some(x=>nested.includes(x.nodeId)))throw Error('不能移动到自身子画布');const destination=scopeSteps(next,toWorkflow,toScope);source.splice(0,source.length,...source.filter(n=>!ids.includes(n.id)));destination.push(...moving);assertLoopPlacement(next,new Set(nested));return next}
export function validateStructure(raw:any):string[]{const errors:string[]=[],ids=new Set<string>();for(const {node,scope,loop}of walkNodes(raw)){if(!/^[a-z0-9][a-z0-9-]*$/.test(node.id))errors.push(node.id+': ID 格式错误');if(ids.has(node.id))errors.push(node.id+': ID 重复');ids.add(node.id);if(scope.length>16)errors.push(node.id+': 嵌套超过16层');if(['break','continue'].includes(node.type)&&!loop)errors.push(node.id+': break/continue 只能放在 while 内')}return errors}
export function variableReferences(raw:any,name:string){const token=new RegExp('(^|[^A-Za-z0-9_])'+name+'([^A-Za-z0-9_]|$)');return walkNodes(raw).filter(x=>{const n={...x.node};delete n.id;for(const c of ['then','else','body'])delete n[c];return token.test(JSON.stringify(n))}).map(x=>x.workflow+'/'+x.node.id)}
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

function assertLoopPlacement(raw:any,ids:Set<string>){if(walkNodes(raw).some(x=>ids.has(x.node.id)&&['break','continue'].includes(x.node.type)&&!x.loop))throw Error('break/continue 只能放在 while 内')}
