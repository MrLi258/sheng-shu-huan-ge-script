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

test('OCR 点击目标从当前文档配方中选择',()=>{
 const change=vi.fn();const field:any={name:'target',label:'目标',type:'target',required:true,has_default:false,choices:[],variable_types:[],schema:{ocr:{type:'ocr-recipe',required:true}}};
 render(<FieldInput field={field} value={{ocr:'confirm'}} raw={{__ocrRecipes:[{id:'confirm'},{id:'reward'}]}} disabled={false} api={vi.fn()} onChange={change}/>);
 expect(screen.getByLabelText('ocr')).toHaveValue('confirm');
 fireEvent.change(screen.getByLabelText('ocr'),{target:{value:'reward'}});
 expect(change).toHaveBeenCalledWith({ocr:'reward'});
});
