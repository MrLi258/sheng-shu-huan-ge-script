import {expect,test,type Page,type APIRequestContext} from '@playwright/test';
import {stringify} from 'yaml';
const headers={'X-Workbench-Token':'e2e-secret'};
const node=(page:Page,id:string)=>page.locator(`.react-flow__node[data-id="${id}"] > .node-label`);
const canvas=(page:Page)=>page.getByRole('region',{name:'工作流编辑画布'});
async function create(request:APIRequestContext,id:string,steps:any[],extras:any={}){
 await request.post('/api/v1/tasks',{headers,data:{id,name:id}});
 const doc=await(await request.get('/api/v1/tasks/'+id,{headers})).json();Object.assign(doc.raw,extras);doc.raw.workflows.main.steps=steps;
 const p=await request.post('/api/v1/tasks/'+id+'/preview',{headers,data:{source_revision:doc.revision,yaml_text:stringify(doc.raw),layout:{}}});expect(p.ok()).toBeTruthy();const preview=await p.json();
 const save=await request.put('/api/v1/tasks/'+id,{headers,data:{source_revision:doc.revision,yaml_text:preview.yaml_text,layout:{},preview_token:preview.preview_token,confirmed:true}});expect(save.ok()).toBeTruthy();
}
async function open(page:Page,id:string){await page.setViewportSize({width:1700,height:1100});await page.goto('/?token=e2e-secret&task='+id);await expect(page.getByLabel('当前文档')).toHaveValue(id)}
async function save(page:Page){await page.getByRole('button',{name:'校验并保存',exact:true}).click();await page.getByRole('button',{name:'确认保存',exact:true}).click();await expect(page.getByRole('status')).toContainText('保存成功')}
test.beforeEach(async({context})=>{await context.grantPermissions(['clipboard-read','clipboard-write'])});

test('Delete撤销恢复完整子树，原生输入、排序和多选互不干扰',async({page,request})=>{
 await create(request,'keys-delete',[{id:'loop',type:'while',max_iterations:2,max_duration_seconds:2,body:[{id:'child',type:'noop'}]},{id:'tail',type:'noop'}]);await open(page,'keys-delete');
 await node(page,'loop').click();await page.keyboard.press('Delete');await expect(node(page,'child')).toHaveCount(0);
 await page.keyboard.press('Control+z');await expect(node(page,'child')).toBeVisible();await expect(page.locator('.save-state')).toHaveText('已保存');
 await node(page,'tail').click();await page.keyboard.press('F2');await page.keyboard.press('Delete');await expect(node(page,'tail')).toBeVisible();await page.keyboard.type('tail');await page.keyboard.press('Tab');
 await node(page,'tail').click();await page.keyboard.press('Alt+ArrowUp');await expect(node(page,'tail')).toBeVisible();await canvas(page).press('Control+z');
 await node(page,'loop').click();await node(page,'tail').click({modifiers:['Shift']});await expect(canvas(page)).toContainText('已选 2 项');await node(page,'tail').click({modifiers:['Shift']});await expect(canvas(page)).toContainText('已选 1 项');
});

test('系统剪贴板可跨标签页任务粘贴，连续粘贴和副本不覆盖剪贴板',async({page,request,context})=>{
 await create(request,'keys-copy',[{id:'one',type:'noop'}]);await create(request,'keys-target',[]);await open(page,'keys-copy');await node(page,'one').click();await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('已复制到系统剪贴板');
 const second=await context.newPage();await open(second,'keys-target');await canvas(second).focus();await second.keyboard.press('Control+v');await expect(node(second,'one-copy')).toBeVisible();
 await canvas(second).press('Control+v');await expect(node(second,'one-copy-2')).toBeVisible();
 await node(second,'one-copy-2').click();await second.keyboard.press('Control+d');await expect(node(second,'one-copy-2-copy')).toBeVisible();
 await canvas(second).press('Control+v');await expect(node(second,'one-copy-3')).toBeVisible();await second.close();
});

test('跨工作流变量引导创建，一次撤销移除节点和声明',async({page,request})=>{
 await create(request,'keys-variable',[{id:'assign',type:'set',variable:'count',value:'count + 1'}],{variables:{count:{type:'integer',default:0}},workflows:{main:{steps:[]},other:{steps:[]}}});await open(page,'keys-variable');
 await node(page,'assign').click();await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('已复制');await page.getByRole('navigation',{name:'命名工作流'}).getByRole('button',{name:'other',exact:true}).click();await canvas(page).press('Control+v');
 const dialog=page.getByRole('dialog',{name:'粘贴依赖检查'});await expect(dialog).toBeVisible();await page.getByLabel('count变量处理').selectOption('@create');await dialog.getByRole('button',{name:'检查并粘贴'}).click();await expect(dialog).toHaveCount(0);await expect(node(page,'assign-copy')).toBeVisible();
 await canvas(page).press('Control+z');await expect(node(page,'assign-copy')).toHaveCount(0);await expect(page.locator('.save-state')).toHaveText('已保存');
});

