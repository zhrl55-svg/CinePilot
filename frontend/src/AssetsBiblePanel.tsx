import React, { useEffect, useState } from 'react';
import type { ApiFn } from './api';
import type { AssetImage, Character, Scene } from './types';

function englishTraits(a: Character | Scene): string[] {
  const dicts = 'appearance' in a ? [a.appearance, a.wardrobe] : [a.environment, a.lighting];
  return dicts.map(d => (d && typeof d.en === 'string' ? d.en.trim() : '')).filter(Boolean);
}

type ImagePromptModel = 'z-image' | 'chatgpt' | 'muse' | 'generic';
function detailLines(dict: Record<string, string> | undefined): string[] {
  if (!dict) return [];
  return Object.entries(dict)
    .filter(([key, value]) => key !== 'en' && typeof value === 'string' && value.trim())
    .map(([key, value]) => `${key}: ${value.trim()}`);
}

export function AssetsBiblePanel({
  api, apiBase, getAuthToken, project, characters, scenes, busy, onNotice, onError, confirmFn,
  refreshBible, refreshShots, legacyAssets, onLegacyMigrated,
  onAutoGenerate, autoGenerating,
}: {
  api: ApiFn; apiBase: string; getAuthToken?: () => string; project: { id: string } | null; characters: Character[]; scenes: Scene[]; busy: boolean;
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
  const [assetImages, setAssetImages] = useState<Record<string, AssetImage[]>>({});
  const [imageUrls, setImageUrls] = useState<Record<string, string>>({});
  const [imageGeneratingId, setImageGeneratingId] = useState<string | null>(null);
  const [imagePromptModel, setImagePromptModel] = useState<ImagePromptModel>('chatgpt');
  const off = busy || localBusy || !!imageGeneratingId;

  const refreshAssetImages = async () => {
    if (!project) return;
    const assets = [...characters.map(a => ({ type: 'character', id: a.id })), ...scenes.map(a => ({ type: 'scene', id: a.id }))];
    const next: Record<string, AssetImage[]> = {};
    for (const asset of assets) {
      const res = await api<{ items: AssetImage[] }>(`/assets/${asset.type}/${asset.id}/images`);
      next[asset.id] = res.items;
    }
    setAssetImages(next);
    const auth = getAuthToken?.();
    const pairs = await Promise.all(Object.values(next).flat().map(async item => {
      const response = await fetch(`${apiBase}${item.file_url}`, { headers: auth ? { Authorization: `Bearer ${auth}` } : {} });
      if (!response.ok) return [item.id, ''] as const;
      return [item.id, URL.createObjectURL(await response.blob())] as const;
    }));
    setImageUrls(Object.fromEntries(pairs.filter(([, url]) => !!url)));
  };

  useEffect(() => { void refreshAssetImages().catch(() => setAssetImages({})); }, [project?.id, characters, scenes]);
  useEffect(() => () => { Object.values(imageUrls).forEach(url => URL.revokeObjectURL(url)); }, [imageUrls]);

  const imagePrompt = (a: Character | Scene, model: ImagePromptModel = imagePromptModel) => {
    const isCharacter = 'appearance' in a;
    const detail = isCharacter
      ? [...detailLines(a.appearance), ...detailLines(a.wardrobe)]
      : [...detailLines(a.environment), ...detailLines(a.lighting)];
    const fixed = [a.description.trim(), ...detail, ...(englishTraits(a) || [])].filter(Boolean).join('\n');
    const subject = isCharacter
      ? `角色：${a.name}\n角色设定：${fixed || '按名称和已有设定表现，不补造未提供的外貌信息'}\n锁定特征：${a.locked_fields.join('、') || '无额外锁定字段'}`
      : `场景：${a.name}\n地点：${a.location || '未单独指定'}\n场景设定：${fixed || '按名称和已有设定表现，不补造未提供的环境信息'}\n锁定特征：${a.locked_fields.join('、') || '无额外锁定字段'}`;
    if (isCharacter && model === 'z-image') {
      return `生成影视分镜用的角色视觉参考图。严格依据以下角色资料，资料中的外貌、年龄感、发型、体型、服装和配色是固定事实；不要自行改动或添加未写明的身份特征。\n${subject}\n画面要求：只出现该角色一人，完整全身，站立自然的正面偏四分之三视角，双手和服装轮廓清楚，面部可辨认，纯净浅灰摄影棚背景，柔和均匀光线，写实电影概念摄影，适合后续镜头维持角色身份。单张图、单个人、单一姿势；不要多视图拼版、角色重复、文字、标签、边框、水印或额外道具。`;
    }
    if (!isCharacter && model === 'z-image') {
      return `生成影视分镜用的场景视觉参考图。严格依据以下场景资料表现空间、时代、材质、天气和光线；不要添加资料中没有的建筑、标识或时代元素。\n${subject}\n画面要求：宽幅建立镜头构图，清楚呈现场景纵深、主要空间布局和关键环境特征，写实电影概念摄影，自然可信的光影，画面无人，除非场景设定明确要求有人。单张图；不要文字、字幕、标识、水印、拼贴或边框。`;
    }
    const base = isCharacter
      ? `影视角色参考图。请把以下资料当作固定设定，逐项准确表现，不补造资料没有提供的外貌、服饰、配色或身份特征。\n${subject}\n生成单张全身角色概念图，正面偏四分之三自然站姿，面部和服装细节清晰，简洁浅灰背景、柔和棚拍光，写实电影概念摄影。只画一个人，不要拼版、多视图、文字、标签、水印或额外道具。`
      : `影视场景参考图。请把以下资料当作固定设定，准确表现空间布局、材质、天气与光线，不增添资料没有提到的时代或建筑元素。\n${subject}\n生成单张宽幅场景建立镜头，突出空间纵深和关键环境特征，写实电影概念摄影、自然可信的光影。默认不出现人物；不要文字、字幕、标识、水印、拼贴或边框。`;
    if (model === 'chatgpt') return `请为 CinePilot 影视项目创作一张可供后续分镜复用的高质量视觉参考图。\n${base}\n保持清晰、克制、容易在后续画面中复现。`;
    if (model === 'muse') return `影视创作视觉参考图：\n${subject}\n${base}\n优先保证设定准确、主体清楚、构图简单，方便后续镜头保持一致。`;
    return `${base}\n重要：设定准确性优先于自由发挥。`;
  };

  const copyImagePrompt = async (a: Character | Scene) => {
    const prompt = imagePrompt(a);
    try { await navigator.clipboard.writeText(prompt); onNotice(`已复制「${a.name}」的生图提示词`); }
    catch { onNotice(prompt); }
  };

  const importAssetImage = async (a: Character | Scene, file?: File) => {
    if (!project || !file) return;
    const type = 'appearance' in a ? 'character' : 'scene';
    const form = new FormData(); form.append('image', file); form.append('prompt', imagePrompt(a));
    setLocalBusy(true);
    try {
      await api(`/assets/${type}/${a.id}/images`, { method: 'POST', body: form });
      await refreshAssetImages();
      onNotice(`已导入「${a.name}」候选图；确认后会自动注入使用该${type === 'character' ? '角色' : '场景'}的分镜`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const generateAssetImage = async (a: Character | Scene) => {
    if (!project) return;
    if (!confirmFn(`将使用本地 ComfyUI + Z-Image-Turbo INT8 为「${a.name}」生图。任务会占用 GPU；当前 RTX 3060 12GB 可能需要系统内存卸载，生成速度会受影响。继续吗？`)) return;
    const type = 'appearance' in a ? 'character' : 'scene';
    const form = new FormData(); form.append('prompt', imagePrompt(a, 'z-image')); form.append('confirm_local_gpu', 'true');
    setImageGeneratingId(a.id);
    try {
      const started = await api<{ job: { id: string; status: string; error_message?: string } }>(`/assets/${type}/${a.id}/images/generate`, { method: 'POST', body: form });
      if (started.job.status === 'failed') throw new Error(started.job.error_message || 'ComfyUI 生图任务提交失败');
      const deadline = Date.now() + 15 * 60 * 1000;
      while (Date.now() < deadline) {
        await new Promise(resolve => window.setTimeout(resolve, 2000));
        const result = await api<{ job: { status: string; error_message?: string } }>(`/asset-image-jobs/${started.job.id}`);
        if (result.job.status === 'succeeded') {
          await refreshAssetImages();
          onNotice(`已用本地 Z-Image-Turbo 生成「${a.name}」候选图；确认后会自动注入对应分镜`);
          return;
        }
        if (result.job.status === 'failed') throw new Error(result.job.error_message || 'ComfyUI 生图失败');
      }
      throw new Error('本地生图仍在运行，可稍后重试刷新候选图；ComfyUI 任务不会被中断。');
    } catch (e) { onError(e); } finally { setImageGeneratingId(null); }
  };

  const confirmAssetImage = async (image: AssetImage, name: string) => {
    setLocalBusy(true);
    try {
      const result = await api<{ injected_shots: number; matched_shots: number; already_present: number; skipped_limit: number }>(`/asset-images/${image.id}/confirm`, { method: 'POST' });
      await refreshAssetImages();
      await refreshShots(image.project_id);
      onNotice(`已确认「${name}」图片并注入 ${result.injected_shots} 个分镜参考图${result.already_present ? `，${result.already_present} 个已存在` : ''}${result.skipped_limit ? `，${result.skipped_limit} 个因参考图数量已满而跳过` : ''}`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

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
              {(assetImages[a.id] || []).map(image => <div key={image.id} style={{ marginTop: 8 }}>
                {imageUrls[image.id] && <img src={imageUrls[image.id]} alt={`${a.name}概念图`} style={{ width: '100%', maxHeight: 220, objectFit: 'contain', borderRadius: 8, background: 'rgba(0,0,0,.15)' }} />}
                <small className="hint" style={{ display: 'block' }}>{image.is_confirmed ? '已确认' : '候选图'} · {image.original_name}</small>
                {!image.is_confirmed && <button type="button" disabled={off} style={{ marginTop: 5 }} onClick={() => void confirmAssetImage(image, a.name)}>确认并注入对应分镜</button>}
              </div>)}
              <p>{a.description || '暂无描述'}</p>
              {englishTraits(a).length > 0 && <small className="hint" style={{ display: 'block' }} title="会注入到各模型的英文视频提示词中">英文设定：{englishTraits(a).join('；')}</small>}
              <small className="hint">锁定属性：{a.locked_fields.length ? a.locked_fields.join('、') : '无'}</small>
              {editingEn?.id === a.id && <label className="field" style={{ marginTop: 6 }}>{assetType === 'characters' ? '英文外观与服装（写入视频提示词）' : '英文环境与光线（写入视频提示词）'}
                <textarea value={editingEn.text} onChange={e => setEditingEn({ id: a.id, text: e.target.value })} rows={3}
                  placeholder={assetType === 'characters' ? 'a young man in his twenties with short black hair, wearing a simple beige linen coat' : 'vast green grassland with a winding silver river, soft golden morning light'} />
              </label>}
              <div className="row" style={{ marginTop: 8 }}>
                <button type="button" disabled={off} onClick={() => void copyImagePrompt(a)}>复制生图提示词</button>
                <select aria-label="生图提示词适配模型" disabled={off} value={imagePromptModel} onChange={e => setImagePromptModel(e.target.value as ImagePromptModel)}>
                  <option value="chatgpt">ChatGPT Images</option><option value="muse">Meta Muse</option><option value="generic">通用格式</option><option value="z-image">Z-Image-Turbo</option>
                </select>
                <button type="button" className="primary" disabled={off || imageGeneratingId === a.id || !project} onClick={() => void generateAssetImage(a)}>
                  {imageGeneratingId === a.id ? <><span className="workingSpinner" aria-hidden="true" />本地 ComfyUI 生图中…</> : '✦ ComfyUI 本地生图'}
                </button>
                <label className="button" style={{ display: 'inline-flex', alignItems: 'center', cursor: off ? 'wait' : 'pointer' }}>
                  导入生成图<input type="file" accept="image/png,image/jpeg,image/webp" disabled={off} style={{ display: 'none' }} onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; void importAssetImage(a, file); }} />
                </label>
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
