import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {Recognize} from './Modules';

const upload=()=>fireEvent.change(screen.getByLabelText('上传本地图片'),{target:{files:[new File(['image'],'sample.png',{type:'image/png'})]}});

test('shows the fixed comparison image before recognition finishes',async()=>{
  const pending=new Promise(()=>{});
  const api:any=vi.fn((path:string)=>{
    if(path==='/tasks/demo')return Promise.resolve({revision:'r1',layout:{},raw:{templates:{entry:{threshold:.86}}}});
    if(path==='/assets/task/demo')return Promise.resolve({items:[]});
    if(path==='/catalog/scenes')return Promise.resolve([]);
    if(path==='/recognize')return pending;
    throw Error(path);
  });
  render(<Recognize api={api} task="demo"/>);
  await screen.findByRole('option',{name:'entry'});
  upload();
  await waitFor(()=>expect(screen.getByAltText('固定对比图片')).toHaveAttribute('src',expect.stringMatching(/^data:/)));
});

test('loads the selected OCR recipe and uses it for the first preview',async()=>{
  const recipe={ocr:{minimum_confidence:.67,preprocess:{grayscale:false,scale:4,threshold:'170',invert:true,color_filter:{enabled:true,r:245,g:220,b:80,tolerance:24,tolerance_r:20,tolerance_g:30,tolerance_b:25}}},regex:{pattern:'(?P<time>\\d+)',groups:{time:{output:'time_text',default:'0'}}}};
  const api:any=vi.fn((path:string)=>{
    if(path==='/tasks/demo')return Promise.resolve({revision:'r1',layout:{},raw:{templates:{}}});
    if(path==='/assets/task/demo')return Promise.resolve({items:[{file:'ocr/timer.yaml',name:'倒计时',recipe}]});
    if(path==='/catalog/scenes')return Promise.resolve([]);
    if(path==='/recognize')return Promise.resolve({ocr:{text:'12',confidence:.99,accepted:true,matched:true}});
    if(path==='/assets/task/demo/preview')return Promise.resolve({preview_token:'preview',conflicts:[]});
    if(path==='/assets/task/demo/commit')return Promise.resolve({});
    throw Error(path);
  });
  render(<Recognize api={api} task="demo"/>);
  await screen.findByRole('option',{name:'倒计时 · timer'});
  expect(screen.getByLabelText('Regex 模式')).toHaveValue('(?P<time>\\d+)');
  expect(screen.getByLabelText('灰度')).not.toBeChecked();
  expect(screen.getByLabelText('缩放')).toHaveValue(4);
  expect(screen.getByLabelText('二值化（none/otsu/0–255）')).toHaveValue('170');
  expect(screen.getByLabelText('反色')).toBeChecked();
  expect(screen.getByLabelText('启用 RGB 颜色过滤')).toBeChecked();
  expect(screen.getByLabelText('R')).toHaveValue(245);
  expect(screen.getByLabelText('G 容差')).toHaveValue(30);
  expect(screen.getByLabelText('置信度阈值')).toHaveValue('0.67');
  expect(screen.getByText('当前显示的是已保存配置')).toBeVisible();
  upload();
  await waitFor(()=>expect(api.mock.calls.some(([path]:any[])=>path==='/recognize')).toBe(true));
  const call=api.mock.calls.find(([path]:any[])=>path==='/recognize'),body=JSON.parse(call[1].body);
  expect(body.preprocess).toEqual(recipe.ocr.preprocess);
  expect(body.pattern).toBe(recipe.regex.pattern);
  expect(body.threshold).toBe(.67);
  expect(screen.getByRole('button',{name:'确认生效'})).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Regex 模式'),{target:{value:'(?P<time>\\d{2})'}});
  fireEvent.click(screen.getByRole('button',{name:'确认生效'}));
  await waitFor(()=>expect(api.mock.calls.some(([path]:any[])=>path==='/assets/task/demo/preview')).toBe(true));
  const preview=api.mock.calls.find(([path]:any[])=>path==='/assets/task/demo/preview'),parameters=JSON.parse(preview[1].body).parameters;
  expect(parameters.regex).toEqual({pattern:'(?P<time>\\d{2})'});
  expect(parameters.regex).not.toHaveProperty('groups');
});

test('switches between saved target settings and identifies runtime defaults',async()=>{
  const api:any=vi.fn((path:string)=>{
    if(path==='/scenes/scene.demo/document')return Promise.resolve({revision:'r1',layout:{},raw:{templates:{entry:{threshold:.73}}}});
    if(path==='/scenes/scene.demo/properties')return Promise.resolve({revision:'p1',raw:{anchors:[{file:'anchors/home.png',threshold:.91}]}});
    if(path==='/assets/scene/scene.demo')return Promise.resolve({items:[{file:'anchors/home.png',name:'主页'},{file:'ocr/plain.yaml',name:'普通 OCR',recipe:{ocr:{minimum_confidence:.82,preprocess:{scale:3}},regex:{pattern:''}}}]});
    if(path==='/catalog/scenes')return Promise.resolve([]);
    throw Error(path);
  });
  render(<Recognize api={api} task="scene.demo" documentKind="scene"/>);
  await screen.findByRole('option',{name:'普通 OCR · plain'});
  expect(screen.getByLabelText('置信度阈值')).toHaveValue('0.73');
  fireEvent.change(screen.getByLabelText('识别目标'),{target:{value:'anchor:anchors/home.png'}});
  expect(screen.getByLabelText('置信度阈值')).toHaveValue('0.91');
  fireEvent.change(screen.getByLabelText('识别目标'),{target:{value:'ocr:ocr/plain.yaml'}});
  expect(screen.getByLabelText('置信度阈值')).toHaveValue('0.82');
  expect(screen.getByLabelText('缩放')).toHaveValue(3);
  expect(screen.getByLabelText('二值化（none/otsu/0–255）')).toHaveValue('none');
  expect(screen.getByText(/未显式配置，使用运行时默认值：灰度、二值化、反色、RGB 颜色过滤/)).toBeVisible();
});
