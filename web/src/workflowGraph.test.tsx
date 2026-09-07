import {renderToStaticMarkup} from 'react-dom/server';
import {crossesRect,routeAround,type Point} from './workflowRouting';
import {detailCollapsed,structureCollapsed,normalizeLayout} from './workflowAppearance';
import {expect,test} from 'vitest';
import {absolutePosition,workflowGraph} from './workflowGraph';
import {insertNodes,validateStructure} from './editorModel';
const steps=[{id:'outer',type:'while',body:[{id:'choice',type:'if',then:[{id:'again',type:'continue'}],else:[{id:'inner',type:'while',body:[{id:'stop',type:'break'}]},{id:'leave',type:'break'}]},{id:'unreachable',type:'noop'}]},{id:'decision',type:'if',then:[{id:'done',type:'return'}],else:[{id:'bad',type:'fail'}]},{id:'tail',type:'noop'}];
const raw={workflows:{main:{steps}}};
const graph=(collapsed=new Set<string>(),positions={})=>workflowGraph({steps,scope:[],positions,collapsed,errors:validateStructure(raw),toggle:()=>{},insert:()=>{}});
test('无可用绕线路径时降级直连而不让工作台黑屏',()=>expect(routeAround([{x:0,y:0},{x:10,y:0}],[{x:-5,y:-5,width:10,height:10}])).toEqual([{x:0,y:0},{x:10,y:0}]));
test('结构化布局包裹后代、左右分支同高、忽略旧手动坐标，展示不修改 YAML',()=>{
  const before=JSON.stringify(raw),g=graph();
  for(const n of g.nodes.filter(n=>n.parentId)){const parent=g.nodes.find(p=>p.id===n.parentId)!;expect(n.position.x).toBeGreaterThanOrEqual(0);expect(n.position.y).toBeGreaterThanOrEqual(0);expect(n.position.x+Number(n.style!.width)).toBeLessThanOrEqual(Number(parent.style!.width));expect(n.position.y+Number(n.style!.height)).toBeLessThanOrEqual(Number(parent.style!.height))}
  const then=g.nodes.find(n=>n.id==='@summary:choice.then')!,other=g.nodes.find(n=>n.id==='@summary:choice.else')!;
  expect(then.position.y).toBe(other.position.y);expect(then.position.x).toBeLessThan(other.position.x);
  const outer=g.nodes.find(n=>n.id==='outer')!,moved=graph(new Set(),{outer:{x:outer.position.x+123,y:outer.position.y+45}});
  for(const id of ['outer','choice','again','inner','stop']){const a=absolutePosition(g.nodes.find(n=>n.id===id)!,g.nodes),b=absolutePosition(moved.nodes.find(n=>n.id===id)!,moved.nodes);expect(b).toEqual(a)}
  graph(new Set(['outer.body']));expect(JSON.stringify(raw)).toBe(before);
});
test('终止节点不串入下一节点，break/continue 指向最近循环，折叠保留出口语义',()=>{
  const g=graph(),targets=(id:string)=>g.edges.filter(e=>e.source===id).map(e=>e.target);
  expect(targets('again')).toEqual(['outer']);expect(targets('stop')).toEqual(['@join:inner']);expect(targets('leave')).toEqual(['@join:outer']);expect(targets('done')).toEqual([]);expect(targets('bad')).toEqual([]);
  expect(g.edges.some(e=>e.source==='@join:inner'&&e.target==='leave')).toBe(true);
  const closed=graph(new Set(['outer.body','decision.then']));
  expect(closed.nodes.some(n=>n.id==='again')).toBe(false);
  expect(closed.edges.filter(e=>e.source==='@summary:decision.then')).toEqual([]);
  expect(closed.edges.filter(e=>e.source==='@summary:outer.body').map(e=>e.target).sort()).toEqual(['@join:outer','outer'].sort());
  expect(validateStructure(raw)).toEqual([]);
});
test('整体折叠控制结构时隐藏全部后代并保留循环出口',()=>{
  const closed=graph(new Set(),{outer:{collapsed:true},decision:{collapsed:true}});
  expect(closed.nodes.some(n=>n.id==='choice'||n.id==='done')).toBe(false);
  expect(closed.nodes.some(n=>n.id==='@summary:outer')).toBe(true);
  expect(closed.edges.filter(e=>e.source==='@summary:outer').map(e=>e.target).sort()).toEqual(['@join:outer','outer'].sort());
  expect(renderToStaticMarkup(closed.nodes.find(n=>n.id==='@summary:decision')!.data.label as any)).toContain('return / fail 终止');
});
test('明确插入支持前移、后移、跨分支、多选父子去重，拒绝移入后代',()=>{
  const simple={workflows:{main:{steps:['a','b','c','d'].map(id=>({id,type:'noop'}))}}};
  expect(insertNodes(simple,'main',['a','c'],[],4).workflows.main.steps.map((n:any)=>n.id)).toEqual(['b','d','a','c']);
  expect(insertNodes(simple,'main',['d'],[],1).workflows.main.steps.map((n:any)=>n.id)).toEqual(['a','d','b','c']);
  expect(()=>insertNodes(raw,'main',['outer'],[{nodeId:'outer',child:'body'},{nodeId:'choice',child:'then'}],0)).toThrow('自身');
  const moved=insertNodes(raw,'main',['inner','stop'],[],0);expect(moved.workflows.main.steps[0].id).toBe('inner');expect(moved.workflows.main.steps[0].body[0].id).toBe('stop');
  expect(raw.workflows.main.steps[0].id).toBe('outer');
  const optional={workflows:{main:{steps:[{id:'if',type:'if',then:[]},{id:'a',type:'noop'}]}}};
  const inserted=insertNodes(optional,'main',['a'],[{nodeId:'if',child:'else'}],0);
  expect(inserted.workflows.main.steps[0].else[0].id).toBe('a');expect(optional.workflows.main.steps[0]).not.toHaveProperty('else');
});

