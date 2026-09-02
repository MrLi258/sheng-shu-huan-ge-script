import {useEffect,useRef,useState,type ReactNode,type RefObject} from 'react';
import {actions,actionForEvent,bindings,bindingError,defaultSettings,displayBinding,eventBinding,readSettings,settingsError,settingsKey,type ActionId,type ShortcutSettings} from './editorShortcuts';

export function EditorDialog({title,onClose,children}:{title:string;onClose:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{const previous=document.activeElement as HTMLElement|null;ref.current?.showModal();return()=>{previous?.isConnected&&previous.focus()}},[]);
  return <dialog ref={ref} aria-label={title} className="editor-dialog" onCancel={onClose}><header><h2>{title}</h2><button type="button" aria-label="关闭" onClick={onClose}>×</button></header>{children}</dialog>;
}

function ShortcutDialog({settings,onChange,onClose}:{settings:ShortcutSettings;onChange:(s:ShortcutSettings)=>void;onClose:()=>void}){
  const [search,setSearch]=useState(''),[error,setError]=useState('');
  function change(id:ActionId,keys:string[]){const next={...settings,bindings:{...settings.bindings,[id]:keys}},problem=settingsError(next);if(problem)setError(problem);else{setError('');onChange(next)}}
  return <EditorDialog title="快捷键设置" onClose={onClose}><p>仅在编辑画布生效；输入框保留文字编辑快捷键。Esc 退出弹窗、Tab 导航和 Space 临时平移为固定交互。</p>
    <div className="actions"><input aria-label="搜索快捷键" placeholder="搜索操作或分类" value={search} onChange={e=>setSearch(e.target.value)}/><button onClick={()=>{setError('');onChange(defaultSettings())}}>恢复全部默认</button></div>
    <label><input type="checkbox" checked={settings.singleKeys} onChange={e=>onChange({...settings,singleKeys:e.target.checked})}/>启用单字符快捷键</label>
    <p role="alert">{error}</p><div className="shortcut-list">{actions.filter(a=>(a.name+a.group).includes(search)).map(a=><div className="shortcut-row" key={a.id}><span><small>{a.group}</small><b>{a.name}</b></span>{[0,1].map(index=><input key={index} aria-label={a.name+(index?'备用快捷键':'主快捷键')} placeholder="点击后按键" readOnly value={displayBinding(bindings(settings,a.id)[index]||'')} onKeyDown={e=>{
      if(e.key==='Tab'||e.key==='Escape')return;e.preventDefault();e.stopPropagation();if(e.nativeEvent.isComposing)return;
      const key=eventBinding(e.nativeEvent);if(!key)return;const problem=bindingError(key);if(problem){setError(problem);return}
      const keys=[...bindings(settings,a.id)];keys[index]=key;change(a.id,keys.filter(Boolean));
    }}/>) }<button onClick={()=>change(a.id,[])}>停用</button><button onClick={()=>{const next={...settings,bindings:{...settings.bindings}};delete next.bindings[a.id];const problem=settingsError(next);if(problem)setError(problem);else{setError('');onChange(next)}}}>恢复</button></div>)}</div>
    <p>Shift / Ctrl（Mac 为 Cmd）点击切换多选；Shift 拖动框选；方向键访问节点；菜单中的操作也可在这里分配按键。</p>
  </EditorDialog>;
}

