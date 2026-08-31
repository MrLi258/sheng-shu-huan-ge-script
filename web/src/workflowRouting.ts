export type Point={x:number;y:number};
export type Rect={x:number;y:number;width:number;height:number};
export function crossesRect(a:Point,b:Point,r:Rect){return a.x===b.x?a.x>r.x&&a.x<r.x+r.width&&Math.max(a.y,b.y)>r.y&&Math.min(a.y,b.y)<r.y+r.height:a.y===b.y&&a.y>r.y&&a.y<r.y+r.height&&Math.max(a.x,b.x)>r.x&&Math.min(a.x,b.x)<r.x+r.width}
export function simplify(p:Point[]){return p.filter((v,i)=>!i||i===p.length-1||!((p[i-1].x===v.x&&v.x===p[i+1].x)||(p[i-1].y===v.y&&v.y===p[i+1].y)))}
// Search only when the structural route is obstructed, on card boundaries rather than pixels.
export function routeAround(preferred:Point[],obstacles:Rect[]):Point[]{
  const clear=(a:Point,b:Point)=>!obstacles.some(r=>crossesRect(a,b,r));
  if(preferred.slice(1).every((p,i)=>clear(preferred[i],p)))return simplify(preferred);
  const start=preferred[0],end=preferred.at(-1)!;
  const xs=[...new Set([...preferred.map(p=>p.x),...obstacles.flatMap(r=>[r.x-12,r.x+r.width+12])])].sort((a,b)=>a-b),ys=[...new Set([...preferred.map(p=>p.y),...obstacles.flatMap(r=>[r.y-12,r.y+r.height+12])])].sort((a,b)=>a-b);
  const key=(x:number,y:number)=>y*xs.length+x,origin=key(xs.indexOf(start.x),ys.indexOf(start.y)),goal=key(xs.indexOf(end.x),ys.indexOf(end.y));
  const point=(id:number)=>({x:xs[id%xs.length],y:ys[Math.floor(id/xs.length)]});
  const costs=new Map([[origin,0]]),prev=new Map<number,number>(),heap:{id:number;score:number}[]=[];
  function push(id:number,score:number){let i=heap.length;heap.push({id,score});while(i){const p=(i-1)>>1;if(heap[p].score<=score)break;[heap[i],heap[p]]=[heap[p],heap[i]];i=p}}
  function pop(){const first=heap[0],last=heap.pop()!;if(heap.length){heap[0]=last;let i=0;while(i*2+1<heap.length){let c=i*2+1;if(c+1<heap.length&&heap[c+1].score<heap[c].score)c++;if(heap[i].score<=heap[c].score)break;[heap[i],heap[c]]=[heap[c],heap[i]];i=c}}return first}
  push(origin,0);const visited=new Set<number>();
  while(heap.length){const {id}=pop();if(visited.has(id))continue;visited.add(id);
    if(id===goal){const result=[end];let current=id;while(current!==origin){current=prev.get(current)!;result.push(point(current))}return simplify(result.reverse())}
    const x=id%xs.length,y=Math.floor(id/xs.length),a=point(id);
    for(const [nx,ny] of [[x-1,y],[x+1,y],[x,y-1],[x,y+1]]){if(nx<0||ny<0||nx>=xs.length||ny>=ys.length)continue;
      const next=key(nx,ny),b=point(next);if(visited.has(next)||!clear(a,b))continue;
      const parent=prev.has(id)?point(prev.get(id)!):undefined,turn=parent&&((parent.x===a.x)!==(a.x===b.x))?4:0;
      const cost=costs.get(id)!+Math.abs(a.x-b.x)+Math.abs(a.y-b.y)+turn;if(cost>=(costs.get(next)??Infinity))continue;
      costs.set(next,cost);prev.set(next,id);push(next,cost+Math.abs(b.x-end.x)+Math.abs(b.y-end.y));
    }
  }throw new Error('无法在节点之间找到连线路径');
}
