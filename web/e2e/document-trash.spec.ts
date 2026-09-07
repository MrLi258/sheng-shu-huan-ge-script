import {expect,test} from '@playwright/test';

test('current document can be recycled and restored',async({page,request})=>{
 const headers={'X-Workbench-Token':'e2e-secret'};
 expect((await request.post('/api/v1/tasks',{headers,data:{id:'e2e-trash',name:'待清理任务'}})).ok()).toBeTruthy();
 await page.goto('/?token=e2e-secret&task=e2e-trash');
 await expect(page.getByLabel('当前文档')).toHaveValue('e2e-trash');
 await page.getByRole('button',{name:'删除当前文档'}).click();
 await page.getByRole('button',{name:'删除所选（1）'}).click();
 await expect(page.getByRole('region',{name:'文档操作预览'})).toContainText('e2e-trash');
 await page.getByRole('button',{name:'确认移入回收站'}).click();
 await expect(page.getByText('回收站（1）')).toBeVisible();
 await page.getByRole('button',{name:'回收站（1）'}).click();
 await page.getByText('待清理任务').click();
 await page.getByRole('button',{name:'恢复所选'}).click();
 await page.getByRole('button',{name:'确认恢复'}).click();
 await expect(page.getByText('回收站（0）')).toBeVisible();
});
