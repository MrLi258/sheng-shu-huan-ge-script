function outputs(ocr:any,regex:any){return [ocr?.output,ocr?.confidence_output,ocr?.accepted_output,regex?.matched_output,...Object.values(regex?.groups||{}).map((x:any)=>x?.output)].filter(Boolean)}

export function RetryEditor({node,ocr,onChange}:{node:any,ocr?:any,onChange:(retry:any)=>void}){
 const enabled=!!node.retry,regex=node.type==='regex',names=outputs(ocr,node),fallback=regex?[ocr?.accepted_output,node.matched_output].filter(Boolean).join(' and '):'';
 return <fieldset className="retry-editor"><legend>{regex?'OCR + Regex 联合重试':'内置抗波动重试'}</legend>
  <label><input aria-label="启用内置抗波动重试" type="checkbox" checked={enabled} onChange={e=>onChange(e.target.checked?{max_retries:3,interval_seconds:1,...(regex?{until:fallback}:{})}:undefined)}/>启用重试</label>
  {enabled&&<><label>最大重试次数<input aria-label="最大重试次数" type="number" min="1" max="20" step="1" value={node.retry.max_retries} onChange={e=>onChange({...node.retry,max_retries:Number(e.target.value)})}/></label><label>重试间隔（秒）<input aria-label="重试间隔（秒）" type="number" min="0.05" max="60" step="0.05" value={node.retry.interval_seconds} onChange={e=>onChange({...node.retry,interval_seconds:Number(e.target.value)})}/></label>{regex&&<label>停止表达式<input aria-label="联合重试停止表达式" list="retry-output-list" value={node.retry.until||''} onChange={e=>onChange({...node.retry,until:e.target.value})}/><datalist id="retry-output-list">{names.map(name=><option key={name} value={name}/>)}</datalist></label>}</>}
  <small>{regex?'本节点必须紧邻 OCR；条件满足即停止。':'仅重试点击前的视觉定位，不会重复已发送的点击。'}</small>
 </fieldset>
}
