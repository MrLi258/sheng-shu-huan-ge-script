import {render,screen,fireEvent} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {ParameterForm,AutomationEditor} from './ParameterForm';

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
  if(path==='/automation')return {revision:'r1',raw:{profiles:{default:{mode:'once',routine:[{task:'broken',enabled:true}],enabled_interrupts:[]}}}};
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
