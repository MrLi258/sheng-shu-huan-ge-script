import {useEffect,useState} from 'react';
import {ConfirmationPanel} from './ConfirmationPanel';
import {HelpTip} from './HelpTip';
import {SwipeDiagram,sameSwipe,swipeImage} from './SwipeCapture';
import type {Api} from './Modules';

export function SwipePresetPicker({api,kind,id,node,source,onApply,onDetach,onManage}:{api:Api,kind:string,id:string,node:any,source:any,onApply:(asset:any)=>void,onDetach:()=>void,onManage:()=>void}){
 const [items,setItems]=useState<any[]>([]),[error,setError]=useState(''),[pending,setPending]=useState<any>();
 useEffect(()=>{let active=true;api<any>('/assets/'+kind+'/'+id).then(d=>{if(active)setItems(d.items.filter((a:any)=>a.kind==='swipe'))}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[id,kind]);
 useEffect(()=>setPending(undefined),[node.id,source?.file]);
 const asset=items.find(a=>a.file===source?.file),options=source?.file&&!asset?[{file:source.file,name:source.file,swipe:{id:source.file.split('/').at(-1)?.replace(/\.yaml$/,''),duration_ms:'—'},missing:true},...items]:items;
 return <section className="ocr-recipe swipe-preset"><div className="parameter-heading"><h4>滑动动作素材</h4><HelpTip title="滑动素材填充" description="选择后只复制起点、终点、时长、滑动后动作及其参数，节点独立保存。修改素材不会自动改变节点。解除来源关联也不会清除节点参数。" example="选择列表向上滑后可把此节点的时长单独改成 800 毫秒。"/></div>
 {source&&<p><b>当前绑定：</b>{asset?asset.name+' · '+asset.swipe.id:source.file}</p>}
 <label>滑动动作素材<select aria-label="滑动动作素材" value={source?.file||''} onChange={e=>{const a=items.find(x=>x.file===e.target.value);if(a)onApply(a)}}><option value="">选择素材并填入参数</option>{options.map(a=><option key={a.file} value={a.file}>{a.name} · {a.swipe.id} · {a.swipe.duration_ms} ms{a.missing?' · 来源素材未找到':' · '+(a.swipe.release_point?'拖至安全位置释放':a.swipe.tap_at_end?'终点点击／按住':'无后续动作')}</option>)}</select></label>
 <p role="alert">{error}</p>{asset&&<><SwipeDiagram image={swipeImage(kind,id,asset.swipe.background)} values={asset.swipe}/><small>{sameSwipe(node,asset.swipe)?'参数与素材一致':'已自定义 · 节点参数与素材不同'}{source?.version!==asset.swipe.version?' · 素材版本已变化':''}</small><button onClick={()=>setPending(asset)}>重新应用素材</button></>}
 {source&&!asset&&<p>来源素材未找到；节点仍使用已保存参数，可解除关联。</p>}
 <div className="actions"><button onClick={onManage}>前往素材管理</button><button disabled={!source} onClick={onDetach}>解除来源关联</button></div>
 {pending&&<ConfirmationPanel label="重新应用滑动素材" actions={<><button onClick={()=>{onApply(pending);setPending(undefined)}}>确认覆盖滑动参数</button><button onClick={()=>setPending(undefined)}>取消</button></>}><p>将覆盖起点、终点、时长、滑动后动作及其参数；节点 ID、备注及其他属性保持不变。可使用一次撤销恢复。</p></ConfirmationPanel>}
 </section>
}
