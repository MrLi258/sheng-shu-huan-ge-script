export type ActionId = 'delete'|'copy'|'cut'|'paste'|'duplicate'|'undo'|'redo'|'selectAll'|'cancel'|'save'|'search'|'edit'|'rename'|'add'|'up'|'down'|'fit'|'fitSelection'|'actualSize'|'zoomIn'|'zoomOut'|'help'|'expand'|'collapse'|'details'|'hideDetails';
export type ActionDefinition={id:ActionId;name:string;group:string;keys:string[];repeat?:boolean};
export const isMac=()=>/Mac|iPhone|iPad/.test(navigator.platform);
export const actions:ActionDefinition[]=[
  {id:'delete',name:'删除所选',group:'编辑',keys:['Delete','Backspace']},
  {id:'copy',name:'复制',group:'编辑',keys:['Mod+C']},
  {id:'cut',name:'剪切',group:'编辑',keys:['Mod+X']},
  {id:'paste',name:'粘贴',group:'编辑',keys:['Mod+V']},
  {id:'duplicate',name:'创建副本',group:'编辑',keys:['Mod+D']},
  {id:'undo',name:'撤销',group:'编辑',keys:['Mod+Z']},
  {id:'redo',name:'重做',group:'编辑',keys:['Mod+Shift+Z',...(isMac()?[]:['Ctrl+Y'])]},
  {id:'selectAll',name:'全选',group:'选择',keys:['Mod+A']},
  {id:'cancel',name:'取消选择',group:'选择',keys:['Escape']},
  {id:'save',name:'校验并保存',group:'文档',keys:['Mod+S']},
  {id:'search',name:'查找节点',group:'导航',keys:['Mod+F']},
  {id:'edit',name:'编辑节点属性',group:'编辑',keys:['Enter']},
  {id:'rename',name:'修改节点 ID',group:'编辑',keys:['F2']},
  {id:'add',name:'添加节点',group:'编辑',keys:['Mod+Enter']},
  {id:'up',name:'步骤上移',group:'结构',keys:['Alt+ArrowUp'],repeat:true},
  {id:'down',name:'步骤下移',group:'结构',keys:['Alt+ArrowDown'],repeat:true},
  {id:'fit',name:'适应画布',group:'视图',keys:['Shift+1']},
  {id:'fitSelection',name:'定位所选',group:'视图',keys:['Shift+2']},
  {id:'actualSize',name:'100% 倍率',group:'视图',keys:['0']},
  {id:'zoomIn',name:'放大',group:'视图',keys:['Plus','='],repeat:true},
  {id:'zoomOut',name:'缩小',group:'视图',keys:['-'],repeat:true},
  {id:'help',name:'快捷键',group:'帮助',keys:['?']},
  {id:'expand',name:'展开所选结构',group:'结构',keys:[]},
  {id:'collapse',name:'折叠所选结构',group:'结构',keys:[]},
  {id:'details',name:'展开全部详情',group:'视图',keys:[]},
  {id:'hideDetails',name:'折叠全部详情',group:'视图',keys:[]},
];
export type ShortcutSettings={version:1;singleKeys:boolean;bindings:Partial<Record<ActionId,string[]>>};
export const settingsKey='workbench-shortcuts-v1';
export const defaultSettings=():ShortcutSettings=>({version:1,singleKeys:true,bindings:{}});
export const bindings=(settings:ShortcutSettings,id:ActionId)=>settings.bindings[id]??actions.find(a=>a.id===id)!.keys;

