import {render,screen,fireEvent,waitFor,act} from '@testing-library/react';
import {test,expect,vi} from 'vitest';
import {CapturePanel} from './CapturePanel';

test('截图错误标注来源，重试清除，切换文档拒收旧响应',async()=>{
  let finish:(value:any)=>void=()=>{};
  const api:any=vi.fn().mockResolvedValue({});
  const view=render(<CapturePanel api={api} kind="scene" task="scene.home"/>);
  api.mockRejectedValueOnce(new Error('设备离线'));
  fireEvent.click(screen.getByText('ADB 截图'));
  await screen.findByText('截图失败：设备离线');
  api.mockResolvedValueOnce({image:'data:image/png;base64,AA=='});
  fireEvent.click(screen.getByText('ADB 截图'));
  await screen.findByAltText('采集截图');
  await waitFor(()=>expect(screen.queryByText('截图失败：设备离线')).not.toBeInTheDocument());
  api.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve}));
  fireEvent.click(screen.getByText('ADB 截图'));
  view.rerender(<CapturePanel api={api} kind="scene" task="scene.other"/>);
  await act(async()=>finish({image:'data:image/png;base64,OLD='}));
  expect(screen.queryByAltText('采集截图')).not.toBeInTheDocument();
});

test('采集面板显示三种搜索模式与 OCR 配置',async()=>{
  const api=vi.fn().mockResolvedValue({});
  render(<CapturePanel api={api} task="demo"/>);
  const review=screen.getByRole('complementary',{name:'生成差异与保存'});
  expect(review).toContainElement(screen.getByRole('button',{name:'生成差异预览'}));
  expect(screen.getByText('外扩像素（默认80，允许0）')).toBeInTheDocument();
  expect(screen.getByRole('option',{name:'full-screen'})).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('采集模式'),{target:{value:'ocr-region'}});
  expect(screen.getByText('Python 正则')).toBeInTheDocument();
  expect(screen.getByText(/命名组默认值/)).toBeInTheDocument();
});

test('键盘坐标沿用采集预览请求，拒绝无效矩形',async()=>{
  const api=vi.fn().mockResolvedValue({image:'data:image/png;base64,AA=='});
  render(<CapturePanel api={api} task="demo"/>);
  await screen.findByAltText('采集截图');
  const values=[100,100,180,140],labels=['左上 X','左上 Y','右下 X','右下 Y'];
  labels.forEach((label,i)=>fireEvent.change(screen.getByLabelText(label),{target:{value:values[i]}}));
  fireEvent.submit(screen.getByRole('form',{name:'坐标选区'}));
  fireEvent.click(screen.getByRole('button',{name:'生成差异预览'}));
  const previewImage=await screen.findByAltText('新模板');
  expect(screen.getByRole('button',{name:'确认保存此预览'}).compareDocumentPosition(previewImage)&Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  const call=api.mock.calls.find(([path])=>path==='/capture/task-template/preview');
  expect(call).toBeDefined();
  expect(JSON.parse(call![1].body)).toMatchObject({task:'demo',capture:{template_rect:values,region:values,search_mode:'padding',threshold:.97}});
  fireEvent.change(screen.getByLabelText('右下 X'),{target:{value:50}});
  fireEvent.submit(screen.getByRole('form',{name:'坐标选区'}));
  expect(screen.getByRole('alert')).toHaveTextContent('右下角大于左上角');
  expect(screen.getByText(/模板\/OCR坐标：100, 100, 180, 140/)).toBeInTheDocument();
});

test('模板坐标完成后立即执行只读 Match 复验',async()=>{
  const api:any=vi.fn((path:string)=>Promise.resolve(path==='/bootstrap'?{image:'data:image/png;base64,AA=='}:path.endsWith('/match')?{matches:[{rectangle:[100,100,180,140],center:[140,120],confidence:.99}],best_confidence:.99,search_region:[20,20,260,220],template_region:[100,100,180,140],matched:true,verification_source:'same-image'}:{}));
  render(<CapturePanel api={api} task="demo"/>);
  await screen.findByAltText('采集截图');
  for(const [label,value] of [['左上 X',100],['左上 Y',100],['右下 X',180],['右下 Y',140]] as const)fireEvent.change(screen.getByLabelText(label),{target:{value}});
  fireEvent.submit(screen.getByRole('form',{name:'坐标选区'}));
  await screen.findByLabelText('即时匹配结果');
  const call=api.mock.calls.find(([path]:[string])=>path==='/capture/task-template/match');
  expect(JSON.parse(call[1].body)).toMatchObject({template_rect:[100,100,180,140],threshold:.97,verification_source:'same-image'});
  expect(screen.getByText(/已命中 1 个候选/)).toBeInTheDocument();
});

test('OCR 成功后显示命名组，并只补齐缺失的默认值',async()=>{
  const api:any=vi.fn((path:string)=>Promise.resolve(path==='/bootstrap'?{image:'data:image/png;base64,AA=='}:{matched:true,groups:{remain:'3',total:'3'},resolved_groups:{remain:'3',total:'3'}}));
  render(<CapturePanel api={api} task="demo"/>);
  await screen.findByAltText('采集截图');
  fireEvent.change(screen.getByLabelText('采集模式'),{target:{value:'ocr-region'}});
  const values=[100,100,180,140],labels=['左上 X','左上 Y','右下 X','右下 Y'];
  labels.forEach((label,i)=>fireEvent.change(screen.getByLabelText(label),{target:{value:values[i]}}));
  fireEvent.submit(screen.getByRole('form',{name:'坐标选区'}));
  expect(await screen.findByText('remain')).toBeInTheDocument();
  expect(screen.getByText('total')).toBeInTheDocument();
  expect(screen.getByDisplayValue('{"remain":"0","total":"0"}')).toBeInTheDocument();
});
