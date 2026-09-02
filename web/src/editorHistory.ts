import type {EditorSnapshot} from './editorModel';
import type {TaskDocument} from './types';

export function documentContent(raw:any,layout:any){
  const clean=structuredClone(layout||{});
  for(const key of ['source_revision','schema_version','task_id'])delete clean[key];
  clean.nodes=Object.fromEntries(Object.entries(clean.nodes||{}).filter(([,v])=>Object.keys(v as object).length));
  // YAML loading can reorder mappings; key order is not an edit.
  function sorted(value:any):any{return Array.isArray(value)?value.map(sorted):value&&typeof value==='object'?Object.fromEntries(Object.keys(value).sort().map(k=>[k,sorted(value[k])])):value}
  return JSON.stringify(sorted({raw,layout:clean}));
}
type Entry={past:EditorSnapshot[];future:EditorSnapshot[];baseline:string;revision:string};
export class EditorHistory{
  entries=new Map<string,Entry>();
  key='';
  group:Element|null=null;
  get current(){return this.entries.get(this.key)}
  get past(){return this.current?.past||[]}
  get future(){return this.current?.future||[]}
  load(doc:TaskDocument,reset=false){
    this.key=(doc.kind||'task')+':'+doc.task_id;this.group=null;
    const old=this.current,baseline=documentContent(doc.raw,doc.layout);
    const changed=!!old&&(old.revision!==doc.revision||old.baseline!==baseline);
    if(reset||!old||changed)this.entries.set(this.key,{past:[],future:[],baseline,revision:doc.revision});
    return changed;
  }
  saved(doc:TaskDocument){const entry=this.entries.get((doc.kind||'task')+':'+doc.task_id);if(entry){entry.baseline=documentContent(doc.raw,doc.layout);entry.revision=doc.revision}}
  dirty(raw:any,layout:any){return documentContent(raw,layout)!==this.current?.baseline}
  record(before:EditorSnapshot,group:Element|null){
    const entry=this.current;if(!entry)return;
    if(!group||group!==this.group)entry.past=[...entry.past.slice(-49),structuredClone(before)];
    entry.future=[];this.group=group;
  }
  travel(current:EditorSnapshot,redo=false){
    const entry=this.current;if(!entry)return;
    const list=redo?entry.future:entry.past,next=redo?list.shift():list.pop();if(!next)return;
    if(redo)entry.past=[...entry.past.slice(-49),structuredClone(current)];else entry.future.unshift(structuredClone(current));
    this.group=null;return next;
  }
  clear(){if(this.current){this.current.past=[];this.current.future=[]}this.group=null}
}
