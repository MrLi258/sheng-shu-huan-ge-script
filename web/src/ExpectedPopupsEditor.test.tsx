import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {expect, test, vi} from 'vitest';

vi.mock('./App', () => ({
  api: vi.fn(async () => ({images: [
    {file: 'anchors/congrats.png'},
    {file: 'anchors/other.png'},
    {file: '.history/old.png'},
  ]})),
}));

import {ExpectedPopupsEditor} from './ExpectedPopupsEditor';

const WORKFLOWS = {main: {steps: []}, 'dismiss-congrats': {steps: []}};
const NAMES = ['main', 'dismiss-congrats'];

function setup(initial: any = {workflows: WORKFLOWS}) {
  const draft = structuredClone(initial);
  const edit = vi.fn((fn: (raw: any) => void) => fn(draft));
  const utils = render(<ExpectedPopupsEditor taskId="draw-reward" raw={draft} workflowNames={NAMES} edit={edit}/>);
  return {draft, edit, ...utils};
}

async function openForm() {
  fireEvent.click(screen.getByRole('button', {name: '注册局域弹窗'}));
  await screen.findByRole('combobox', {name: '识别锚点素材'});
}

test('空任务显示计数 0 并可注册局域弹窗，素材自动过滤 .history', async () => {
  const {draft, edit} = setup();
  expect(screen.getByText(/局域预期弹窗（0）/)).toBeInTheDocument();
  await openForm();
  const fileSelect = screen.getByLabelText('识别锚点素材');
  await waitFor(() => expect(fileSelect).toHaveTextContent('anchors/congrats.png'));
  expect(fileSelect).not.toHaveTextContent('.history/old.png');

  fireEvent.change(screen.getByLabelText('弹窗 ID（kebab-case，任务内唯一）'), {target: {value: 'congrats-popup'}});
  fireEvent.change(fileSelect, {target: {value: 'anchors/congrats.png'}});
  fireEvent.change(screen.getByLabelText(/消除工作流/), {target: {value: 'dismiss-congrats'}});
  fireEvent.click(screen.getByRole('button', {name: '保存'}));

  expect(edit).toHaveBeenCalled();
  const spec = draft.expected_popups['congrats-popup'];
  expect(spec).toMatchObject({
    anchors: [{file: 'anchors/congrats.png', threshold: 0.9}],
    anchor_mode: 'all',
    dismiss_workflow: 'dismiss-congrats',
  });
  expect(spec.stable_hits).toBe(1);
  expect(spec.priority).toBe(100);
  expect(spec.timeout_seconds).toBe(30);
  expect(spec.id).toBeUndefined();
});

test('ID 不符合 kebab-case 时提示且阻止保存', async () => {
  const {edit} = setup();
  await openForm();
  fireEvent.change(screen.getByLabelText('弹窗 ID（kebab-case，任务内唯一）'), {target: {value: 'Bad Id'}});
  expect(await screen.findByText(/ID 必须为 kebab-case/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('识别锚点素材'), {target: {value: 'anchors/congrats.png'}});
  fireEvent.change(screen.getByLabelText(/消除工作流/), {target: {value: 'dismiss-congrats'}});
  fireEvent.click(screen.getByRole('button', {name: '保存'}));
  expect(edit).not.toHaveBeenCalled();
});

test('未选锚点素材时阻止保存', async () => {
  const {edit} = setup();
  await openForm();
  fireEvent.change(screen.getByLabelText('弹窗 ID（kebab-case，任务内唯一）'), {target: {value: 'congrats-popup'}});
  fireEvent.change(screen.getByLabelText(/消除工作流/), {target: {value: 'dismiss-congrats'}});
  fireEvent.click(screen.getByRole('button', {name: '保存'}));
  expect(screen.getByRole('alert')).toHaveTextContent(/素材管理/);
  expect(edit).not.toHaveBeenCalled();
});

test('已注册弹窗显示卡片与计数，可删除', async () => {
  const {draft, edit} = setup({
    workflows: WORKFLOWS,
    expected_popups: {'congrats-popup': {
      name: '恭喜领取',
      anchors: [{file: 'anchors/congrats.png', threshold: 0.9}],
      dismiss_workflow: 'dismiss-congrats',
    }},
  });
  await act(async () => { await new Promise(r => setTimeout(r, 0)); });
  expect(screen.getByText(/局域预期弹窗（1）/)).toBeInTheDocument();
  expect(screen.getByText('恭喜领取')).toBeInTheDocument();
  expect(screen.getByText('congrats-popup')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name: '删除'}));
  expect(edit).toHaveBeenCalled();
  expect(draft.expected_popups['congrats-popup']).toBeUndefined();
});

test('编辑已有弹窗时 ID 只读并预填字段，可改中文名保存', async () => {
  const {draft} = setup({
    workflows: WORKFLOWS,
    expected_popups: {'congrats-popup': {
      name: '恭喜领取',
      anchors: [{file: 'anchors/congrats.png', threshold: 0.85}],
      dismiss_workflow: 'dismiss-congrats',
    }},
  });
  fireEvent.click(screen.getByRole('button', {name: '编辑'}));
  const idInput = screen.getByLabelText('弹窗 ID（kebab-case，任务内唯一）');
  expect(idInput).toBeDisabled();
  await waitFor(() => expect(screen.getByLabelText('识别锚点素材')).toHaveValue('anchors/congrats.png'));
  expect(screen.getByLabelText(/消除工作流/)).toHaveValue('dismiss-congrats');
  fireEvent.change(screen.getByLabelText('中文名称'), {target: {value: '恭喜获得奖励'}});
  fireEvent.click(screen.getByRole('button', {name: '保存'}));
  expect(draft.expected_popups['congrats-popup'].name).toBe('恭喜获得奖励');
});

test('消除工作流下拉标注 main 建议另建专用工作流', async () => {
  setup();
  await openForm();
  const dismiss = screen.getByLabelText(/消除工作流/);
  expect(dismiss).toHaveTextContent(/main（建议另建专用工作流）/);
  expect(dismiss).toHaveTextContent('dismiss-congrats');
});
