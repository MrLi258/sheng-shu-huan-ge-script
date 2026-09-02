import {render,screen,fireEvent,within} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {ParameterForm,UserParameterEditor} from './ParameterForm';
import {AutomationEditor} from './AutomationEditor';

it('必填无默认参数保持未选，不偷偷注入变量默认值',()=>{
  const onChange=vi.fn();
  render(<ParameterForm raw={{variables:{level:{type:'integer',default:0}},user_parameters:{potion:{variable:'level',label:'药水',required:true,choices:[1,2,3]}}}} value={{}} onChange={onChange}/>);
  expect((screen.getByLabelText('药水') as HTMLSelectElement).value).toBe('');
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('药水'),{target:{value:'2'}});
  expect(onChange).toHaveBeenCalledWith({potion:2});
});


it('非法任务不阻断其他任务，已选非法任务可取消但不能再次勾选',async()=>{
 const api=vi.fn(async(path:string)=>{
  if(path==='/automation')return {revision:'r1',raw:{schema_version:2,profiles:{default:{mode:'once',routine:[{task:'broken',enabled:true,priority:10}],enabled_interrupts:[]}}}};
  if(path==='/popups')return [];
  if(path==='/tasks')return [{id:'valid'},{id:'broken'}];
  if(path==='/tasks/valid')return {task_id:'valid',raw:{name:'正常任务'}};
  throw Error('schema_version 必须为 2');
 });
 render(<AutomationEditor api={api as any}/>);
 const valid=await screen.findByRole('checkbox',{name:'正常任务'});
 expect(valid).not.toBeDisabled();
 expect(screen.getByText(/schema_version 必须为 2/)).toBeVisible();
 const broken=screen.getByRole('checkbox',{name:'broken'});
 expect(broken).toBeChecked();expect(broken).not.toBeDisabled();
 fireEvent.click(broken);expect(broken).not.toBeChecked();expect(broken).toBeDisabled();
 fireEvent.click(valid);expect(valid).toBeChecked();
 expect(api.mock.calls.every(([path])=>!path.includes('preview'))).toBe(true);
});

it('创建方案显示明确校验，优先级延迟排序且弹窗只选择可运行项',async()=>{
 const api=vi.fn(async(path:string)=>{
  if(path==='/automation')return {revision:'r1',raw:{schema_version:2,profiles:{default:{name:'默认方案',mode:'once',routine:[{task:'a',enabled:true,priority:10},{task:'b',enabled:true,priority:20}],enabled_interrupts:[]}}}};
  if(path==='/tasks')return [{id:'a'},{id:'b'}];
  if(path==='/tasks/a')return {task_id:'a',raw:{name:'任务 A',variables:{},user_parameters:{}}};
  if(path==='/tasks/b')return {task_id:'b',raw:{name:'任务 B',variables:{},user_parameters:{}}};
  if(path==='/popups')return [{id:'ready',name:'可用弹窗',runnable:true,reason:null},{id:'draft',name:'草稿弹窗',runnable:false,reason:'缺少处理工作流'}];
  throw Error(path);
 });
 const {container}=render(<AutomationEditor api={api as any}/>);
 await screen.findByRole('checkbox',{name:'任务 A'});
 expect(screen.getByLabelText('轮次冷却秒数')).toHaveValue(30);
 fireEvent.change(screen.getByLabelText('轮次冷却秒数'),{target:{value:'1'}});
 expect(screen.getByLabelText('轮次冷却秒数')).toHaveValue(1);
 fireEvent.change(screen.getByLabelText('编辑执行方案'),{target:{value:'__new__'}});
 fireEvent.change(screen.getByLabelText('新方案 ID'),{target:{value:'中文'}});
 expect(screen.getByText('方案 ID 只能使用小写字母、数字和短横线')).toBeVisible();
 fireEvent.change(screen.getByLabelText('新方案 ID'),{target:{value:'daily-round'}});
 fireEvent.change(screen.getByLabelText('新方案名称'),{target:{value:'每日轮询'}});
 expect(screen.getByLabelText('编辑执行方案')).toHaveValue('__new__');
 expect(screen.getByLabelText('新方案名称')).toHaveValue('每日轮询');
 fireEvent.change(screen.getByLabelText('编辑执行方案'),{target:{value:'default'}});
 fireEvent.click(screen.getByText('方案弹窗白名单'));
 const popupSection=screen.getByText('方案弹窗白名单').closest('details')!;
 expect(within(popupSection).getByRole('checkbox',{name:/草稿弹窗/})).toBeDisabled();
 fireEvent.click(within(popupSection).getByRole('button',{name:'全选全部'}));
 expect(within(popupSection).getByRole('checkbox',{name:/可用弹窗/})).toBeChecked();
 expect([...container.querySelectorAll('.scheduler-task > legend')].map(node=>node.textContent)).toEqual(['任务 B','任务 A']);
 const priority=screen.getByLabelText('a 优先级');fireEvent.change(priority,{target:{value:'30'}});
 expect([...container.querySelectorAll('.scheduler-task > legend')].map(node=>node.textContent)).toEqual(['任务 B','任务 A']);
 fireEvent.blur(priority);
 expect([...container.querySelectorAll('.scheduler-task > legend')].map(node=>node.textContent)).toEqual(['任务 A','任务 B']);
});

it('方案状态变量不能公开为用户参数',()=>{
 const onChange=vi.fn();
 render(<UserParameterEditor raw={{variables:{normal:{type:'integer',default:0},state:{type:'integer',static:true}},user_parameters:{}}} onChange={onChange}/>);
 const choices=within(screen.getByLabelText('公开变量')).getAllByRole('option').map(option=>option.textContent);
 expect(choices).toEqual(['选择标量变量','normal']);
});