test('剪切保存后跨任务返回仍能撤销，撤销触发自动保存',async({page,request})=>{
 await create(request,'keys-cut',[{id:'source',type:'noop'}]);await create(request,'keys-cut-target',[]);await open(page,'keys-cut');await page.getByLabel('保存方式').selectOption('auto');
 await node(page,'source').click();await page.keyboard.press('Control+x');await expect(node(page,'source')).toHaveCount(0);await expect(page.getByRole('status')).toContainText('已自动校验并保存');
 await page.getByLabel('当前文档').selectOption('keys-cut-target');await expect(page.getByRole('status')).toContainText('已加载 keys-cut-target');await page.getByLabel('当前文档').selectOption('keys-cut');await expect(page.getByRole('status')).toContainText('已加载 keys-cut');
 await canvas(page).press('Control+z');await expect(node(page,'source')).toBeVisible();await expect(page.getByRole('status')).toContainText('已自动校验并保存');
 const doc=await(await request.get('/api/v1/tasks/keys-cut',{headers})).json();expect(doc.raw.workflows.main.steps[0].id).toBe('source');
});

test('自定义绑定、冲突提示、刷新持久化和弹窗保护',async({page,request})=>{
 await create(request,'keys-config',[{id:'item',type:'noop'}]);await open(page,'keys-config');await node(page,'item').click();await page.getByRole('button',{name:'快捷键',exact:true}).click();
 await page.getByLabel('删除所选主快捷键').press('Alt+Shift+d');await page.getByLabel('复制主快捷键').press('Control+v');await expect(page.getByRole('alert')).toContainText('已用于');
 await page.getByRole('heading',{name:'快捷键设置'}).click();await page.keyboard.press('Delete');await expect(node(page,'item')).toBeVisible();await page.keyboard.press('Escape');
 await node(page,'item').click();await page.keyboard.press('Delete');await expect(node(page,'item')).toBeVisible();await page.keyboard.press('Alt+Shift+d');await expect(node(page,'item')).toHaveCount(0);await canvas(page).press('Control+z');
 await page.reload();await node(page,'item').click();await page.keyboard.press('Alt+Shift+d');await expect(node(page,'item')).toHaveCount(0);
});

test('右键插入点粘贴并保留执行顺序',async({page,request})=>{
 await create(request,'keys-menu',[{id:'a',type:'noop'},{id:'b',type:'noop'}]);await open(page,'keys-menu');await node(page,'b').click();await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('已复制');
 await page.getByRole('button',{name:'插入到 主流程 第 1 位',exact:true}).click({button:'right'});await page.getByRole('menuitem',{name:/粘贴/}).click();await expect(node(page,'b-copy')).toBeVisible();
 await save(page);const doc=await(await request.get('/api/v1/tasks/keys-menu',{headers})).json();expect(doc.raw.workflows.main.steps.map((n:any)=>n.id)).toEqual(['b-copy','a','b']);
});

test('剪贴板拒绝写入不删除，拒绝读取可手动粘贴',async({page,request})=>{
 await create(request,'keys-denied',[{id:'safe',type:'noop'}]);await page.addInitScript(()=>{Object.defineProperty(navigator,'clipboard',{value:{writeText:async()=>{throw Error('denied')},readText:async()=>{throw Error('denied')}}})});await open(page,'keys-denied');
 await node(page,'safe').click();await page.keyboard.press('Control+x');const dialog=page.getByRole('dialog',{name:'手动复制节点'});await expect(dialog).toBeVisible();const text=await page.getByLabel('节点片段 JSON').inputValue();await expect(node(page,'safe')).toBeVisible();await dialog.getByRole('button',{name:'完成'}).click();
 await canvas(page).press('Control+v');await page.getByLabel('节点片段 JSON').fill(text);await page.getByRole('button',{name:'检查并粘贴'}).click();await expect(node(page,'safe-copy')).toBeVisible();
});

test('任务片段粘贴到Scene，跨分支复制不摊平',async({page,request})=>{
 await create(request,'keys-scene',[{id:'choice',type:'if',condition:'true',then:[{id:'left',type:'noop'}],else:[{id:'right',type:'noop'}]}]);await open(page,'keys-scene');
 await node(page,'left').click();await node(page,'right').click({modifiers:['Shift']});await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('共同容器');
 await node(page,'choice').click();await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('已复制');
 await page.getByLabel('文档类型').selectOption('scene');await expect(page.getByLabel('当前文档')).toHaveValue(/scene\./);await expect(page.locator('output[role=status]')).toContainText('已加载');await canvas(page).press('Control+v');await expect(node(page,'choice-copy')).toBeVisible();await expect(node(page,'left-copy')).toBeVisible();
});

test('异步粘贴后上下文变化不会插入旧结果',async({page,request})=>{
 await create(request,'keys-stale',[{id:'a',type:'noop'},{id:'b',type:'noop'}]);await open(page,'keys-stale');await node(page,'a').click();await page.keyboard.press('Control+c');await expect(page.getByRole('status')).toContainText('已复制');
 let release!:()=>void;const gate=new Promise<void>(r=>{release=r});await page.route('**/clipboard/preview',async route=>{await gate;await route.continue()});
 const pending=page.waitForRequest('**/clipboard/preview');await page.keyboard.press('Control+v');await pending;await node(page,'b').click();release();await expect(page.getByRole('status')).toContainText('上下文已变化');await expect(node(page,'a-copy')).toHaveCount(0);
});
