import{expect,test}from'@playwright/test';

test.beforeEach(async({page})=>{await page.goto('/?token=e2e-secret');await expect(page.getByRole('button',{name:'外观'})).toBeVisible()});

test('主题实时预览、取消、保存和跨标签页同步',async({page,context})=>{
  await page.getByRole('button',{name:'外观'}).click();await page.getByRole('button',{name:'日间清晰'}).click();
  await expect.poll(()=>page.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--bg').trim())).toBe('#f3f6fa');
  await page.getByRole('button',{name:'取消'}).click();await expect.poll(()=>page.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--bg').trim())).toBe('#101827');
  await page.getByRole('button',{name:'外观'}).click();await page.getByRole('button',{name:'日间清晰'}).click();await page.getByRole('button',{name:'应用并保存'}).click();
  const other=await context.newPage();await other.goto('/?token=e2e-secret');await expect.poll(()=>other.evaluate(()=>getComputedStyle(document.documentElement).getPropertyValue('--bg').trim())).toBe('#f3f6fa');
  await page.reload();await expect.poll(()=>page.evaluate(()=>JSON.parse(localStorage.getItem('workbench-appearance-v1')!).preset)).toBe('light');
});

test('区域字号、对比度保护和本地图片背景',async({page})=>{
  await page.getByRole('button',{name:'外观'}).click();await page.getByRole('tab',{name:'字体与大小'}).click();
  const globalSize=page.locator('fieldset').filter({hasText:'全局 UI'}).locator('input[type=range]');await globalSize.fill('18');
  await expect.poll(()=>page.evaluate(()=>document.documentElement.style.getPropertyValue('--area-global-size'))).toBe('18px');
  await page.getByRole('tab',{name:'高级颜色'}).click();const textColor=page.locator('.appearance-color-grid label').filter({hasText:'正文'}).locator('input[type=color]');await textColor.fill('#101827');
  await expect(page.getByText(/正文与背景对比度不足/).first()).toBeVisible();await expect(page.getByRole('button',{name:'应用并保存'})).toBeDisabled();
  await page.getByRole('button',{name:'恢复全部默认'}).click();await page.getByRole('tab',{name:'主题与背景'}).click();
  await page.getByLabel('上传背景图片').setInputFiles({name:'background.png',mimeType:'image/png',buffer:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64')});
  await expect(page.getByText(/background\.png/)).toBeVisible();await page.getByRole('button',{name:'应用并保存'}).click();
  await expect.poll(()=>page.evaluate(()=>document.documentElement.style.getPropertyValue('--appearance-image'))).toContain('blob:');await page.reload();await expect.poll(()=>page.evaluate(()=>document.documentElement.style.getPropertyValue('--appearance-image'))).toContain('blob:');
});
