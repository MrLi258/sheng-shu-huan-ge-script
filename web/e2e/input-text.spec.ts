import{expect,test}from'@playwright/test';

test('文本输入节点可编辑表达式、清空和提交方式',async({page})=>{
  await page.goto('/?token=e2e-secret');
  await page.getByRole('button',{name:/文本输入/}).click();
  await page.getByRole('combobox',{name:'文本表达式'}).fill('"demo@example.com"');
  await expect(page.getByRole('checkbox',{name:'输入前清空'})).toBeChecked();
  const submitField=page.locator('.field').filter({has:page.getByText('输入后提交',{exact:true})});
  await submitField.getByRole('checkbox',{name:'使用默认值 / 省略'}).uncheck();
  await page.getByRole('combobox',{name:'输入后提交'}).selectOption('tab');
  await page.getByRole('button',{name:'YAML预览'}).click();
  await expect(page.getByLabel('YAML 文本')).toContainText('type: input-text');
  await expect(page.getByLabel('YAML 文本')).toContainText('submit: tab');
});
