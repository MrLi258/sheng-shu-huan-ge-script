import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,it,vi} from 'vitest';
import {DocumentManager} from './DocumentManager';

it('previews, confirms and restores documents through the shared manager',async()=>{
 const changed=vi.fn(async()=>{}),api=vi.fn(async(path:string,init?:RequestInit)=>{
  if(path==='/documents/trash')return [];
  if(path==='/documents/operations/preview')return {operation:'delete',items:[{kind:'popup',id:'old',file_count:2,bytes:1024}],blockers:[],can_commit:true,preview_token:'token'};
  if(path==='/documents/operations/commit')return {operation:'delete',count:1,trash:[]};
  throw Error(path);
 });
 render(<DocumentManager api={api as any} documents={[{id:'old',name:'旧弹窗',kind:'popup'}]} current={{id:'old',kind:'popup'}} dirty={false} initialCurrent onClose={()=>{}} onChanged={changed}/>);
 fireEvent.click(screen.getByRole('button',{name:'删除所选（1）',hidden:true}));
 await screen.findByRole('region',{name:'文档操作预览',hidden:true});
 fireEvent.click(screen.getByRole('button',{name:'确认移入回收站',hidden:true}));
 await waitFor(()=>expect(changed).toHaveBeenCalledWith('delete',expect.any(Array)));
 expect(api).toHaveBeenCalledWith('/documents/operations/commit',expect.objectContaining({method:'POST'}));
});

it('does not allow deleting the current dirty document',async()=>{
 const api=vi.fn(async()=>[]);
 render(<DocumentManager api={api as any} documents={[{id:'old',name:'旧任务',kind:'task'}]} current={{id:'old',kind:'task'}} dirty initialCurrent onClose={()=>{}} onChanged={async()=>{}}/>);
 expect(screen.getByRole('button',{name:'删除所选（1）',hidden:true})).toBeDisabled();
 expect(screen.getByText(/当前选中文档有未保存草稿/)).toBeInTheDocument();
});
