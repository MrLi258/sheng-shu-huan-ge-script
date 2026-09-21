import {beforeEach,describe,expect,it,vi} from 'vitest';
import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {AccountLifecyclePanel,branchCaseIssues,lifecycleDocument} from './AccountLifecyclePanel';
import {debugSessionStore} from './Modules';

const catalog=[
  {task:'login-task',task_name:'登录',workflow:'open',interface:{
    inputs:{username:{type:'string',required:true},enabled:{type:'boolean',default:true}},
    outputs:{matched:{type:'boolean'},page:{type:'string'}},
  }},
  {task:'other-task',task_name:'其他',workflow:'open',interface:{inputs:{username:{type:'string'}},outputs:{}}},
];
const fields=[
  {key:'login_name',label:'登录账号',type:'string'},
  {key:'enabled',label:'启用',type:'boolean'},
  {key:'password',label:'密码',type:'string',secret:true},
];
const bound={schema_version:2,entry:'node-1',nodes:{'node-1':{kind:'workflow',label:'登录',task:'login-task',workflow:'open',inputs:{},routes:{}}}};
const multiBound={schema_version:2,entry:'node-1',nodes:{...bound.nodes,'node-2':{kind:'identity-gate',label:'身份核验',task:'other-task',workflow:'verify',inputs:{},output:'matched',routes:{}}}};

function apiMock(raw:any={schema_version:2,entry:'',nodes:{}},runState:any={id:'run-1',status:'completed',current_node_id:'node-1',current_route:'success',lifecycle_trace:[{node_id:'node-1',kind:'workflow',status:'completed',route:'success'}]},runnable=false,activeRun:any={}){
  return vi.fn(async(path:string,init?:RequestInit)=>{
    if(path==='/account-lifecycle'&&init?.method!=='PUT')return {raw,revision:'r1'};
    if(path==='/account-lifecycle'&&init?.method==='PUT')return {raw,revision:'r2'};
    if(path==='/catalog/workflows')return catalog;
    if(path==='/catalog/nodes')return [];
    if(path==='/tasks/login-task')return {raw:{schema_version:2,id:'login-task',name:'登录',variables:{},templates:{},workflows:{open:{steps:[{id:'click-1',type:'noop'}]}}},layout:{}};
    if(path==='/tasks/other-task')return {raw:{schema_version:2,id:'other-task',name:'核验',variables:{},templates:{},workflows:{verify:{steps:[{id:'verify-1',type:'noop'}]}}},layout:{}};
    if(path==='/popups')return [{id:'home-popup',name:'主页弹窗',runnable:true}];
    if(path==='/account-fields')return {items:fields};
    if(path==='/accounts')return {items:[{id:'a1',name:'测试账号',enabled:true,secret_fields:{password:{has_value:true}}},{id:'a2',name:'二号',enabled:true},{id:'a3',name:'停用账号',enabled:false}]};
    if(path==='/environment')return {serial:'test-device'};
    if(path==='/environment/devices')return {devices:[{serial:'test-device',state:'device'},{serial:'other-device',state:'device'}]};
    if(path==='/account-lifecycle/preview')return {yaml_text:JSON.stringify(raw),preview_token:'preview-1',runnable,issues:runnable?[]:[{node_id:'node-1',message:'草稿问题'}],diff:'preview'};
    if(path==='/account-lifecycle/runs')return {id:'run-1',status:'running',node_id:'node-1'};
    if(path==='/runs/active')return activeRun;
    if(path==='/runs/run-1'||activeRun?.id&&path==='/runs/'+activeRun.id)return structuredClone(runState);
    return {};
  });
}

beforeEach(()=>{sessionStorage.clear();debugSessionStore.set(undefined)});