export function editableTarget(target:EventTarget|null){return target instanceof Element&&!!target.closest('input,textarea,select,[contenteditable=true],[role=textbox]')}
type Options={active:boolean;canvas:RefObject<HTMLElement|null>;run:(id:ActionId)=>void|Promise<void>;enabled:(id:ActionId)=>boolean;onError:(message:string)=>void;navigate:(key:string)=>void;pasteText:(text:string)=>void};
export function useEditorCommands(options:Options){
  const current=useRef(options);current.current=options;
  const [settings,setSettings]=useState<ShortcutSettings>(defaultSettings),[help,setHelp]=useState(false);
  const [menu,setMenu]=useState<{x:number;y:number;node:boolean}|null>(null),menuRef=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const load=()=>{try{setSettings(readSettings(localStorage.getItem(settingsKey)))}catch(e:any){setSettings(defaultSettings());current.current.onError(e.message)}};
    load();const sync=(e:StorageEvent)=>{if(e.key===settingsKey)load()};window.addEventListener('storage',sync);return()=>window.removeEventListener('storage',sync);
  },[]);
  function configure(next:ShortcutSettings){setSettings(next);try{localStorage.setItem(settingsKey,JSON.stringify(next))}catch{options.onError('无法保存快捷键配置；本次会话仍然生效')}}
  function execute(id:ActionId){
    if(menuRef.current)current.current.canvas.current?.focus();
    setMenu(null);if(id==='help'){setHelp(true);return}
    if(!current.current.enabled(id))return;
    Promise.resolve(current.current.run(id)).catch(e=>current.current.onError(e.message));
  }
  const latestExecute=useRef(execute);latestExecute.current=execute;
  useEffect(()=>{
    function inCanvas(target:EventTarget|null){return target instanceof Node&&(!!current.current.canvas.current?.contains(target)||target instanceof Element&&!!target.closest('[data-editor-menu]'))}
    const keydown=(e:KeyboardEvent)=>{
      const o=current.current;if(!o.active||e.defaultPrevented||e.isComposing||e.keyCode===229||document.querySelector('dialog[open]'))return;
      const action=actionForEvent(e,settings);if(!action)return;
      if(e.key==='Escape'&&e.target instanceof Element&&e.target.closest('[data-editor-menu]')){e.preventDefault();e.stopPropagation();setMenu(null);o.canvas.current?.focus();return}
      if(action.id!=='save'&&(!inCanvas(e.target)||editableTarget(e.target)||window.getSelection()?.toString()))return;
      if(action.id==='save'&&!o.enabled('save'))return;
      // Preserve native button activation; canvas surface/node labels use Enter to edit.
      if(action.id==='edit'&&e.target instanceof Element&&e.target.closest('button,summary,a'))return;
      e.preventDefault();e.stopPropagation();if(e.repeat&&!action.repeat)return;
      if(action.id==='save'&&editableTarget(e.target)){(e.target as HTMLElement).blur();setTimeout(()=>latestExecute.current('save'),0);return}
      latestExecute.current(action.id);
    };
    const arrows=(e:KeyboardEvent)=>{
      if(!current.current.active||e.defaultPrevented||e.isComposing||document.querySelector('dialog[open]')||!inCanvas(e.target)||editableTarget(e.target)||e.target instanceof Element&&e.target.closest('[data-editor-menu]')||e.ctrlKey||e.metaKey||e.altKey||e.shiftKey)return;
      if(['ArrowUp','ArrowDown','ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();e.stopPropagation();current.current.navigate(e.key)}
    };
    const paste=(e:ClipboardEvent)=>{if(!current.current.active||!inCanvas(e.target)||editableTarget(e.target)||document.querySelector('dialog[open]'))return;e.preventDefault();current.current.pasteText(e.clipboardData?.getData('text/plain')||'')};
    window.addEventListener('keydown',keydown,true);window.addEventListener('keydown',arrows,true);window.addEventListener('paste',paste);
    return()=>{window.removeEventListener('keydown',keydown,true);window.removeEventListener('keydown',arrows,true);window.removeEventListener('paste',paste)};
  },[settings]);
  useEffect(()=>{
    if(!menu)return;
    const element=menuRef.current;if(element){const rect=element.getBoundingClientRect();element.style.left=Math.max(4,Math.min(menu.x,window.innerWidth-rect.width-4))+'px';element.style.top=Math.max(4,Math.min(menu.y,window.innerHeight-rect.height-4))+'px';element.querySelector<HTMLButtonElement>('button:not(:disabled)')?.focus()}
    const close=(e:PointerEvent)=>{if(!menuRef.current?.contains(e.target as Node))setMenu(null)};window.addEventListener('pointerdown',close);return()=>window.removeEventListener('pointerdown',close);
  },[menu]);
  useEffect(()=>{if(!options.active){setMenu(null);setHelp(false)}},[options.active]);
  const title=(id:ActionId)=>actions.find(a=>a.id===id)!.name+(bindings(settings,id).length?' · '+bindings(settings,id).map(displayBinding).join(' / '):'');
  const button=(id:ActionId)=><button key={id} title={title(id)} disabled={id!=='help'&&!options.enabled(id)} onClick={()=>execute(id)}>{actions.find(a=>a.id===id)!.name}</button>;
  const menuIds:ActionId[]=menu?.node?['copy','cut','paste','duplicate','delete','up','down','fitSelection','expand','collapse','edit']:['paste','add','selectAll','undo','redo','fit','actualSize','details','hideDetails','help'];
  return {settings,title,button,execute,closeMenu:()=>setMenu(null),openMenu:(x:number,y:number,node:boolean)=>setMenu({x,y,node}),
    overlays:<>{help&&<ShortcutDialog settings={settings} onChange={configure} onClose={()=>setHelp(false)}/>} {menu&&<div ref={menuRef} data-editor-menu role="menu" aria-label="画布操作" className="editor-context-menu" style={{left:menu.x,top:menu.y}} onKeyDown={e=>{
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();setMenu(null);options.canvas.current?.focus()}
      if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();e.stopPropagation();const items=[...e.currentTarget.querySelectorAll<HTMLButtonElement>('button:not(:disabled)')],at=items.indexOf(document.activeElement as HTMLButtonElement);items[e.key==='Home'?0:e.key==='End'?items.length-1:(at+(e.key==='ArrowUp'?-1:1)+items.length)%items.length]?.focus()}
    }}>{menuIds.map(id=><button role="menuitem" key={id} disabled={id!=='help'&&!options.enabled(id)} onClick={()=>execute(id)}><span>{actions.find(a=>a.id===id)!.name}</span><kbd>{bindings(settings,id).map(displayBinding).join(' / ')}</kbd></button>)}</div>}</>};
}

