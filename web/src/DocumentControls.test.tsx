import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {test,expect,vi} from 'vitest';
import {SceneSettings} from './DocumentControls';
import {CapturePanel} from './CapturePanel';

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
  expect([...parent.querySelectorAll('option')].map(o=>o.value)).toEqual(['','scene.home']);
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
