import {fireEvent,render,screen} from '@testing-library/react';
import {expect,test,vi} from 'vitest';
import {MatchTargetEditor} from './MatchTargetEditor';
import {OcrRegionEditor} from './OcrRegionEditor';

test('within Match and OCR Match region expose candidate validation',()=>{
 const onChange=vi.fn(),raw={templates:{entry:{}},variables:{candidate:{type:'match'},out:{type:'match'}}};
 render(<MatchTargetEditor node={{id:'m',type:'match',output:'out',target:{template:'entry',within:{match:'candidate'}}}} raw={raw} onChange={onChange} onMode={()=>{}}/>);
 expect(screen.getByLabelText('候选使用验证')).toHaveValue('recheck');
 fireEvent.change(screen.getByLabelText('候选使用验证'),{target:{value:'relocalize'}});
 expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({candidate_validation:'relocalize',candidate_relocalize_radius_pixels:24}));
});

test('OCR Match region exposes the same validation policy',()=>{
 const onChange=vi.fn(),raw={variables:{candidate:{type:'match'}}};
 render(<OcrRegionEditor node={{id:'ocr',type:'ocr',region:{match:'candidate'}}} raw={raw} onChange={onChange}/>);
 expect(screen.getByLabelText('候选使用验证')).toHaveValue('recheck');
 fireEvent.change(screen.getByLabelText('候选使用验证'),{target:{value:'none'}});
 expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({candidate_validation:'none'}));
});
