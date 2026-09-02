import {HelpTip,HelpSetting} from './HelpTip';
import {ConfirmationPanel} from './ConfirmationPanel';
import {useEffect,useState,useId} from 'react';
import {stringify} from 'yaml';
import {ScalarInput} from './WorkflowInterface';
import type {Api} from './Modules';

export function ParameterForm({raw,value,onChange}:{raw:any,value:any,onChange:(v:any)=>void}){
  return <fieldset><legend>本次业务参数</legend>{!Object.keys(raw?.user_parameters||{}).length&&<small>此任务没有公开业务参数；如需用户配置，请先在工作流编辑器中公开变量。</small>}{Object.entries(raw?.user_parameters||{}).map(([name,spec]:any)=>{const definition=raw.variables?.[spec.variable||name],current=Object.hasOwn(value,name)?value[name]:spec.default??(spec.required?undefined:definition?.default);return <HelpSetting key={name} title={spec.label||name} description={(spec.description||'覆盖此方案中本任务的输入，不修改任务变量默认值。')+ (spec.required?' 此参数必填；已配置的默认值也满足必填要求。':' 未覆盖时使用配置的默认值。')} example={'例如填写/选择：'+JSON.stringify(spec.choices?.[0]??spec.default??definition?.default??(definition?.type==='boolean'?true:definition?.type==='integer'?1:'示例值'))}><label>{spec.label||name}{spec.required?' *':''}<small>{spec.description}</small>{spec.choices?.length?<select aria-label={spec.label||name} value={current===undefined?'':JSON.stringify(current)} onChange={e=>onChange({...value,[name]:e.target.value===''?undefined:JSON.parse(e.target.value)})}><option value="">请选择</option>{spec.choices.map((v:any)=><option key={JSON.stringify(v)} value={JSON.stringify(v)}>{String(v)}</option>)}</select>:(definition?.type==='boolean'&&spec.required&&!Object.hasOwn(spec,'default'))?<select aria-label={spec.label||name} value={current===undefined?'':String(current)} onChange={e=>onChange({...value,[name]:e.target.value===''?undefined:e.target.value==='true'})}><option value="">请选择</option><option value="true">是</option><option value="false">否</option></select>:<ScalarInput type={definition?.type||'string'} label={spec.label||name} value={current} onChange={v=>onChange({...value,[name]:v})}/>}<small>{spec.minimum!==undefined?'最小 '+spec.minimum:''} {spec.maximum!==undefined?'最大 '+spec.maximum:''}</small></label></HelpSetting>})}</fieldset>;
}

const parameterHelp={
 binding:['参数标识与绑定变量','左边是对外参数，右边是接收本次输入的任务变量。类型继承变量；公开参数不会自动修改工作流逻辑。','purchase_exp_up_level → purchase_exp_up_level：用户传入 2，本次任务变量就取 2。'],
 label:['中文名称','运行与调试、调度方案中显示的名称，不会修改参数标识或变量名。','填写：经验药水等级'],
 description:['说明','展示给使用者的操作提示，不参与执行。','填写：选择本次经验副本使用的药水等级，可选 1、2、3。'],
 required:['必填','没有用户默认值时，必须提供此参数才能启动。若同时提供了用户默认值，默认值也能满足必填要求；不要求用户每次亲手输入。','希望每次明确选择：勾选“必填”，取消“提供用户默认值”。'],
 fallback:['提供用户默认值','勾选后先复制任务变量当前默认值，之后可单独修改。未勾选且非必填时，使用任务变量默认值。','勾选并填 3：用户未覆盖时用 3；用户本次填 2，则用 2。'],
 default:['默认值','类型继承绑定变量。默认值也必须符合允许选项及数值范围；这里的字符串直接填写文本，不加 JSON 引号。','整数填 3；小数填 0.5；字符串填 高级；布尔值勾选为 true，不勾选为 false。'],
 choices:['允许选项（JSON 数组）','非空时，用户通过下拉框选择；[] 表示不限制枚举值。请使用英文逗号，字符串用英文双引号，元素类型必须与变量一致。失去焦点后应用；不支持显示名称和值分开的对象选项。','整数：[1, 2, 3]；字符串：["普通", "高级"]；布尔：[true, false]。整数不能写成 ["1", "2"]。'],
 minimum:['最小值','数字下限，包含边界；留空表示不设置下限。与允许选项同时生效，整数变量应填写整数。','填 1：允许 1，拒绝 0。若允许选项为 [1, 2, 3]，通常无需再填范围。'],
 maximum:['最大值','数字上限，包含边界；留空表示不设置上限。不能小于最小值，默认值也不能超过上限。','填 3：允许 3，拒绝 4。'],
 remove:['取消公开','仅移除用户填写入口，保留任务变量及引用它的工作流节点。保存工作流后生效。','内部计数器不应让用户修改时取消公开；变量仍可在工作流中使用。'],
 publish:['公开变量','选择已声明的字符串、整数、小数或布尔变量，再点击“公开为用户参数”。新参数默认复制变量的默认值。','先在“变量”中创建整数 purchase_exp_up_level，再在此选择并公开。']
} as const;
function ParameterHelp({topic}:{topic:keyof typeof parameterHelp}){
 const [title,description,example]=parameterHelp[topic];
 return <HelpTip title={title} description={description} example={example}/>;
}