describe('lifecycle document helpers',()=>{
  it('保留合法 false/0，省略默认参数，并以稳定 case 序列生成路由',()=>{
    const raw=lifecycleDocument([{id:'n',position:{x:1,y:2},data:{kind:'workflow',label:'步骤',output:'page',output_type:'string',inputs:{flag:{literal:false},count:{literal:0},optional:{literal:9}},input_modes:{flag:'literal',count:'literal',optional:'omit'},routes:{default:'failed'},branch_cases:[{id:'a',value:'home',target:'done'}]}}] as any,'n');
    expect(raw.nodes.n.inputs).toEqual({flag:{literal:false},count:{literal:0}});
    expect(raw.nodes.n.routes).toEqual({default:'failed',home:'done'});
    expect(raw.nodes.n).not.toHaveProperty('branch_values');
    expect(raw.layout.nodes.n.branch_cases[0].id).toBe('a');
  });

  it('重复和错误类型的精确结果会被本地校验阻止',()=>{
    expect(branchCaseIssues({output_type:'integer',branch_cases:[{id:'1',value:'x'},{id:'2',value:'x'}]})).toEqual(expect.arrayContaining(['结果值 x 不是整数','结果值重复：x']));
  });
});

describe('AccountLifecyclePanel',()=>{
  it('Task 与 Workflow 严格联动并由接口生成输入',async()=>{
    render(<AccountLifecyclePanel api={apiMock()}/>);
    fireEvent.click(await screen.findByRole('button',{name:'＋ 工作流'}));
    fireEvent.change(await screen.findByLabelText('所属任务'),{target:{value:'login-task'}});
    expect(screen.getByLabelText('工作流')).toBeEnabled();
    fireEvent.change(screen.getByLabelText('工作流'),{target:{value:'open'}});
    expect(await screen.findByLabelText('username 来源')).toBeVisible();
    expect(screen.getByRole('button',{name:'编辑此工作流'})).toBeVisible();
  });

  it('非布尔分支可同时保留两个重复行并即时提示',async()=>{
    render(<AccountLifecyclePanel api={apiMock(bound)}/>);
    fireEvent.change(await screen.findByLabelText('路由输出'),{target:{value:'page'}});
    fireEvent.click(screen.getByRole('button',{name:'添加结果分支'}));
    fireEvent.click(screen.getByRole('button',{name:'添加结果分支'}));
    const values=screen.getAllByLabelText('结果值');
    expect(values).toHaveLength(2);
    fireEvent.change(values[0],{target:{value:'home'}});fireEvent.change(values[1],{target:{value:'home'}});
    expect(await screen.findAllByText('结果值重复：home')).toHaveLength(2);
  });

  it('预览不会自动保存，用户确认后才 PUT，问题草稿仍可保存',async()=>{
    const api=apiMock(bound);render(<AccountLifecyclePanel api={api}/>);
    fireEvent.click(await screen.findByRole('button',{name:'预览并保存'}));
    expect(await screen.findByRole('heading',{name:/草稿，尚不可运行/})).toBeVisible();
    expect(api.mock.calls.filter(([path,init])=>path==='/account-lifecycle'&&(init as RequestInit)?.method==='PUT')).toHaveLength(0);
    fireEvent.click(screen.getByRole('button',{name:'确认保存草稿'}));
    await waitFor(()=>expect(api.mock.calls.some(([path,init])=>path==='/account-lifecycle'&&(init as RequestInit)?.method==='PUT')).toBe(true));
  });

  it('单节点调试轮询后显示当前步骤、命中分支和运行轨迹',async()=>{
    const state={id:'run-1',status:'completed',current_node_id:'node-1',current_route:'success',lifecycle_trace:[{node_id:'node-1',kind:'workflow',status:'completed',route:'success',outputs:{ok:true}}]};
    render(<AccountLifecyclePanel api={apiMock(bound,state)}/>);
    fireEvent.click(await screen.findByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'调试此节点'}));
    expect(await screen.findByText(/命中分支：成功/)).toBeVisible();
    expect(screen.getByText(/当前步骤：登录/)).toBeVisible();
    expect(document.querySelector('.lifecycle-node.debug-current-running')).toBeTruthy();
  });

  it('节点弹窗选择会保存并用于单节点调试',async()=>{
    const api=apiMock(bound);render(<AccountLifecyclePanel api={api}/>);
    fireEvent.click(await screen.findByText(/此步骤启用弹窗/));
    fireEvent.click(screen.getByRole('checkbox',{name:/主页弹窗/}));
    fireEvent.click(screen.getByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'调试此节点'}));
    await waitFor(()=>expect(api.mock.calls.some(([path,init])=>path==='/account-lifecycle/preview'&&JSON.parse(String((init as RequestInit).body)).yaml_text.includes('home-popup'))).toBe(true));
  });

  it('execute 默认填入口令并从在线设备下拉框确认当前设备',async()=>{
    render(<AccountLifecyclePanel api={apiMock(bound)}/>);
    fireEvent.change(await screen.findByLabelText('运行模式'),{target:{value:'execute'}});
    expect(screen.getByLabelText('授权口令')).toHaveValue('MULTI-ACCOUNT');
    expect(screen.getByLabelText('确认设备序列号')).toHaveValue('test-device');
    expect(screen.getByRole('option',{name:'other-device'})).toBeVisible();
  });

  it('完整流程支持账号子集、方案开关和统一测试轮数',async()=>{
    const api=apiMock(bound,undefined,true);render(<AccountLifecyclePanel api={api}/>);
    fireEvent.click(await screen.findByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('checkbox',{name:/二号 · 已启用/}));
    expect(screen.getByRole('checkbox',{name:/停用账号/})).toBeDisabled();
    fireEvent.click(screen.getByLabelText('执行账号方案'));
    fireEvent.change(screen.getByLabelText('每账号方案测试轮数'),{target:{value:'3'}});
    fireEvent.change(screen.getByLabelText('完整流程账号失败处理'),{target:{value:'continue-after-safe-exit'}});
    fireEvent.click(screen.getByRole('button',{name:'完整流程调试'}));
    await waitFor(()=>expect(api.mock.calls.some(([path,init])=>{
      if(path!=='/account-lifecycle/runs')return false;
      const body=JSON.parse(String((init as RequestInit).body));
      return JSON.stringify(body.account_ids)===JSON.stringify(['a1','a2'])&&body.include_plan===true&&body.plan_rounds===3&&body.account_failure_policy==='continue-after-safe-exit';
    })).toBe(true));
  });

  it('未启动时常驻动作画布，并把预设动作断点带入完整流程',async()=>{
    const api=apiMock(bound,undefined,true);render(<AccountLifecyclePanel api={api}/>);
    expect(await screen.findByRole('heading',{name:'动作级调试'})).toBeVisible();
    await waitFor(()=>expect(document.querySelector('.debug-canvas .react-flow__node')).toBeTruthy());
    fireEvent.click(document.querySelector('.debug-canvas .react-flow__node')!);
    fireEvent.click(screen.getByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'完整流程调试'}));
    await waitFor(()=>expect(api.mock.calls.some(([path,init])=>{
      if(path!=='/account-lifecycle/runs')return false;
      return JSON.parse(String((init as RequestInit).body)).action_breakpoints?.includes('click-1');
    })).toBe(true));
  });

  it('未启动时可以直接打开任意生命周期 Workflow',async()=>{
    const api=apiMock(multiBound);render(<AccountLifecyclePanel api={api}/>);
    fireEvent.click(await screen.findByRole('button',{name:'身份核验 · verify'}));
    await waitFor(()=>expect(api).toHaveBeenCalledWith('/tasks/other-task'));
    await waitFor(()=>expect(document.querySelector('.debug-canvas .react-flow__node')?.textContent).toContain('verify-1'));
  });

  it('调试结束后手动切换 Workflow 不会再被最后变量帧切回',async()=>{
    const raw={schema_version:2,id:'login-task',name:'登录',variables:{},templates:{},workflows:{open:{steps:[]},check:{steps:[]}}};
    const snapshot={sequence:3,latest:{},frames:[],variable_frames:[{frame_id:'f1',task_id:'login-task',workflow:'open',variables:{},active:false}],nodes:{},qualified_nodes:{},events:[]};
    const state={id:'kept-run',task_id:'account-lifecycle',status:'cancelled',current_account_id:'a1',account_runs:[{account_id:'a1',status:'cancelled',debug_snapshot:snapshot}],documents:{'login-task':{raw,layout:{}}},snapshot};
    const api=apiMock(bound,state,false,state);render(<AccountLifecyclePanel api={api}/>);
    const workflows=await screen.findByRole('navigation',{name:'调试工作流'});
    fireEvent.click(await within(workflows).findByRole('button',{name:'check'}));
    await waitFor(()=>expect(api.mock.calls.filter(([path])=>path==='/runs/kept-run').length).toBeGreaterThan(1),{timeout:1500});
    expect(within(workflows).getByRole('button',{name:'check'})).toHaveAttribute('aria-pressed','true');
  });

  it('再次启动完整流程后动作调试器切换到新 run ID',async()=>{
    const old={id:'old-run',task_id:'account-lifecycle',status:'cancelled',account_ids:['a1']};
    const api=apiMock(bound,undefined,true,old);render(<AccountLifecyclePanel api={api}/>);
    fireEvent.click(await screen.findByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'完整流程调试'}));
    await waitFor(()=>expect(api.mock.calls.some(([path])=>path==='/runs/run-1')).toBe(true));
  });

  it('运行预检期间 documents 为空时保持调试页面',async()=>{
    const state={id:'run-1',status:'running',documents:{},snapshot:{}};
    render(<AccountLifecyclePanel api={apiMock(bound,state,true)}/>);
    fireEvent.click(await screen.findByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'完整流程调试'}));
    expect(await screen.findByRole('heading',{name:'动作级调试'})).toBeVisible();
  });

  it('完整流程按当前节点 Task 选择调试文档，不混用其他文档的 Workflow',async()=>{
    const other={schema_version:2,id:'other-task',name:'其他',variables:{},templates:{},workflows:{verify:{steps:[]}}};
    const login={schema_version:2,id:'login-task',name:'登录',variables:{},templates:{},workflows:{open:{steps:[]}}};
    const state={id:'run-1',status:'paused',current_node_id:'node-1',documents:{'other-task':{raw:other,layout:{}},'login-task':{raw:login,layout:{}}},snapshot:{}};
    render(<AccountLifecyclePanel api={apiMock(bound,state,true)}/>);
    fireEvent.click(await screen.findByRole('checkbox',{name:/测试账号 · 已启用/}));
    fireEvent.click(screen.getByRole('button',{name:'完整流程调试'}));
    expect(await screen.findByRole('heading',{name:'工作流画布'})).toBeVisible();
  });

  it('重新进入页面时恢复活动切号调试及控制按钮',async()=>{
    const active={id:'kept-run',task_id:'account-lifecycle',status:'paused',current_node_id:'node-1',account_ids:['a1']};
    render(<AccountLifecyclePanel api={apiMock(bound,active,false,active)}/>);
    expect(await screen.findByText('运行 kept-run')).toBeVisible();
    expect(screen.getByRole('button',{name:'安全停止'})).toBeVisible();
    expect(debugSessionStore.session?.id).toBe('kept-run');
  });

  it('切号页直接显示动作画布、截图、变量和事件且不出现第二个启动表单',async()=>{
    const task={schema_version:2,id:'login-task',name:'登录',variables:{account:{type:'string'}},templates:{},workflows:{open:{steps:[]}}};
    const snapshot={sequence:3,latest:{screenshot:{image:'data:image/png;base64,AA=='}},frames:[],variable_frames:[{frame_id:'f1',task_id:'login-task',workflow:'open',variables:{account:'a1'},active:false}],nodes:{},qualified_nodes:{},events:[]};
    const state={id:'kept-run',task_id:'account-lifecycle',status:'paused',current_account_id:'a1',account_runs:[{account_id:'a1',account_name:'测试账号',status:'running',debug_snapshot:snapshot}],documents:{'login-task':{raw:task,layout:{}}},snapshot};
    render(<AccountLifecyclePanel api={apiMock(bound,state,false,state)}/>);
    expect(await screen.findByRole('heading',{name:'动作级调试'})).toBeVisible();
    expect(screen.getByRole('heading',{name:'工作流画布'})).toBeVisible();
    expect(screen.getByRole('heading',{name:'实时截图'})).toBeVisible();
    expect(screen.getByRole('heading',{name:'实时变量'})).toBeVisible();
    expect(screen.getByText('最近100条事件')).toBeVisible();
    expect(screen.queryByRole('button',{name:'启动'})).not.toBeInTheDocument();
  });
});