export function ClipboardDialog({state,onClose,onPreview}:{state:any;onClose:()=>void;onPreview:(text:string,mappings:any)=>void}){
  const [text,setText]=useState(state.text||''),[mappings,setMappings]=useState<any>({}),[error,setError]=useState('');
  function update(key:string,value:any){setMappings((m:any)=>({...m,[key]:value}))}
  const manual=state.mode==='copy'||state.mode==='paste';
  return <EditorDialog title={state.mode==='copy'?'手动复制节点':state.mode==='paste'?'手动粘贴节点':'粘贴依赖检查'} onClose={onClose}>
    <p>{state.message||'请选择目标依赖；全部检查通过后才会修改草稿。取消不会留下部分修改。'}</p>
    {manual?<textarea aria-label="节点片段 JSON" readOnly={state.mode==='copy'} value={text} onChange={e=>setText(e.target.value)} onFocus={e=>state.mode==='copy'&&e.target.select()}/>:<div className="dependency-list">{state.result.issues.map((issue:any)=><div key={issue.key} className="dependency-row"><b>{issue.name||'结构校验'}</b><p>{issue.message}</p>
      {issue.kind==='variable'?<><select aria-label={issue.name+'变量处理'} value={mappings[issue.key]?.mode==='create'?'@create':mappings[issue.key]?.target||''} onChange={e=>update(issue.key,e.target.value==='@create'?{mode:'create',target:issue.name,definition:issue.spec||{type:'string',default:''}}:{mode:'map',target:e.target.value})}><option value="">选择处理方式</option>{issue.options.map((n:string)=><option key={n}>{n}</option>)}<option value="@create">创建局部变量…</option></select>{mappings[issue.key]?.mode==='create'&&<><input aria-label={issue.name+'新变量名'} value={mappings[issue.key].target} onChange={e=>update(issue.key,{...mappings[issue.key],target:e.target.value})}/><label>变量声明（JSON）<textarea aria-label={issue.name+'变量声明'} defaultValue={JSON.stringify(mappings[issue.key].definition)} onBlur={e=>{try{update(issue.key,{...mappings[issue.key],definition:JSON.parse(e.target.value)});setError('')}catch{setError('变量声明必须是 JSON')}}}/></label></>}</>:
      issue.kind==='dynamic'?<label><input type="checkbox" checked={!!mappings[issue.key]?.confirmed} onChange={e=>update(issue.key,{confirmed:e.target.checked})}/>已检查动态引用</label>:
      issue.kind==='source'?<><select aria-label={issue.key+'来源处理'} value={mappings[issue.key]?.mode||''} onChange={e=>update(issue.key,{mode:e.target.value})}><option value="">选择处理方式</option><option value="detach">解除来源关联，保留实际参数</option><option value="map">重新关联来源</option></select>{mappings[issue.key]?.mode==='map'&&<input aria-label={issue.key+'来源值'} placeholder={'ocr_recipe 填配方 ID；swipe_source 填 {"file":"swipes/…yaml","version":"…"}'} onChange={e=>{try{update(issue.key,{mode:'map',value:issue.key.startsWith('ocr_recipe:')?e.target.value:JSON.parse(e.target.value)});setError('')}catch{setError('来源值必须为有效 JSON')}}}/>}</>:
      issue.options?.length>0?<select aria-label={issue.name+'目标依赖'} value={mappings[issue.key]?.target||''} onChange={e=>update(issue.key,{mode:'map',target:e.target.value})}><option value="">选择目标依赖</option>{issue.options.map((n:string)=><option key={n}>{n}</option>)}</select>:null}
    </div>)}</div>}
    {!!state.result?.existingDiagnostics?.length&&<details><summary>目标文档原有问题</summary>{state.result.existingDiagnostics.map((s:string,i:number)=><p key={i}>{s}</p>)}</details>}
    <p role="alert">{error}</p><footer><button onClick={onClose}>{state.mode==='copy'?'完成':'取消'}</button>{state.mode!=='copy'&&<button className="primary" disabled={!!error} onClick={()=>onPreview(manual?text:state.text,{...state.mappings,...mappings})}>检查并粘贴</button>}</footer>
  </EditorDialog>;
}
