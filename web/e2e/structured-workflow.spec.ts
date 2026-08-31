import {expect,test,type Page} from '@playwright/test';
import {parse,stringify} from 'yaml';
const boxNode=(page:Page,id:string)=>page.locator(`.react-flow__node[data-id="${id}"]`);
const header=(page:Page,id:string)=>boxNode(page,id).locator(':scope > .node-label');
const slot=(page:Page,path:string,index:number)=>page.getByRole('button',{name:`插入到 ${path} 第 ${index} 位`,exact:true});
async function open(page:Page,steps:any[]){
  await page.setViewportSize({width:1920,height:1200});
  await page.route('**/api/v1/tasks/demo',async route=>{const response=await route.fetch(),doc=await response.json();doc.raw.workflows={main:{steps},other:{steps:[{id:'elsewhere',type:'noop'}]}};doc.layout={};await route.fulfill({json:doc})});
  await page.goto('/?token=e2e-secret&task=demo');await expect(header(page,steps[0].id)).toBeVisible();
}
async function yaml(page:Page){await page.getByRole('button',{name:'YAML预览',exact:true}).click();const raw=parse(await page.getByLabel('YAML 文本').inputValue());await page.getByRole('button',{name:'YAML预览',exact:true}).click();return raw}
async function moveTo(page:Page,id:string,target:{x:number;y:number}){const b=(await header(page,id).boundingBox())!;await page.mouse.move(b.x+b.width/2,b.y+28);await page.mouse.down();await page.mouse.move(target.x,target.y,{steps:15});await page.mouse.up()}

test('插入点弹出节点选择，取消不移动所选，新增到准确分支并限制循环节点',async({page})=>{
  const steps=[{id:'first',type:'noop'},{id:'choice',type:'if',then:[],else:[]}];await open(page,steps);
  await header(page,'first').click();await slot(page,'choice.then',1).click();
  const dialog=page.getByRole('dialog',{name:'添加节点'});await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button',{name:/退出循环/})).toBeDisabled();
  await page.screenshot({path:'test-results/compact-node-picker.png'});
  await page.keyboard.press('Escape');await expect(dialog).toHaveCount(0);expect((await yaml(page)).workflows.main.steps).toEqual(steps);
  await slot(page,'choice.then',1).click();await page.getByLabel('搜索新增节点').fill('延时');await page.keyboard.press('ArrowDown');await page.keyboard.press('Enter');
  await expect(dialog).toHaveCount(0);expect((await yaml(page)).workflows.main.steps[1].then[0].type).toBe('sleep');
  await slot(page,'choice.else',1).click();await page.getByLabel('搜索新增节点').fill('ocr');await dialog.getByRole('button',{name:/OCR识别/}).click();
  expect((await yaml(page)).workflows.main.steps[1].else.map((n:any)=>n.type)).toEqual(['ocr','regex']);
});

test('紧凑卡片长文字截断，详情折叠不隐藏结构，拖动无效则归位',async({page})=>{
  const long='click-daily-activity-dungeon-adventure-exp-purchase-count-popup-ensure-button';
  const steps=[{id:'loop',type:'while',condition:'matches("a-long-template-condition")',body:[{id:'choose',type:'if',condition:'remain > 0',then:[{id:long,type:'click'}],else:[{id:'no',type:'noop'}]}]},{id:'tail',type:'noop'}];await open(page,steps);
  expect(await header(page,long).locator('b').evaluate(el=>getComputedStyle(el).textOverflow)).toBe('ellipsis');
  const before=(await header(page,'loop').boundingBox())!;await moveTo(page,'loop',{x:before.x+before.width/2+80,y:before.y+35});
  await expect.poll(async()=>Math.round((await header(page,'loop').boundingBox())!.x)).toBe(Math.round(before.x));
  await page.getByRole('button',{name:'展开全部详情',exact:true}).click();await expect(header(page,'loop').locator('.node-detail')).toBeVisible();
  await page.getByRole('button',{name:'折叠全部详情',exact:true}).click();await expect(header(page,'loop').locator('.node-detail')).toHaveCount(0);await expect(header(page,long)).toBeVisible();
  await header(page,'loop').getByRole('button',{name:/收起结构/}).click();await expect(header(page,long)).toHaveCount(0);
  await header(page,'loop').getByRole('button',{name:/展开结构/}).click();await expect(header(page,long)).toBeVisible();
  expect((await yaml(page)).workflows.main.steps).toEqual(steps);await page.screenshot({path:'test-results/compact-workflow.png'});
});

