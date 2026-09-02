import {describe,it,expect} from 'vitest';
import {applyInterface,visibleVariables,localVariables} from './workflowContract';
describe('function contract application',()=>{
 it('synchronizes every return without inventing values and retains void returns',()=>{
  const raw={variables:{outer:{type:'integer'}},workflows:{main:{steps:[]},part:{steps:[{id:'if',type:'if',then:[{id:'early',type:'return',value:{outputs:{ok:'local'}}}],else:[]}]}}};
  const next=applyInterface(raw,'part',{outputs:{ok:{type:'boolean'},second:{type:'integer'}}});
  expect(next.workflows.part.steps).toHaveLength(2);
  expect(next.workflows.part.steps[0].then[0].value.outputs).toEqual({ok:'local',second:''});
  expect(applyInterface(next,'part',next.workflows.part.interface).workflows.part.steps).toHaveLength(2);
  const empty=applyInterface(next,'part',{outputs:{}});
  expect(empty.workflows.part.steps).toHaveLength(2);
  expect(empty.workflows.part.steps[1].value.outputs).toEqual({});
  expect(raw.workflows.part.steps).toHaveLength(1);
 });
 it('does not append unreachable returns',()=>{
  expect(()=>applyInterface({workflows:{main:{steps:[{id:'fail',type:'fail'}]}}},'main',{outputs:{x:{type:'integer'}}})).toThrow('可达');
 });
 it('keeps main variables out of child scope and creates local declarations',()=>{
  const raw:any={variables:{outer:{type:'integer'}},workflows:{main:{},part:{}}};
  localVariables(raw,'part').inner={type:'point'};
  expect(visibleVariables(raw,'part')).toEqual({inner:{type:'point'}});
  expect(visibleVariables(raw,'main')).toEqual({outer:{type:'integer'}});
 });
});
