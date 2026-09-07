import {fireEvent,render,screen} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {useState} from 'react';
import {ClickTargetEditor,cachedOcrClickErrors} from './ClickTargetEditor';

const raw={templates:{entry:{}},variables:{point:{type:'point'},text:{type:'string'}}};
test('已有模板目标映射为 Template 且切换 OCR 清理旧参数',()=>{
 const onChange=vi.fn();render(<ClickTargetEditor node={{id:'tap',type:'click',target:{template:'entry',selection:{index:2}}}} raw={raw} ocrRecipes={[{id:'confirm'}]} onChange={onChange}/>);
 expect(screen.getByLabelText('点击类型')).toHaveValue('template');expect(screen.getByLabelText('模板 ID')).toHaveValue('entry');expect(screen.queryByLabelText('OCR 配方 ID')).not.toBeInTheDocument();
 fireEvent.change(screen.getByLabelText('点击类型'),{target:{value:'ocr'}});
 expect(onChange).toHaveBeenCalledWith({id:'tap',type:'click',target:{ocr:''},condition:'accepted and matched'});
});

test('三类目标互斥且未知资源立即提示',()=>{
 const onChange=vi.fn();const {rerender}=render(<ClickTargetEditor node={{type:'click',target:{ocr:'missing'},condition:'accepted'}} raw={raw} ocrRecipes={[{id:'confirm'}]} onChange={onChange}/>);
 expect(screen.getByLabelText('OCR 配方 ID')).toHaveAttribute('aria-invalid','true');expect(screen.getByRole('alert')).toHaveTextContent('引用不存在');
 rerender(<ClickTargetEditor node={{type:'click',target:{template:'entry',ocr:'confirm'}}} raw={raw} ocrRecipes={[{id:'confirm'}]} onChange={onChange}/>);expect(screen.getByLabelText('点击类型')).toHaveValue('conflict');
 fireEvent.change(screen.getByLabelText('点击类型'),{target:{value:'variable'}});expect(onChange).toHaveBeenLastCalledWith({type:'click',target:{variable:''}});
});

test('OCR 点击条件允许 not 和自定义合法表达式',()=>{
 const onChange=vi.fn();render(<ClickTargetEditor node={{type:'click',target:{ocr:'confirm'},condition:'not matched'}} raw={raw} ocrRecipes={[{id:'confirm'}]} onChange={onChange}/>);
 expect(screen.getByLabelText('OCR 点击条件')).not.toHaveAttribute('aria-invalid');
 fireEvent.change(screen.getByLabelText('OCR 点击条件'),{target:{value:'accepted and not matched'}});
 expect(onChange).toHaveBeenCalledWith(expect.objectContaining({condition:'accepted and not matched'}));
});

test('候选 Match 类型在选择具体变量前保持选中',()=>{
 const matchRaw={...raw,variables:{...raw.variables,current:{type:'match'}}};
 function Harness(){const [node,setNode]=useState<any>({id:'tap',type:'click',target:{}});return <ClickTargetEditor node={node} raw={matchRaw} ocrRecipes={[]} onChange={setNode}/>}
 render(<Harness/>);
 fireEvent.change(screen.getByLabelText('点击类型'),{target:{value:'match'}});
 expect(screen.getByLabelText('点击类型')).toHaveValue('match');
 expect(screen.getByLabelText('候选 Match 变量')).toBeInTheDocument();
 fireEvent.change(screen.getByLabelText('候选 Match 变量'),{target:{value:'current'}});
 expect(screen.getByLabelText('候选 Match 变量')).toHaveValue('current');
});