test('拖放只通过插入点重排，父子去重并拒绝移入自身',async({page})=>{
  await open(page,[{id:'a',type:'noop'},{id:'b',type:'noop'},{id:'choice',type:'if',then:[]}]);
  let b=(await slot(page,'主流程',1).boundingBox())!;await moveTo(page,'b',{x:b.x+b.width/2,y:b.y+b.height/2});
  expect((await yaml(page)).workflows.main.steps.map((n:any)=>n.id)).toEqual(['b','a','choice']);
  await slot(page,'choice.else',1).hover(); // YAML preview remounts the canvas; wait for its restored viewport to settle.
  b=(await slot(page,'choice.else',1).boundingBox())!;await moveTo(page,'a',{x:b.x+b.width/2,y:b.y+b.height/2});
  let raw=await yaml(page);expect(raw.workflows.main.steps[1].else[0].id).toBe('a');
  await page.getByRole('button',{name:'撤销',exact:true}).click();raw=await yaml(page);expect(raw.workflows.main.steps.map((n:any)=>n.id)).toEqual(['b','a','choice']);
});

test('最近循环出口、局部终止以及聚焦视口恢复',async({page})=>{
  await open(page,[{id:'loop',type:'while',body:[{id:'inner',type:'while',body:[{id:'stop',type:'break'}]},{id:'choose',type:'if',then:[{id:'again',type:'continue'}],else:[{id:'leave',type:'break'}]}]},{id:'result',type:'if',then:[{id:'done',type:'return'}],else:[{id:'bad',type:'fail'}]}]);
  for(const id of ['stop→@join:inner:break','again→loop:continue','leave→@join:loop:break'])await expect(page.locator(`.react-flow__edge[data-id="${id}"]`)).toBeAttached();
  for(const id of ['done','bad'])await expect(page.locator(`.react-flow__edge[data-id^="${id}→"]`)).toHaveCount(0);
  await page.locator('.react-flow').screenshot({path:'test-results/compact-control-flow.png'});
  const transform=await page.locator('.react-flow__viewport').getAttribute('style');
  await header(page,'choose').click();await page.getByRole('button',{name:'聚焦 then'}).click();await expect(header(page,'again')).toBeVisible();
  await page.getByRole('button',{name:'返回总览',exact:true}).click();await expect(page.locator('.react-flow__viewport')).toHaveAttribute('style',transform!);
});

test('搜索展开整体收起祖先，详情和颜色不改YAML',async({page})=>{
  const steps=[{id:'loop',type:'while',body:[{id:'choose',type:'if',then:[{id:'Bad',type:'noop'}],else:[]}]}];await open(page,steps);
  await header(page,'loop').getByRole('button',{name:/收起结构/}).click();await page.getByLabel('查找画布节点').fill('Bad');await page.getByRole('button',{name:'main / Bad',exact:true}).click();
  await expect(header(page,'Bad')).toBeInViewport();await page.getByLabel('查找画布节点').fill('');
  await page.getByText('分类配色',{exact:true}).click();await page.getByLabel('控制颜色预设',{exact:true}).selectOption('#54C7B0');
  expect((await yaml(page)).workflows.main.steps).toEqual(steps);
});

