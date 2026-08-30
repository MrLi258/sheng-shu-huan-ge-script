import {useEffect, useRef, useState} from 'react';
import type {Api} from './Modules';

export function CapturePanel({api, task}:{api:Api, task?:string}) {
  const [image,setImage]=useState(''), [mode,setMode]=useState('task-template');
  const [rect,setRect]=useState<number[]>([]), [search,setSearch]=useState<number[]>([]);
  const [drawing,setDrawing]=useState<'template'|'search'>('template');
  const [id,setId]=useState('new-template'), [scene,setScene]=useState('scene.home');
  const [name,setName]=useState(''), [parent,setParent]=useState(''), [route,setRoute]=useState('');
  const [directory,setDirectory]=useState('states'), [searchMode,setSearchMode]=useState('padding');
  const [padding,setPadding]=useState(80), [threshold,setThreshold]=useState(.86);
  const [offsetX,setOffsetX]=useState(0), [offsetY,setOffsetY]=useState(0);
  const [gray,setGray]=useState(true), [scale,setScale]=useState(2), [binary,setBinary]=useState('otsu'), [invert,setInvert]=useState(false);
  const [pattern,setPattern]=useState(''), [defaults,setDefaults]=useState('{}');
  const [ocr,setOcr]=useState<any>(), [preview,setPreview]=useState<any>(), [error,setError]=useState('');
  const ref=useRef<HTMLImageElement>(null), start=useRef<number[]>([]), request=useRef(0);
  const preprocess={grayscale:gray,scale,threshold:binary,invert}; const effectiveSearch=searchMode==='full-screen'?[0,0,720,1280]:searchMode==='manual'?search:rect.length===4?[Math.max(0,rect[0]-padding),Math.max(0,rect[1]-padding),Math.min(720,rect[2]+padding),Math.min(1280,rect[3]+padding)]:[];
  useEffect(()=>{api<any>('/bootstrap').then(x=>{if(x.image)setImage(x.image);if(x.capture_mode)setMode(x.capture_mode);if(x.scene)setScene(x.scene)}).catch(e=>setError(e.message))},[]);
  useEffect(()=>{
    setPreview(undefined);
    const version=++request.current;
    if(mode!=='ocr-region'||rect.length!==4||!image)return;
    const timer=setTimeout(()=>{
      let values;try{values=JSON.parse(defaults)}catch{setError('命名组默认值必须是 JSON 对象');return}
      api<any>('/capture/ocr-test',{method:'POST',body:JSON.stringify({image,region:rect,preprocess,pattern,defaults:values,minimum_confidence:threshold})})
        .then(result=>{if(version===request.current){setOcr(result);setError('')}})
        .catch(e=>{if(version===request.current){setOcr(undefined);setError(e.message)}});
    },300);
    return()=>clearTimeout(timer);
  },[image,mode,rect,gray,scale,binary,invert,pattern,defaults,threshold]);
  useEffect(()=>setPreview(undefined),[id,scene,name,parent,route,directory,searchMode,padding,search,offsetX,offsetY,task]); function point(e:React.PointerEvent){const b=ref.current!.getBoundingClientRect();return[Math.max(0,Math.min(720,Math.round((e.clientX-b.left)*720/b.width))),Math.max(0,Math.min(1280,Math.round((e.clientY-b.top)*1280/b.height)))]}
  async function screenshot(){try{setImage((await api<any>('/capture/screenshot',{method:'POST',body:'{}'})).image);setRect([]);setSearch([])}catch(e:any){setError(e.message)}}
  async function makePreview(){
    try{
      if(rect.length!==4||rect[2]<=rect[0]||rect[3]<=rect[1])throw Error('请先框选非空区域');
      const capture={template_id:id,anchor_id:id,recipe_id:id,task_name:name,scene_name:name,parent:parent||null,return_workflow:route||null,
        relative_directory:directory,template_rect:rect,region:rect,search_mode:searchMode,padding,search_rect:search.length===4?search:null,
        threshold,offset_x:offsetX,offset_y:offsetY,minimum_confidence:threshold,preprocess,pattern,defaults:JSON.parse(defaults),
        sample_text:ocr?.text||'',sample_confidence:ocr?.confidence||0,sample_matched:ocr?.matched||false,sample_groups:ocr?.resolved_groups||{}};
      setPreview(await api('/capture/'+mode+'/preview',{method:'POST',body:JSON.stringify({image,capture,task,scene})}));setError('');
    }catch(e:any){setError(e.message)}
  }
  function box(r:number[],color:string){return r.length===4?<div className="selection" style={{pointerEvents:'none',borderColor:color,left:r[0]/7.2+'%',top:r[1]/12.8+'%',width:(r[2]-r[0])/7.2+'%',height:(r[3]-r[1])/12.8+'%'}}/>:null}
  return <section className="module"><h2>任务与素材 · 原生采集</h2><p role="alert">{error}</p>
    <div className="actions"><button onClick={screenshot}>ADB 截图</button><label>上传720×1280图片<input type="file" accept="image/*" onChange={e=>{const file=e.target.files?.[0];if(file){const reader=new FileReader();reader.onload=()=>{setImage(String(reader.result));setRect([]);setSearch([])};reader.readAsDataURL(file)}}}/></label>
    <select aria-label="采集模式" value={mode} onChange={e=>{setMode(e.target.value);setThreshold(e.target.value==='ocr-region'?.8:.86);setDrawing('template');setPreview(undefined)}}>{['task-template','scene-anchor','scene-template','ocr-region'].map(x=><option key={x}>{x}</option>)}</select></div>
    <div className="actions"><label>名称/ID（必填）<input value={id} onChange={e=>setId(e.target.value)}/></label><label>中文名称（新建时使用）<input value={name} onChange={e=>setName(e.target.value)}/></label>
    {mode.startsWith('scene')&&<label>完整 Scene ID<input value={scene} onChange={e=>setScene(e.target.value)}/></label>}
    {mode==='scene-anchor'?<><label>父 Scene ID（根留空）<input value={parent} onChange={e=>setParent(e.target.value)}/></label><label>返回工作流（可选）<input value={route} onChange={e=>setRoute(e.target.value)}/></label></>:mode!=='ocr-region'&&<label>相对目录<input value={directory} onChange={e=>setDirectory(e.target.value)}/></label>}
    <label>匹配/最低置信度<input type="number" min="0" max="1" step=".01" value={threshold} onChange={e=>setThreshold(+e.target.value)}/></label></div>
    {mode!=='ocr-region'&&<div className="actions"><label>搜索模式<select value={searchMode} onChange={e=>setSearchMode(e.target.value)}>{['full-screen','padding','manual'].map(x=><option key={x}>{x}</option>)}</select></label>
    {searchMode==='padding'&&<label>外扩像素（默认80，允许0）<input type="number" min="0" value={padding} onChange={e=>setPadding(+e.target.value)}/></label>}
    <button onClick={()=>setDrawing('template')}>框选模板（红）</button>{searchMode==='manual'&&<button onClick={()=>setDrawing('search')}>框选搜索范围（蓝）</button>}
    {mode!=='scene-anchor'&&<><label>offset.x<input type="number" value={offsetX} onChange={e=>setOffsetX(+e.target.value)}/></label><label>offset.y<input type="number" value={offsetY} onChange={e=>setOffsetY(+e.target.value)}/></label></>}</div>}
    {mode==='ocr-region'&&<div className="actions"><label><input type="checkbox" checked={gray} onChange={e=>setGray(e.target.checked)}/>灰度</label><label>缩放<input type="number" min=".1" max="8" step=".1" value={scale} onChange={e=>setScale(+e.target.value)}/></label><label>二值化：none/otsu/0–255<input value={binary} onChange={e=>setBinary(e.target.value)}/></label><label><input type="checkbox" checked={invert} onChange={e=>setInvert(e.target.checked)}/>反色</label>
    <label>Python 正则<input value={pattern} onChange={e=>setPattern(e.target.value)}/></label><label>命名组默认值（JSON，例如 {`{"remain":"0"}`}）<input value={defaults} onChange={e=>setDefaults(e.target.value)}/></label></div>}
    {image&&<div className="capture-image"><img ref={ref} src={image} alt="采集截图" draggable={false} style={{touchAction:'none'}} onPointerDown={e=>{start.current=point(e);e.currentTarget.setPointerCapture(e.pointerId)}} onPointerUp={e=>{if(!start.current.length)return;const p=point(e),s=start.current;const r=[Math.min(s[0],p[0]),Math.min(s[1],p[1]),Math.max(s[0],p[0]),Math.max(s[1],p[1])];drawing==='search'&&mode!=='ocr-region'?setSearch(r):setRect(r);setPreview(undefined)}}/>{box(rect,'red')}{mode!=='ocr-region'&&box(effectiveSearch,'blue')}</div>}
    <p>模板/OCR坐标：{rect.join(', ')}；搜索坐标：{effectiveSearch.join(', ')||'由搜索模式决定'}。保存前请核对下方差异。</p>
    {mode==='ocr-region'&&<><div className="actions">{ocr?.crop&&<figure><figcaption>原始裁剪</figcaption><img alt="OCR 原始裁剪" src={ocr.crop}/></figure>}{ocr?.processed&&<figure><figcaption>预处理结果</figcaption><img alt="OCR 预处理结果" src={ocr.processed}/></figure>}</div><pre>{JSON.stringify(ocr?{...ocr,crop:undefined,processed:undefined}:null,null,2)}</pre></>}<button onClick={makePreview}>生成差异预览</button>
    {preview&&<><div className="actions">{preview.previous_image&&<figure><figcaption>覆盖前</figcaption><img alt="旧模板" src={preview.previous_image}/></figure>}{preview.image&&<figure><figcaption>即将保存</figcaption><img alt="新模板" src={preview.image}/></figure>}</div><pre>{preview.summary}</pre><button onClick={async()=>{try{await api('/capture/commit',{method:'POST',body:JSON.stringify({preview_token:preview.preview_token})});setPreview(undefined);setError('保存成功，请重新加载任务查看新素材')}catch(e:any){setError(e.message)}}}>确认保存此预览</button><button onClick={()=>setPreview(undefined)}>取消</button></>}
  </section>;
}
