import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import {describe,it,expect,vi} from 'vitest';
import {OcrSearchEditor} from './OcrSearchEditor';

const recipe={
 id:'find-text',
 ocr:{preprocess:{grayscale:true,scale:2},minimum_confidence:0.8},
 regex:{pattern:'(?P<who>领取)',groups:{who:{output:'who_text',default:'x'}}},
};
const raw={variables:{who_text:{type:'string',default:''}}};
const node={id:'find',type:'ocr-search',recipe:'find-text',selection:{order:'top-to-bottom',index:0}};

describe('OcrSearchEditor',()=>{
 it('渲染配方、搜索区域与候选选择字段',()=>{
  render(<OcrSearchEditor node={{...node,recipe:''}} raw={raw} ocrRecipes={[recipe]} api={vi.fn() as any} onChange={vi.fn()}/>);
  expect(screen.getByLabelText('OCR 素材配方')).toBeInTheDocument();
  expect(screen.getByLabelText('搜索区域来源')).toHaveValue('full');
  expect(screen.getByLabelText('候选排序方式')).toHaveValue('top-to-bottom');
 });

 it('在设备当前画面测试并显示命中结果与标注图',async()=>{
  const api=vi.fn(async()=>({matched:true,count:3,hit_count:1,
   screen:'data:image/png;base64,AAAA',hits:[{text:'领取',groups:{who:'领取'}}]}));
  render(<OcrSearchEditor node={node} raw={raw} ocrRecipes={[recipe]} api={api as any} onChange={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button',{name:'在设备当前画面测试搜索'}));
  await waitFor(()=>expect(screen.getByText('检测到 3 个文字块，正则命中 1 个')).toBeInTheDocument());
  expect(screen.getByAltText('OCR 搜索结果标注')).toBeInTheDocument();
  expect(api).toHaveBeenCalledOnce();
 });
});
