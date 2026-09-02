import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {Recognize} from './Modules';

test('shows the fixed comparison image before recognition finishes',async()=>{
  const pending=new Promise(()=>{});
  const api:any=vi.fn((path:string)=>{
    if(path==='/tasks/demo')return Promise.resolve({revision:'r1',layout:{},raw:{templates:{entry:{threshold:.86}}}});
    if(path==='/assets/task/demo')return Promise.resolve({items:[]});
    if(path==='/recognize')return pending;
    throw Error(path);
  });
  render(<Recognize api={api} task="demo"/>);
  await screen.findByRole('option',{name:'entry'});
  fireEvent.change(screen.getByLabelText('上传本地图片'),{target:{files:[new File(['image'],'sample.png',{type:'image/png'})]}});
  await waitFor(()=>expect(screen.getByAltText('固定对比图片')).toHaveAttribute('src',expect.stringMatching(/^data:/)));
});
