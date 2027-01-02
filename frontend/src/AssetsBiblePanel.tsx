import React, { useEffect, useRef, useState } from 'react';
import type { ApiFn } from './api';
import { translateWithBrowser } from './browserTranslate';
import { imageSizeError } from './imageLimits';
import { loadAssetImages } from './assetImages';
import type { AssetImage, Character, Scene } from './types';

function englishTraits(a: Character | Scene): string[] {
  const dicts = 'appearance' in a ? [a.appearance, a.wardrobe] : [a.environment, a.lighting];
  return dicts.map(d => (d && typeof d.en === 'string' ? d.en.trim() : '')).filter(Boolean);
}

function assetCode(a: Character | Scene): string {
  return ('appearance' in a ? a.appearance.asset_code : a.environment.asset_code)?.trim() || '';
}

type ImagePromptModel = 'z-image' | 'chatgpt' | 'muse' | 'generic';
function detailLines(dict: Record<string, string> | undefined): string[] {
  if (!dict) return [];
  return Object.entries(dict)
    .filter(([key, value]) => !['en', 'asset_code', 'image_prompt_en', 'image_prompt_zh'].includes(key) && typeof value === 'string' && value.trim())
    .map(([key, value]) => `${key}: ${value.trim()}`);
}

export function AssetsBiblePanel({
  api, apiBase, getAuthToken, project, characters, scenes, busy, onNotice, onError, confirmFn,
  refreshBible, refreshShots, legacyAssets, onLegacyMigrated,
  onAutoGenerate, autoGenerating, propCount, propsContent,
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
  propCount: number;
  propsContent: React.ReactNode;
}) {
  const [assetType, setAssetType] = useState<'characters' | 'scenes' | 'props'>('characters');
  const [manualType, setManualType] = useState<'characters' | 'scenes' | 'props'>('characters');
  const [assetName, setAssetName] = useState('');
  const [assetDescription, setAssetDescription] = useState('');
  const [assetLocked, setAssetLocked] = useState('');
  const [assetEnglish, setAssetEnglish] = useState('');
  const [imagePromptDrafts, setImagePromptDrafts] = useState<Record<string, string>>({});
  const [imagePromptChineseDrafts, setImagePromptChineseDrafts] = useState<Record<string, string>>({});
  const [promptSaveStatuses, setPromptSaveStatuses] = useState<Record<string, string>>({});
  const translationTimers = useRef<Record<string, number>>({});
  const translationSequences = useRef<Record<string, number>>({});
  const promptSaveChains = useRef<Record<string, Promise<void>>>({});
  const initializedChinesePrompts = useRef(new Set<string>());
  const [localBusy, setLocalBusy] = useState(false);
  const [assetImages, setAssetImages] = useState<Record<string, AssetImage[]>>({});
  const [imageUrls, setImageUrls] = useState<Record<string, string>>({});
  const [imageGeneratingId, setImageGeneratingId] = useState<string | null>(null);
  const [imageGenerationMessage, setImageGenerationMessage] = useState('');
  const [imageGenerationErrorId, setImageGenerationErrorId] = useState<string | null>(null);
  const [imagePromptModel, setImagePromptModel] = useState<ImagePromptModel>('chatgpt');
  const off = busy || localBusy || !!imageGeneratingId;

  const refreshAssetImages = async () => {
    if (!project) return;
    const assets = [...characters.map(a => ({ type: 'character' as const, id: a.id })), ...scenes.map(a => ({ type: 'scene' as const, id: a.id }))];
    const next: Record<string, AssetImage[]> = {};
    for (const asset of assets) {
      next[asset.id] = await loadAssetImages(api, asset.type, asset.id);
    }
    setAssetImages(next);
    const auth = getAuthToken?.();
    const pairs = await Promise.all(Object.values(next).flat().map(async item => {
      const filePath = item.file_url.startsWith(`${apiBase}/`) ? item.file_url.slice(apiBase.length) : item.file_url;
      const response = await fetch(`${apiBase}${filePath}`, { headers: auth ? { Authorization: `Bearer ${auth}` } : {} });
      if (!response.ok) return [item.id, ''] as const;
      return [item.id, URL.createObjectURL(await response.blob())] as const;
    }));
    setImageUrls(Object.fromEntries(pairs.filter(([, url]) => !!url)));
  };

  useEffect(() => { void refreshAssetImages().catch(() => setAssetImages({})); }, [project?.id, characters, scenes]);
  useEffect(() => () => { Object.values(imageUrls).forEach(url => URL.revokeObjectURL(url)); }, [imageUrls]);

  const storedImagePrompt = (a: Character | Scene) => ('appearance' in a ? a.appearance.image_prompt_en : a.environment.image_prompt_en)?.trim() || '';
  const storedChineseImagePrompt = (a: Character | Scene) => ('appearance' in a ? a.appearance.image_prompt_zh : a.environment.image_prompt_zh)?.trim() || '';

  const saveTranslatedPromptPair = (a: Character | Scene, english: string, chinese: string, sequence: number, translator = '') => {
    const id = a.id;
    const save = async () => {
      if (translationSequences.current[id] !== sequence) return;
      const type = 'appearance' in a ? 'characters' : 'scenes';
      const field = 'appearance' in a ? 'appearance' : 'environment';
      const current = 'appearance' in a ? a.appearance : a.environment;
      await api(`/${type}/${id}`, {
        method: 'PATCH', body: JSON.stringify({ [field]: { ...current, image_prompt_en: english, image_prompt_zh: chinese }, force: true }),
      });
      if (translationSequences.current[id] === sequence) setPromptSaveStatuses(currentStatus => ({ ...currentStatus, [id]: translator ? `已自动保存 · ${translator}` : '已自动保存' }));
    };
    setPromptSaveStatuses(current => ({ ...current, [id]: translator ? `正在保存 · ${translator}…` : '正在保存…' }));
    promptSaveChains.current[id] = (promptSaveChains.current[id] || Promise.resolve())
      .catch(() => undefined)
      .then(save)
      .catch(error => {
        if (translationSequences.current[id] === sequence) setPromptSaveStatuses(current => ({ ...current, [id]: '自动保存失败' }));
        onError(error);
      });
  };

  const translateImagePrompt = (a: Character | Scene, text: string, direction: 'en2cn' | 'cn2en') => {
    const id = a.id;
    window.clearTimeout(translationTimers.current[id]);
    const sequence = (translationSequences.current[id] || 0) + 1;
    translationSequences.current[id] = sequence;
    setPromptSaveStatuses(current => ({ ...current, [id]: text.trim() ? '正在同步翻译…' : '正在保存…' }));
    translationTimers.current[id] = window.setTimeout(() => {
      if (!text.trim()) {
        if (direction === 'en2cn') setImagePromptChineseDrafts(current => ({ ...current, [id]: '' }));
        else setImagePromptDrafts(current => ({ ...current, [id]: '' }));
        saveTranslatedPromptPair(a, '', '', sequence);
        return;
      }
      void api<{ english?: string; chinese?: string; used_llm?: boolean; used_google?: boolean; translator?: string }>('/prompts/translate', {
        method: 'POST', body: JSON.stringify({ text: text.trim(), direction, purpose: 'image' }),
      }).then(async result => {
        if (translationSequences.current[id] !== sequence) return;
        let translated = direction === 'en2cn' ? (result.chinese || '') : (result.english || '');
        let translator = result.translator || (result.used_google ? 'Google 翻译' : result.used_llm ? '大模型' : '');
        if (result.used_llm === false && !result.used_google) {
          const browserTranslation = await translateWithBrowser(text, direction);
          if (!browserTranslation) {
            if (translationSequences.current[id] === sequence) {
              setPromptSaveStatuses(current => ({ ...current, [id]: '翻译不可用，未保存不匹配的文本' }));
            }
            return;
          }
          translated = browserTranslation;
          translator = '浏览器本地翻译';
        }
        if (translationSequences.current[id] !== sequence) return;
        const english = direction === 'en2cn' ? text.trim() : translated;
        const chinese = direction === 'en2cn' ? translated : text.trim();
        if (direction === 'en2cn') setImagePromptChineseDrafts(current => ({ ...current, [id]: chinese }));
        if (direction === 'cn2en') setImagePromptDrafts(current => ({ ...current, [id]: english }));
        saveTranslatedPromptPair(a, english, chinese, sequence, translator);
      }).catch(error => {
        if (translationSequences.current[id] === sequence) setPromptSaveStatuses(current => ({ ...current, [id]: '自动翻译失败' }));
        onError(error);
      });
    }, 500);
  };

  useEffect(() => {
    const assets = [...characters, ...scenes];
    for (const asset of assets) {
      if (initializedChinesePrompts.current.has(asset.id)) continue;
      initializedChinesePrompts.current.add(asset.id);
      if (!storedChineseImagePrompt(asset)) {
        const english = storedImagePrompt(asset);
        if (english) translateImagePrompt(asset, english, 'en2cn');
      }
    }
    return () => Object.values(translationTimers.current).forEach(window.clearTimeout);
  }, [characters, scenes]);

  const imagePrompt = (a: Character | Scene, model: ImagePromptModel = imagePromptModel, editedPrompt?: string) => {
    const isCharacter = 'appearance' in a;
    const visualPrompt = editedPrompt?.trim() || storedImagePrompt(a);
    const english = englishTraits(a);
    const details = isCharacter
      ? [...english, ...detailLines(a.appearance), ...detailLines(a.wardrobe), ...(english.length ? [] : [a.description])]
      : [...english, ...detailLines(a.environment), ...detailLines(a.lighting), a.location, ...(english.length ? [] : [a.description])];
    const identity = `${isCharacter ? 'Character' : 'Scene'} ID: ${assetCode(a) || (isCharacter ? 'CHAR-UNASSIGNED' : 'SCENE-UNASSIGNED')}; ${isCharacter ? 'Character' : 'Scene'} Name: ${a.name}.`;
    const facts = visualPrompt?.trim() || `${identity} ${details.filter(Boolean).join('; ') || a.name}`;
    if (isCharacter) {
      const framing = 'single character design reference, one subject only, full body visible from head to shoes, natural front three-quarter standing pose, both hands visible, clear face and clothing silhouette, plain light gray studio background, soft even studio lighting, polished cinematic concept art';
      const avoid = 'no extra people, no duplicate character, no turnaround sheet, no collage, no text, no labels, no watermark, no frame';
      if (visualPrompt && model === 'generic') return visualPrompt;
      if (visualPrompt && model === 'z-image') return `${visualPrompt} Preserve the stated identity, facial features, hairstyle, body shape, outfit, colors and accessories consistently. ${avoid}.`;
      if (visualPrompt && model === 'muse') return `Character reference: ${visualPrompt}. Keep the full-body silhouette, face, clothing layers, materials and colors easy to read and reproduce. ${avoid}.`;
      if (visualPrompt && model === 'chatgpt') return `Create a polished, reusable character reference from this visual brief: ${visualPrompt}. Follow the described framing and visual facts exactly. ${avoid}.`;
      if (model === 'z-image') return `${facts}. ${framing}. Preserve the stated identity, facial features, hairstyle, body shape, outfit, colors and accessories consistently. ${avoid}.`;
      if (model === 'muse') return `Character reference: ${facts}. Show one full-body character in a relaxed three-quarter pose on a clean light-gray studio background. Keep face, silhouette, clothing layers, materials and colors easy to read and reproduce. ${avoid}.`;
      if (model === 'chatgpt') return `Create a polished, reusable character design reference for a film project. Character name: ${a.name}. Visual design: ${facts}. Show the character alone, full length, facing slightly three-quarter toward camera, with the entire outfit and both hands visible. Use a simple light-gray studio background and soft even lighting. Keep every stated feature consistent. ${avoid}.`;
      return `single full-body character reference, ${facts}, front three-quarter standing pose, one subject, complete silhouette, visible face and outfit details, light gray studio background, soft even lighting, cinematic concept art, consistent design; avoid: ${avoid}`;
    }
    const framing = 'wide cinematic environment establishing image, clear foreground middle ground and background, readable spatial layout, no people, realistic materials, natural perspective, balanced film lighting';
    const avoid = 'no text, no captions, no logos, no watermark, no collage, no frame';
    if (visualPrompt && model === 'generic') return visualPrompt;
    if (visualPrompt && model === 'z-image') return `${visualPrompt} Preserve the specified location, architecture, weather, time of day, materials and color palette. ${avoid}.`;
    if (visualPrompt && model === 'muse') return `Environment reference: ${visualPrompt}. Keep the spatial depth and described environmental details clear. ${avoid}.`;
    if (visualPrompt && model === 'chatgpt') return `Create a reusable cinematic environment reference from this visual brief: ${visualPrompt}. Follow the described composition and environmental facts exactly. ${avoid}.`;
    if (model === 'z-image') return `${facts}. ${framing}. Preserve the specified location, architecture, weather, time of day, materials and color palette; do not add conflicting elements. ${avoid}.`;
    if (model === 'muse') return `Environment reference: ${facts}. Show a wide establishing composition with clear depth and recognizable layout. Keep architecture, materials, weather, time of day and light coherent with the description. ${avoid}.`;
    if (model === 'chatgpt') return `Create a reusable cinematic environment reference for a film project. Scene name: ${a.name}. Location and visual design: ${facts}. Use a wide establishing composition with clear foreground, middle ground and background. Preserve the stated architecture, materials, weather, time of day and palette; leave out people. ${avoid}.`;
    return `wide cinematic environment reference, ${facts}, clear foreground middle ground and background, readable spatial layout, natural perspective, coherent weather and lighting, realistic materials; avoid: ${avoid}`;
  };

  const copyImagePrompt = async (a: Character | Scene) => {
    const prompt = imagePrompt(a, imagePromptModel, imagePromptDrafts[a.id] || undefined);
    try { await navigator.clipboard.writeText(prompt); onNotice(`已复制「${a.name}」的生图提示词`); }
    catch { onNotice(prompt); }
  };

  const importAssetImage = async (a: Character | Scene, file?: File) => {
    if (!project || !file) return;
    const sizeError = imageSizeError(file);
    if (sizeError) { onNotice(sizeError); return; }
    const type = 'appearance' in a ? 'character' : 'scene';
    const form = new FormData(); form.append('image', file); form.append('prompt', imagePrompt(a, imagePromptModel, imagePromptDrafts[a.id] || undefined));
    setLocalBusy(true);
    try {
      const result = await api<{ injected_shots: number; skipped_limit: number }>(`/assets/${type}/${a.id}/images`, { method: 'POST', body: form });
      await refreshAssetImages();
      await refreshShots(project.id);
      onNotice(`已导入「${a.name}」并自动注入 ${result.injected_shots} 个关联分镜${result.skipped_limit ? `，${result.skipped_limit} 个分镜参考图已满` : ''}`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const generateAssetImage = async (a: Character | Scene) => {
    if (!project) return;
    const type = 'appearance' in a ? 'character' : 'scene';
    const form = new FormData(); form.append('prompt', imagePrompt(a, 'z-image', imagePromptDrafts[a.id] || undefined)); form.append('confirm_local_gpu', 'true');
    setImageGeneratingId(a.id);
    setImageGenerationErrorId(null);
    setImageGenerationMessage('正在连接 ComfyUI 并准备工作流…');
    try {
      const started = await api<{ job: { id: string; status: string; error_message?: string } }>(`/assets/${type}/${a.id}/images/generate`, { method: 'POST', body: form });
      if (started.job.status === 'failed') throw new Error(started.job.error_message || 'ComfyUI 生图任务提交失败');
      setImageGenerationMessage('工作流已提交，等待 ComfyUI 开始生成…');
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
        setImageGenerationMessage(result.job.status === 'queued' ? '任务已排队，等待 GPU 空闲…' : 'ComfyUI 正在生成图片，首次加载模型可能需要较长时间…');
      }
      throw new Error('本地生图仍在运行，可稍后重试刷新候选图；ComfyUI 任务不会被中断。');
    } catch (e) {
      setImageGenerationMessage(`生成失败：${e instanceof Error ? e.message : String(e)}`);
      setImageGenerationErrorId(a.id);
      onError(e);
    } finally { setImageGeneratingId(null); }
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

  const deleteAssetImage = async (image: AssetImage, name: string) => {
    setLocalBusy(true);
    try {
      await api(`/asset-images/${image.id}`, { method: 'DELETE' });
      await refreshAssetImages();
      onNotice(`已删除「${name}」的参考图片`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const convertToProp = async (a: Character) => {
    if (!project || !confirmFn(`将「${a.name}」转为道具？现有参考图和镜头关联会保留。`)) return;
    setLocalBusy(true);
    try {
      await api(`/characters/${a.id}/convert-to-prop`, { method: 'POST' });
      await refreshBible(project.id);
      await refreshShots(project.id);
      onNotice(`「${a.name}」已转入道具库`);
    } catch (e) { onError(e); } finally { setLocalBusy(false); }
  };

  const saveAsset = async () => {
    if (!project) { onNotice('请先选择项目'); return; }
    if (!assetName.trim()) { onNotice('请填写名称'); return; }
    setLocalBusy(true);
    try {
      if (manualType === 'characters') {
        await api(`/projects/${project.id}/characters`, {
          method: 'POST',
          body: JSON.stringify({ name: assetName.trim(), description: assetDescription.trim(), appearance: assetEnglish.trim() ? { en: assetEnglish.trim() } : {}, wardrobe: assetLocked.trim() ? { top: assetLocked.trim() } : {}, locked_fields: assetLocked.trim() ? ['wardrobe.top'] : [] }),
        });
      } else if (manualType === 'scenes') {
        await api(`/projects/${project.id}/scenes`, {
          method: 'POST',
          body: JSON.stringify({ name: assetName.trim(), description: assetDescription.trim(), environment: assetEnglish.trim() ? { en: assetEnglish.trim() } : {}, lighting: assetLocked.trim() ? { style: assetLocked.trim() } : {}, locked_fields: assetLocked.trim() ? ['lighting.style'] : [] }),
        });
      } else {
        await api(`/projects/${project.id}/props`, { method: 'POST', body: JSON.stringify({
          name: assetName.trim(), description: assetDescription.trim(),
          design: assetEnglish.trim() ? { image_prompt_en: assetEnglish.trim() } : {},
        }) });
      }
      await refreshBible(project.id);
      setAssetName(''); setAssetDescription(''); setAssetLocked(''); setAssetEnglish('');
      setAssetType(manualType);
      onNotice(`已手动新增${manualType === 'characters' ? '角色' : manualType === 'scenes' ? '场景' : '道具'}「${assetName.trim()}」`);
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

  const list = assetType === 'characters' ? characters : assetType === 'scenes' ? scenes : [];
  return (
    <div className="panel insetBox" role="region" aria-label="角色、场景与道具" style={{ marginTop: 12 }}>
      <div className="row space" style={{ flexWrap: 'wrap', gap: 8 }}>
        <h2 style={{ margin: 0 }}>♧ 角色、场景与道具</h2>
      </div>
      <p className="hint">根据上方故事或歌词自动生成角色、场景和道具，也可以手动添加。同名卡片会复用，分镜会引用这些设定。</p>
      {legacyAssets && <div className="assetCard" style={{ marginBottom: 10 }}>
        <div className="row space" style={{ flexWrap: 'wrap', gap: 8 }}>
          <span>检测到本项目有 {legacyAssets.length} 条早期保存在浏览器 localStorage 的角色/场景草稿。</span>
          <button type="button" disabled={off} onClick={() => void migrateLegacyAssets()}>迁移到后端数据库（保留本地原数据）</button>
        </div>
      </div>}
      <div className="assetBibleLayout">
        <section>
          <div className="row" style={{ flexWrap: 'nowrap', gap: 8 }}>
            {([['characters', '角色库', characters.length], ['scenes', '场景库', scenes.length], ['props', '道具库', propCount]] as const).map(([type, label, count]) =>
              <button key={type} type="button" aria-pressed={assetType === type} className={assetType === type ? 'primary' : ''} onClick={() => { setAssetType(type); setManualType(type); }}>{label} ({count})</button>)}
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            {onAutoGenerate && (
              <button type="button" className="primary" disabled={off || !!autoGenerating || !project}
                title="按上方「故事 / 歌词」用大模型识别角色、场景和道具并建卡（同名已有卡直接复用，不覆盖手动内容）"
                onClick={() => void onAutoGenerate()}>
                {autoGenerating ? <><span className="workingSpinner" aria-hidden="true" />正在识别角色、场景和道具…</> : '✦ 自动生成角色、场景和道具（按剧本）'}
              </button>
            )}
          </div>
          {assetType === 'props' && propsContent}
          {assetType !== 'props' && list.length === 0 && <p className="hint">暂无{assetType === 'characters' ? '角色' : '场景'}，可自动生成或在下方手动添加。</p>}
          <div className="assetGrid" style={{ marginTop: 10 }}>
            {list.map(a => <div className="assetCard bibleAssetCard" key={a.id}>
              <div className="assetPromptLayout">
                <div className="assetPromptImageColumn">
                  <strong>{assetCode(a) ? `${assetCode(a)} · ${a.name}` : a.name}</strong>
                  {(assetImages[a.id] || []).map(image => <div key={image.id} className="assetPromptImageItem">
                    {imageUrls[image.id] && <img src={imageUrls[image.id]} alt={`${a.name}概念图`} />}
                    <small className="hint" style={{ display: 'block' }}>{image.source === 'local' ? '本地导入' : image.is_confirmed ? '已确认' : '候选图'} · {image.original_name}</small>
                    <div className="assetImageActions">
                      {image.source === 'comfyui' && !image.is_confirmed && <button type="button" className="assetActionButton" disabled={off} onClick={() => void confirmAssetImage(image, a.name)}>确认并注入对应分镜</button>}
                      <button type="button" className="assetActionButton assetImageDeleteButton" disabled={off} onClick={() => void deleteAssetImage(image, a.name)}>删除图片</button>
                    </div>
                  </div>)}
                  {!(assetImages[a.id] || []).length && <div className="assetPromptImageEmpty">{assetType === 'characters' ? '♙' : '✦'}<small>尚无参考图片</small></div>}
                </div>
                <div className="field assetImagePromptField">
                  <div className="assetPromptFieldHeader">
                    <label htmlFor={`asset-image-prompt-${a.id}`}>生图视觉提示词（英文）</label>
                    <button type="button" className="assetPromptCopyButton" disabled={off} title="复制生图提示词" aria-label="复制生图提示词" onClick={() => void copyImagePrompt(a)}>
                      <svg aria-hidden="true" viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
                        <rect x="8" y="8" width="12" height="12" rx="2" /><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3" />
                      </svg>
                    </button>
                  </div>
                  <textarea id={`asset-image-prompt-${a.id}`} rows={7} value={imagePromptDrafts[a.id] ?? imagePrompt(a, 'generic')} onChange={e => {
                    const value = e.target.value;
                    setImagePromptDrafts(current => ({ ...current, [a.id]: value }));
                    translateImagePrompt(a, value, 'en2cn');
                  }} />
                </div>
                <label className="field assetImagePromptField">
                  <span className="assetPromptFieldHeader">中文译文</span>
                  <textarea rows={7} value={imagePromptChineseDrafts[a.id] ?? storedChineseImagePrompt(a)} onFocus={e => {
                    if (e.currentTarget.value.trim() || promptSaveStatuses[a.id] === '正在同步翻译…') return;
                    const english = imagePromptDrafts[a.id] ?? imagePrompt(a, 'generic');
                    if (english.trim()) translateImagePrompt(a, english, 'en2cn');
                  }} onChange={e => {
                    const value = e.target.value;
                    setImagePromptChineseDrafts(current => ({ ...current, [a.id]: value }));
                    translateImagePrompt(a, value, 'cn2en');
                  }} />
                  <small className="assetPromptSaveStatus" role="status" aria-live="polite">{promptSaveStatuses[a.id] || '编辑后自动翻译并保存'}</small>
                </label>
              </div>
              <small className="hint">锁定属性：{a.locked_fields.length ? a.locked_fields.join('、') : '无'}</small>
              <div className="row bibleAssetActions" style={{ marginTop: 8 }}>
                <select aria-label="生图提示词适配模型" disabled={off} value={imagePromptModel} onChange={e => setImagePromptModel(e.target.value as ImagePromptModel)}>
                  <option value="chatgpt">ChatGPT Images</option><option value="muse">Meta Muse</option><option value="generic">通用格式</option><option value="z-image">Z-Image-Turbo</option>
                </select>
                <button type="button" className="primary assetActionButton" disabled={off || imageGeneratingId === a.id || !project} onClick={() => void generateAssetImage(a)}>
                  {imageGeneratingId === a.id ? <><span className="workingSpinner" aria-hidden="true" />本地 ComfyUI 生图中…</> : '✦ ComfyUI 本地生图'}
                </button>
                <label className={`assetActionButton assetImagePicker${off ? ' isDisabled' : ''}`} aria-disabled={off}>
                  导入本地图片<input className="assetImageFileInput" type="file" accept="image/png,image/jpeg,image/webp" disabled={off} onChange={e => { const file = e.target.files?.[0]; e.target.value = ''; void importAssetImage(a, file); }} />
                </label>
                {'appearance' in a && <button type="button" className="assetActionButton" disabled={off} onClick={() => void convertToProp(a)}>转为道具</button>}
                <button type="button" className="assetActionButton" disabled={off} onClick={() => void removeAsset(a.id, a.name)}>删除</button>
              </div>
              {imageGeneratingId === a.id && <div className="bibleImageProgress" role="status" aria-live="polite"><span className="workingSpinner" aria-hidden="true" />{imageGenerationMessage}</div>}
              {imageGeneratingId !== a.id && imageGenerationErrorId === a.id && <div className="bibleImageProgress isError" role="status">{imageGenerationMessage}</div>}
            </div>)}
          </div>
        </section>
      </div>
      <section className="assetManualAdd">
          <h3 style={{ marginTop: 0 }}>＋ 手动添加角色、场景、道具</h3>
          <label className="field">资产类型<select value={manualType} onChange={e => setManualType(e.target.value as typeof manualType)}><option value="characters">角色</option><option value="scenes">场景</option><option value="props">道具</option></select></label>
          <p className="hint">锁定字段会进入一致性检查：镜头文本与锁定设定冲突时给出警告；修改角色锁定属性需显式确认。被镜头引用的卡删除时会提示确认。</p>
          <label className="field">名称<input value={assetName} onChange={e => setAssetName(e.target.value)} /></label>
          <label className="field">外貌 / 服装 / 环境描述<textarea value={assetDescription} onChange={e => setAssetDescription(e.target.value)} /></label>
          <label className="field">{manualType === 'characters' ? '英文外观与服装（可选）' : manualType === 'scenes' ? '英文环境与光线（可选）' : '英文道具视觉提示词（可选）'}<textarea value={assetEnglish} onChange={e => setAssetEnglish(e.target.value)} /></label>
          {manualType !== 'props' && <label className="field">{manualType === 'characters' ? '锁定服装（可留空）' : '锁定光线风格（可留空）'}<input value={assetLocked} onChange={e => setAssetLocked(e.target.value)} /></label>}
          <button type="button" className="primary" disabled={off} onClick={() => void saveAsset()}>保存设定</button>
      </section>
    </div>
  );
}
