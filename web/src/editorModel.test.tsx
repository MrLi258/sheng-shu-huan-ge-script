import {expect,test} from 'vitest';
import {copyNodes,moveNodes,removeNodes,scopeSteps,validateStructure,variableNameError,walkNodes} from './editorModel';
const task=()=>({workflows:{main:{steps:[{id:'loop',type:'while',body:[{id:'branch',type:'if',then:[{id:'stop',type:'break'}],else:[]}],max_iterations:3,max_duration_seconds:4},{id:'pause',type:'sleep',seconds:1}]}},variables:{}});
test('复制嵌套节点分配全局唯一 ID，不修改原任务',()=>{const raw=task();const result=copyNodes(raw,'main',[],['loop']);expect(walkNodes(result).length).toBe(7);expect(new Set(walkNodes(result).map(x=>x.node.id)).size).toBe(7);expect(walkNodes(raw)).toHaveLength(4)});
test('跨容器移动不允许移动父节点到自己内部',()=>{expect(()=>moveNodes(task(),'main',[],['loop'],'main',[{nodeId:'loop',child:'body'}])).toThrow();const result=moveNodes(task(),'main',[],['pause'],'main',[{nodeId:'loop',child:'body'}]);expect(scopeSteps(result,'main',[])).toHaveLength(1);expect(scopeSteps(result,'main',[{nodeId:'loop',child:'body'}])).toHaveLength(2)});
test('禁止把 break 移出循环，删除只影响指定节点',()=>{expect(()=>moveNodes(task(),'main',[{nodeId:'loop',child:'body'},{nodeId:'branch',child:'then'}],['stop'],'main',[])).toThrow('break/continue 只能放在循环内');expect(walkNodes(removeNodes(task(),['pause']))).toHaveLength(3)});
test('变量名在创建前拒绝非法字符和表达式保留字',()=>{expect(variableNameError('if-smelt')).toContain('下划线');expect(variableNameError('if')).toContain('保留字');expect(variableNameError('true')).toContain('保留字');expect(variableNameError('if_smelt')).toBe('')});
test('validateStructure 校验 expected_popups 局域弹窗',()=>{
 const base=()=>({workflows:{main:{steps:[]},'dismiss-congrats':{steps:[]}},variables:{}});
 expect(validateStructure({...base(),expected_popups:{'congrats-popup':{anchors:[{file:'a.png'}],dismiss_workflow:'dismiss-congrats'}}})).toHaveLength(0);
 expect(validateStructure({...base(),expected_popups:[]})).toContain('expected_popups: 必须是映射');
 expect(validateStructure({...base(),expected_popups:{'BadId':{anchors:[{file:'a.png'}],dismiss_workflow:'main'}}})).toContain('expected_popups.BadId: id 必须为 kebab-case');
 expect(validateStructure({...base(),expected_popups:{'congrats-popup':{anchors:[],dismiss_workflow:'main'}}})).toContain('expected_popups.congrats-popup: anchors 不能为空');
 expect(validateStructure({...base(),expected_popups:{'congrats-popup':{anchors:[{}],dismiss_workflow:'main'}}})).toContain('expected_popups.congrats-popup.anchors[0].file 不能为空');
 expect(validateStructure({...base(),expected_popups:{'congrats-popup':{anchors:[{file:'a.png'}]}}})).toContain('expected_popups.congrats-popup: dismiss_workflow 必填');
 expect(validateStructure({...base(),expected_popups:{'congrats-popup':{anchors:[{file:'a.png'}],dismiss_workflow:'nope'}}})).toContain('expected_popups.congrats-popup: dismiss_workflow 必须引用本任务已声明的工作流');
});
