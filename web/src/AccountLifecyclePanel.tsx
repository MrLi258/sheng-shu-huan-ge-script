import {useEffect,useMemo,useRef,useState} from 'react';
import {Background,Controls,Handle,MiniMap,Position,ReactFlow,type Connection,type Edge} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import {PopupSelector,type PopupOption} from './PopupSelector';
import {DebugRun,debugSessionStore} from './Modules';

type Api=(path:string,init?:RequestInit)=>Promise<any>;
type LifecycleKind='workflow'|'identity-gate'|'plan'|'safe-exit'|'done'|'fail';
type BranchCase={id:string;value:string;target:string};
type FlowNode={id:string;position:{x:number;y:number};data:any};

const kinds:[LifecycleKind,string][]=[
  ['workflow','工作流'],['identity-gate','身份核验'],['plan','账号方案'],
  ['safe-exit','安全退出'],['done','完成'],['fail','失败'],
];
const terminal=new Set(['success','completed','completed_with_errors','failed','cancelled','preempted','dry_run']);
let sequence=0;
const nextId=(prefix:string)=>`${prefix}-${Date.now()}-${sequence++}`;
const branchCases=(data:any):BranchCase[]=>(data.branch_cases||[]).map((item:any)=>({id:item.id||nextId('case'),value:String(item.value??''),target:String(item.target??'')}));
const workflowItem=(catalog:any[],data:any)=>catalog.find(item=>item.task===data.task&&item.workflow===data.workflow);
const routeLabel=(data:any,key:string)=>key==='true'?(data.kind==='identity-gate'?'匹配':'成立'):key==='false'?(data.kind==='identity-gate'?'不匹配':'不成立'):key==='default'?'其他结果':key==='success'?'成功':key;
const requiredInput=(spec:any)=>spec?.required!==false&&!Object.hasOwn(spec||{},'default');

function normalizeNode(id:string,raw:any,index:number,catalog:any[],layout:any):FlowNode{
  const item=workflowItem(catalog,raw),outputType=item?.interface?.outputs?.[raw.output]?.type;
  const savedLayout=layout?.nodes?.[id]||{};
  const position=savedLayout.position||raw.position||{x:80+(index%3)*240,y:80+Math.floor(index/3)*150};
  let cases=savedLayout.branch_cases||raw.branch_cases;
  const routes={...(raw.routes||{})};
  if(raw.output&&outputType&&outputType!=='boolean'){
    cases=cases||Object.entries(routes).filter(([key])=>key!=='default').map(([value,target],caseIndex)=>({id:`case-${id}-${caseIndex}`,value,target}));
    for(const item of cases||[])delete routes[String(item.value)];
  }
  const inputModes={...(savedLayout.input_modes||{})};
  for(const [name,spec] of Object.entries(item?.interface?.inputs||{}) as any){
    const mapping=raw.inputs?.[name];
    inputModes[name]=mapping?.account_field?'account':mapping&&Object.hasOwn(mapping,'literal')?'literal':requiredInput(spec)?'unset':'omit';
  }
  cases=branchCases({branch_cases:cases||[]});
  return {id,position,data:{...raw,position:undefined,routes,branch_cases:cases,input_modes:inputModes,output_type:outputType}};
}

export function lifecycleDocument(nodes:FlowNode[],entry:string){
  const graphNodes:any={},layoutNodes:any={};
  for(const node of nodes){
    const data=node.data,cases=branchCases(data),routes:any={};
    for(const [key,target] of Object.entries(data.routes||{}))if(target)routes[key]=target;
    if(data.output&&data.output_type!=='boolean')for(const item of cases)if(item.value!==''&&item.target&&!Object.hasOwn(routes,item.value))routes[item.value]=item.target;
    const inputs=Object.fromEntries(Object.entries(data.inputs||{}).filter(([name,mapping]:any)=>
      data.input_modes?.[name]==='account'&&mapping?.account_field||data.input_modes?.[name]==='literal'&&Object.hasOwn(mapping||{},'literal')&&mapping.literal!==undefined));
    const {branch_cases,branch_values,input_modes,output_type,debugCurrent,debugClass,invalid,position,...stored}=data;
    graphNodes[node.id]={...stored,routes,...(Object.keys(inputs).length?{inputs}:{} )};
    layoutNodes[node.id]={position:node.position,branch_cases:cases,input_modes:input_modes||{}};
  }
  return {schema_version:2,entry,nodes:graphNodes,layout:{nodes:layoutNodes}};
}

export function branchCaseIssues(data:any){
  const cases=branchCases(data),seen=new Set<string>(),issues:string[]=[];
  for(const item of cases){
    const value=item.value.trim();
    if(!value)continue;
    if(value==='default')issues.push('结果值不能使用保留字 default');
    if(seen.has(value))issues.push(`结果值重复：${value}`);else seen.add(value);
    if(data.output_type==='integer'&&!/^-?\d+$/.test(value))issues.push(`结果值 ${value} 不是整数`);
    if(data.output_type==='float'&&!Number.isFinite(Number(value)))issues.push(`结果值 ${value} 不是数值`);
  }
  return issues;
}

function ports(data:any){
  if(data.kind==='done'||data.kind==='fail')return [];
  if(data.kind==='identity-gate'||data.output_type==='boolean')return [{handle:'true',route:'true',label:routeLabel(data,'true')},{handle:'false',route:'false',label:routeLabel(data,'false')}];
  if(data.output&&data.output_type&&data.output_type!=='boolean')return [...branchCases(data).map(item=>({handle:`case:${item.id}`,route:item.value,label:item.value||'未填写结果'})),{handle:'default',route:'default',label:'其他结果'}];
  return [{handle:'success',route:'success',label:'成功'}];
}

