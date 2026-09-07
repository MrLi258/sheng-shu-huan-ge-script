import {expect,test} from '@playwright/test';

test('工作流名称创建前校验并支持重命名和删除',async({page})=>{
 await page.goto('/?token=e2e-secret&task=demo');
 const workflows=page.getByRole('navigation',{name:'命名工作流'});
 const submit=async(button:string,value?:string)=>{await workflows.getByRole('button',{name:button,exact:true}).click();const dialog=page.getByRole('dialog');if(value!==undefined)await dialog.getByLabel('工作流名称').fill(value);await dialog.getByRole('button',{name:value===undefined?'确认删除':'确认',exact:true}).click()};
 await submit('新增工作流','bad_name');
 await expect(page.getByRole('status')).toContainText('只能使用小写字母、数字和连字符');
 await expect(workflows.getByRole('button',{name:'bad_name',exact:true})).toHaveCount(0);

 await page.getByRole('dialog').getByLabel('工作流名称').fill('temporary-flow');
 await page.getByRole('dialog').getByRole('button',{name:'确认',exact:true}).click();
 await expect(workflows.getByRole('button',{name:'temporary-flow',exact:true})).toHaveAttribute('aria-pressed','true');

 await submit('重命名当前工作流','renamed-flow');
 await expect(workflows.getByRole('button',{name:'renamed-flow',exact:true})).toHaveAttribute('aria-pressed','true');

 await submit('删除当前工作流');
 await expect(workflows.getByRole('button',{name:'renamed-flow',exact:true})).toHaveCount(0);
 await expect(workflows.getByRole('button',{name:'main',exact:true})).toHaveAttribute('aria-pressed','true');
});
