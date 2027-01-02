import React, { useEffect, useState } from 'react';
import type { ApiFn } from './api';

type EngineSettings = {
  comfyui_install_dir: string; comfyui_workflows_dir: string; comfyui_image_workflow_path: string; comfyui_base_url: string; comfyui_extra_model_paths: string;
  tela_install_dir: string; tela_exe_path: string; tela_models_dir: string; tela_base_url: string; tela_ram_budget: string;
};
type ScanResult = {
  comfyui?: { found: boolean; install_dir?: string; models: { name: string; category: string; size_gb: number }[]; workflows: { name: string; path: string; candidate_for_image_generation: boolean; video_output: boolean }[]; image_workflow_count: number; message?: string };
  tela?: { install_dir: string; executable: string; executable_found: boolean; models_dir: string; models_dir_found: boolean; models: { name: string; path: string; size_gb: number }[] };
};
const EMPTY: EngineSettings = {
  comfyui_install_dir: '', comfyui_workflows_dir: '', comfyui_image_workflow_path: '', comfyui_base_url: 'http://127.0.0.1:8188', comfyui_extra_model_paths: '',
  tela_install_dir: '', tela_exe_path: '', tela_models_dir: '', tela_base_url: 'http://127.0.0.1:8765', tela_ram_budget: 'auto',
};

