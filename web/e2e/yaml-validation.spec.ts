import {test,expect} from '@playwright/test';
test('非法任务无法加载为可编辑流程，错误包含重复键和行号',async({page})=>{
 await page.goto('/?token=e2e-secret&task=zz-invalid-yaml');
 await expect(page.locator('header output')).toContainText("YAML 重复键 'name'");
 await expect(page.locator('header output')).toContainText('第 2 行');
 await expect(page.locator('header output')).toContainText('第 3 行');
 await expect(page.getByRole('button',{name:'校验并保存',exact:true})).toBeDisabled();
 await expect(page.locator('.react-flow__node').filter({has:page.locator('.node-label')})).toHaveCount(0);
 await page.getByLabel('当前文档').selectOption('demo');
 await expect(page.locator('.react-flow__node[data-id="first"]')).toBeVisible();
 await page.getByLabel('当前文档').selectOption('zz-invalid-yaml');
 await expect(page.locator('header output')).toContainText('加载失败');
 await expect(page.getByLabel('当前文档')).toHaveValue('demo');
});
test('非JSON服务器错误不会掩盖成用户JSON格式错误',async({page})=>{
 await page.goto('/?token=e2e-secret&task=demo');
 await expect(page.getByLabel('当前文档')).toHaveValue('demo');
 await page.route('**/api/v1/tasks/demo/preview',route=>route.fulfill({status:500,contentType:'text/plain',body:'Internal Server Error'}));
 await page.getByRole('button',{name:'校验并保存',exact:true}).click();
 await expect(page.locator('header output')).toContainText('HTTP 500');
 await expect(page.locator('header output')).not.toContainText('Unexpected token');
});
