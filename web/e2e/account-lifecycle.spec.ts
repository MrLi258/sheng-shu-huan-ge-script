import {expect,test} from '@playwright/test';

test('切号工作流：节点联动、账号字段映射、分支保存与单节点调试',async({page})=>{
  const pageErrors:Error[]=[];
  page.on('pageerror',error=>pageErrors.push(error));
  await page.goto('/?token=e2e-secret&task=demo');
  await page.getByRole('button',{name:'调度中心',exact:true}).click();
  await page.getByRole('button',{name:'切号工作流',exact:true}).click();
  await expect(page.getByRole('heading',{name:'切号工作流'})).toBeVisible();
  await expect(page.locator('.lifecycle-canvas .react-flow')).toBeVisible();

  await page.getByRole('button',{name:'＋ 工作流',exact:true}).last().click();
  await page.locator('.react-flow__node').filter({hasText:'身份核验'}).first().click();
  await expect(page.getByText(/retry_count\s+integer/)).toBeVisible();
  await page.getByLabel('retry_count 来源').selectOption('omit');
  await expect(page.getByLabel('retry_count 来源')).toHaveValue('omit');

  // 布尔结果会自动生成“成立/不成立”端口；下拉连接与画布连线共享 routes。
  await page.getByLabel('路由输出').selectOption('matched');

  // Boolean 分支沿用身份门禁的接口端口；下拉连接和画布连线写入同一 routes。
  const identity=page.locator('.react-flow__node').filter({hasText:'身份核验'}).first();
  await page.getByLabel(/匹配 下一步/).first().selectOption({label:'账号方案'});
  await page.getByRole('button',{name:'预览并保存'}).click();
  await expect(page.getByRole('heading',{name:/保存预览/})).toBeVisible();
  await expect(page.getByRole('button',{name:/确认保存/})).toBeVisible();
  await page.getByRole('button',{name:/确认保存/}).click();
  await expect(page.getByRole('status').filter({hasText:'已保存'})).toBeVisible();

  await page.getByLabel('测试账号').check();
  await page.getByRole('button',{name:'调试此节点'}).click();
  await expect(page.getByRole('status').filter({hasText:'调试运行'})).toBeVisible();
  await expect(page.getByText('参数来源')).toBeVisible();
  expect(pageErrors).toEqual([]);
});

test('切号工作流在窄屏保持画布和调试区可见',async({page})=>{
  await page.setViewportSize({width:390,height:844});
  await page.goto('/?token=e2e-secret&task=demo');
  await page.getByRole('button',{name:'调度中心',exact:true}).click();
  await page.getByRole('button',{name:'切号工作流',exact:true}).click();
  await expect(page.locator('.lifecycle-canvas .react-flow')).toBeVisible();
  await expect(page.getByRole('heading',{name:'账号上下文调试'})).toBeVisible();
  await expect(page.getByRole('button',{name:'配置所选步骤'})).toBeVisible();
  await page.getByRole('button',{name:'配置所选步骤'}).click();
  await expect(page.getByRole('complementary',{name:'节点配置'})).toHaveClass(/is-open/);
  await page.getByRole('button',{name:'关闭'}).click();
  await expect(page.getByRole('complementary',{name:'节点配置'})).not.toHaveClass(/is-open/);
  await expect(page.locator('body')).not.toHaveCSS('overflow-x','hidden');
});
