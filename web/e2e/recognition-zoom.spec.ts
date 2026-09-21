import {expect,test} from '@playwright/test';

test('模板图片放大后能滚动到全部四边，并利用可用高度',async({page})=>{
  await page.setViewportSize({width:1440,height:900});
  await page.goto('/?token=e2e-secret&task=demo');
  await page.addStyleTag({path:'src/style.css'});
  await page.getByRole('button',{name:'模板识别'}).click();
  await page.getByRole('button',{name:'固定当前 ADB 截图'}).click();
  const frame=page.locator('.recognition-original .recognition-image-frame');
  const image=frame.locator('.recognition-image');
  await expect(image).toHaveAttribute('src',/^data:/);
  const initial=await frame.evaluate(element=>{
    const box=element.getBoundingClientRect(),image=element.querySelector('img')!.getBoundingClientRect();
    return {height:box.height,imageHeight:image.height};
  });
  expect(initial.height).toBeGreaterThan(600);
  expect(initial.imageHeight).toBeLessThanOrEqual(initial.height);
  await page.getByRole('button',{name:'放大对比图片'}).click();
  const partial=await frame.evaluate(element=>{
    element.scrollTop=element.scrollHeight;
    return {scrollY:element.scrollTop,bottom:element.querySelector('img')!.getBoundingClientRect().bottom-element.getBoundingClientRect().bottom};
  });
  expect(partial.scrollY).toBeGreaterThan(0);
  expect(partial.bottom).toBeLessThanOrEqual(2);
  await frame.evaluate(element=>{element.scrollTop=0});
  for(let i=0;i<3;i++)await page.getByRole('button',{name:'放大对比图片'}).click();
  await expect(page.getByLabel('当前图片缩放')).toHaveText('200%');
  const limits=await frame.evaluate(element=>{
    const image=element.querySelector('.recognition-image')!;
    const top=()=>image.getBoundingClientRect().top-element.getBoundingClientRect().top;
    const left=()=>image.getBoundingClientRect().left-element.getBoundingClientRect().left;
    const first={top:top(),left:left()};
    element.scrollTo(element.scrollWidth,element.scrollHeight);
    const box=element.getBoundingClientRect(),imageBox=image.getBoundingClientRect();
    return {first,scrollX:element.scrollLeft,scrollY:element.scrollTop,
      bottom:imageBox.bottom-box.bottom,right:imageBox.right-box.right};
  });
  expect(limits.first.top).toBeGreaterThanOrEqual(-2);
  expect(limits.first.left).toBeGreaterThanOrEqual(-2);
  expect(limits.scrollX).toBeGreaterThan(0);
  expect(limits.scrollY).toBeGreaterThan(0);
  expect(limits.bottom).toBeLessThanOrEqual(2);
  expect(limits.right).toBeLessThanOrEqual(2);
});

test('高屏幕不再被固定最大高度截断',async({page})=>{
  await page.setViewportSize({width:1440,height:1600});
  await page.goto('/?token=e2e-secret&task=demo');
  await page.addStyleTag({path:'src/style.css'});
  await page.getByRole('button',{name:'模板识别'}).click();
  await page.getByRole('button',{name:'固定当前 ADB 截图'}).click();
  const frame=page.locator('.recognition-original .recognition-image-frame');
  await expect(frame.locator('.recognition-image')).toHaveAttribute('src',/^data:/);
  expect(await frame.evaluate(element=>element.getBoundingClientRect().height)).toBeGreaterThan(1200);
});
