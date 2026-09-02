import{beforeAll,describe,expect,it,vi}from'vitest';
import{fireEvent,render,screen,waitFor}from'@testing-library/react';
import{appearanceErrors,applyAppearance,cloneAppearance,defaultAppearance,readAppearance,resolvedPalette}from'./appearanceSettings';
import{AppearanceDialog}from'./AppearanceDialog';

beforeAll(()=>{vi.stubGlobal('matchMedia',vi.fn(()=>({matches:true,addEventListener:vi.fn(),removeEventListener:vi.fn()})));HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')}});

describe('外观配置',()=>{
  it('默认主题有效并应用语义变量',()=>{const settings=defaultAppearance();expect(appearanceErrors(settings)).toEqual([]);applyAppearance(settings);expect(document.documentElement.style.getPropertyValue('--canvas-grid')).toBe('#52647a');expect(document.documentElement.style.getPropertyValue('--area-code-font')).toContain('Consolas')});
  it('损坏配置、越界字号和低对比颜色会被拒绝',()=>{expect(()=>readAppearance('{')).toThrow();const settings=cloneAppearance(defaultAppearance());settings.areas.global.sizePx=30;expect(appearanceErrors(settings)).toContain('global 字号或字体无效');settings.areas.global.sizePx=14;settings.paletteOverrides.text='#101827';expect(appearanceErrors(settings).some(x=>x.includes('对比度不足'))).toBe(true)});
  it('系统主题分别解析深色和浅色',()=>{const settings=defaultAppearance();settings.preset='system';expect(resolvedPalette(settings,true).background).toBe('#101827');expect(resolvedPalette(settings,false).background).toBe('#f3f6fa')});
  it('默认自定义纯色和图片主题满足约束',()=>{for(const preset of ['custom-solid','custom-image'] as const){const settings=defaultAppearance();settings.preset=preset;expect(appearanceErrors(settings)).toEqual([])}});
  it('整页预览可取消回滚',async()=>{const saved=defaultAppearance();applyAppearance(saved);render(<AppearanceDialog saved={saved} onSaved={vi.fn()} onClose={vi.fn()}/>);fireEvent.click(screen.getByRole('button',{name:'日间清晰'}));expect(document.documentElement.style.getPropertyValue('--bg')).toBe('#f3f6fa');fireEvent.click(screen.getByRole('button',{name:'取消'}));await waitFor(()=>expect(document.documentElement.style.getPropertyValue('--bg')).toBe('#101827'))});
});
