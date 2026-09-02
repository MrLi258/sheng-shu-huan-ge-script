import {test,expect} from '@playwright/test';
test('编辑和调试共享节点视觉、连线与布局配色',async({page})=>{
  await page.setViewportSize({width:1920,height:1200});
  await page.route('**/api/v1/tasks/demo',async route=>{
    const response=await route.fetch(),doc=await response.json();
    doc.layout={categoryColors:{动作:'#44AA99'},nodes:{first:{color:'#AB78CD',note:'同一份备注',detailsCollapsed:false}}};
    await route.fulfill({json:doc});
  });
  await page.goto('/?token=e2e-secret&task=demo');
  const card=page.locator('.react-flow__node[data-id="first"] > .node-label');
  await expect(card).toBeVisible();
  const appearance=()=>card.evaluate(el=>{const s=getComputedStyle(el);return [s.width,s.height,s.fontFamily,s.fontSize,s.fontWeight,s.borderRadius,s.borderLeftColor,s.backgroundColor,el.textContent]});
  const editor=await appearance();
  const tap=page.locator('.react-flow__node[data-id="tap"] > .node-label');
  const accent=await tap.evaluate(el=>getComputedStyle(el).borderLeftColor);
  await expect(page.locator('.react-flow__edge')).toHaveCount(3);
  const edgeCount=3; // Both canvases must expose the fixture's three edges, even during layout remeasurement.
  await page.getByRole('button',{name:'运行与调试',exact:true}).click();
  await expect(card).toBeVisible();
  await expect.poll(appearance).toEqual(editor);
  await expect.poll(()=>tap.evaluate(el=>getComputedStyle(el).borderLeftColor)).toBe(accent);
  await expect(page.locator('.react-flow__edge')).toHaveCount(edgeCount);
  expect(edgeCount).toBeGreaterThan(0);
  await expect(page.locator('.react-flow__node-default')).toHaveCount(0);
  await expect(page.locator('.insertion-node')).toHaveCount(0);
  await page.getByRole('button',{name:'折叠全部详情',exact:true}).click();
  await expect(card.locator('.node-detail')).toHaveCount(0);
  await page.screenshot({path:'test-results/debug-canvas-parity.png'});
});
