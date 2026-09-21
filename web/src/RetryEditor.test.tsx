import {fireEvent,render,screen} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {RetryEditor} from './RetryEditor';

test('Click 重试可选配置点击后成功条件且旧配置保持空',()=>{
 const change=vi.fn();render(<RetryEditor node={{type:'click',target:{template:'close-button'},retry:{max_retries:3,interval_seconds:1}}} onChange={change}/>);
 expect(screen.getByLabelText('点击后成功条件')).toHaveValue('');
 fireEvent.change(screen.getByLabelText('点击后成功条件'),{target:{value:'not matches("close")'}});
 expect(change).toHaveBeenCalledWith({max_retries:3,interval_seconds:1,success_condition:'not matches("close")'});
 fireEvent.click(screen.getByRole('button',{name:'填入“close-button 消失”'}));
 expect(change).toHaveBeenLastCalledWith({max_retries:3,interval_seconds:1,success_condition:'not matches("close-button")'});
});
