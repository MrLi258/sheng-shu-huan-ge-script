export const categoryColors:Record<string,string>={动作:'#6EA8FE',视觉:'#54C7B0',变量:'#B49AF4',控制:'#D8BD7A',控制流:'#F0A563',复用:'#8E9FF5',结束:'#CF9AA8'};
export const categoryIcons:Record<string,string>={动作:'↗',视觉:'◎',变量:'ƒ',控制:'◷',控制流:'◇',复用:'▣',结束:'■'};
export const detailCollapsed=(meta:any={})=>meta.detailsCollapsed??meta.collapsed??true;
export const structureCollapsed=(meta:any={})=>meta.structureCollapsed??meta.collapsed??false;
export function normalizeLayout(layout:any){
  const next=structuredClone(layout||{});
  for(const meta of Object.values(next.nodes||{}) as any[]){
    if(Object.hasOwn(meta,'collapsed')){meta.detailsCollapsed??=meta.collapsed;meta.structureCollapsed??=meta.collapsed;delete meta.collapsed}
  }
  return next;
}
export function nodeColor(category:string,colors:Record<string,string>={},meta:any={}){return meta.color||colors[category]||categoryColors[category]||'#94A3B8'}
