import {fireEvent,render,screen} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {EditableCombobox} from './EditableCombobox';

test('资源组合框支持候选和手工输入并标记未知引用',()=>{
 const onChange=vi.fn();const {rerender}=render(<EditableCombobox label="资源" value="entry" options={[{value:'entry',label:'入口 · entry'},'reward']} onChange={onChange}/>);
 const input=screen.getByLabelText('资源');expect(input).toHaveAttribute('list');expect(input).not.toHaveAttribute('aria-invalid');fireEvent.change(input,{target:{value:'reward'}});expect(onChange).toHaveBeenCalledWith('reward');
 rerender(<EditableCombobox label="资源" value="missing" options={['entry']} onChange={onChange}/>);expect(screen.getByLabelText('资源')).toHaveAttribute('aria-invalid','true');expect(screen.getByRole('alert')).toBeInTheDocument();
});
