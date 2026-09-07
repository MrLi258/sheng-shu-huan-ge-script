import {act,fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {App} from './App';

vi.stubGlobal('fetch',vi.fn((url:string)=>Promise.resolve({ok:true,text:()=>Promise.resolve(JSON.stringify(url.endsWith('/documents')?[{id:'demo',name:'演示',kind:'task'}]:url.includes('catalog/scenes')||url.includes('catalog/extensions')?[]:url.includes('catalog/nodes')?[{type:'sleep',label:'延时',category:'控制',description:'等待',fields:[{name:'seconds',label:'秒数',type:'float',required:false,has_default:true,default:0,description:'延时',choices:[],variable_types:[]}],children:[],scope:'workflow'}]:{task_id:'demo',kind:'task',revision:'x',yaml_text:'',raw:{variables:{remaining:{type:'integer',default:0}},user_parameters:{remaining:{variable:'remaining',label:'剩余次数'}},workflows:{main:{steps:[{id:'pause',type:'sleep',seconds:1}]}}},layout:{}}))})));

test('显示完整节点参数元数据',async()=>{
 render(<App/>);
 const node=await screen.findByText('pause',{selector:'b'});fireEvent.click(node);
 expect(await screen.findByText(/默认示例：0/)).toBeInTheDocument();
 expect(screen.getByLabelText('秒数',{exact:true})).toHaveAccessibleDescription(/秒数/);
 expect(screen.getByRole('button',{name:'工作流编辑器'})).toHaveAttribute('aria-current','page');
 expect(screen.getAllByRole('button',{name:'main'})[0]).toHaveAttribute('aria-pressed','true');
});

test('普通 Task main 标量可切换为无默认值方案状态变量',async()=>{
 render(<App/>);fireEvent.click(await screen.findByText('remaining · main · integer · 未使用'));
 expect(screen.getByLabelText('未引用').closest('details')).toHaveClass('is-unreferenced');
 expect(screen.getByLabelText('变量引用颜色使用说明')).toBeInTheDocument();
 fireEvent.click(screen.getByLabelText('方案状态（static）'));
 expect(screen.getByLabelText('方案状态（static）')).toBeChecked();
 expect(screen.getByText('未初始化：首次赋值前读取会失败。')).toBeVisible();
 expect(screen.queryByText('剩余次数')).not.toBeInTheDocument();
 fireEvent.click(screen.getByLabelText('提供启动默认值'));
 expect(screen.getByLabelText('提供启动默认值')).toBeChecked();
});

test('节点 ID 输入只在失焦时提交工作流修改',async()=>{
 render(<App/>);fireEvent.click(await screen.findByText('pause',{selector:'b'}));
 const input=screen.getByLabelText('节点 ID · 必填');
 fireEvent.change(input,{target:{value:'pause-renamed'}});
 expect(screen.getByText('pause',{selector:'b'})).toBeInTheDocument();
 expect(screen.getByText('已保存')).toBeInTheDocument();
 fireEvent.blur(input);
 expect(await screen.findByText('pause-renamed',{selector:'b'})).toBeInTheDocument();
 expect(screen.getByText('未保存')).toBeInTheDocument();
});

test('所有节点失败处理可直接选择，非默认策略显示节点徽标',async()=>{
 render(<App/>);fireEvent.click(await screen.findByText('pause',{selector:'b'}));
 const policy=screen.getByLabelText('执行失败后');
 expect(policy).toHaveValue('fail');
 fireEvent.change(policy,{target:{value:'skip-task'}});
 expect(await screen.findByText('跳过任务')).toBeInTheDocument();
 fireEvent.change(screen.getByLabelText('执行失败后'),{target:{value:'fail'}});
 expect(screen.queryByText('跳过任务')).not.toBeInTheDocument();
});

test('自动保存进行中点击手动保存会等待新版本再预览',async()=>{
 let finishAuto:(value:any)=>void=()=>{};const autoSaved=new Promise(resolve=>finishAuto=resolve),previews:any[]=[];let puts=0;
 const response=(body:any)=>Promise.resolve({ok:true,text:()=>Promise.resolve(JSON.stringify(body))});
 vi.mocked(fetch).mockImplementation((input:any,init:any={})=>{
  const url=String(input),method=init.method||'GET';
  if(url.endsWith('/documents'))return response([{id:'demo',name:'演示',kind:'task'}]) as any;
  if(url.includes('/catalog/nodes'))return response([{type:'sleep',label:'延时',category:'控制',description:'等待',fields:[{name:'seconds',label:'秒数',type:'float',required:false,has_default:true,default:0,description:'延时',choices:[],variable_types:[]}],children:[],scope:'workflow'}]) as any;
  if(method==='GET'&&url.endsWith('/tasks/demo'))return response({task_id:'demo',kind:'task',revision:'r1',yaml_text:'',raw:{variables:{},workflows:{main:{steps:[{id:'pause',type:'sleep',seconds:1}]}}},layout:{}}) as any;
  if(method==='POST'&&url.endsWith('/tasks/demo/preview')){const body=JSON.parse(init.body);previews.push(body);return response({preview_token:'p'+previews.length,yaml_text:body.yaml_text,changes:[]}) as any}
  if(method==='PUT'&&url.endsWith('/tasks/demo')){puts++;return (puts===1?autoSaved:Promise.resolve({task_id:'demo',revision:'r3',raw:{variables:{},workflows:{main:{steps:[{id:'pause',type:'sleep',seconds:2}]}}},layout:{}})).then((body:any)=>({ok:true,text:()=>Promise.resolve(JSON.stringify(body))})) as any}
  return response([]) as any;
 });
 render(<App/>);fireEvent.click(await screen.findByText('pause',{selector:'b'}));
 fireEvent.change(screen.getByLabelText('保存方式'),{target:{value:'auto'}});
 fireEvent.change(screen.getByLabelText('秒数',{exact:true}),{target:{value:'2'}});
 await waitFor(()=>expect(puts).toBe(1),{timeout:2000});
 fireEvent.click(screen.getByRole('button',{name:'校验并保存'}));
 await new Promise(resolve=>setTimeout(resolve,20));expect(previews).toHaveLength(1);
 await act(async()=>finishAuto({task_id:'demo',revision:'r2',raw:{variables:{},workflows:{main:{steps:[{id:'pause',type:'sleep',seconds:2}]}}},layout:{}}));
 await waitFor(()=>expect(previews).toHaveLength(2));
 expect(previews[1].source_revision).toBe('r2');
});
