import {render,screen,waitFor} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {SwipePresetPicker} from './SwipePresetPicker';

test('素材列表加载前后始终回显已保存的 swipe_source',async()=>{
 const source={file:'swipes/up.yaml',version:'old'},asset={file:'swipes/up.yaml',name:'向上滑动',kind:'swipe',swipe:{id:'up',version:'new',background:'swipes/up.png',start:{x:1,y:2},end:{x:3,y:4},duration_ms:500}};
 const api=vi.fn().mockResolvedValue({items:[asset]});
 render(<SwipePresetPicker api={api} kind="task" id="demo" node={{id:'swipe',start:asset.swipe.start,end:asset.swipe.end,duration_ms:500}} source={source} onApply={()=>{}} onDetach={()=>{}} onManage={()=>{}}/>);
 expect(screen.getByLabelText('滑动动作素材')).toHaveValue(source.file);
 expect(screen.getByText(/当前绑定：/).parentElement).toHaveTextContent(source.file);
 await waitFor(()=>expect(screen.getByText(/当前绑定：/).parentElement).toHaveTextContent('向上滑动 · up'));
 expect(screen.getByText(/素材版本已变化/)).toBeInTheDocument();
});

test('来源素材丢失时保留绑定文件并明确提示',async()=>{
 render(<SwipePresetPicker api={vi.fn().mockResolvedValue({items:[]})} kind="popup" id="notice" node={{id:'swipe'}} source={{file:'swipes/missing.yaml',version:'v'}} onApply={()=>{}} onDetach={()=>{}} onManage={()=>{}}/>);
 expect(screen.getByLabelText('滑动动作素材')).toHaveValue('swipes/missing.yaml');
 await waitFor(()=>expect(screen.getByText(/来源素材未找到；节点仍使用已保存参数/)).toBeInTheDocument());
});