export function UserParameterEditor({raw,onChange}:{raw:any,onChange:(v:any)=>void}){
 const [variable,setVariable]=useState(''),[expanded,setExpanded]=useState<string[]>([]),prefix=useId();
 const entries=raw.user_parameters||{};
 return <details className="sidebar-section user-parameters"><summary>对用户公开的业务参数</summary>
  <p className="parameter-intro">设置运行时允许用户填写的变量。点击 ? 查看说明与示例。</p>
  {Object.entries(entries).map(([name,spec]:any)=>{
   const definition=raw.variables[spec.variable||name],id=prefix+name;
   const update=(changes:any)=>onChange({...entries,[name]:{...spec,...changes}});
   return <details key={name} className="parameter-card" open={expanded.includes(name)} onToggle={e=>{const open=e.currentTarget.open;setExpanded(old=>old.includes(name)===open?old:open?[...old,name]:old.filter(x=>x!==name))}}><summary className="parameter-summary"><strong title={spec.label||name}>{spec.label||name}</strong><small title={name}>{name}</small><small>{definition?.type} · {spec.required?'必填':'选填'} · {Object.hasOwn(spec,'default')?'默认 '+JSON.stringify(spec.default):'无用户默认值'}</small></summary><div className="parameter-card-body">
    <div className="parameter-heading"><span>参数绑定 · {definition?.type}</span><ParameterHelp topic="binding"/></div>
    <code className="parameter-binding">{name} → {spec.variable||name}</code>
    {(['label','description'] as const).map(key=><div className="parameter-field" key={key}><div className="parameter-heading"><label htmlFor={id+key}>{key==='label'?'中文名称':'说明'}</label><ParameterHelp topic={key}/></div><input id={id+key} value={spec[key]||''} placeholder={key==='label'?'例如：经验药水等级':'告诉用户如何选择'} onChange={e=>update({[key]:e.target.value})}/></div>)}
    <div className="parameter-check"><label><input type="checkbox" checked={!!spec.required} onChange={e=>update({required:e.target.checked})}/><span>必填</span></label><ParameterHelp topic="required"/></div>
    <div className="parameter-check"><label><input type="checkbox" checked={Object.hasOwn(spec,'default')} onChange={e=>{const next={...spec};if(e.target.checked)next.default=definition?.default;else delete next.default;onChange({...entries,[name]:next})}}/><span>提供用户默认值</span></label><ParameterHelp topic="fallback"/></div>
    {Object.hasOwn(spec,'default')&&<div className="parameter-field"><div className="parameter-heading"><span>默认值</span><ParameterHelp topic="default"/></div><ScalarInput type={definition?.type} value={spec.default} label={name+' 用户默认值'} onChange={v=>update({default:v})}/></div>}
    <div className="parameter-field"><div className="parameter-heading"><label htmlFor={id+'choices'}>允许选项（JSON 数组）</label><ParameterHelp topic="choices"/></div><input id={id+'choices'} defaultValue={JSON.stringify(spec.choices||[])} onBlur={e=>{try{const choices=JSON.parse(e.target.value);if(!Array.isArray(choices))throw Error();e.target.setCustomValidity('');update({choices})}catch{e.target.setCustomValidity('请输入 JSON 数组，例如 [1, 2, 3]；不限制请填 []');e.target.reportValidity()}}}/><small>[] 不限制；非空时显示下拉选项。</small></div>
    {['integer','float'].includes(definition?.type)&&(['minimum','maximum'] as const).map((key,i)=><div className="parameter-field" key={key}><div className="parameter-heading"><label htmlFor={id+key}>{i?'最大值':'最小值'}</label><ParameterHelp topic={key}/></div><input id={id+key} type="number" step={definition.type==='integer'?1:'any'} placeholder="不限制" value={spec[key]??''} onChange={e=>{const next={...spec};if(e.target.value==='')delete next[key];else next[key]=Number(e.target.value);onChange({...entries,[name]:next})}}/></div>)}
    <div className="parameter-heading parameter-remove"><button type="button" className="danger" aria-label={'取消公开 '+name} onClick={()=>{const next={...entries};delete next[name];onChange(next)}}>取消公开</button><ParameterHelp topic="remove"/></div>
   </div></details>;
  })}
  <div className="parameter-heading"><label htmlFor={prefix+'publish'}>公开变量</label><ParameterHelp topic="publish"/></div>
  <select id={prefix+'publish'} aria-label="公开变量" value={variable} onChange={e=>setVariable(e.target.value)}><option value="">选择标量变量</option>{Object.entries(raw.variables||{}).filter(([key,v]:any)=>!entries[key]&&!v.static&&['string','integer','float','boolean'].includes(v.type)).map(([key])=><option key={key}>{key}</option>)}</select><button className="parameter-publish" disabled={!variable} onClick={()=>{onChange({...entries,[variable]:{variable,label:variable,default:raw.variables[variable].default}});setExpanded(old=>[...old,variable]);setVariable('')}}>公开为用户参数</button>
 </details>;
}
