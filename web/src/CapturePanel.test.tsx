import {render,screen,fireEvent} from '@testing-library/react';
import {test,expect,vi} from 'vitest';
import {CapturePanel} from './CapturePanel';

test('采集面板显示三种搜索模式与 OCR 配置',async()=>{
  const api=vi.fn().mockResolvedValue({});
  render(<CapturePanel api={api} task="demo"/>);
  expect(screen.getByText('外扩像素（默认80，允许0）')).toBeInTheDocument();
  expect(screen.getByRole('option',{name:'full-screen'})).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('采集模式'),{target:{value:'ocr-region'}});
  expect(screen.getByText('Python 正则')).toBeInTheDocument();
  expect(screen.getByText(/命名组默认值/)).toBeInTheDocument();
});
