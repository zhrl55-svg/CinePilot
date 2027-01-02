import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, it, expect, beforeEach } from 'vitest';
import { useGpuConfirm } from './gpuConfirm';

function Harness() {
  const g = useGpuConfirm('test_skip_key');
  const [result, setResult] = React.useState('');
  return <div>
    {g.modal}
    {g.skipped && <span>已跳过提醒</span>}
    <button onClick={async () => setResult((await g.askGpuConfirm('确认占用 GPU？', true)) ? 'yes' : 'no')}>本地提交</button>
    <button onClick={async () => setResult((await g.askGpuConfirm('含云端计费节点', false)) ? 'yes' : 'no')}>云端计费提交</button>
    <button onClick={g.restoreReminders}>恢复提醒</button>
    <output>{result}</output>
  </div>;
}

describe('useGpuConfirm (不再提醒)', () => {
  beforeEach(() => localStorage.clear());

  it('skips local GPU prompt once 不再提醒 is checked, but never skips cloud billing warnings', async () => {
    render(<Harness />);
    await userEvent.click(screen.getByRole('button', { name: '本地提交' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog.querySelector('.gpuConfirmCard')).toBeTruthy();
    await userEvent.click(screen.getByLabelText('不再提醒'));
    await userEvent.click(screen.getByRole('button', { name: '确认提交' }));
    await screen.findByText('已跳过提醒');
    expect(screen.getByText('yes')).toBeInTheDocument();

    // Next local submission bypasses the dialog
    await userEvent.click(screen.getByRole('button', { name: '本地提交' }));
    expect(screen.queryByRole('dialog')).toBeNull();

    // Cloud billing node submission ALWAYS shows dialog and never offers 不再提醒
    await userEvent.click(screen.getByRole('button', { name: '云端计费提交' }));
    await screen.findByRole('dialog');
    expect(screen.queryByLabelText('不再提醒')).toBeNull();
    expect(screen.getByText(/不提供「不再提醒」/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '取消' }));
    expect(screen.getByText('no')).toBeInTheDocument();

    // Restoring reminders brings local prompt back even after remount
    await userEvent.click(screen.getByRole('button', { name: '恢复提醒' }));
    expect(localStorage.getItem('test_skip_key')).toBeNull();
  });

  it('persists 不再提醒 across remounts via localStorage', async () => {
    localStorage.setItem('test_skip_key', '1');
    render(<Harness />);
    expect(screen.getByText('已跳过提醒')).toBeInTheDocument();
  });
});