test('关闭点击前重检后使用配方真实变量并显示前序缺失',()=>{
 const recipe={id:'confirm',ocr:{output:'confirm_raw',confidence_output:'confirm_confidence',accepted_output:'confirm_accepted'},regex:{matched_output:'confirm_matched',groups:{count:{output:'confirm_count'}}}};
 const cachedRaw={templates:{},variables:{confirm_raw:{type:'string'},confirm_confidence:{type:'float'},confirm_accepted:{type:'boolean'},confirm_matched:{type:'boolean'},confirm_count:{type:'string'}},workflows:{main:{steps:[{id:'tap',type:'click',target:{ocr:'confirm'},recheck_ocr:false,condition:'confirm_accepted and not confirm_matched'}]}}};
 const errors=cachedOcrClickErrors(cachedRaw,[recipe]);expect(errors[0]).toContain('confirm_accepted');
 const onChange=vi.fn();render(<ClickTargetEditor node={cachedRaw.workflows.main.steps[0]} raw={cachedRaw} ocrRecipes={[recipe]} warning={errors[0]} onChange={onChange}/>);
 expect(screen.getByLabelText('点击前重新 OCR 判断')).not.toBeChecked();
 expect(screen.getAllByText('confirm_count').length).toBeGreaterThan(0);expect(screen.getByRole('alert')).toHaveTextContent('前序节点未产生');
 fireEvent.click(screen.getByLabelText('点击前重新 OCR 判断'));
 expect(onChange).toHaveBeenCalledWith({id:'tap',type:'click',target:{ocr:'confirm'},condition:'accepted and matched'});
});

test('OCR 和 Regex 在同一路径前序执行时允许复用',()=>{
 const recipe={id:'confirm',ocr:{output:'raw',confidence_output:'confidence',accepted_output:'accepted'},regex:{matched_output:'matched',groups:{}}};
 const rawWithSource:any={workflows:{main:{steps:[{id:'read',type:'ocr',output:'raw',confidence_output:'confidence',accepted_output:'accepted'},{id:'check',type:'regex',matched_output:'matched',groups:{}},{id:'tap',type:'click',target:{ocr:'confirm'},recheck_ocr:false,condition:'accepted and not matched'}]}}};
  expect(cachedOcrClickErrors(rawWithSource,[recipe])).toEqual([]);
 rawWithSource.workflows.main.steps=[{id:'branch',type:'if',then:rawWithSource.workflows.main.steps.slice(0,2),else:[]},rawWithSource.workflows.main.steps[2]];
  expect(cachedOcrClickErrors(rawWithSource,[recipe])).toEqual([]);
 rawWithSource.workflows.main.steps=[rawWithSource.workflows.main.steps[1],rawWithSource.workflows.main.steps[0]];
 expect(cachedOcrClickErrors(rawWithSource,[recipe])).toHaveLength(1);
});

test('前序 while 内 OCR 和 Regex 允许保存并由运行时核对',()=>{
 const recipe={id:'confirm',ocr:{output:'raw',confidence_output:'confidence',accepted_output:'accepted'},regex:{matched_output:'matched',groups:{}}};
 const raw:any={workflows:{main:{steps:[{id:'loop',type:'while',body:[{id:'read',type:'ocr',output:'raw',confidence_output:'confidence',accepted_output:'accepted'},{id:'check',type:'regex',matched_output:'matched',groups:{}}]},{id:'tap',type:'click',target:{ocr:'confirm'},recheck_ocr:false,condition:'accepted and matched'}]}}};
 expect(cachedOcrClickErrors(raw,[recipe])).toEqual([]);
});

test('候选 Match 点击显示验证策略并使用规范半径字段',()=>{
 const onChange=vi.fn();const matchRaw={...raw,variables:{...raw.variables,current:{type:'match'}}};
 render(<ClickTargetEditor node={{id:'tap',type:'click',target:{variable:'current'},candidate_validation:'relocalize',candidate_relocalize_radius_pixels:18}} raw={matchRaw} ocrRecipes={[]} onChange={onChange}/>);
 expect(screen.getByLabelText('候选使用验证')).toHaveValue('relocalize');
 expect(screen.getByLabelText('重新定位半径（像素）')).toHaveValue(18);
 fireEvent.change(screen.getByLabelText('候选使用验证'),{target:{value:'none'}});
 expect(onChange).toHaveBeenLastCalledWith(expect.not.objectContaining({candidate_relocalize_radius_pixels:18}));
});