test('详情和结构折叠独立、旧数据迁移不改原对象',()=>{
  const original={nodes:{outer:{collapsed:true,x:999}}},next=normalizeLayout(original);
  expect(next.nodes.outer).toEqual({detailsCollapsed:true,structureCollapsed:true,x:999});expect(original.nodes.outer.collapsed).toBe(true);
  expect(detailCollapsed()).toBe(true);expect(structureCollapsed()).toBe(false);
  expect(graph(new Set(),{outer:{detailsCollapsed:true,structureCollapsed:false}}).nodes.some(n=>n.id==='again')).toBe(true);
});
test('紧凑20节点缩短至少20%，200节点和五层嵌套无节点穿线',()=>{
  const project=(steps:any[])=>workflowGraph({steps,scope:[],positions:{},collapsed:new Set(),errors:[],toggle:()=>{},insert:()=>{}});
  const simple=project(Array.from({length:20},(_,i)=>({id:'long-node-'+i,type:'noop'})));
  expect(simple.nodes.find(n=>n.id==='@end')!.position.y).toBeLessThan((40+20*108+32)*.8);
  let nested:any={id:'last',type:'break'};
  for(let i=0;i<5;i++)nested={id:'loop-'+i,type:'while',body:[{id:'if-'+i,type:'if',then:[nested],else:[{id:'return-'+i,type:'return'}]}]};
  for(const g of [graph(),project([nested]),project(Array.from({length:200},(_,i)=>({id:'n-'+i,type:'noop'})))]){
    for(const e of g.edges){const points=e.data!.points as Point[];for(let i=1;i<points.length;i++)for(const r of g.obstacles)expect(crossesRect(points[i-1],points[i],r),e.id).toBe(false)}
  }
});
test('拒绝把退出循环节点移出循环，允许整体移动循环',()=>{
  expect(()=>insertNodes(raw,'main',['leave'],[],0)).toThrow('循环内');
  expect(insertNodes(raw,'main',['outer'],[],2).workflows.main.steps.some((n:any)=>n.id==='outer')).toBe(true);
});

test('默认结构连线不发生无关交叉',()=>{
  const g=workflowGraph({steps:[{id:'loop',type:'while',body:[{id:'opposite',type:'if',then:[{id:'break-left',type:'break'}],else:[{id:'continue-right',type:'continue'}]}]}],scope:[],positions:{},collapsed:new Set(),errors:[],toggle:()=>{},insert:()=>{}}),crossings:string[]=[];
  for(let i=0;i<g.edges.length;i++)for(let j=i+1;j<g.edges.length;j++){
    const a=g.edges[i].data!.points as Point[],b=g.edges[j].data!.points as Point[];
    for(let k=1;k<a.length;k++)for(let l=1;l<b.length;l++){
      const p=a[k-1],q=a[k],r=b[l-1],s=b[l];
      const cross=(v:Point,w:Point,h:Point,t:Point)=>v.x===w.x&&h.y===t.y&&v.x>Math.min(h.x,t.x)&&v.x<Math.max(h.x,t.x)&&h.y>Math.min(v.y,w.y)&&h.y<Math.max(v.y,w.y);
      if(cross(p,q,r,s)||cross(r,s,p,q))crossings.push(g.edges[i].id+' / '+g.edges[j].id);
    }
  }
  expect(crossings).toEqual([]);
});
