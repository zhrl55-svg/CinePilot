import React, { useState } from 'react';
import type { ApiFn } from './api';
import type { Character, Scene } from './types';

function englishTraits(a: Character | Scene): string[] {
  const dicts = 'appearance' in a ? [a.appearance, a.wardrobe] : [a.environment, a.lighting];
  return dicts.map(d => (d && typeof d.en === 'string' ? d.en.trim() : '')).filter(Boolean);
}

export function AssetsBiblePanel({
  api, project, characters, scenes, busy, onNotice, onError, confirmFn,
  refreshBible, refreshShots, legacyAssets, onLegacyMigrated,
  onAutoGenerate, autoGenerating,
}: {
  api: ApiFn; project: { id: string } | null; characters: Character[]; scenes: Scene[]; busy: boolean;
  onNotice: (msg: string) => void; onError: (e: unknown) => void;
  confirmFn: (msg: string) => boolean;
  refreshBible: (id: string) => Promise<unknown>;
  refreshShots: (id: string) => Promise<unknown>;
  legacyAssets: { type: string; name: string; description: string }[] | null;
  onLegacyMigrated: () => void;
  onAutoGenerate?: () => Promise<void> | void;
  autoGenerating?: boolean;
}) {
  const [assetType, setAssetType] = useState<'characters' | 'scenes'>('characters');
  const [assetName, setAssetName] = useState('');
  const [assetDescription, setAssetDescription] = useState('');
  const [assetLocked, setAssetLocked] = useState('');
  const [assetEnglish, setAssetEnglish] = useState('');
  const [editingEn, setEditingEn] = useState<{ id: string; text: string } | null>(null);
  const [localBusy, setLocalBusy] = useState(false);
  const off = busy || localBusy;

  const saveAsset = async () => {
    if (!project) { onNotice('请先选择项目'); return; }
    if (!assetName.trim()) { onNotice('请填写名称'); return; }
    setLocalBusy(true);
    try {
      if (assetType === 'characters') {
        await api(`/projects/${project.id}/characters`, {
          method: 'POST',
          body: JSON.stringify({ name: assetName.trim(), description: assetDescription.trim(), appearance: assetEnglish.trim() ? { en: assetEnglish.trim() } : {}, wardrobe: assetLocked.trim() ? { top: assetLocked.trim() } : {}, locked_fields: assetLocked.trim() ? ['wardrobe.top'] : [] }),
        });
      } else {
        await api(`/projects/${project.id}/scenes`, {
          method: 'POST',
          body: JSON.stringify({ name: assetName.trim(), description: assetDescription.trim(), environment: assetEnglish.trim() ? { en: assetEnglish.trim() } : {}, lighting: assetLocked.trim() ? { style: assetLocked.trim() } : {}, locked_fields: assetLocked.trim() ? ['lighting.style'] : [] }),
        });
      }
      await refreshBible(project.id);
      setAssetName(''); setAssetDescription(''); setAssetLocked(''); setAssetEnglish('');
      onNotice(`已手动新增${assetType === 'characters' ? '角色' : '场景'}「${assetName.trim()}」`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const saveEnglishTraits = async (a: Character | Scene) => {
    if (!project || !editingEn) return;
    const text = editingEn.text.trim();
    setLocalBusy(true);
    try {
      if ('appearance' in a) {
        await api(`/characters/${a.id}`, { method: 'PATCH', body: JSON.stringify({ appearance: { ...a.appearance, en: text } }) });
      } else {
        await api(`/scenes/${a.id}`, { method: 'PATCH', body: JSON.stringify({ environment: { ...a.environment, en: text } }) });
      }
      await refreshBible(project.id);
      setEditingEn(null);
      onNotice(`「${a.name}」的英文设定已保存，之后编译各模型提示词时会自动注入`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const removeAsset = async (id: string, nameItem: string) => {
    if (!project) return;
    const url = assetType === 'characters' ? `/characters/${id}` : `/scenes/${id}`;
    setLocalBusy(true);
    try {
      await api(url, { method: 'DELETE' });
      await refreshBible(project.id); await refreshShots(project.id);
      onNotice(`已删除「${nameItem}」`);
    } catch (e) {
      if ((e as { status?: number }).status === 409 && confirmFn(`「${nameItem}」正被镜头引用。是否确认解除引用并删除？`)) {
        try {
          await api(url + '?force=true', { method: 'DELETE' });
          await refreshBible(project.id); await refreshShots(project.id);
          onNotice(`已解除引用并删除「${nameItem}」`);
        } catch (e2) { onError(e2); }
      } else onError(e);
    } finally { setLocalBusy(false); }
  };

  const migrateLegacyAssets = async () => {
    if (!project || !legacyAssets) return;
    setLocalBusy(true);
    try {
      for (const item of legacyAssets) {
        if (item.type === 'characters') await api(`/projects/${project.id}/characters`, { method: 'POST', body: JSON.stringify({ name: item.name, description: item.description }) });
        else await api(`/projects/${project.id}/scenes`, { method: 'POST', body: JSON.stringify({ name: item.name, description: item.description }) });
      }
      await refreshBible(project.id);
      onLegacyMigrated();
      onNotice('旧浏览器设定已迁移到数据库（原 localStorage 数据未删除）');
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const list = assetType === 'characters' ? characters : scenes;
  return (
    <div className="panel insetBox" role="region" aria-label="角色与场景" style={{ marginTop: 12 }}>
      <div className="row space" style={{ flexWrap: 'wrap', gap: 8 }}>
        <h2 style={{ margin: 0 }}>♧ 角色与场景</h2>
      </div>
      <p className="hint">先根据上方「故事 / 歌词」自动生成角色和场景（同名已有卡会直接复用，不会覆盖你手动填写的内容），也可以手动添加；确认角色与场景后再生成 AI 分镜，分镜会自动引用这里的设定。</p>
      {legacyAssets && <div className="assetCard" style={{ marginBottom: 10 }}>
        <div className="row space" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span>检测到本项目有 {legacyAssets.length} 条早期保存在浏览器 localStorage 的角色/场景草稿。</span>
          <button type="button" disabled={off} onClick={() => void migrateLegacyAssets()}>迁移到后端数据库（保留本地原数据）</button>
        </div>
      </div>}
      <div className="grid two">
        <section>
          <div className="row" style={{ flexWrap: 'wrap', gap: 8 }}>
            <button type="button" className={assetType === 'characters' ? 'primary' : ''} onClick={() => setAssetType('characters')}>角色库 ({characters.length})</button>
            <button type="button" className={assetType === 'scenes' ? 'primary' : ''} onClick={() => setAssetType('scenes')}>场景库 ({scenes.length})</button>
            {onAutoGenerate && (
              <button type="button" className="primary" disabled={off || !!autoGenerating || !project}
                title="按上方「故事 / 歌词」用大模型识别角色与场景并建卡（同名已有卡直接复用，不覆盖手动内容）"
                onClick={() => void onAutoGenerate()}>
                {autoGenerating ? <><span className="workingSpinner" aria-hidden="true" />正在识别角色与场景…</> : '✦ 自动生成角色和场景（按剧本）'}
              </button>
            )}
          </div>
          {list.length === 0 && <p className="hint">暂无{assetType === 'characters' ? '角色' : '场景'}：可点上方「自动生成角色和场景」，或在右侧手动添加。</p>}
          <div className="assetGrid" style={{ marginTop: 10 }}>
            {list.map(a => <div className="assetCard" key={a.id}>
              <div className="assetIcon" style={{ height: 44, fontSize: 22 }}>{assetType === 'characters' ? '♙' : '✦'}</div>
              <strong>{a.name}</strong>
              <p>{a.description || '暂无描述'}</p>
              {englishTraits(a).length > 0 && <small className="hint" style={{ display: 'block' }} title="会注入到各模型的英文视频提示词中">英文设定：{englishTraits(a).join('；')}</small>}
              <small className="hint">锁定属性：{a.locked_fields.length ? a.locked_fields.join('、') : '无'}</small>
              {editingEn?.id === a.id && <label className="field" style={{ marginTop: 6 }}>{assetType === 'characters' ? '英文外观与服装（写入视频提示词）' : '英文环境与光线（写入视频提示词）'}
                <textarea value={editingEn.text} onChange={e => setEditingEn({ id: a.id, text: e.target.value })} rows={3}
                  placeholder={assetType === 'characters' ? 'a young man in his twenties with short black hair, wearing a simple beige linen coat' : 'vast green grassland with a winding silver river, soft golden morning light'} />
              </label>}
              <div className="row" style={{ marginTop: 8 }}>
                {editingEn?.id === a.id
                  ? <><button type="button" className="primary" disabled={off} onClick={() => void saveEnglishTraits(a)}>保存英文设定</button><button type="button" onClick={() => setEditingEn(null)}>取消</button></>
                  : <button type="button" onClick={() => setEditingEn({ id: a.id, text: ('appearance' in a ? a.appearance?.en : a.environment?.en) || '' })}>编辑英文设定</button>}
                <button type="button" disabled={off} onClick={() => void removeAsset(a.id, a.name)}>删除</button>
              </div>
            </div>)}
          </div>
        </section>
        <section>
          <h3 style={{ marginTop: 0 }}>＋ 手动添加{assetType === 'characters' ? '角色' : '场景'}</h3>
          <p className="hint">锁定字段会进入一致性检查：镜头文本与锁定设定冲突时给出警告；修改角色锁定属性需显式确认。被镜头引用的卡删除时会提示确认。</p>
          <label className="field">名称<input value={assetName} onChange={e => setAssetName(e.target.value)} /></label>
          <label className="field">外貌 / 服装 / 环境描述<textarea value={assetDescription} onChange={e => setAssetDescription(e.target.value)} /></label>
          <label className="field">{assetType === 'characters' ? '英文外观与服装（可选，会注入各模型英文视频提示词）' : '英文环境与光线（可选，会注入各模型英文视频提示词）'}<textarea value={assetEnglish} onChange={e => setAssetEnglish(e.target.value)} placeholder={assetType === 'characters' ? 'a young woman with a short black bob, wearing a charcoal trench coat' : 'a quiet coffee shop at night, warm tungsten lamps, rain on the windows'} /></label>
          <label className="field">{assetType === 'characters' ? '锁定服装（如 white shirt，可留空）' : '锁定光线风格（如 moonlit / night，可留空）'}<input value={assetLocked} onChange={e => setAssetLocked(e.target.value)} placeholder={assetType === 'characters' ? 'white shirt' : 'moonlit'} /></label>
          <button type="button" className="primary" disabled={off} onClick={() => void saveAsset()}>保存设定</button>
        </section>
      </div>
    </div>
  );
}
