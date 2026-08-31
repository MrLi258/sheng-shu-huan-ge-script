import {render,screen,fireEvent} from '@testing-library/react';
import {test,expect,vi} from 'vitest';
import {FieldInput} from './FieldInput';
test('嵌套 target 参数全部可见且默认值可选',()=>{
 const change=vi.fn();const field:any={name:'target',label:'目标',type:'target',required:true,has_default:false,choices:[],variable_types:[],schema:{template:{type:'template',required:true},'selection.index':{type:'integer',default:0,minimum:0}}};
 render(<FieldInput field={field} value={{template:'entry'}} raw={{templates:{entry:{}}}} disabled={false} api={vi.fn()} onChange={change}/>);
 expect(screen.getByLabelText('template')).toHaveValue('entry');
 expect(screen.getByLabelText('template')).toHaveAttribute('aria-required','true');
 expect(screen.getByLabelText('template')).toHaveAccessibleDescription(/必填/);
 expect(screen.getByLabelText('selection.index')).toBeDisabled();
 fireEvent.click(screen.getByRole('checkbox'));
 expect(change).toHaveBeenCalledWith({template:'entry',selection:{index:0}});
});
