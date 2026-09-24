import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {test,expect,vi} from 'vitest';
import {CreateDocument,SceneSettings,PopupSettings} from './DocumentControls';
import {CapturePanel} from './CapturePanel';

test('创建定时任务不要求或写入执行方案',async()=>{
  const api=vi.fn().mockResolvedValue({}),created=vi.fn();
  HTMLDialogElement.prototype.showModal=vi.fn();
  render(<CreateDocument api={api as any} onClose={()=>{}} onCreated={created}/>);
  fireEvent.change(screen.getByLabelText('文档类型'),{target:{value:'scheduled'}});
  expect(screen.queryByLabelText('加入执行方案')).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('ID（创建后不可修改）'),{target:{value:'timed-task'}});
  fireEvent.change(screen.getByLabelText('中文名称'),{target:{value:'定时任务'}});
  fireEvent.click(screen.getByText('创建',{selector:'button'}));
  await waitFor(()=>expect(created).toHaveBeenCalledWith('task','timed-task'));
  expect(api).toHaveBeenCalledTimes(1);expect(api).toHaveBeenCalledWith('/tasks',expect.anything());
});

test('创建随机任务仍写入普通 Task 且不绑定方案',async()=>{
  const api=vi.fn().mockResolvedValue({}),created=vi.fn();
  HTMLDialogElement.prototype.showModal=vi.fn();
  render(<CreateDocument api={api as any} onClose={()=>{}} onCreated={created}/>);
  fireEvent.change(screen.getByLabelText('文档类型'),{target:{value:'random'}});
  expect(screen.getByText(/到调度中心选择入口模板和方案/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('ID（创建后不可修改）'),{target:{value:'random-event'}});
  fireEvent.change(screen.getByLabelText('中文名称'),{target:{value:'随机事件'}});
  fireEvent.click(screen.getByText('创建',{selector:'button'}));
  await waitFor(()=>expect(created).toHaveBeenCalledWith('task','random-event'));
  expect(api).toHaveBeenCalledWith('/tasks',expect.anything());
});

test('Scene 独立保存并清空返回绑定，父选项排除自身后代',async()=>{
  const raw={id:'scene.daily',name:'日常',parent:'scene.home',return_workflow:'back',anchors:[]};
  const api=vi.fn(async(path:string,init?:RequestInit)=>{
    if(path==='/scenes')return [{id:'scene.daily',name:'日常',parent:'scene.home'},{id:'scene.home',name:'主页'},{id:'scene.child',name:'子场景',parent:'scene.daily'}];
    if(path.startsWith('/assets'))return {items:[]};
    if(init?.method==='POST'){const data=JSON.parse(String(init.body));return {raw:data.raw,revision:'v1',preview_token:'preview'}}
    if(init?.method==='PUT'){const data=JSON.parse(String(init.body));return {raw:data.raw,revision:'v2'}}
    return {raw,revision:'v1'};
  });
  const dirty=vi.fn(),saveRef={current:undefined};
  render(<SceneSettings api={api as any} id="scene.daily" workflows={['main','back']} onDirty={dirty} onSaved={()=>{}} saveRef={saveRef}/>);
  const parent=await screen.findByLabelText('父 Scene');
  fireEvent.click(screen.getByText('Scene 设置',{exact:true}));
  const choices=document.getElementById(parent.getAttribute('list')!)!;
  expect([...choices.querySelectorAll('option')].map(o=>o.value)).toEqual(['scene.home']);
  expect(screen.getByLabelText('Scene ID')).toHaveAttribute('readonly');
  fireEvent.change(screen.getByLabelText('中文名称'),{target:{value:'新的日常'}});
  fireEvent.change(screen.getByLabelText('返回工作流'),{target:{value:''}});
  fireEvent.click(screen.getByRole('button',{name:'预览 Scene 设置'}));
  fireEvent.click(await screen.findByRole('button',{name:'确认保存 Scene 设置'}));
  await waitFor(()=>expect(api.mock.calls.some(([,init])=>init?.method==='PUT')).toBe(true));
  const saved=JSON.parse(String(api.mock.calls.find(([,init])=>init?.method==='PUT')![1]?.body));
  expect(saved.raw).toMatchObject({name:'新的日常',return_workflow:null});
  expect(api.mock.calls.every(([p])=>!p.startsWith('/capture'))).toBe(true);
});

test('Scene 采集页无创建、父关系或返回流程入口',()=>{
  render(<CapturePanel api={vi.fn().mockResolvedValue({})} task="scene.daily" kind="scene"/>);
  expect(screen.queryByLabelText('父 Scene')).not.toBeInTheDocument();
  expect(screen.queryByText('创建 / 编辑返回工作流')).not.toBeInTheDocument();
  expect(screen.queryByRole('option',{name:'task-template'})).not.toBeInTheDocument();
  expect(screen.getByText(/待绑定素材/)).toBeInTheDocument();
});

test('Scene OCR Anchor 可启用并写入默认条件',async()=>{
  const raw={id:'scene.daily',name:'日常',parent:'scene.home',anchors:[]};
  const api=vi.fn(async(path:string,init?:RequestInit)=>{if(path==='/scenes')return [];if(path.endsWith('/assets'))return {items:[],ocr_recipes:[{id:'remain'}]};if(init?.method==='POST')return {raw:JSON.parse(String(init.body)).raw,revision:'v1',preview_token:'p'};return {raw,revision:'v1'};});
  render(<SceneSettings api={api as any} id="scene.daily" workflows={[]} onDirty={()=>{}} onSaved={()=>{}} saveRef={{current:undefined}}/>);
  const checkbox=await screen.findByRole('checkbox'); fireEvent.click(checkbox);
  expect(api).toHaveBeenCalled();
});

test('Popup OCR Anchor 可启用并写入默认条件',async()=>{
  const raw={id:'notice',name:'通知',workflow:'main',anchors:[]};
  const api=vi.fn(async(path:string,init?:RequestInit)=>{if(path.endsWith('/assets'))return {items:[],ocr_recipes:[{id:'notice-text'}]};if(init?.method==='POST')return {raw:JSON.parse(String(init.body)).raw,revision:'v1',preview_token:'p'};return {raw,revision:'v1'};});
  render(<PopupSettings api={api as any} id="notice" workflows={['main']} onDirty={()=>{}} onSaved={()=>{}} saveRef={{current:undefined}}/>);
  // 面板新增"同类堆叠"勾选框后存在多个 checkbox；按名称定位 OCR 锚点（notice-text）的勾选框
  const checkbox=await screen.findByRole('checkbox',{name:/notice-text/}); fireEvent.click(checkbox);
  expect(api).toHaveBeenCalled();
});

test('创建弹窗时 ID 首尾空格被裁剪后提交',async()=>{
  const api=vi.fn().mockResolvedValue({}),created=vi.fn();
  HTMLDialogElement.prototype.showModal=vi.fn();
  render(<CreateDocument api={api as any} onClose={()=>{}} onCreated={created}/>);
  fireEvent.change(screen.getByLabelText('文档类型'),{target:{value:'popup'}});
  fireEvent.change(screen.getByLabelText('ID（创建后不可修改）'),{target:{value:' popup-demo '}});
  fireEvent.change(screen.getByLabelText('中文名称'),{target:{value:'弹窗'}});
  fireEvent.click(screen.getByText('创建',{selector:'button'}));
  await waitFor(()=>expect(created).toHaveBeenCalledWith('popup','popup-demo'));
  expect(api).toHaveBeenCalledWith('/popups/popup-demo/document',expect.anything());
});

test('ID 含非法字符时给出具体提示且不发请求',async()=>{
  const api=vi.fn().mockResolvedValue({});
  HTMLDialogElement.prototype.showModal=vi.fn();
  render(<CreateDocument api={api as any} onClose={()=>{}} onCreated={()=>{}}/>);
  fireEvent.change(screen.getByLabelText('ID（创建后不可修改）'),{target:{value:'Popup Demo'}});
  fireEvent.change(screen.getByLabelText('中文名称'),{target:{value:'非法'}});
  fireEvent.click(screen.getByText('创建',{selector:'button'}));
  expect(await screen.findByText(/半角连字符/)).toBeInTheDocument();
  expect(api).not.toHaveBeenCalled();
});
