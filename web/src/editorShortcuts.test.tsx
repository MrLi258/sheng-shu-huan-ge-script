import {expect,test} from 'vitest';
import {actionForEvent,defaultSettings,eventBinding,insertionTarget,reorderSelection,selectedRoots,settingsError,readSettings} from './editorShortcuts';
import {EditorHistory} from './editorHistory';
const key=(key:string,code='',extra:any={})=>({key,code,ctrlKey:false,shiftKey:false,altKey:false,metaKey:false,...extra});
test('默认、自定义、冲突和单字符开关',()=>{
 const defaults=defaultSettings();expect(actionForEvent(key('Delete'),defaults)?.id).toBe('delete');
 expect(actionForEvent(key('c','KeyC',{ctrlKey:true}),defaults)?.id).toBe('copy');
 expect(actionForEvent(key('!','Digit1',{shiftKey:true}),defaults)?.id).toBe('fit');
 expect(eventBinding(key('+','Equal',{shiftKey:true}))).toBe('Plus');
 expect(actionForEvent(key('?','Slash',{shiftKey:true}),{...defaults,singleKeys:false})).toBeUndefined();
 const custom={...defaults,bindings:{delete:['Alt+Shift+D']}};expect(actionForEvent(key('Delete'),custom)).toBeUndefined();
 expect(settingsError({...custom,bindings:{copy:['Mod+V']}})).toContain('已用于');
 expect(()=>readSettings('{"version":2}')).toThrow();expect(readSettings(JSON.stringify(custom))).toEqual(custom);
});
test('同层顺序、跨分支拒绝和准确插入',()=>{
 const raw={workflows:{main:{steps:[{id:'a',type:'noop'},{id:'b',type:'noop'},{id:'if',type:'if',then:[{id:'child',type:'noop'}],else:[]}]}}};
 expect(insertionTarget(raw,'main',[],['a','b']).index).toBe(2);
 expect(selectedRoots(raw,'main',['if','child'],true).map(x=>x.node.id)).toEqual(['if']);
 expect(()=>insertionTarget(raw,'main',[],['a','child'])).toThrow('共同容器');
 expect(reorderSelection(raw,'main',['a','b'],1).workflows.main.steps.map((n:any)=>n.id)).toEqual(['if','a','b']);
 expect(raw.workflows.main.steps[0].id).toBe('a');
});
test('跨文档历史、保存基线和字段输入合并',()=>{
 const history=new EditorHistory(),raw={workflows:{main:{steps:[]}}},doc={task_id:'a',revision:'1',raw,layout:{},yaml_text:''};history.load(doc);
 const field=document.createElement('input');history.record({raw,layout:{}},field);history.record({raw:{...raw,name:'x'},layout:{}},field);expect(history.past).toHaveLength(1);
 const changed={...doc,revision:'2',raw:{...raw,name:'changed'}};history.saved(changed);expect(history.dirty(changed.raw,{})).toBe(false);
 history.load({...doc,task_id:'b'});expect(history.past).toHaveLength(0);history.load(changed);expect(history.past).toHaveLength(1);
 const restored=history.travel({raw:changed.raw,layout:{}})!;expect(restored.raw).toEqual(raw);expect(history.dirty(raw,{})).toBe(true);
 history.load({...changed,revision:'external'});expect(history.past).toHaveLength(0);
});
