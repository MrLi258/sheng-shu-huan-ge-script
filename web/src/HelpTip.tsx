import {useId,type ReactNode} from 'react';
export function HelpTip({title,description,example}:{title:string,description:string,example:string}){
 const id=useId();
 return <><button type="button" className="parameter-help" aria-label={title+'使用说明'} popoverTarget={id}><svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5"/><path d="M7.9 7.6a2.15 2.15 0 0 1 4.2.65c0 1.55-2.1 1.6-2.1 3.05"/><circle className="help-dot" cx="10" cy="14" r=".75"/></svg></button><div id={id} popover="auto" className="parameter-help-popover" role="note" aria-label={title+'说明'}><div className="parameter-help-heading"><strong>{title}</strong><button type="button" aria-label="关闭说明" popoverTarget={id} popoverTargetAction="hide">×</button></div><p>{description}</p><b>填写示例</b><p className="parameter-help-example">{example}</p></div></>;
}
export function HelpSetting({title,description,example,children}:{title:string,description:string,example:string,children:ReactNode}){return <div className="help-setting"><HelpTip title={title} description={description} example={example}/>{children}</div>}
