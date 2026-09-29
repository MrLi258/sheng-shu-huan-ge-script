import {useState} from 'react';
import type {Api} from './Modules';

const ORDERS: [string,string][] = [
 ['confidence-desc','置信度从高到低'],
 ['confidence-asc','置信度从低到高'],
 ['top-to-bottom','从上到下'],
 ['left-to-right','从左到右'],
 ['closest-to-farthest','由近到远'],
];

export function OcrSearchEditor({node,raw,ocrRecipes,api,onChange}:{node:any,raw:any,ocrRecipes:any[],api:Api,onChange:(node:any)=>void}){
 const [busy,setBusy]=useState(false);
 const [result,setResult]=useState<any>(null);
 const [error,setError]=useState('');
 const sr=node.search_region;
 const recipe=ocrRecipes.find((r:any)=>r.id===node.recipe);
 const recipeRegion=recipe?.search_region;
 const selection=node.selection||{};
 const variableNames=Object.keys(raw.variables||{});
 const setSearchRegion=(next:any)=>onChange({...node,search_region:next});
 const declaredGroups=Object.keys(recipe?.regex?.groups||{});
 const groups=node.groups||{};
 const setGroup=(name:string,spec:any)=>onChange({...node,groups:{...groups,[name]:spec}});
 const removeGroup=(name:string)=>{const next={...groups};delete next[name];onChange({...node,groups:next})};

 function chooseRecipe(id:string){
  const r=ocrRecipes.find((x:any)=>x.id===id);
  onChange({...node,recipe:id||undefined,search_region:r?.search_region?{...r.search_region}:undefined});
 }

 async function runTest(){
  if(!recipe){setError('请先选择 OCR 素材配方');return;}
  setBusy(true);setError('');
  try{
   const payload:any={
    preprocess:recipe.ocr?.preprocess||{},
    minimum_confidence:recipe.ocr?.minimum_confidence??.8,
    pattern:recipe.regex?.pattern||'',
   };
   if(sr)payload.region=[sr.x,sr.y,sr.x+sr.width,sr.y+sr.height];
   const data=await api<any>('/capture/ocr-search-test',{method:'POST',body:JSON.stringify(payload)});
   setResult(data);
  }catch(e:any){setResult(null);setError(e.message);}
  finally{setBusy(false);}
 }

 return <section className="ocr-search-editor">
  <label>OCR 素材配方
   <select aria-label="OCR 素材配方" value={node.recipe||''} onChange={e=>chooseRecipe(e.target.value)}>
    <option value="">选择配方</option>
    {ocrRecipes.map((r:any)=><option key={r.id} value={r.id}>{r.id}</option>)}
   </select></label>
  <fieldset><legend>搜索区域</legend>
   {recipeRegion&&<small>配方「{recipe.id}」自带搜索区域，选择配方时已自动填充；可手动修改或改回整屏。</small>}
   <label>区域来源
    <select aria-label="搜索区域来源" value={sr?'fixed':'full'} onChange={e=>setSearchRegion(e.target.value==='full'?undefined:recipeRegion?{...recipeRegion}:{x:0,y:600,width:720,height:400})}>
     <option value="full">整张屏幕</option><option value="fixed">固定区域</option>
    </select></label>
   {sr&&<div className="compact-field-row">
    {(['x','y','width','height'] as const).map(key=><label key={key}>{key}
     <input aria-label={'搜索区域 '+key} type="number" min={key==='x'||key==='y'?0:1} value={sr?.[key]??0}
      onChange={e=>setSearchRegion({...sr,[key]:Number(e.target.value)})}/></label>)}</div>}
   {recipeRegion&&<button type="button" onClick={()=>setSearchRegion({...recipeRegion})}>恢复为配方搜索区域</button>}
  </fieldset>
  <fieldset><legend>候选选择</legend>
   <label>排序方式
    <select aria-label="候选排序方式" value={selection.order||'confidence-desc'}
     onChange={e=>onChange({...node,selection:{...selection,order:e.target.value}})}>
     {ORDERS.map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label>
   <label>选择序号<input aria-label="候选选择序号" type="number" min={0} step={1} value={selection.index??0}
    onChange={e=>onChange({...node,selection:{...selection,index:Number(e.target.value)}})}/></label>
   <small>输出单个命中时按序号取一个；输出命中列表时序号可忽略。</small>
  </fieldset>
  {declaredGroups.length>0&&<fieldset><legend>命名组提取（可选）</legend>
   {declaredGroups.map(name=>{const spec=groups[name];return <div className="ocr-search-group" key={name}>
    <div className="field-heading"><strong>{name}</strong></div>
    <label>输出变量
     <select aria-label={'命名组 '+name+' 输出变量'} value={spec?.output||''}
      onChange={e=>{const v=e.target.value;if(!v)removeGroup(name);else setGroup(name,{...(spec||{}),output:v})}}>
      <option value="">不提取</option>
      {variableNames.map(n=><option key={n} value={n}>{n}</option>)}</select></label>
    {spec?.output&&<label>默认值<input aria-label={'命名组 '+name+' 默认值'} value={spec.default??''}
     onChange={e=>setGroup(name,{...spec,default:e.target.value||undefined})}/></label>}
   </div>})}</fieldset>}
  <button type="button" onClick={()=>void runTest()} disabled={busy||!recipe}>{busy?'测试中…':'在设备当前画面测试搜索'}</button>
  {error&&<p className="error">{error}</p>}
  {result&&<div className="ocr-search-result">
   <p>检测到 {result.count} 个文字块，正则命中 {result.hit_count} 个</p>
   {!result.matched&&<p className="error">当前画面没有命中正则的文字块</p>}
   {result.screen&&<img className="ocr-search-annotated" src={result.screen} alt="OCR 搜索结果标注"/>}
   {result.hits?.map((h:any,i:number)=><p key={i} className="ocr-search-hit">“{h.text}” {JSON.stringify(h.groups)}</p>)}
  </div>}
 </section>;
}