export function LocalEnginesSettingsPanel({ api, onNotice, onError }: { api: ApiFn; onNotice: (message: string) => void; onError: (error: unknown) => void }) {
  const [settings, setSettings] = useState(EMPTY);
  const [scan, setScan] = useState<ScanResult | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api<{ settings: EngineSettings }>('/settings/local-engines').then(r => setSettings({ ...EMPTY, ...r.settings })).catch(onError); }, [api]);
  const set = (key: keyof EngineSettings, value: string) => setSettings(prev => ({ ...prev, [key]: value }));

  const pick = async (engine: 'comfyui' | 'comfyui_workflows' | 'tela') => {
    try {
      const result = await api<{ path: string; cancelled: boolean }>(`/settings/local-engines/pick-directory?engine=${engine}`, { method: 'POST' });
      if (result.path) set(engine === 'comfyui' ? 'comfyui_install_dir' : engine === 'tela' ? 'tela_install_dir' : 'comfyui_workflows_dir', result.path);
    } catch (e) { onError(e); }
  };

  const saveAndScan = async () => {
    setBusy(true);
    try {
      const saved = await api<{ settings: EngineSettings }>('/settings/local-engines', { method: 'PUT', body: JSON.stringify(settings) });
      setSettings(saved.settings);
      const result = await api<ScanResult>('/settings/local-engines/scan', { method: 'POST' });
      setScan(result);
      onNotice('本地引擎目录已保存并完成扫描');
    } catch (e) { onError(e); } finally { setBusy(false); }
  };

  return <section className="panel">
    <h2>⚙ 本地引擎与目录扫描</h2>
    <p className="hint">选择安装目录后，CinePilot 会扫描 ComfyUI 模型与工作流、tela 程序与模型。目录仅保存在本机；扫描不会下载文件或提交生成任务。</p>
    <div className="grid two">
      <section className="assetCard">
        <h3>ComfyUI</h3>
        <label className="field">安装目录（包含 main.py）<div className="row"><input value={settings.comfyui_install_dir} onChange={e => set('comfyui_install_dir', e.target.value)} placeholder="例如 D:/ComfyUI" /><button type="button" disabled={busy} onClick={() => void pick('comfyui')}>选择目录</button></div></label>
        <label className="field">工作流目录<div className="row"><input value={settings.comfyui_workflows_dir} onChange={e => set('comfyui_workflows_dir', e.target.value)} placeholder="留空则扫描安装目录默认位置" /><button type="button" disabled={busy} onClick={() => void pick('comfyui_workflows')}>选择目录</button></div></label>
        <label className="field">角色/场景默认生图工作流（留空使用内置 Z-Image-Turbo）<input value={settings.comfyui_image_workflow_path} onChange={e => set('comfyui_image_workflow_path', e.target.value)} placeholder="扫描候选工作流后可点击设为默认" /></label>
        <label className="field">本地服务地址<input value={settings.comfyui_base_url} onChange={e => set('comfyui_base_url', e.target.value)} /></label>
        <label className="field">额外模型路径配置（extra_model_paths.yaml，可多个路径用逗号分隔）<input value={settings.comfyui_extra_model_paths} onChange={e => set('comfyui_extra_model_paths', e.target.value)} placeholder="D:/ComfyUI/extra_model_paths.yaml" /></label>
      </section>
      <section className="assetCard">
        <h3>tela</h3>
        <label className="field">安装目录<div className="row"><input value={settings.tela_install_dir} onChange={e => set('tela_install_dir', e.target.value)} placeholder="例如 D:/tela" /><button type="button" disabled={busy} onClick={() => void pick('tela')}>选择目录</button></div></label>
        <label className="field">tela.exe 完整路径（可选）<input value={settings.tela_exe_path} onChange={e => set('tela_exe_path', e.target.value)} placeholder="留空则从安装目录自动识别" /></label>
        <label className="field">模型目录（可选）<input value={settings.tela_models_dir} onChange={e => set('tela_models_dir', e.target.value)} placeholder="留空则使用安装目录下的 models" /></label>
        <label className="field">本地服务地址<input value={settings.tela_base_url} onChange={e => set('tela_base_url', e.target.value)} /></label>
        <label className="field">主机内存预算（RAM）
          <input list="tela-ram-budgets" value={settings.tela_ram_budget} onChange={e => set('tela_ram_budget', e.target.value)} />
          <datalist id="tela-ram-budgets">{['auto', '6gb', '8gb', '10gb', '12gb', '16gb'].map(value => <option key={value} value={value} />)}</datalist>
          <small className="hint">默认 auto 自动规划。关闭编解码器常驻预加载。保存后需停止并重新启动 Tela 服务。</small>
        </label>
      </section>
    </div>
    <div className="row" style={{ marginTop: 12 }}><button className="primary" type="button" disabled={busy} onClick={() => void saveAndScan()}>{busy ? <><span className="workingSpinner" aria-hidden="true" />正在保存并扫描…</> : '保存目录并扫描模型 / 工作流'}</button></div>
    {scan && <div className="grid two" style={{ marginTop: 14 }}>
      <section className="assetCard"><h3>ComfyUI 扫描结果</h3>
        {!scan.comfyui?.found ? <p className="hint">{scan.comfyui?.message || '未找到 ComfyUI 安装目录'}</p> : <>
          <p className="hint">已定位：{scan.comfyui.install_dir} · 本地图像工作流候选 {scan.comfyui.image_workflow_count}</p>
          <strong>模型文件（{scan.comfyui.models.length}）</strong>
          <div className="hint" style={{ maxHeight: 180, overflow: 'auto' }}>{scan.comfyui.models.length ? scan.comfyui.models.map((m, i) => <div key={`${m.category}-${m.name}-${i}`}>{m.name} · {m.category} · {m.size_gb} GB</div>) : '没有扫描到模型文件'}</div>
          <strong style={{ display: 'block', marginTop: 8 }}>工作流（{scan.comfyui.workflows.length}）</strong>
          <div className="hint" style={{ maxHeight: 220, overflow: 'auto' }}>{scan.comfyui.workflows.length ? scan.comfyui.workflows.map(w => <div key={w.path} style={{ marginBottom: 8 }}>{w.name} · {w.candidate_for_image_generation ? '文生图候选' : w.video_output ? '视频工作流' : '未识别为生图'}<br /><small>{w.path}</small>{w.candidate_for_image_generation && <div><button type="button" onClick={() => set('comfyui_image_workflow_path', w.path)}>{settings.comfyui_image_workflow_path === w.path ? '已选为默认生图流程' : '设为角色/场景默认生图流程'}</button></div>}</div>) : '未扫描到 JSON 工作流'}</div>
        </>}
      </section>
      <section className="assetCard"><h3>tela 扫描结果</h3>
        <p className="hint">程序：{scan.tela?.executable_found ? scan.tela.executable : '未找到 tela.exe'}<br />模型目录：{scan.tela?.models_dir_found ? scan.tela.models_dir : '未找到模型目录'}</p>
        <strong>模型文件（{scan.tela?.models.length || 0}）</strong>
        <div className="hint" style={{ maxHeight: 300, overflow: 'auto' }}>{scan.tela?.models.length ? scan.tela.models.map(m => <div key={m.path}>{m.name} · {m.size_gb} GB</div>) : '没有扫描到模型文件'}</div>
      </section>
    </div>}
  </section>;
}
