import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';

type LicenseInfo = {
  license_id: string; customer: string; tier: string; starts_at: string; expires_at?: string | null;
};
type LicenseStatus = {
  status: 'community' | 'active' | 'expired' | 'invalid';
  device_fingerprint: string;
  verification_ready: boolean;
  support_email: string;
  license: LicenseInfo | null;
  message?: string;
};
type SupportKind = 'activation' | 'renewal' | 'refund' | 'device_transfer' | 'technical';
const SUPPORT_LABELS: Record<SupportKind, string> = {
  activation: '购买后激活', renewal: '许可证续期', refund: '退款申请', device_transfer: '更换设备 / 设备迁移', technical: '技术支持',
};

export function LicensePanel({ api, onNotice, confirmFn }: {
  api: ApiFn; onNotice: (message: string) => void; confirmFn: (message: string) => boolean;
}) {
  const [info, setInfo] = useState<LicenseStatus | null>(null);
  const [token, setToken] = useState('');
  const [kind, setKind] = useState<SupportKind>('activation');
  const [contact, setContact] = useState('');
  const [orderRef, setOrderRef] = useState('');
  const [details, setDetails] = useState('');
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try { setInfo(await api<LicenseStatus>('/license')); }
    catch (error) { onNotice('读取授权状态失败：' + (error instanceof Error ? error.message : String(error))); }
  }, [api, onNotice]);
  useEffect(() => { void refresh(); }, [refresh]);

  const copy = async (value: string, label: string) => {
    try { await navigator.clipboard.writeText(value); onNotice(`${label}已复制`); }
    catch { onNotice('剪贴板不可用，请手动选择并复制'); }
  };

  const activate = async () => {
    if (!token.trim()) { onNotice('请粘贴完整许可证'); return; }
    setBusy(true);
    try {
      await api('/license/activate', { method: 'POST', body: JSON.stringify({ token: token.trim() }) });
      setToken(''); await refresh(); onNotice('许可证已在本机验证并激活');
    } catch (error) { onNotice('激活失败：' + (error instanceof Error ? error.message : String(error))); }
    finally { setBusy(false); }
  };

  const deactivate = async () => {
    if (!confirmFn('移除此设备上的许可证？项目和生成文件会保留；之后可重新激活许可证。')) return;
    setBusy(true);
    try { await api('/license', { method: 'DELETE' }); await refresh(); onNotice('本机许可证已移除，项目数据保持不变'); }
    catch (error) { onNotice('移除许可证失败：' + (error instanceof Error ? error.message : String(error))); }
    finally { setBusy(false); }
  };

  const createTicket = () => {
    if (!info) { onNotice('授权状态尚未读取完成'); return; }
    const ticket = {
      schema: 1,
      product: 'CinePilot 本地版',
      request_type: kind,
      request_label: SUPPORT_LABELS[kind],
      created_at: new Date().toISOString(),
      contact: contact.trim(),
      order_reference: orderRef.trim(),
      device_fingerprint: info.device_fingerprint,
      license_id: info.license?.license_id || null,
      license_status: info.status,
      details: details.trim(),
      privacy_note: '此工单不含项目、剧本、提示词或生成媒体。只有用户主动发送后，内容才会离开本机。',
    };
    const text = JSON.stringify(ticket, null, 2);
    const blob = new Blob([text], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `cinepilot-support-${kind}-${new Date().toISOString().slice(0, 10)}.json`;
    a.click(); URL.revokeObjectURL(url);
    void copy(text, '工单内容');
    onNotice('已生成并下载人工支持工单；请通过购买渠道的联系方式发送给支持人员');
  };

  const statusLabel = info?.status === 'active' ? '已授权' : info?.status === 'expired' ? '已到期' : info?.status === 'invalid' ? '授权异常' : '社区 / 未激活';
  return <div className="grid" style={{ gap: 14 }}>
    <section className="panel">
      <div className="row space"><h2>🔐 本地许可证与设备授权</h2><span className="tag">{statusLabel}</span></div>
      <p className="hint">许可证在本机用发行方签名公钥验证，不联网、不上传设备信息。设备指纹由系统标识哈希生成；支持人员只需它即可签发或迁移许可证。</p>
      <div className="assetCard" style={{ marginTop: 10 }}>
        <strong>本机设备指纹</strong>
        <div className="row" style={{ marginTop: 8, flexWrap: 'wrap' }}><code style={{ overflowWrap: 'anywhere' }}>{info?.device_fingerprint || '正在读取…'}</code><button type="button" disabled={!info} onClick={() => info && void copy(info.device_fingerprint, '设备指纹')}>复制指纹</button></div>
        {info?.license && <p className="hint" style={{ marginBottom: 0 }}>持有人：{info.license.customer} · 版本：{info.license.tier} · 许可证：{info.license.license_id}{info.license.expires_at ? ` · 到期：${new Date(info.license.expires_at).toLocaleDateString()}` : ' · 长期有效'}</p>}
        {info?.message && <p className="dangerText">{info.message}</p>}
      </div>
      {!info?.verification_ready && <p className="hint" style={{ color: 'var(--warning, #d97706)' }}>此开发环境尚未配置发行公钥，因此不能验证商业许可证。发行构建需配置 LICENSE_PUBLIC_KEY；这不影响项目编辑、导出和备份。</p>}
      <label className="field" style={{ marginTop: 12 }}>许可证（CPL1）<textarea value={token} onChange={e => setToken(e.target.value)} rows={4} placeholder="粘贴购买渠道或支持人员发来的完整许可证" /></label>
      <div className="row">
        <button type="button" className="primary" disabled={busy || !info?.verification_ready || !token.trim()} onClick={() => void activate()}>{busy ? '处理中…' : info?.status === 'active' ? '激活 / 续期许可证' : '激活许可证'}</button>
        {info?.status === 'active' && <button type="button" disabled={busy} onClick={() => void deactivate()}>移除此设备授权</button>}
        <button type="button" onClick={() => void refresh()}>刷新状态</button>
      </div>
      <p className="hint" style={{ marginBottom: 0 }}>续期由支持人员签发一份新许可证，再在这里激活即可。许可证不管理或限制你的项目文件；退款、设备迁移及订单核验由人工按购买渠道规则处理。</p>
    </section>

    <section className="panel">
      <div className="row space"><h2>🧾 退款、续期与人工支持</h2><span className="tag">离线提交</span></div>
      <p className="hint">选择事项后生成一份可检查的 JSON 工单。应用不会自动发送；请通过购买渠道提供的联系方式人工提交。工单不包含项目或媒体内容。</p>
      {info?.support_email && <p className="hint">发行方支持邮箱：<a href={`mailto:${encodeURIComponent(info.support_email)}`}>{info.support_email}</a></p>}
      <div className="grid two">
        <label className="field">申请事项<select value={kind} onChange={e => setKind(e.target.value as SupportKind)}>{Object.entries(SUPPORT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label className="field">回复联系方式<input value={contact} maxLength={240} onChange={e => setContact(e.target.value)} placeholder="邮箱或你希望使用的联系方式" /></label>
      </div>
      <label className="field">订单号 / 购买凭证编号<input value={orderRef} maxLength={160} onChange={e => setOrderRef(e.target.value)} placeholder="退款、续期或购买激活时填写" /></label>
      <label className="field">说明<textarea value={details} maxLength={3000} rows={4} onChange={e => setDetails(e.target.value)} placeholder="说明问题；设备迁移请写明旧设备是否仍可访问。请勿粘贴 API 密钥。" /></label>
      <div className="row"><button type="button" className="primary" disabled={!info} onClick={createTicket}>下载并复制人工工单</button><span className="hint">退款按购买页面承诺和适用规则人工处理；应用不收款、不自动退款。</span></div>
    </section>
  </div>;
}