function NodeCard({data,id}:any){
  const items=ports(data);
  return <div id={'lifecycle-node-'+id} className={`runtime-task lifecycle-node ${data.debugClass||''}`}>
    <Handle type="target" position={Position.Left}/>
    <b>{data.debugCurrent&&<span className="current-node-indicator">当前</span>}{data.isEntry&&<span className="lifecycle-entry-badge">入口</span>}{data.label||kinds.find(item=>item[0]===data.kind)?.[1]}</b>
    <small>{kinds.find(item=>item[0]===data.kind)?.[1]}{data.workflow?` · ${data.workflow}`:''}</small>
    {data.invalid&&<em className="node-error-policy">目标已失效</em>}
    {items.map((item,index)=><Handle key={item.handle} id={item.handle} type="source" position={Position.Right} style={{top:34+index*18}} title={item.label}/>)}
  </div>;
}

export function AccountLifecyclePanel({api,token,onEditWorkflow,onOpenRun}:{api:Api;token?:string;onEditWorkflow?:(task:string,workflow:string)=>void;onOpenRun?:(run:any,task:string,workflow:string)=>void}){
  const sessionToken=token||new URLSearchParams(location.search).get('token')||'';
  const [revision,setRevision]=useState(''),[catalog,setCatalog]=useState<any[]>([]),[popups,setPopups]=useState<PopupOption[]>([]),[fields,setFields]=useState<any[]>([]),[accounts,setAccounts]=useState<any[]>([]);
  const [nodes,setNodes]=useState<FlowNode[]>([]),[entry,setEntry]=useState(''),[selected,setSelected]=useState(''),[dirty,setDirty]=useState(false);
  const [error,setError]=useState(''),[status,setStatus]=useState(''),[previewData,setPreviewData]=useState<any>(),[issues,setIssues]=useState<any[]>([]);
  const [debugAccounts,setDebugAccounts]=useState<string[]>([]),[includePlan,setIncludePlan]=useState(false),[planRounds,setPlanRounds]=useState(1),[accountFailurePolicy,setAccountFailurePolicy]=useState('stop-all'),[viewAccount,setViewAccount]=useState('');
  const [runMode,setRunMode]=useState('dry-run'),[device,setDevice]=useState(''),[devices,setDevices]=useState<any[]>([]),[serialConfirm,setSerialConfirm]=useState(''),[unlock,setUnlock]=useState('MULTI-ACCOUNT');
  const restoredRun=debugSessionStore.session?.task_id==='account-lifecycle'?debugSessionStore.session:undefined;
  const [run,setRun]=useState<any>(restoredRun),[runState,setRunState]=useState<any>(restoredRun),[breakpoints,setBreakpoints]=useState<string[]>([]),[actionBreakpoints,setActionBreakpoints]=useState<string[]>([]);
  const [history,setHistory]=useState<any[]>([]),[future,setFuture]=useState<any[]>([]);
  const [inspectorOpen,setInspectorOpen]=useState(false);
  const loaded=useRef(false);

  const loadCatalog=async()=>{const value=await api('/catalog/workflows');setCatalog(value);return value};
  const loadPopups=async()=>{const value=await api('/popups');setPopups(value);return value};
  useEffect(()=>{void Promise.all([api('/account-lifecycle'),api('/catalog/workflows'),api('/popups'),api('/account-fields'),api('/accounts'),api('/environment').catch(()=>({})),api('/environment/devices').catch(()=>({devices:[]})),api('/runs/active').catch(()=>({}))]).then(([document,workflowCatalog,popupCatalog,fieldData,accountData,environment,deviceData,activeRun])=>{
    setCatalog(workflowCatalog);setPopups(popupCatalog);setFields(fieldData.items||[]);setAccounts(accountData.items||accountData||[]);setDevice(environment.serial||'');setDevices(deviceData.devices||[]);setSerialConfirm(environment.serial||'');setRevision(document.revision||'');
    const saved=document.raw||document,draft=sessionStorage.getItem('account-lifecycle-draft');let source=saved;
    if(draft)try{source=JSON.parse(draft);setStatus('已恢复未保存草稿')}catch{sessionStorage.removeItem('account-lifecycle-draft')}
    if((saved.schema_version||document.schema_version)===1)setError('当前生命周期仍是 v1 兼容配置；请完成迁移后再使用自由图编辑器。');
    const loadedNodes=Object.entries(source.nodes||{}).map(([id,value],index)=>normalizeNode(id,value,index,workflowCatalog,source.layout));
    setNodes(loadedNodes);setEntry(source.entry||'');setSelected(source.entry||loadedNodes[0]?.id||'');loaded.current=true;
    if(activeRun?.id&&(activeRun.task_id==='account-lifecycle'||activeRun.current_node_id)){setRun(activeRun);setRunState(activeRun);debugSessionStore.set({...activeRun,task_id:'account-lifecycle'});setStatus(`已恢复调试运行 ${activeRun.id}`)}
  }).catch(reason=>setError(reason.message))},[api]);
  useEffect(()=>{if(!loaded.current||!dirty)return;sessionStorage.setItem('account-lifecycle-draft',JSON.stringify(lifecycleDocument(nodes,entry)))},[nodes,entry,dirty]);

  const remember=()=>{setHistory(items=>[...items.slice(-49),structuredClone({nodes,entry})]);setFuture([]);setDirty(true);setPreviewData(undefined)};
  const mutate=(fn:(items:FlowNode[])=>FlowNode[])=>{remember();setNodes(fn)};
  const update=(patch:any)=>mutate(items=>items.map(node=>node.id===selected?{...node,data:{...node.data,...patch}}:node));
  const undo=()=>setHistory(items=>{const previous=items.at(-1);if(!previous)return items;setFuture(next=>[...next,structuredClone({nodes,entry})]);setNodes(previous.nodes);setEntry(previous.entry);setDirty(true);return items.slice(0,-1)});
  const redo=()=>setFuture(items=>{const next=items.at(-1);if(!next)return items;setHistory(previous=>[...previous,structuredClone({nodes,entry})]);setNodes(next.nodes);setEntry(next.entry);setDirty(true);return items.slice(0,-1)});

  const current=nodes.find(node=>node.id===selected),bound=workflowItem(catalog,current?.data||{}),workflowInterface=bound?.interface;
  const inputs=Object.entries(workflowInterface?.inputs||{}),outputs=Object.entries(workflowInterface?.outputs||{});
  const outputSpec=current?.data.output?workflowInterface?.outputs?.[current.data.output]:undefined;
  const taskOptions=useMemo(()=>[...new Map(catalog.filter(item=>item.workflow).map(item=>[item.task,item])).values()],[catalog]);
  const accountRuns=runState?.account_runs||runState?.snapshot?.account_runs||[],activeAccountId=runState?.current_account_id||runState?.snapshot?.current_account_id;
  const viewedRun=accountRuns.find((item:any)=>item.account_id===(viewAccount||activeAccountId));
  const trace=viewedRun?.lifecycle_trace||runState?.lifecycle_trace||runState?.snapshot?.lifecycle_trace||[];
  const currentNodeId=viewedRun?.current_node_id||runState?.current_node_id||runState?.snapshot?.current_node_id||run?.node_id;
  const completedTrace=trace.filter((item:any)=>item.status==='completed'&&item.route);
  const traced=(source:string,route:string)=>completedTrace.some((item:any)=>item.node_id===source&&String(item.route)===route);
  const debugNodes=nodes.map(node=>({...node,data:{...node.data,isEntry:node.id===entry,invalid:!!node.data.workflow&&!workflowItem(catalog,node.data),debugCurrent:node.id===currentNodeId,debugClass:node.id===currentNodeId?'debug-current-running':trace.some((item:any)=>item.node_id===node.id)?'debug-active-path':''}}));
  const edges:Edge[]=nodes.flatMap(node=>ports(node.data).flatMap(port=>{
    const target=port.handle.startsWith('case:')?branchCases(node.data).find(item=>`case:${item.id}`===port.handle)?.target:node.data.routes?.[port.route];
    return target?[{id:`${node.id}:${port.handle}`,source:node.id,target,sourceHandle:port.handle,label:port.label,type:'smoothstep',className:traced(node.id,port.route)?'debug-edge-active':''}]:[];
  }));

  useEffect(()=>{if(!runState)return;const id=runState.current_node_id||runState.snapshot?.current_node_id,route=runState.current_route||runState.snapshot?.current_route;
    if(terminal.has(runState.status))setStatus(`调试运行已${runState.status}`);
    else if(id)setStatus(`当前步骤：${nodes.find(node=>node.id===id)?.data.label||'未命名步骤'}${route?` · ${routeLabel(nodes.find(node=>node.id===id)?.data||{},route)}`:''}`);
  },[runState,nodes]);

  const setRoute=(source:string,handle:string,target:string)=>mutate(items=>items.map(node=>{
    if(node.id!==source)return node;
    if(handle.startsWith('case:'))return {...node,data:{...node.data,branch_cases:branchCases(node.data).map(item=>item.id===handle.slice(5)?{...item,target}:item)}};
    const routes={...(node.data.routes||{})};if(target)routes[handle]=target;else delete routes[handle];return {...node,data:{...node.data,routes}};
  }));
  const connect=(connection:Connection)=>{if(connection.source&&connection.target)setRoute(connection.source,connection.sourceHandle||'success',connection.target)};
  const deleteEdges=(deleted:any[])=>mutate(items=>items.map(node=>{
    const routes={...(node.data.routes||{})},cases=branchCases(node.data);
    for(const edge of deleted)if(edge.source===node.id){if(String(edge.sourceHandle).startsWith('case:')){const item=cases.find(value=>`case:${value.id}`===edge.sourceHandle);if(item)item.target=''}else delete routes[edge.sourceHandle]}
    return {...node,data:{...node.data,routes,branch_cases:cases}};
  }));
  const add=(kind:LifecycleKind)=>{remember();const id=nextId('node'),base=kinds.find(item=>item[0]===kind)![1],used=new Set(nodes.map(node=>node.data.label));let label=base,index=2;while(used.has(label))label=`${base} ${index++}`;
    setNodes(items=>[...items,{id,position:{x:80+items.length*28,y:80+items.length*28},data:{kind,label,routes:{},branch_cases:[],input_modes:{}}}]);setEntry(value=>value||id);setSelected(id);
  };
  const remove=()=>{if(!current||!confirm(`删除“${current.data.label}”及其全部连线？`))return;mutate(items=>items.filter(node=>node.id!==selected).map(node=>({...node,data:{...node.data,routes:Object.fromEntries(Object.entries(node.data.routes||{}).filter(([,target])=>target!==selected)),branch_cases:branchCases(node.data).map(item=>item.target===selected?{...item,target:''}:item)}})));if(entry===selected)setEntry('');setSelected('')};
  const changeEntry=()=>{remember();setEntry(selected)};

  const changeBinding=(patch:any)=>{const hasImpact=current&&(Object.keys(current.data.inputs||{}).length||current.data.output||Object.keys(current.data.routes||{}).length||branchCases(current.data).length);
    if(hasImpact&&!confirm('切换绑定会清除当前参数、输出和连线，继续吗？'))return;
    update({...patch,...(Object.hasOwn(patch,'task')?{workflow:''}:{}),inputs:{},input_modes:{},output:'',output_type:undefined,routes:{},branch_cases:[]});
  };
  const setOutput=(name:string)=>{if((current?.data.output||Object.keys(current?.data.routes||{}).length)&&!confirm('切换路由输出会清除现有结果连线，继续吗？'))return;const spec=workflowInterface?.outputs?.[name];update({output:name,output_type:spec?.type,routes:{},branch_cases:[]})};
  const setCase=(id:string,patch:Partial<BranchCase>)=>update({branch_cases:branchCases(current?.data||{}).map(item=>item.id===id?{...item,...patch}:item)});
  const addCase=()=>update({branch_cases:[...branchCases(current?.data||{}),{id:nextId('case'),value:'',target:''}]});
  const removeCase=(id:string)=>update({branch_cases:branchCases(current?.data||{}).filter(item=>item.id!==id)});

  const inputRow=(name:string,spec:any)=>{
    const mapping=current?.data.inputs?.[name],mode=current?.data.input_modes?.[name]||(mapping?.account_field?'account':mapping&&Object.hasOwn(mapping,'literal')?'literal':requiredInput(spec)?'unset':'omit');
    const compatible=fields.filter(field=>field.type===spec.type||spec.type==='float'&&field.type==='integer'),selectedField=fields.find(field=>field.key===mapping?.account_field),account=debugAccounts.length===1?accounts.find(item=>item.id===debugAccounts[0]):undefined;
    const changeMode=(nextMode:string)=>{const next={...(current?.data.inputs||{})};if(nextMode==='account')next[name]={account_field:compatible[0]?.key||''};else if(nextMode==='literal')next[name]={literal:Object.hasOwn(spec,'default')?spec.default:spec.type==='boolean'?false:spec.type==='string'?'':0};else delete next[name];update({input_modes:{...(current?.data.input_modes||{}),[name]:nextMode},inputs:next})};
    const literal=mapping?.literal,type=spec.type==='boolean'?'checkbox':spec.type==='string'?'text':'number';
    const requirement=requiredInput(spec)?' · 必填':Object.hasOwn(spec,'default')?` · 默认 ${JSON.stringify(spec.default)}`:' · 可选';
    return <div className="lifecycle-input-row" key={name}><span className="lifecycle-input-label"><b>{name}</b> {spec.type}{requirement}</span>
      <select aria-label={`${name} 来源`} value={mode} onChange={event=>changeMode(event.target.value)}><option value="unset">未配置</option><option value="account">账号字段</option><option value="literal">固定值</option>{!requiredInput(spec)&&<option value="omit">工作流默认值 / 不传入</option>}</select>
      {mode==='account'&&<><select aria-label={`${name} 账号字段`} value={mapping?.account_field||''} onChange={event=>update({inputs:{...(current?.data.inputs||{}),[name]:{account_field:event.target.value}}})}><option value="">请选择兼容字段</option>{compatible.map(field=><option key={field.key} value={field.key}>{field.label} · {field.key}{field.secret?' 🔒':''}</option>)}</select>{selectedField?.secret&&<small>{account?account.secret_fields?.[selectedField.key]?.has_value?'该账号已设置；运行时安全注入':'该账号尚未设置':'敏感字段仅在运行时安全注入，不显示值'}</small>}</>}
      {mode==='literal'&&<input aria-label={`${name} 固定值`} type={type} step={spec.type==='integer'?'1':'any'} checked={type==='checkbox'?literal===true:undefined} value={type==='checkbox'?undefined:literal??''} onChange={event=>update({inputs:{...(current?.data.inputs||{}),[name]:{literal:type==='checkbox'?event.target.checked:type==='number'?(event.target.value===''?undefined:Number(event.target.value)):event.target.value}}})}/>}
      {mode==='unset'&&requiredInput(spec)&&<span className="node-error-policy">必填参数未配置</span>}
    </div>;
  };

  const localIssues=nodes.flatMap(node=>branchCaseIssues(node.data).map(message=>({node_id:node.id,message})));
  const preview=async(show=true,nodeId?:string)=>{const scopedIssues=nodeId?localIssues.filter(item=>item.node_id===nodeId):localIssues;if(scopedIssues.length){setIssues(scopedIssues);setPreviewData(show?{runnable:false,issues:scopedIssues,diff:'请先修复本地结构问题'}:undefined);throw Error(scopedIssues[0].message)}const value=await api('/account-lifecycle/preview',{method:'POST',body:JSON.stringify({yaml_text:JSON.stringify(lifecycleDocument(nodes,entry))})});setIssues(value.issues||[]);if(show)setPreviewData(value);return value};
  const validate=async()=>{try{setError('');const value=await preview(false);setStatus(value.runnable?'校验通过，可以运行':'结构可保存为草稿，但尚不可运行')}catch(reason:any){setError(reason.message)}};
  const confirmSave=async()=>{try{const value=await api('/account-lifecycle',{method:'PUT',body:JSON.stringify({source_revision:revision,yaml_text:previewData.yaml_text||JSON.stringify(lifecycleDocument(nodes,entry)),preview_token:previewData.preview_token,confirmed:true})});setRevision(value.revision);setPreviewData(undefined);setDirty(false);sessionStorage.removeItem('account-lifecycle-draft');setStatus('已保存')}catch(reason:any){setError(reason.message)}};
  const debug=async(mode:'node'|'rehearsal')=>{try{setError('');if(!debugAccounts.length)throw Error('请选择测试账号');if(mode==='node'&&debugAccounts.length!==1)throw Error('单节点调试只能选择一个账号');const node=mode==='node'?current:nodes.find(item=>item.id===entry);if(mode==='node'&&(!node||!['workflow','identity-gate','safe-exit'].includes(node.data.kind)))throw Error('该控制节点不能单独测试，请选择已绑定 Workflow 的节点');if(mode==='node'&&(!node?.data.task||!node?.data.workflow))throw Error('当前节点尚未绑定 Task 和 Workflow');if(mode==='rehearsal'&&!node)throw Error('请先设置入口节点');const checked=await preview(false,mode==='node'?node?.id:undefined);if(mode==='rehearsal'&&!checked.runnable)throw Error('完整流程调试前必须修复所有运行校验问题');
      const value=await api('/account-lifecycle/runs',{method:'POST',body:JSON.stringify({mode,run_mode:runMode,...(mode==='node'?{account_id:debugAccounts[0]}:{account_ids:debugAccounts,include_plan:includePlan,plan_rounds:planRounds,account_failure_policy:accountFailurePolicy}),node_id:node?.id,preview_token:checked.preview_token,execute_unlock:unlock,execute_serial:serialConfirm,breakpoints,action_breakpoints:actionBreakpoints})});setRun(value);setRunState(value);debugSessionStore.set({...value,task_id:'account-lifecycle'});setViewAccount('');setStatus(`调试运行 ${value.id} 已启动`);
    }catch(reason:any){setError(reason.message)}};
  const command=async(name:string,body:any={})=>{if(!run?.id)return;try{await api('/runs/'+run.id+'/'+name,{method:'POST',body:JSON.stringify(body)})}catch(reason:any){setError(reason.message)}};

  const routeSelect=(label:string,value:string,onChange:(target:string)=>void)=><label>{label} 下一步<select aria-label={`${label} 下一步`} value={value||''} onChange={event=>onChange(event.target.value)}><option value="">未连接</option>{nodes.filter(node=>node.id!==selected).map(node=><option key={node.id} value={node.id}>{node.data.label}</option>)}</select></label>;
  const staleInputs=current&&bound?Object.keys(current.data.inputs||{}).filter(name=>!Object.hasOwn(workflowInterface?.inputs||{},name)):[];
  const staleOutput=current?.data.output&&bound&&!Object.hasOwn(workflowInterface?.outputs||{},current.data.output);
  const selectedBreakpoint=!!current&&breakpoints.includes(current.id);
  const inspector=current&&<>
    <label>名称<input aria-label="名称" value={current.data.label||''} onChange={event=>update({label:event.target.value})}/></label>
    <button type="button" aria-pressed={entry===selected} onClick={changeEntry}>{entry===selected?'当前入口':'设为入口'}</button>
    <label><input type="checkbox" checked={selectedBreakpoint} onChange={event=>setBreakpoints(value=>event.target.checked?[...new Set([...value,selected])]:value.filter(id=>id!==selected))}/>演练到此步骤时暂停</label>
    {['workflow','identity-gate','safe-exit'].includes(current.data.kind)&&<>
      <label>所属任务<select aria-label="所属任务" value={current.data.task||''} onChange={event=>changeBinding({task:event.target.value})}><option value="">请选择真实 Task</option>{taskOptions.map((item:any)=><option key={item.task} value={item.task}>{item.task_name||item.task} · {item.task}</option>)}</select></label>
      <label>工作流<select aria-label="工作流" disabled={!current.data.task} value={current.data.workflow||''} onChange={event=>changeBinding({workflow:event.target.value})}><option value="">{current.data.task?'请选择 Workflow':'请先选择所属任务'}</option>{catalog.filter(item=>item.task===current.data.task&&item.workflow).map(item=><option key={`${item.task}:${item.workflow}`} value={item.workflow}>{item.workflow}</option>)}</select></label>
      {current.data.task&&current.data.workflow&&<div className="actions"><button type="button" onClick={()=>onEditWorkflow?.(current.data.task,current.data.workflow)}>编辑此工作流</button><button type="button" onClick={()=>void loadCatalog().then(()=>setStatus('工作流接口已刷新')).catch(reason=>setError(reason.message))}>刷新接口</button></div>}
      <PopupSelector label="此步骤启用弹窗" options={popups} value={current.data.interrupts||[]} onChange={interrupts=>update({interrupts})} onRefresh={()=>void loadPopups().catch(reason=>setError(reason.message))}/>
      {!bound&&current.data.workflow&&<p role="alert">目标已失效；系统不会自动改选同名 Workflow。</p>}
      {bound&&!workflowInterface&&<p role="alert">该 Workflow 未声明 interface，请先在工作流编辑器声明接口。</p>}
      {staleInputs.length>0&&<p role="alert">失效输入：{staleInputs.join('、')} <button onClick={()=>update({inputs:Object.fromEntries(Object.entries(current.data.inputs||{}).filter(([name])=>!staleInputs.includes(name))),input_modes:Object.fromEntries(Object.entries(current.data.input_modes||{}).filter(([name])=>!staleInputs.includes(name)))})}>移除失效输入</button></p>}
      {staleOutput&&<p role="alert">原路由输出已失效。<button onClick={()=>update({output:'',output_type:undefined,routes:{},branch_cases:[]})}>清除失效输出</button></p>}
      <h4>输入参数</h4>{workflowInterface?inputs.length?inputs.map(([name,spec])=>inputRow(name,spec)):<p className="muted">此工作流无需输入参数</p>:<p className="muted">选择已声明接口的 Workflow 后自动生成。</p>}
      {current.data.kind!=='safe-exit'&&workflowInterface&&<label>路由输出<select aria-label="路由输出" value={current.data.output||''} onChange={event=>setOutput(event.target.value)}><option value="">仅按执行成功继续</option>{outputs.filter(([,spec]:any)=>current.data.kind!=='identity-gate'||spec.type==='boolean').map(([name,spec]:any)=><option key={name} value={name}>{name} · {spec.type}</option>)}</select></label>}
    </>}
    {current.data.kind==='identity-gate'&&workflowInterface&&!outputs.some(([,spec]:any)=>spec.type==='boolean')&&<p role="alert">身份核验需要 Workflow 声明至少一个 boolean 输出。</p>}
    {outputSpec?.type==='boolean'&&<>{routeSelect(routeLabel(current.data,'true'),current.data.routes?.true||'',target=>setRoute(selected,'true',target))}{routeSelect(routeLabel(current.data,'false'),current.data.routes?.false||'',target=>setRoute(selected,'false',target))}</>}
    {current.data.output&&outputSpec&&outputSpec.type!=='boolean'&&<fieldset className="lifecycle-branches"><legend>精确结果分支</legend>{branchCases(current.data).map(item=><div className="lifecycle-branch-row" key={item.id}><input aria-label="结果值" type={outputSpec.type==='string'?'text':'number'} step={outputSpec.type==='integer'?'1':'any'} value={item.value} onChange={event=>setCase(item.id,{value:event.target.value})}/><select aria-label="结果下一步" value={item.target} onChange={event=>setCase(item.id,{target:event.target.value})}><option value="">未连接</option>{nodes.filter(node=>node.id!==selected).map(node=><option key={node.id} value={node.id}>{node.data.label}</option>)}</select><button type="button" onClick={()=>removeCase(item.id)}>删除</button>{branchCaseIssues(current.data).filter(message=>message.includes(item.value)).map(message=><small role="alert" key={message}>{message}</small>)}</div>)}<button type="button" onClick={addCase}>添加结果分支</button>{routeSelect('其他结果',current.data.routes?.default||'',target=>setRoute(selected,'default',target))}</fieldset>}
    {!current.data.output&&['workflow','plan','safe-exit'].includes(current.data.kind)&&routeSelect('成功',current.data.routes?.success||'',target=>setRoute(selected,'success',target))}
    {current.data.kind==='fail'&&<label>停止原因<textarea value={current.data.message||''} onChange={event=>update({message:event.target.value})}/></label>}
    <button className="danger" type="button" onClick={remove}>删除节点</button>
  </>;

  const lastTrace=[...completedTrace].at(-1),traceNode=nodes.find(node=>node.id===lastTrace?.node_id),nextNode=nodes.find(node=>node.id===(lastTrace?.next_node_id||traceNode?.data.routes?.[lastTrace?.route]||branchCases(traceNode?.data||{}).find(item=>item.value===String(lastTrace?.route))?.target));
  const debugNode=nodes.find(node=>node.id===(currentNodeId||run?.node_id))||current;
  const debugTargets=[...new Map(nodes.filter(node=>['workflow','identity-gate','safe-exit'].includes(node.data.kind)&&node.data.task&&node.data.workflow).map(node=>[`${node.data.task}\0${node.data.workflow}`,{task:node.data.task!,workflow:node.data.workflow!,label:node.data.label}])).values()];
  const selectedActionAccount=viewAccount||activeAccountId,viewingHistory=!!viewAccount&&viewAccount!==activeAccountId;
  const mappingSummary=debugNode?Object.entries(debugNode.data.inputs||{}).map(([name,mapping]:any)=>({parameter:name,source:mapping.account_field?`账号字段 · ${fields.find(field=>field.key===mapping.account_field)?.label||mapping.account_field}`:Object.hasOwn(mapping,'literal')?`固定值 · ${JSON.stringify(mapping.literal)}`:'工作流默认值 / 不传入'})):[];
  const identityMismatch=lastTrace&&traceNode?.data.kind==='identity-gate'&&lastTrace.route==='false';

  return <section className="module account-lifecycle-module">
    <header className="lifecycle-heading"><div><h2>切号工作流</h2><p>添加步骤 → 选择任务与工作流 → 配置参数来源 → 连接结果 → 调试并保存。</p></div><strong aria-live="polite">{dirty?'未保存更改':'已保存版本'}</strong><div className="actions"><button onClick={undo} disabled={!history.length}>撤销</button><button onClick={redo} disabled={!future.length}>重做</button><button onClick={validate}>校验</button><button className="primary" onClick={()=>void preview(true).catch(reason=>setError(reason.message))}>预览并保存</button></div></header>
    {error&&<p role="alert">{error}</p>}{status&&<p role="status">{status}</p>}
    {previewData&&<section className="lifecycle-preview" aria-label="保存预览"><h3>保存预览 · {previewData.runnable?'可运行':'草稿，尚不可运行'}</h3><pre>{previewData.diff||'没有文本变化'}</pre>{(issues||[]).map((item,index)=><button key={`${item.code||'issue'}-${index}`} onClick={()=>{if(item.node_id){setSelected(item.node_id);document.getElementById('lifecycle-node-'+item.node_id)?.scrollIntoView({block:'center'})}}}>{item.message||item.code}</button>)}<div className="actions"><button className="primary" disabled={!previewData.preview_token} onClick={confirmSave}>{previewData.runnable?'确认保存':'确认保存草稿'}</button><button onClick={()=>setPreviewData(undefined)}>取消</button></div></section>}
    <div className="lifecycle-layout">
      <aside className="lifecycle-palette"><b>节点工具栏</b>{kinds.map(([kind,label])=><button key={kind} onClick={()=>add(kind)}>＋ {label}</button>)}</aside>
      <div className="lifecycle-canvas" aria-label="切号流程画布"><ReactFlow nodes={debugNodes} edges={edges} nodeTypes={{default:NodeCard}} deleteKeyCode={null} onNodesChange={changes=>setNodes(items=>changes.reduce((all:any[],change:any)=>change.type==='position'?all.map(node=>node.id===change.id?{...node,position:change.position||node.position}:node):all,items))} onNodeDragStart={remember} onNodeDragStop={()=>setDirty(true)} onEdgesDelete={deleteEdges} onConnect={connect} onNodeClick={(_,node)=>{setSelected(node.id);setInspectorOpen(true)}} fitView><Background/><Controls/><MiniMap/></ReactFlow></div>
      <button className="lifecycle-inspector-toggle" type="button" onClick={()=>setInspectorOpen(true)}>配置所选步骤</button>
      <aside className={`lifecycle-inspector ${inspectorOpen?'is-open':''}`} aria-label="节点配置"><header><h3>节点配置</h3><button className="lifecycle-inspector-close" type="button" onClick={()=>setInspectorOpen(false)}>关闭</button></header>{inspector||<p className="muted">选择画布中的步骤后配置。</p>}</aside>
    </div>
    <details className="runtime-task lifecycle-debug" open><summary><h3>账号上下文调试</h3></summary><fieldset className="lifecycle-debug-accounts"><legend>测试账号队列 · 已选 {debugAccounts.length}</legend>{accounts.map(account=><label key={account.id}><input type="checkbox" disabled={account.enabled===false} checked={debugAccounts.includes(account.id)} onChange={event=>setDebugAccounts(ids=>event.target.checked?[...ids,account.id]:ids.filter(id=>id!==account.id))}/>{account.name} · {account.enabled===false?'已停用':'已启用'}</label>)}</fieldset><div className="lifecycle-debug-controls"><label>运行模式<select aria-label="运行模式" value={runMode} onChange={event=>setRunMode(event.target.value)}><option>dry-run</option><option>confirm</option><option>execute</option></select></label><label><input aria-label="执行账号方案" type="checkbox" checked={includePlan} onChange={event=>setIncludePlan(event.target.checked)}/>执行账号方案</label><label>每账号方案测试轮数<input aria-label="每账号方案测试轮数" type="number" min="1" max="100" step="1" disabled={!includePlan} value={planRounds} onChange={event=>setPlanRounds(Math.max(1,Math.min(100,Number(event.target.value)||1)))}/></label><label>账号方案失败处理<select aria-label="完整流程账号失败处理" disabled={!includePlan} value={accountFailurePolicy} onChange={event=>setAccountFailurePolicy(event.target.value)}><option value="stop-all">停止所有账号</option><option value="continue-after-safe-exit">安全退出后继续下一账号</option></select></label><small>仅业务 Task 失败可继续；登录、身份核验、弹窗、设备或安全退出失败始终停止全部账号。</small>{runMode==='execute'&&<><label>授权口令<input aria-label="授权口令" value={unlock} onChange={event=>setUnlock(event.target.value)}/></label><label>确认设备序列号<select aria-label="确认设备序列号" value={serialConfirm} onChange={event=>setSerialConfirm(event.target.value)}><option value="">请选择设备序列号</option>{(devices.some(item=>item.serial===device)||!device?devices:[{serial:device,state:'device'},...devices]).map(item=><option key={item.serial} value={item.serial} disabled={item.state!=='device'}>{item.serial}{item.serial===device?' · 当前设备':item.state&&item.state!=='device'?` · ${item.state}`:''}</option>)}</select></label></>}</div>
      <div className="actions"><button disabled={debugAccounts.length!==1||!current||!['workflow','identity-gate','safe-exit'].includes(current.data.kind)||!bound} onClick={()=>debug('node')}>调试此节点</button><button disabled={!debugAccounts.length} onClick={()=>debug('rehearsal')}>完整流程调试</button>{run&&<><button disabled={viewingHistory} onClick={()=>command('step')}>单步</button><button disabled={viewingHistory} onClick={()=>command('continue')}>继续</button><button disabled={viewingHistory} onClick={()=>command('pause')}>请求暂停</button><button onClick={()=>command('stop')}>安全停止</button>{runState?.confirmation&&<><button disabled={viewingHistory} onClick={()=>command('confirm',{confirmation_id:runState.confirmation.id,accepted:true})}>确认执行</button><button disabled={viewingHistory} onClick={()=>command('confirm',{confirmation_id:runState.confirmation.id,accepted:false})}>拒绝</button></>}{viewingHistory&&<button onClick={()=>setViewAccount('')}>返回当前账号</button>}<button onClick={()=>onOpenRun?.(run,debugNode?.data.task||'',debugNode?.data.workflow||'')}>全屏动作级调试</button></>}</div>
      <p className="muted">完整流程按账号列表顺序串行执行。未勾选“执行账号方案”时只调试切号、身份核验与安全退出；方案完成条件未满足会记录警告后继续，真实错误会停留现场并停止后续账号。</p><p className="muted">dry-run 不执行设备动作。confirm / execute 可能真实登录、运行方案并退出；execute 必须输入 MULTI-ACCOUNT 并确认当前设备序列号。截图可能包含账号信息，请按敏感资料保管。</p>
      {run&&<section className="lifecycle-run-panel" aria-label="调试运行状态"><b>运行 {run.id}</b><span>状态：{runState?.status||run.status}</span><span>当前账号：{accounts.find(item=>item.id===activeAccountId)?.name||activeAccountId||'—'}{activeAccountId&&accountRuns.length?` · 第 ${Math.max(1,accountRuns.findIndex((item:any)=>item.account_id===activeAccountId)+1)} / ${accountRuns.length} 个`:''}</span><span>当前步骤：{debugNode?.data.label||'—'}</span>{viewingHistory&&<p role="status">正在查看历史账号现场；单步、继续、暂停和确认只允许在当前账号视图中操作。</p>}{accountRuns.length>0&&<div className="monitor-task-list lifecycle-account-runs">{accountRuns.map((item:any)=><button type="button" className={`monitor-task ${item.account_id===(viewAccount||activeAccountId)?'is-current':''} ${item.status==='failed'?'has-error':''}`} key={item.account_id} onClick={()=>setViewAccount(item.account_id)}><b>{item.account_name||item.account_id}</b><span>{item.status}</span><small>{item.current_node_id?`步骤 ${item.current_node_id}`:'尚未执行'}{item.current_route?` · 路由 ${item.current_route}`:''}</small><small>方案 {item.plan?.status||'—'}{item.plan?.round?` · ${item.plan.round}/${item.plan.rounds} 轮`:''}</small>{item.warnings?.map((warning:string)=><small role="status" key={warning}>{warning}</small>)}{item.error&&<small role="alert">{item.error}</small>}</button>)}</div>}{mappingSummary.length>0&&<><h4>参数来源</h4><ul>{mappingSummary.map(item=><li key={item.parameter}><b>{item.parameter}</b>：{item.source}</li>)}</ul></>}{identityMismatch&&<p role="status">Workflow 执行成功，身份不匹配。</p>}{lastTrace&&<p>命中分支：{routeLabel(traceNode?.data||{},String(lastTrace.route))}；下一步：{nextNode?.data.label||'未连接'}</p>}<pre>{JSON.stringify({account:viewAccount||activeAccountId,outputs:lastTrace?.outputs,trajectory:trace,result:runState?.result},null,2)}</pre></section>}
      <DebugRun api={api} token={sessionToken} task={debugNode?.data.task} initialWorkflow={debugNode?.data.workflow||'main'} sessionStore={debugSessionStore} variant="inline" selectedAccountId={run?selectedActionAccount:undefined} onStateChange={setRunState} initialBreakpoints={actionBreakpoints} onBreakpointsChange={setActionBreakpoints} debugTargets={debugTargets}/>
    </details>
  </section>;
}