type KeyEvent=Pick<KeyboardEvent,'key'|'code'|'ctrlKey'|'metaKey'|'shiftKey'|'altKey'>;
export function eventBinding(e:KeyEvent){
  let key=e.key===' '?'Space':e.key==='+'?'Plus':e.key.length===1?e.key.toUpperCase():e.key;
  if(['Control','Meta','Alt','Shift','Dead','Unidentified','Process'].includes(key))return '';
  // Shift+digits are stable even when the keyboard produces punctuation (e.g. ! or @).
  if(e.shiftKey&&/^Digit[0-9]$/.test(e.code))key=e.code.slice(-1);
  const implicitShift=['Plus','?'].includes(key);
  return [...(e.ctrlKey?['Ctrl']:[]),...(e.metaKey?['Meta']:[]),...(e.altKey?['Alt']:[]),...(e.shiftKey&&!implicitShift?['Shift']:[]),key].join('+');
}
export const physicalBinding=(binding:string)=>binding.replace('Mod',isMac()?'Meta':'Ctrl');
export const displayBinding=(binding:string)=>binding.replace('Mod',isMac()?'Cmd':'Ctrl').replace('Meta','Cmd').replace('Plus','+').replace('ArrowUp','↑').replace('ArrowDown','↓').replace('Escape','Esc');
export function actionForEvent(e:KeyEvent,settings:ShortcutSettings){
  const key=eventBinding(e);
  if(!settings.singleKeys&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&e.key.length===1)return;
  return actions.find(a=>bindings(settings,a.id).some(k=>physicalBinding(k)===key));
}
export function bindingError(value:string){
  if(!value)return '';
  const parts=physicalBinding(value).split('+'),key=parts.at(-1)!;
  if(!key||['Ctrl','Meta','Alt','Shift'].includes(key))return '不能只绑定修饰键';
  if(parts.slice(0,-1).some(k=>!['Ctrl','Meta','Alt','Shift'].includes(k))||new Set(parts).size!==parts.length)return '组合键格式无效';
  if(!/^(?:[A-Z0-9]|F[1-9]|F1[0-2]|Delete|Backspace|Enter|Escape|Space|Arrow(?:Up|Down|Left|Right)|Plus|[=?\-])$/.test(key))return '不支持的按键';
  if(key==='Space'||key==='Escape'||key.startsWith('Arrow')&&parts.length===1)return '此按键保留给平移、退出或键盘导航';
  if(key==='F5'||key==='F12'||parts.includes('Alt')&&['F4','ArrowLeft','ArrowRight'].includes(key)||parts.length===2&&parts[0]==='Alt'&&key==='D'||parts.some(k=>['Ctrl','Meta'].includes(k))&&['L','W','R','T','N','Q'].includes(key))return '此组合键保留给浏览器或系统';
  return '';
}
export function settingsError(settings:ShortcutSettings){
  const used=new Map<string,string>();
  for(const action of actions){
    for(const binding of bindings(settings,action.id)){
      const error=action.id==='cancel'&&binding==='Escape'?'':bindingError(binding);
      if(error)return error;
      const normalized=physicalBinding(binding),previous=used.get(normalized);
      if(previous)return `${displayBinding(binding)} 已用于「${previous}」`;
      used.set(normalized,action.name);
    }
  }
  return '';
}
export function readSettings(text:string|null):ShortcutSettings{
  if(!text)return defaultSettings();
  const value=JSON.parse(text);
  if(value.version!==1||typeof value.singleKeys!=='boolean'||!value.bindings||typeof value.bindings!=='object'||Array.isArray(value.bindings))throw Error('快捷键配置损坏，已恢复默认');
  for(const [id,keys]of Object.entries(value.bindings))if(!actions.some(a=>a.id===id)||!Array.isArray(keys)||keys.length>2||keys.some(k=>typeof k!=='string'))throw Error('快捷键配置损坏，已恢复默认');
  if(settingsError(value))throw Error('快捷键配置冲突，已恢复默认');
  return value;
}

export function selectedRoots(raw:any,workflow:string,ids:string[],sameScope=false){
  const entries=walkNodes(raw).filter(x=>x.workflow===workflow&&ids.includes(x.node.id)&&!x.scope.some(p=>ids.includes(p.nodeId)));
  if(sameScope&&new Set(entries.map(x=>JSON.stringify(x.scope))).size>1)throw Error('跨分支操作请选择共同容器或明确的插入点');
  return entries;
}
import {walkNodes,scopeSteps,type Scope} from './editorModel';
export function insertionTarget(raw:any,workflow:string,scope:Scope,ids:string[]){
  const roots=selectedRoots(raw,workflow,ids,true);
  const target=roots.at(-1);
  return target?{scope:target.scope,index:scopeSteps(raw,workflow,target.scope).findIndex(n=>n.id===target.node.id)+1}:{scope,index:scopeSteps(raw,workflow,scope).length};
}
export function reorderSelection(raw:any,workflow:string,ids:string[],direction:number){
  const roots=selectedRoots(raw,workflow,ids,true);
  if(!roots.length)return raw;
  const next=structuredClone(raw),steps=scopeSteps(next,workflow,roots[0].scope),indices=roots.map(x=>steps.findIndex(n=>n.id===x.node.id));
  if(indices.some((n,i)=>i>0&&n!==indices[i-1]+1))throw Error('步骤排序请选择同层连续节点');
  const first=indices[0],last=indices.at(-1)!;
  if(direction<0&&first===0||direction>0&&last===steps.length-1)return raw;
  const moved=steps.splice(first,indices.length);steps.splice(first+direction,0,...moved);return next;
}