test('分类和独立折叠状态保存重载，兼容旧位置',async({page,request})=>{
  const headers={'X-Workbench-Token':'e2e-secret'},id='compact-save';await request.post('/api/v1/tasks',{headers,data:{id,name:'紧凑保存测试'}});
  const doc=await(await request.get('/api/v1/tasks/'+id,{headers})).json();doc.raw.workflows.main.steps=[{id:'loop',type:'while',max_iterations:2,max_duration_seconds:10,body:[{id:'child',type:'noop'}]}];
  const layout={nodes:{loop:{x:99999,y:99999,collapsed:false}}};const p=await(await request.post('/api/v1/tasks/'+id+'/preview',{headers,data:{source_revision:doc.revision,yaml_text:stringify(doc.raw),layout}})).json();
  expect((await request.put('/api/v1/tasks/'+id,{headers,data:{source_revision:doc.revision,yaml_text:p.yaml_text,layout,preview_token:p.preview_token,confirmed:true}})).ok()).toBeTruthy();
  await page.goto('/?token=e2e-secret&task='+id);await expect(header(page,'child')).toBeVisible();await page.getByRole('button',{name:'折叠全部详情',exact:true}).click();
  await page.getByText('分类配色',{exact:true}).click();await page.getByLabel('控制颜色预设',{exact:true}).selectOption('#54C7B0');await page.getByText('分类配色',{exact:true}).click();
  await page.getByRole('button',{name:'校验并保存',exact:true}).click();await page.getByRole('button',{name:'确认保存',exact:true}).click();await expect(page.getByRole('status')).toContainText('保存成功');
  await page.getByRole('button',{name:'重新加载',exact:true}).click();await expect(header(page,'child')).toBeVisible();
  const saved=await(await request.get('/api/v1/tasks/'+id,{headers})).json();expect(saved.raw).toEqual(doc.raw);expect(saved.layout.categoryColors['控制']).toBe('#54C7B0');expect(saved.layout.nodes.loop.detailsCollapsed).toBe(true);expect(saved.layout.nodes.loop.structureCollapsed).toBe(false);expect(saved.layout.nodes.loop.x).toBe(99999);
});

test('200节点与五层结构可显示和定位',async({page})=>{
  let nested:any={id:'deepest',type:'noop'};for(let i=0;i<5;i++)nested={id:'loop-'+i,type:'while',body:[nested]};
  await open(page,[nested,...Array.from({length:194},(_,i)=>({id:'long-workflow-step-'+i,type:'noop'}))]);
  await page.getByLabel('查找画布节点').fill('deepest');await page.getByRole('button',{name:'main / deepest',exact:true}).click();await expect(header(page,'deepest')).toBeInViewport();
  await page.getByLabel('查找画布节点').fill('long-workflow-step-193');await page.getByRole('button',{name:'main / long-workflow-step-193',exact:true}).click();await expect(header(page,'long-workflow-step-193')).toBeInViewport();
});

test('悬停点显形、键盘可看全文，小屏新增浮层不越界',async({page})=>{
  const id='very-long-node-name-for-keyboard-reading-and-compact-ellipsis';await open(page,[{id,type:'noop'}]);
  const add=slot(page,'主流程',1);await page.mouse.move(0,0);
  await expect(add.locator('span')).toHaveCSS('width','6px');await add.hover();await expect(add.locator('span')).toHaveCSS('width','24px');
  await header(page,id).focus();await expect(header(page,id).getByRole('tooltip')).toBeVisible();
  await page.setViewportSize({width:600,height:900});await add.scrollIntoViewIfNeeded();await add.click();
  const dialog=page.getByRole('dialog',{name:'添加节点'});await expect(dialog).toBeVisible();const b=(await dialog.boundingBox())!;expect(b.x).toBeGreaterThanOrEqual(0);expect(b.x+b.width).toBeLessThanOrEqual(600);
  await page.keyboard.press('Escape');await expect(add).toBeFocused();
});

test('相反方向的退出路径仍使用独立通道',async({page})=>{
  await open(page,[{id:'loop',type:'while',body:[{id:'choice',type:'if',then:[{id:'break-left',type:'break'}],else:[{id:'continue-right',type:'continue'}]}]},{id:'tail',type:'noop'}]);
  await expect(page.locator('.react-flow__edge[data-id="break-left→@join:loop:break"]')).toBeAttached();
  await expect(page.locator('.react-flow__edge[data-id="continue-right→loop:continue"]')).toBeAttached();
  await page.locator('.react-flow').screenshot({path:'test-results/compact-opposite-exits.png'});
});
