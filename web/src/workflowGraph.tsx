import {BaseEdge,Handle,MarkerType,Position,type Node,type Edge,type NodeProps,type EdgeProps} from '@xyflow/react';
import type {CSSProperties,ReactNode} from 'react';
import {type Scope,walkNodes} from './editorModel';
import type {NodeDescriptor} from './types';
import {categoryIcons,detailCollapsed,structureCollapsed,nodeColor} from './workflowAppearance';
import {routeAround,type Point,type Rect} from './workflowRouting';

export function WorkflowNode({data}:NodeProps){
  if(data.slot)return <>{data.label as ReactNode}</>;
  const h=Number(data.headerHeight||data.height||56),w=Number(data.width||240);
  const current=data.currentRuntime as {label:string,icon:string}|undefined;
  return <><Handle type="target" id="top" position={Position.Top}/><Handle type="target" id="return" position={Position.Left} style={{left:(w-240)/2,top:h/2}}/>
    <Handle type="target" id="return-right" position={Position.Right} style={{left:(w+240)/2,top:h*.75}}/>{data.label as ReactNode}<Handle type="source" id="bottom" position={Position.Bottom} style={{top:h,bottom:'auto'}}/>
    <Handle type="source" id="then" position={Position.Bottom} style={{left:w/2-56,top:h}}/><Handle type="source" id="else" position={Position.Bottom} style={{left:w/2+56,top:h}}/>
    <Handle type="source" id="exit" position={Position.Right} style={{left:(w+240)/2,top:h/2}}/><Handle type="target" id="right" position={Position.Right}/>{current?<span className="current-node-indicator" role="status"><span aria-hidden="true">{current.icon}</span>{current.label}</span>:!!data.runtime&&<span className="runtime-badge" role="status" title={String(data.runtime)} style={{position:'absolute',left:(w+240)/2-68,top:h-22}}>{String(data.runtime)}</span>}{!!data.breakpoint&&<span className="breakpoint-badge" title="断点" style={{position:'absolute',left:(w-240)/2-9,top:12}}>●</span>}</>;
}
export const workflowNodeTypes={workflow:WorkflowNode};
function RoutedEdge({id,data,markerEnd,style,label}:EdgeProps){
  const points=data!.points as Point[],middle=points[Math.max(0,Math.floor((points.length-1)/2))];
  return <><BaseEdge id={id} path={points.map((p,i)=>`${i?'L':'M'} ${p.x} ${p.y}`).join(' ')} markerEnd={markerEnd} style={style} label={label} labelX={middle.x} labelY={middle.y-8}/>{((data?.junctions||[]) as Point[]).map((p,i)=><circle key={i} cx={p.x} cy={p.y} r={2.5} fill={String(style?.stroke||'#73869B')} style={{pointerEvents:'none'}}/>)}</>;
}
export const workflowEdgeTypes={control:RoutedEdge};
export type InsertSlot={id:string;scope:Scope;index:number};
type Options={steps:any[];scope:Scope;positions:Record<string,any>;collapsed:Set<string>;errors:string[];toggle:(key:string)=>void;insert:(slot:InsertSlot)=>void;outerLoop?:string;catalog?:NodeDescriptor[];colors?:Record<string,string>};
type Size={width:number;height:number;header:number;branches:{child:string;width:number;height:number}[]};
const W=240,GAP=28,PAD=36;
const children=(item:any)=>item.type==='if'?['then','else']:['while','for-each-match'].includes(item.type)?['body']:[];
export function outcomes(items:any[]):Set<string>{
  const result=new Set(['normal']);
  for(const item of items){if(!result.delete('normal'))break;
    const exits=item.type==='if'?new Set([...outcomes(item.then||[]),...outcomes(item.else||[])]):['while','for-each-match'].includes(item.type)?new Set(['normal',...[...outcomes(item.body||[])].filter(x=>x==='return'||x==='fail')]):new Set([['break','continue','return','fail'].includes(item.type)?item.type:'normal']);
    for(const exit of exits)result.add(exit);
  }return result;
}
export function workflowGraph({steps,scope,positions,collapsed,errors,toggle,insert,outerLoop,catalog=[],colors={}}:Options){
  const nodes:Node[]=[],edges:Edge[]=[],slots:InsertSlot[]=[],sizes=new Map<any,Size>();
  const closed=(item:any)=>structureCollapsed(positions[item.id])||collapsed.has(item.id+'.@control');
  const descriptors=new Map(catalog.map(d=>[d.type,d]));
  function measure(items:any[]):{width:number;height:number}{
    let width=W,height=GAP;
    for(const item of items){const control=children(item).length>0,header=detailCollapsed(positions[item.id])?56:80;
      const branches=(control&&!closed(item)?children(item):[]).map(child=>({child,...(collapsed.has(item.id+'.'+child)?{width:W,height:28}:measure(item[child]||[]))}));
      const size={width:branches.length?2*PAD+branches.reduce((n,b)=>n+b.width,0)+(branches.length-1)*48:control?W+2*PAD:W,
        height:control?header+56+Math.max(28,...branches.map(b=>b.height)):header,header,branches};
      sizes.set(item,size);width=Math.max(width,size.width);height+=size.height+GAP;
    }return {width,height};
  }
  const total=measure(steps);
  function add(id:string,x:number,y:number,width:number,height:number,label:ReactNode,parentId?:string,extra:Partial<Node>={}){
    nodes.push({id,type:'workflow',position:{x,y},parentId,width,height,style:{width,height},data:{label,width,height},...extra});
  }
  function marker(id:string,x:number,y:number,parentId?:string){add(id,x-4,y,8,8,<span/>,parentId,{draggable:false,selectable:false,className:'junction-node',data:{width:8,height:8,headerHeight:8}})}
  function place(items:any[],path:Scope,width:number,parentId?:string,ox=0,oy=0){
    let y=oy+GAP;
    const slot=(index:number)=>{const s={id:'@slot:'+JSON.stringify(path)+':'+index,scope:path,index};slots.push(s);
      const name='插入到 '+(path.map(p=>p.nodeId+'.'+p.child).join('/')||'主流程')+' 第 '+(index+1)+' 位';
      const label=<button className={'insert-slot nodrag'+(!items.length?' empty-slot':'')} onClick={()=>insert(s)} aria-label={name} title={name}><span aria-hidden="true">＋</span>{!items.length&&<em>添加节点</em>}</button>;
      add(s.id,ox+(width-32)/2,y-GAP/2-16,32,32,label,parentId,{draggable:false,selectable:false,className:'insertion-node',data:{slot:true,label}});
    };
    for(let i=0;i<items.length;i++){
      slot(i);const item=items[i],size=sizes.get(item)!,meta=positions[item.id]||{},control=children(item).length>0,d=descriptors.get(item.type);
      const descendants=control?walkNodes({workflows:{main:{steps:children(item).flatMap(c=>item[c]||[])}}}):[];
      const count=errors.filter(e=>[item.id,...descendants.map(x=>x.node.id)].some(id=>e.startsWith(id+':'))).length;
      const summary=meta.note||item.condition||(item.type==='call-workflow'?(item.task||'当前任务')+'/'+item.workflow+' · '+Object.entries(item.inputs||{}).map(([k,v])=>k+'='+v).join(', '):''),color=nodeColor(d?.category||'',colors,meta);
      const loop=['while','for-each-match'].includes(item.type),label=<div className="node-label" style={{width:W,height:size.header,marginInline:'auto'}} tabIndex={0} title={[item.id,summary,loop?'达到迭代或时长上限时失败':''].filter(Boolean).join('\n')}>
        <span className="node-type"><i aria-hidden="true">{categoryIcons[d?.category||'']||'·'}</i>{d?.label||item.type}{loop&&<span className="loop-limit" title="达到迭代或时长上限时任务失败">上限→失败</span>}{item.retry&&<span className="node-retry-policy" title={'最多额外重试 '+item.retry.max_retries+' 次'}>重试 ≤{item.retry.max_retries}</span>}{item.on_error&&item.on_error!=='fail'&&<span className="node-error-policy" title={'失败处理：'+item.on_error}>{item.on_error==='skip-node'?'跳过节点':'跳过任务'}</span>}{count>0&&<span className="node-error" title={count+' 处错误'}>! {count}</span>}{control&&<button className="control-toggle nodrag" aria-expanded={!closed(item)} aria-label={(closed(item)?'展开结构':'收起结构')+' · '+descendants.length+' 节点'} onClick={()=>toggle(item.id+'.@control')}>{closed(item)?'▸':'▾'} {descendants.length}</button>}</span>
        <b>{item.id}</b><span className="node-tooltip" role="tooltip">{item.id}{summary&&<small>{summary}</small>}</span>{!detailCollapsed(meta)&&<small className="node-detail">{summary||'无摘要'}</small>}
        {['return','fail'].includes(item.type)&&<span className="terminal-dot" title={item.type==='fail'?'任务失败，路径终止':'工作流返回，路径终止'}>■</span>}
      </div>;
      add(item.id,ox+(width-size.width)/2,y,size.width,size.height,label,parentId,{dragHandle:'.node-label',className:control?'workflow-container '+item.type+(closed(item)?' control-collapsed':''):'',style:{width:size.width,height:size.height,'--node-accent':color} as CSSProperties,data:{label,width:size.width,height:size.height,headerHeight:size.header,card:true,container:control}});
      if(control){
        if(closed(item)){
          const exits=[...new Set(children(item).flatMap(c=>[...outcomes(item[c]||[])]))].filter(x=>x==='return'||x==='fail');
          add('@summary:'+item.id,(size.width-W)/2,size.header+20,W,24,<span className="control-summary">{loop?'循环体已收起':'分支已收起'}{exits.length?' · '+exits.join(' / ')+' 终止':''}</span>,item.id,{draggable:false,selectable:false,className:'control-summary-node'});
        }
        let bx=PAD;
        for(const branch of size.branches){const key=item.id+'.'+branch.child,hidden=collapsed.has(key),list=item[branch.child]||[],n=walkNodes({workflows:{main:{steps:list}}}).length;
          const name={then:'成立',else:'不成立',body:'循环体'}[branch.child];
          add('@summary:'+key,bx+(branch.width-100)/2,size.header+16,100,20,<button className="branch-toggle nodrag" aria-label={(hidden?'展开 ':'折叠 ')+branch.child+' · '+n+' 节点'} aria-expanded={!hidden} onClick={()=>toggle(key)}>{hidden?'▸':'▾'} {name}<small>{n}{hidden&&[...outcomes(list)].some(x=>x==='return'||x==='fail')?' ■':''}</small></button>,item.id,{draggable:false,selectable:false,className:'branch-node'});
          if(!hidden)place(list,[...path,{nodeId:item.id,child:branch.child}],branch.width,item.id,bx,size.header+36);
          bx+=branch.width+48;
        }
        if(loop||outcomes([item]).has('normal'))marker('@join:'+item.id,size.width/2,size.height-8,item.id);
      }
      y+=size.height+GAP;
    }slot(items.length);
  }
  place(steps,scope,total.width);
  if(outcomes(steps).has('normal'))marker('@end',total.width/2,total.height+8);
  if(outerLoop){add('@outer-loop',0,-48,W,24,'↶ '+outerLoop,undefined,{draggable:false,selectable:false,className:'control-summary-node'});add('@outer-exit',total.width-W,total.height+32,W,24,'退出 '+outerLoop,undefined,{draggable:false,selectable:false,className:'control-summary-node'})}
  const byId=new Map(nodes.map(n=>[n.id,n])),absolute=new Map<string,Point>();
  for(const n of nodes){const p=n.parentId?absolute.get(n.parentId)!:{x:0,y:0};absolute.set(n.id,{x:p.x+n.position.x,y:p.y+n.position.y})}
  const obstacles:(Rect&{id:string})[]=nodes.filter(n=>n.data.card||n.className==='branch-node'||n.className==='control-summary-node').map(n=>{const p=absolute.get(n.id)!,width=n.data.card?W:Number(n.style!.width);return {id:n.id,x:p.x+(Number(n.style!.width)-width)/2,y:p.y,width,height:Number(n.data.headerHeight||n.style!.height)}});
  function port(id:string,kind:string):Point{const n=byId.get(id)!,p=absolute.get(id)!,w=Number(n.style!.width),h=Number(n.data.headerHeight||n.style!.height);
    if(kind==='return-right')return {x:p.x+(w+W)/2,y:p.y+h*.75};if(kind==='return')return {x:p.x+(w-W)/2,y:p.y+h/2};if(kind==='exit')return {x:p.x+(w+W)/2,y:p.y+h/2};
    if(kind==='right')return {x:p.x+w,y:p.y+Number(n.style!.height)/2};
    return {x:p.x+w/2+(kind==='then'?-56:kind==='else'?56:0),y:p.y+(kind==='top'?0:h)};
  }
  const requests:{source:string;target:string;label?:string;handle:string}[]=[];
  function edge(source:string,target:string,label?:string,handle='bottom'){requests.push({source,target,label,handle})}
  function routeEdge(source:string,target:string,label?:string,handle='bottom'){
    if(!byId.has(source)||!byId.has(target)||source===target)return;
    const back=label==='continue'||label==='下一轮',exit=label==='break'||label==='条件不成立'||label==='候选完成',owner=back?target:exit?target.replace('@join:',''):undefined;
    let targetHandle=back?'return':exit?'right':'top';const a=port(source,handle),b=port(target,targetHandle);
    let points:Point[];
    if(owner&&byId.has(owner)){
      const p=absolute.get(owner)!,w=Number(byId.get(owner)!.style!.width),lane=back?p.x+12:p.x+w-12;
      points=back?[a,{x:a.x,y:a.y+12},{x:lane,y:a.y+12},{x:lane,y:b.y},b]:handle==='exit'?[a,{x:lane,y:a.y},{x:lane,y:b.y},b]:[a,{x:a.x,y:a.y+12},{x:lane,y:a.y+12},{x:lane,y:b.y},b];
    }else{const mid=a.y+(b.y-a.y)/2;points=[a,{x:a.x,y:mid},{x:b.x,y:mid},b]}
    const occupied:Rect[]=edges.filter(e=>e.target!==target).flatMap(e=>{const path=e.data!.points as Point[];return path.slice(1).flatMap((b,i)=>{const a=path[i],length=Math.abs(a.x-b.x)+Math.abs(a.y-b.y);if(!length)return [];return [a.x===b.x?{x:a.x-2,y:Math.min(a.y,b.y),width:4,height:length}:{x:Math.min(a.x,b.x),y:a.y-2,width:length,height:4}]})});
    const blockers=[...obstacles.map(r=>r.id===source||r.id===target?r:{...r,x:r.x-6,y:r.y-6,width:r.width+12,height:r.height+12}),...occupied];
    try{points=routeAround(points,blockers)}catch(error){
      if(!back)throw new Error(source+' → '+target+': '+String(error));
      // Opposite branch exits can enclose the left return port; use a separate right inlet.
      targetHandle='return-right';const right=port(target,targetHandle);points=routeAround([a,{x:a.x,y:a.y+12},{x:right.x+18,y:a.y+12},{x:right.x+18,y:right.y},right],blockers);
    }
    edges.push({id:source+'→'+target+':'+(label||''),source,target,sourceHandle:handle,targetHandle,type:'control',label:label==='条件不成立'?label:undefined,data:{points,semantic:label},markerEnd:{type:MarkerType.ArrowClosed},style:{stroke:back?'#BBA77C':'#73869B',strokeWidth:1.25},selectable:false,focusable:false,zIndex:0});
  }
  function exits(summary:string,items:any[],next:string,loop?:{head:string;exit:string}){for(const value of outcomes(items)){const target=value==='normal'?next:value==='break'?loop?.exit:value==='continue'?loop?.head:undefined;if(target)edge(summary,target,value==='normal'?(next===loop?.head?'下一轮':undefined):value)}}
  function branch(item:any,child:string,next:string,loop?:{head:string;exit:string}){const summary='@summary:'+item.id+'.'+child,items=item[child]||[];if(collapsed.has(item.id+'.'+child))exits(summary,items,next,loop);else edge(summary,wire(items,next,loop),!items.length&&next===loop?.head?'下一轮':undefined)}
  function wire(items:any[],next:string,loop?:{head:string;exit:string}):string{
    for(let i=items.length-1;i>=0;i--){const item=items[i],id=item.id;
      if(children(item).length){const join='@join:'+id;edge(join,next,next===loop?.head?'下一轮':undefined);
        if(['while','for-each-match'].includes(item.type)){
          edge(id,join,item.type==='while'?'条件不成立':'候选完成','exit');const own={head:id,exit:join};
          if(closed(item)){edge(id,'@summary:'+id);exits('@summary:'+id,item.body||[],id,own)}else{edge(id,'@summary:'+id+'.body');branch(item,'body',id,own)}
        }else if(closed(item)){edge(id,'@summary:'+id);for(const child of ['then','else'])exits('@summary:'+id,item[child]||[],join,loop)}
        else for(const child of ['then','else']){edge(id,'@summary:'+id+'.'+child,undefined,child);branch(item,child,join,loop)}
      }else if(item.type==='break'){if(loop)edge(id,loop.exit,'break')}
      else if(item.type==='continue'){if(loop)edge(id,loop.head,'continue')}
      else if(!['return','fail'].includes(item.type))edge(id,next,next===loop?.head?'下一轮':undefined);
      next=id;
    }return next;
  }
  wire(steps,'@end',outerLoop?{head:'@outer-loop',exit:'@outer-exit'}:undefined);
  const priority=(label?:string)=>label==='continue'||label==='下一轮'?3:label==='break'?2:label==='条件不成立'?1:0;
  requests.sort((a,b)=>priority(a.label)-priority(b.label)).forEach(r=>routeEdge(r.source,r.target,r.label,r.handle));
  const unique=[...new Map(edges.map(e=>[e.id,e])).values()];
  // Shared destination buses have visible junctions; unrelated routes reserve separate corridors.
  for(const e of unique){const path=e.data!.points as Point[],junctions:Point[]=[];
    for(const p of path.slice(1,-1))if(unique.some(other=>other!==e&&other.target===e.target&&(other.data!.points as Point[]).some((b,i,a)=>i>0&&((p.x===b.x&&p.x===a[i-1].x&&p.y>Math.min(b.y,a[i-1].y)&&p.y<Math.max(b.y,a[i-1].y))||(p.y===b.y&&p.y===a[i-1].y&&p.x>Math.min(b.x,a[i-1].x)&&p.x<Math.max(b.x,a[i-1].x))))))junctions.push(p);
    e.data!.junctions=junctions;
  }
  return {nodes,edges:unique,slots,obstacles};
}
export function absolutePosition(node:Node,nodes:Node[]):Point{const parent=nodes.find(n=>n.id===node.parentId),p=parent?absolutePosition(parent,nodes):{x:0,y:0};return {x:p.x+node.position.x,y:p.y+node.position.y}}
