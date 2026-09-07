import {describe,expect,test} from 'vitest';
import {deleteWorkflow,renameWorkflow,workflowNameError} from './editorModel';

const document=()=>({id:'demo',workflows:{main:{steps:[{id:'call-local',type:'call-workflow',workflow:'old-name'}]},'old-name':{steps:[{id:'done',type:'noop'}]}}});

describe('工作流管理',()=>{
 test('名称创建前使用 Loader 相同的 kebab-case 规则',()=>{
  expect(workflowNameError('purchase_boss_go_times')).toContain('连字符');
  expect(workflowNameError('purchase-boss-go-times')).toBe('');
 });
 test('重命名同步本地调用且不修改原草稿',()=>{
  const raw=document(),next=renameWorkflow(raw,'old-name','new-name');
  expect(next.workflows['new-name']).toBeDefined();
  expect(next.workflows['old-name']).toBeUndefined();
  expect(next.workflows.main.steps[0].workflow).toBe('new-name');
  expect(raw.workflows['old-name']).toBeDefined();
 });
 test('被引用的工作流不能删除；main 始终受保护',()=>{
  expect(()=>deleteWorkflow(document(),'old-name')).toThrow('call-local');
  expect(()=>deleteWorkflow(document(),'main')).toThrow('main 工作流不能删除');
 });
});
