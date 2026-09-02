import {useEffect, useRef, useState} from 'react';
import type {Api} from './Modules';
import {SwipeCapture} from './SwipeCapture';

export function CapturePanel({api,task,kind='task',onDocument,onSaved,blocked=false}:{api:Api,task?:string,kind?:'task'|'scene'|'popup',onDocument?:(document:any)=>void,onSaved?:()=>void,blocked?:boolean}) {
  const [image,setImage]=useState(''), [mode,setMode]=useState('task-template');
  const [rect,setRect]=useState<number[]>([]), [search,setSearch]=useState<number[]>([]);
  const [drawing,setDrawing]=useState<'template'|'search'>('template');
  const [dragRect,setDragRect]=useState<number[]|null>(null), pointer=useRef<number|null>(null);
  const [id,setId]=useState('new-template'); const scene=task;
  const [name,setName]=useState('');
  const captureRequest=useRef(0);
  const defaultMode=kind==='scene'?'scene-anchor':kind==='popup'?'popup-anchor':'task-template';
  useEffect(()=>{captureRequest.current++;setMode(defaultMode);setImage('');setRect([]);setSearch([]);setError('');setPreview(undefined);return()=>{captureRequest.current++}},[kind,task]);
  const [directory,setDirectory]=useState('states'), [searchMode,setSearchMode]=useState('padding');
  const [padding,setPadding]=useState(80), [threshold,setThreshold]=useState(.86);
  const [offsetX,setOffsetX]=useState(0), [offsetY,setOffsetY]=useState(0);
  const [gray,setGray]=useState(true), [scale,setScale]=useState(2), [binary,setBinary]=useState('otsu'), [invert,setInvert]=useState(false);
  const [pattern,setPattern]=useState(''), [defaults,setDefaults]=useState('{}');
  const [ocr,setOcr]=useState<any>(), [preview,setPreview]=useState<any>(), [error,setError]=useState('');
  const ref=useRef<HTMLImageElement>(null), start=useRef<number[]>([]), request=useRef(0);
  const preprocess={grayscale:gray,scale,threshold:binary,invert}; const effectiveSearch=searchMode==='full-screen'?[0,0,720,1280]:searchMode==='manual'?search:rect.length===4?[Math.max(0,rect[0]-padding),Math.max(0,rect[1]-padding),Math.min(720,rect[2]+padding),Math.min(1280,rect[3]+padding)]:[];
  const extracted=ocr?.matched&&ocr?.resolved_groups&&typeof ocr.resolved_groups==='object'?Object.entries(ocr.resolved_groups):[];
  function fillDefaults(groups:Record<string,unknown>){setDefaults(current=>{try{const next={...JSON.parse(current)};let changed=false;for(const name of Object.keys(groups))if(!Object.hasOwn(next,name)){next[name]='0';changed=true}return changed?JSON.stringify(next):current}catch{return current}})}
  useEffect(()=>{const version=captureRequest.current;api<any>('/bootstrap').then(x=>{if(version===captureRequest.current&&x.image)setImage(x.image);}).catch(e=>{if(version===captureRequest.current)setError('初始化失败：'+e.message)})},[]);
  useEffect(()=>{
    setPreview(undefined);
    const version=++request.current;
    if(mode!=='ocr-region'||rect.length!==4||!image)return;
    const timer=setTimeout(()=>{
      let values;try{values=JSON.parse(defaults)}catch{setError('命名组默认值必须是 JSON 对象');return}
      api<any>('/capture/ocr-test',{method:'POST',body:JSON.stringify({image,region:rect,preprocess,pattern,defaults:values,minimum_confidence:threshold})})
        .then(result=>{if(version===request.current){setOcr(result);if(result.matched&&result.groups&&typeof result.groups==='object')fillDefaults(result.groups);setError('')}})
        .catch(e=>{if(version===request.current){setOcr(undefined);setError(e.message)}});
    },300);
    return()=>clearTimeout(timer);
  },[image,mode,rect,gray,scale,binary,invert,pattern,defaults,threshold]);
  useEffect(()=>setPreview(undefined),[id,scene,name,directory,searchMode,padding,search,offsetX,offsetY,task]); function point(e:React.PointerEvent){const b=ref.current!.getBoundingClientRect();return[Math.max(0,Math.min(720,Math.round((e.clientX-b.left)*720/b.width))),Math.max(0,Math.min(1280,Math.round((e.clientY-b.top)*1280/b.height)))]}
  function dragged(e:React.PointerEvent){const p=point(e),s=start.current;return[Math.min(s[0],p[0]),Math.min(s[1],p[1]),Math.max(s[0],p[0]),Math.max(s[1],p[1])]}
  function cancelDrag(){pointer.current=null;start.current=[];setDragRect(null)}
  const drawingSearch=drawing==='search'&&mode!=='ocr-region';
  const shownRect=dragRect&&!drawingSearch?dragRect:rect;
  const shownSearch=dragRect&&drawingSearch?dragRect:searchMode==='padding'&&shownRect.length===4?[Math.max(0,shownRect[0]-padding),Math.max(0,shownRect[1]-padding),Math.min(720,shownRect[2]+padding),Math.min(1280,shownRect[3]+padding)]:effectiveSearch;
  async function screenshot(){const version=++captureRequest.current;setError('');setPreview(undefined);try{const result=await api<any>('/capture/screenshot',{method:'POST',body:'{}'});if(version!==captureRequest.current)return;setImage(result.image);setRect([]);setSearch([]);setError('')}catch(e:any){if(version===captureRequest.current)setError('截图失败：'+e.message)}}
  async function makePreview(){
    try{
      if(blocked)throw Error("请先保存或放弃工作流草稿，再采集素材");
      if(!task)throw Error("请先在工作流编辑器创建所属文档");
      if(rect.length!==4||rect[2]<=rect[0]||rect[3]<=rect[1])throw Error('请先框选非空区域');
      const capture={template_id:id,anchor_id:id,recipe_id:id,name,
        relative_directory:directory,template_rect:rect,region:rect,search_mode:searchMode,padding,search_rect:search.length===4?search:null,
        threshold,offset_x:offsetX,offset_y:offsetY,minimum_confidence:threshold,preprocess,pattern,defaults:JSON.parse(defaults),
        sample_text:ocr?.text||'',sample_confidence:ocr?.confidence||0,sample_matched:ocr?.matched||false,sample_groups:ocr?.resolved_groups||{}};
      setPreview(await api('/capture/'+mode+'/preview',{method:'POST',body:JSON.stringify({image,capture,task,scene,popup:task,kind})}));setError('');
    }catch(e:any){setError(e.message)}
  }
  function box(r:number[],color:string){return r.length===4?<div className={"selection "+(color==='blue'?'search':'template')} style={{pointerEvents:'none',borderColor:color==='blue'?'var(--accent)':'var(--danger)',left:r[0]/7.2+'%',top:r[1]/12.8+'%',width:(r[2]-r[0])/7.2+'%',height:(r[3]-r[1])/12.8+'%'}}/>:null}
  if(mode==='swipe'&&task){const modes=kind==='scene'?['scene-anchor','scene-template','ocr-region','swipe']:kind==='popup'?['popup-anchor','popup-template','ocr-region','swipe']:['task-template','ocr-region','swipe'];return <SwipeCapture key={kind+task} api={api} id={task} kind={kind} blocked={blocked} modes={modes} onMode={setMode} onSaved={()=>onSaved?.()} onExit={()=>setMode(defaultMode)}/>}
  return <section className="module"><h2>素材采集</h2><p role={error.startsWith("保存成功")?"status":"alert"} data-tone={error.startsWith("保存成功")?"success":"error"}>{error}</p>
    <div className="capture-layout"><div className="capture-settings">
    <div className="actions capture-toolbar"><button onClick={screenshot}>ADB 截图</button><label>上传720×1280图片<input type="file" accept="image/*" onChange={e=>{const file=e.target.files?.[0];if(file){const version=++captureRequest.current;const reader=new FileReader();reader.onload=()=>{if(version!==captureRequest.current)return;setImage(String(reader.result));setRect([]);setSearch([]);setError('');setPreview(undefined)};reader.readAsDataURL(file)}}}/></label>
    <select aria-label="采集模式" value={mode} onChange={e=>{setMode(e.target.value);setThreshold(e.target.value==='ocr-region'?.8:.86);setDrawing('template');setPreview(undefined)}}>{(kind==='scene'?['scene-anchor','scene-template','ocr-region','swipe']:kind==='popup'?['popup-anchor','popup-template','ocr-region','swipe']:['task-template','ocr-region','swipe']).map(x=><option key={x}>{x}</option>)}</select></div>
    <div className="actions capture-basics"><label>名称/ID（必填）<input aria-required="true" value={id} onChange={e=>setId(e.target.value)}/></label><label>素材显示名称<input value={name} onChange={e=>setName(e.target.value)}/></label>
    {mode!=='ocr-region'&&!mode.endsWith('-anchor')&&<label>相对目录<input value={directory} onChange={e=>setDirectory(e.target.value)}/></label>}
    {kind!=='task'&&<p>所属 {kind==='scene'?'Scene':'Popup'}：{task}。锚点采集后为待绑定素材，请在编辑器设置中明确绑定。</p>}
    <label>匹配/最低置信度<input type="number" min="0" max="1" step=".01" value={threshold} onChange={e=>setThreshold(+e.target.value)}/></label></div>
    {mode!=='ocr-region'&&<div className="actions capture-match-options"><label>搜索模式<select value={searchMode} onChange={e=>setSearchMode(e.target.value)}>{['full-screen','padding','manual'].map(x=><option key={x}>{x}</option>)}</select></label>
    {searchMode==='padding'&&<label>外扩像素（默认80，允许0）<input type="number" min="0" value={padding} onChange={e=>setPadding(+e.target.value)}/></label>}
    <button aria-pressed={drawing==='template'} onClick={()=>setDrawing('template')}>框选模板（红）</button>{searchMode==='manual'&&<button aria-pressed={drawing==='search'} onClick={()=>setDrawing('search')}>框选搜索范围（蓝）</button>}
    {!mode.endsWith('-anchor')&&<><label>offset.x<input type="number" value={offsetX} onChange={e=>setOffsetX(+e.target.value)}/></label><label>offset.y<input type="number" value={offsetY} onChange={e=>setOffsetY(+e.target.value)}/></label></>}</div>}
    {mode==='ocr-region'&&<div className="actions capture-ocr-options"><label><input type="checkbox" checked={gray} onChange={e=>setGray(e.target.checked)}/>灰度</label><label>缩放<input type="number" min=".1" max="8" step=".1" value={scale} onChange={e=>setScale(+e.target.value)}/></label><label>二值化：none/otsu/0–255<input value={binary} onChange={e=>setBinary(e.target.value)}/></label><label><input type="checkbox" checked={invert} onChange={e=>setInvert(e.target.checked)}/>反色</label>
    <label>Python 正则<input value={pattern} onChange={e=>setPattern(e.target.value)}/></label><label>命名组默认值（JSON，例如 {`{"remain":"0"}`}）<input value={defaults} onChange={e=>setDefaults(e.target.value)}/></label></div>}

    {image&&<form className="coordinate-form capture-coordinates" aria-label="坐标选区" key={drawing+mode+rect.join(',')+search.join(',')} onSubmit={e=>{
      e.preventDefault();
      const data=new FormData(e.currentTarget),values=['x1','y1','x2','y2'].map(k=>Number(data.get(k)));
      if(values.some((v,i)=>!Number.isInteger(v)||v<0||v>(i%2?1280:720))||values[2]<=values[0]||values[3]<=values[1]){setError('坐标必须在720×1280范围内，且右下角大于左上角');return}
      drawing==='search'&&mode!=='ocr-region'?setSearch(values):setRect(values);setPreview(undefined);setError('');
    }}><fieldset><legend>{drawing==='search'&&mode!=='ocr-region'?'搜索范围坐标':'模板 / OCR 坐标'}（键盘输入）</legend>
      <div className="actions">{['x1','y1','x2','y2'].map((key,i)=><label key={key}>{['左上 X','左上 Y','右下 X','右下 Y'][i]}<input name={key} type="number" required min="0" max={i%2?1280:720} step="1" defaultValue={(drawing==='search'&&mode!=='ocr-region'?search:rect)[i]??0}/></label>)}</div><button type="submit">应用坐标选区</button>
    </fieldset></form>}
    <p className="capture-coordinate-summary">模板/OCR坐标：{rect.join(', ')}；搜索坐标：{effectiveSearch.join(', ')||'由搜索模式决定'}。保存前请核对下方差异。</p>
    {mode==='ocr-region'&&<><div className="ocr-results">{ocr?.crop&&<figure><figcaption>原始裁剪</figcaption><img alt="OCR 原始裁剪" src={ocr.crop}/></figure>}{ocr?.processed&&<figure><figcaption>预处理结果</figcaption><img alt="OCR 预处理结果" src={ocr.processed}/></figure>}<section className="ocr-groups" aria-live="polite"><h3>命名组结果</h3>{extracted.length?<dl>{extracted.map(([name,value])=><div key={name}><dt>{name}</dt><dd>{String(value)}</dd></div>)}</dl>:<p>{ocr?.matched?"未提取到命名组":"框选区域并输入正则后，这里会显示提取结果。"}</p>}</section></div><details><summary>OCR 原始结果</summary><pre>{JSON.stringify(ocr?{...ocr,crop:undefined,processed:undefined}:null,null,2)}</pre></details></>}<button className="primary" disabled={blocked||!task} onClick={makePreview}>生成差异预览</button>
    {preview&&<section className="capture-preview" role="region" aria-label="采集预览确认"><div className="capture-preview-body"><div className="actions">{preview.previous_image&&<figure><figcaption>覆盖前</figcaption><img alt="旧模板" src={preview.previous_image}/></figure>}{preview.image&&<figure><figcaption>即将保存</figcaption><img alt="新模板" src={preview.image}/></figure>}</div><pre>{preview.summary}</pre></div><div className="capture-preview-actions"><button onClick={async()=>{try{const result=await api<any>('/capture/commit',{method:'POST',body:JSON.stringify({preview_token:preview.preview_token})});if(result.document)onDocument?.(result.document);setPreview(undefined);setError('保存成功；OCR 配方需在编辑器显式应用，Scene 锚点需显式绑定');onSaved?.()}catch(e:any){setError(e.message)}}}>确认保存此预览</button><button onClick={()=>setPreview(undefined)}>取消</button></div></section>}
    </div><section className="capture-stage" aria-label="截图与框选"><h3>截图与框选</h3><p>720 × 1280 · 拖动实时预览，松开确定选区</p>
    {image&&<div className="capture-image"><img ref={ref} src={image} alt="采集截图" draggable={false} style={{touchAction:'none'}} onPointerDown={e=>{if(e.button!==0||pointer.current!==null)return;pointer.current=e.pointerId;start.current=point(e);setDragRect([...start.current,...start.current]);e.currentTarget.setPointerCapture(e.pointerId)}}
      onPointerMove={e=>{if(pointer.current===e.pointerId)setDragRect(dragged(e))}}
      onPointerUp={e=>{if(pointer.current!==e.pointerId)return;const r=dragged(e);drawingSearch?setSearch(r):setRect(r);setPreview(undefined);cancelDrag()}}
      onPointerCancel={cancelDrag} onLostPointerCapture={cancelDrag}/>{box(shownRect,'red')}{mode!=='ocr-region'&&box(shownSearch,'blue')}</div>}
    {!image&&<div className="capture-empty">点击「ADB 截图」或上传图片后开始框选。</div>}
    {image&&<small>实线：模板 / OCR；虚线：搜索范围。也可使用左侧坐标输入。</small>}
    </section></div>
  </section>;
}