export function AccountFieldsPanel({api,onChanged}:{api:Api;onChanged?:()=>void}){
  const empty={key:'',label:'',type:'string',secret:false,unique:false};
  const [defs,setDefs]=useState<any[]>([]),[revision,setRevision]=useState(''),[form,setForm]=useState<any>(empty),[error,setError]=useState('');
  const refresh=()=>api('/account-fields').then(value=>{setDefs(value.items||[]);setRevision(value.revision)}).catch(reason=>setError(reason.message));
  useEffect(()=>{void refresh()},[]);
  const changed=()=>refresh().then(()=>onChanged?.());
  const add=()=>api('/account-fields',{method:'POST',body:JSON.stringify({...form,source_revision:revision})}).then(()=>{setForm(empty);return changed()}).catch(reason=>setError(reason.message));
  const save=(definition:any)=>api('/account-fields/'+definition.key,{method:'PUT',body:JSON.stringify({...definition,source_revision:revision})}).then(changed).catch(reason=>setError(reason.message));
  const remove=(key:string)=>confirm(`删除字段 ${key} 以及所有账号对应值？`)&&api('/account-fields/'+key,{method:'DELETE',body:JSON.stringify({source_revision:revision})}).then(changed).catch(reason=>setError(reason.message));
  return <section className="module"><h2>账号字段模板</h2><p>字段键创建后不可改名；显示名称可以修改。被方案或切号工作流引用的字段不能删除。</p>{error&&<p role="alert">{error}</p>}<div className="scheduler-fields"><label>字段键<input value={form.key} onChange={event=>setForm({...form,key:event.target.value})}/></label><label>显示名称<input value={form.label} onChange={event=>setForm({...form,label:event.target.value})}/></label><label>类型<select value={form.type} onChange={event=>setForm({...form,type:event.target.value})}>{['string','integer','float','boolean'].map(type=><option key={type}>{type}</option>)}</select></label><label><input type="checkbox" checked={form.secret} onChange={event=>setForm({...form,secret:event.target.checked})}/>敏感</label><label><input type="checkbox" checked={form.unique} onChange={event=>setForm({...form,unique:event.target.checked})}/>唯一</label></div><button className="primary" disabled={!form.key||!form.label} onClick={add}>添加字段</button>{defs.map((definition,index)=><article className="runtime-task" key={definition.key}><label>显示名称<input aria-label={`${definition.key} 显示名称`} value={definition.label} onChange={event=>setDefs(items=>items.map((item,i)=>i===index?{...item,label:event.target.value}:item))}/></label><small>{definition.key} · {definition.type}{definition.secret?' · 敏感':''}{definition.unique?' · 唯一':''}</small><label><input type="checkbox" checked={!!definition.unique} onChange={event=>setDefs(items=>items.map((item,i)=>i===index?{...item,unique:event.target.checked}:item))}/>值唯一</label><div className="actions"><button onClick={()=>save(definition)}>保存字段</button><button onClick={()=>remove(definition.key)}>删除</button></div></article>)}</section>;
}
