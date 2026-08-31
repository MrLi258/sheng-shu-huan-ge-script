import {useEffect,useRef,type ReactNode} from 'react';

/** Only the preview content scrolls; decision buttons stay outside it. */
export function ConfirmationPanel({children,actions,label}:{children:ReactNode;actions:ReactNode;label:string}){
  const panel=useRef<HTMLElement>(null);
  useEffect(()=>{panel.current?.scrollIntoView?.({block:'nearest'})},[]);
  return <section ref={panel} className="confirm" role="region" aria-label={label}><div className="confirm-body" tabIndex={0} aria-label={label+'内容'}>{children}</div><div className="confirm-actions">{actions}</div></section>;
}
