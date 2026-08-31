import {test,expect} from '@playwright/test';
test('业务参数窄侧栏布局与所有点击说明',async({page})=>{
 await page.setViewportSize({width:1440,height:1000});
 await page.route('**/api/v1/tasks/caller',async route=>{
  const response=await route.fetch(),doc=await response.json();
  doc.raw.variables.purchase_exp_up_level={type:'integer',default:3};
  doc.raw.user_parameters={purchase_exp_up_level:{variable:'purchase_exp_up_level',label:'经验药水等级',default:3,choices:[1,2,3]}};
  await route.fulfill({json:doc});
 });
 await page.goto('/?token=e2e-secret&task=caller');
 const editor=page.locator('.user-parameters');await editor.locator(':scope > summary').click();
 await expect(editor.locator('.parameter-card')).not.toHaveAttribute('open','');
 await editor.locator('.parameter-summary').click();
 for(const width of [220,180]){
  if(width===180){const b=(await page.getByRole('separator',{name:'调整左侧边栏宽度'}).boundingBox())!;await page.mouse.move(b.x+3,b.y+30);await page.mouse.down();await page.mouse.move(b.x-37,b.y+30);await page.mouse.up();}
  expect(await editor.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true);
  for(const checkbox of await editor.locator('.parameter-check input').all()){
   const c=(await checkbox.boundingBox())!,label=await checkbox.locator('..').locator('span').boundingBox();
   expect(c.width).toBe(18);expect(label!.width).toBeGreaterThanOrEqual(24);expect(label!.height).toBeLessThanOrEqual(36);expect(Math.abs(c.y+c.height/2-label!.y-label!.height/2)).toBeLessThan(5);
  }
 }
 for(const button of await editor.getByRole('button',{name:/使用说明$/}).all()){
  await button.click();const note=page.locator('.parameter-help-popover:popover-open');
  await expect(note).toBeVisible();await expect(note).toContainText('填写示例');
  const b=(await note.boundingBox())!;expect(b.x).toBeGreaterThanOrEqual(0);expect(b.x+b.width).toBeLessThanOrEqual(1440);
  await page.keyboard.press('Escape');await expect(note).toHaveCount(0);
 }
 const help=editor.getByRole('button',{name:'必填使用说明',exact:true});await help.focus();await page.keyboard.press('Enter');
 await expect(page.locator('.parameter-help-popover:popover-open')).toContainText('默认值也能满足必填要求');
 await page.screenshot({path:'test-results/public-parameter-help.png'});
 await page.getByRole('button',{name:'关闭说明',exact:true}).click();
 await expect(editor.getByRole('checkbox',{name:'必填',exact:true})).not.toBeChecked();
 await editor.getByRole('checkbox',{name:'必填',exact:true}).check();
 await expect(editor.getByRole('checkbox',{name:'必填',exact:true})).toBeChecked();
 await expect(editor.getByRole('checkbox',{name:'提供用户默认值',exact:true})).toBeChecked();
 await editor.getByLabel('中文名称',{exact:true}).scrollIntoViewIfNeeded();
 await page.screenshot({path:'test-results/public-parameter-layout.png'});
 await editor.getByLabel('中文名称',{exact:true}).fill('我的药水等级');
 await editor.locator('.parameter-summary').click();
 await expect(editor.locator('.parameter-card')).not.toHaveAttribute('open','');
 await expect(editor.locator('.parameter-summary')).toContainText('我的药水等级');
 await editor.getByLabel('公开变量',{exact:true}).selectOption('level');
 await editor.getByRole('button',{name:'公开为用户参数',exact:true}).click();
 await expect(editor.locator('.parameter-card')).toHaveCount(2);
 await expect(editor.locator('.parameter-card').nth(1)).toHaveAttribute('open','');
 await expect(editor.locator('.parameter-card').first()).not.toHaveAttribute('open','');
 await editor.locator('.parameter-summary').first().click();
 await expect(editor.locator('.parameter-card').first().getByLabel('中文名称',{exact:true})).toHaveValue('我的药水等级');
 await expect(editor.locator('.parameter-card').first().getByRole('checkbox',{name:'必填',exact:true})).toBeChecked();
 await editor.locator('.parameter-summary').first().click();
 await editor.locator('.parameter-summary').nth(1).click();
 await editor.locator(':scope > summary').scrollIntoViewIfNeeded();
 await page.screenshot({path:'test-results/public-parameters-collapsed.png'});
});


