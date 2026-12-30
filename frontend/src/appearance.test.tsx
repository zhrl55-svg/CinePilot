import React from 'react';
import { render, screen, cleanup, fireEvent } from '@testing-library/react';
import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { App } from './App';

beforeEach(() => {
  localStorage.removeItem('cinepilot_theme');
  localStorage.removeItem('cinepilot_font_scale');
  document.documentElement.dataset.theme = 'dark';
  document.documentElement.style.removeProperty('--font-scale');
  globalThis.fetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    let data: unknown = { items: [] };
    if (url.includes('/projects') && !url.includes('/model-versions')) data = [];
    if (url.includes('/model-versions')) data = { items: [] };
    return new Response(JSON.stringify(data), { status: 200 });
  }) as unknown as typeof fetch;
});

afterEach(() => { cleanup(); });

describe('Appearance preferences', () => {
  it('switches between dark and light themes and scales font size with persistence', async () => {
    render(<App />);

    const themeSelect = (await screen.findByLabelText('界面主题')) as HTMLSelectElement;
    const fontSelect = screen.getByLabelText('界面字号') as HTMLSelectElement;

    expect(themeSelect.value).toBe('dark');
    expect(fontSelect.value).toBe('1');

    fireEvent.change(themeSelect, { target: { value: 'light' } });
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(localStorage.getItem('cinepilot_theme')).toBe('light');

    fireEvent.change(fontSelect, { target: { value: '1.2' } });
    expect(document.documentElement.style.getPropertyValue('--font-scale')).toBe('1.2');
    expect(localStorage.getItem('cinepilot_font_scale')).toBe('1.2');

    // Re-render to simulate page reload with persisted preferences
    cleanup();
    render(<App />);
    expect(((await screen.findByLabelText('界面主题')) as HTMLSelectElement).value).toBe('light');
    expect((screen.getByLabelText('界面字号') as HTMLSelectElement).value).toBe('1.2');
  });
});
