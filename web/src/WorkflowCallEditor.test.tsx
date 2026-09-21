import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {describe,expect,it,vi} from 'vitest';
import {WorkflowCallEditor} from './WorkflowCallEditor';

describe('WorkflowCallEditor',()=>{
 it('selects popup workflows with an explicit document kind',async()=>{
  const api=vi.fn(async()=>[{document_kind:'task',task:'normal',workflow:'main'},{document_kind:'popup',task:'notice',task_name:'提示弹窗',workflow:'close',interface:{}}]);
  const changed=vi.fn();
  const {rerender}=render(<WorkflowCallEditor raw={{id:'caller',workflows:{main:{}}}} node={{id:'call',type:'call-workflow',workflow:''}} api={api as any} onChange={changed}/>);
  await waitFor(()=>expect(api).toHaveBeenCalled());
  fireEvent.change(screen.getByLabelText('目标文档类型'),{target:{value:'popup'}});
  const next=changed.mock.calls.at(-1)![0];
  rerender(<WorkflowCallEditor raw={{id:'caller',workflows:{main:{}}}} node={next} api={api as any} onChange={changed}/>);
  fireEvent.change(screen.getByLabelText('目标文档'),{target:{value:'notice'}});
  expect(changed.mock.calls.at(-1)![0]).toMatchObject({document_kind:'popup',task:'notice'});
 });
});
