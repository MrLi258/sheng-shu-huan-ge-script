import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import {describe,expect,it,vi} from 'vitest';
import {MultiAccountDaemon} from './Modules';

describe('MultiAccountDaemon',()=>{
 it('execute 默认填写口令并从在线设备中选择当前设备',async()=>{
  const api=vi.fn(async(path:string)=>path==='/accounts'?{items:[{id:'one',name:'一号',enabled:true}]}:path==='/environment'?{serial:'emulator-5556'}:path==='/environment/devices'?{devices:[{serial:'emulator-5556',state:'device'},{serial:'phone-1',state:'device'},{serial:'offline-1',state:'offline'}]}:{status:'stopped',accounts:[]});
  render(<MultiAccountDaemon api={api as any}/>);
  fireEvent.change(await screen.findByLabelText('多账号运行模式'),{target:{value:'execute'}});
  expect(screen.getByLabelText('多账号授权口令')).toHaveValue('MULTI-ACCOUNT');
  expect(await screen.findByLabelText('多账号设备序列号')).toHaveValue('emulator-5556');
  expect(screen.getByRole('option',{name:'phone-1'})).toBeEnabled();
 expect(screen.getByRole('option',{name:/offline-1/})).toBeDisabled();
 });

 it('把账号失败策略同时发送给预检和启动',async()=>{
  const api=vi.fn(async(path:string,_init?:RequestInit)=>path==='/accounts'?{items:[{id:'one',name:'一号',enabled:true}]}:path==='/environment'?{serial:'emulator-5556'}:path==='/environment/devices'?{devices:[{serial:'emulator-5556',state:'device'}]}:path==='/account-daemon/preflight'?{ok:true,accounts:[]}:{status:'stopped',accounts:[]});
  render(<MultiAccountDaemon api={api as any}/>);
  fireEvent.change(await screen.findByLabelText('账号方案失败处理'),{target:{value:'continue-after-safe-exit'}});
  fireEvent.click(screen.getByRole('button',{name:'授权并启动'}));
  await waitFor(()=>expect(api.mock.calls.some(([path,init])=>path==='/account-daemon/start'&&JSON.parse(String(init?.body)).account_failure_policy==='continue-after-safe-exit')).toBe(true));
  expect(api.mock.calls.some(([path,init])=>path==='/account-daemon/preflight'&&JSON.parse(String(init?.body)).account_failure_policy==='continue-after-safe-exit')).toBe(true);
 });
});
