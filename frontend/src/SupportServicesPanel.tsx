import React, { useCallback, useEffect, useState } from 'react';
import type { ApiFn } from './api';

type SupportInfo = { support_email: string };
type SupportKind = 'setup' | 'technical' | 'customization' | 'order' | 'feedback';
const SUPPORT_LABELS: Record<SupportKind, string> = {
  setup: '安装与配置',
  technical: '技术问题',
  customization: '定制与集成咨询',
  order: '订单或退款咨询',
  feedback: '产品建议与其他',
};

export function SupportServicesPanel({ api, onNotice }: {
  api: ApiFn; onNotice: (message: string) => void;
}) {
  const [supportEmail, setSupportEmail] = useState('');
  const [kind, setKind] = useState<SupportKind>('technical');
  const [contact, setContact] = useState('');
  const [orderRef, setOrderRef] = useState('');
  const [details, setDetails] = useState('');

  const refresh = useCallback(async () => {
    try {
      const info = await api<SupportInfo>('/support');
      setSupportEmail(info.support_email || '');
    } catch (error) {
      onNotice('读取支持联系方式失败：' + (error instanceof Error ? error.message : String(error)));
    }
  }, [api, onNotice]);
  useEffect(() => { void refresh(); }, [refresh]);

  const createTicket = async () => {
    const ticket = {
      schema: 1,
      product: 'CinePilot 本地版',
      request_type: kind,
      request_label: SUPPORT_LABELS[kind],
      created_at: new Date().toISOString(),
      contact: contact.trim(),
      order_reference: orderRef.trim(),
      details: details.trim(),
      privacy_note: '工单只包含你填写的信息，不包含项目、剧本、提示词、图片、视频、模型密钥或日志。只有你主动发送后，内容才会离开本机。',
    };
    const text = JSON.stringify(ticket, null, 2);
    const blob = new Blob([text], { type: 'application/json;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `cinepilot-support-${kind}-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    try {
      await navigator.clipboard.writeText(text);
      onNotice('工单已下载并复制到剪贴板');
    } catch {
      onNotice('工单已下载；剪贴板不可用时可手动打开文件复制');
    }
  };

  return <div className="grid" style={{ gap: 14 }}>
    <section className="panel">
      <div className="row space"><h2>♡ 支持与服务</h2><span className="tag">本地优先</span></div>
      <p className="hint">CinePilot 采用 MIT 开源许可，核心功能无需商业授权。你可以在这里咨询安装配置、技术问题或定制集成；具体服务范围、费用和时间由双方沟通确认。</p>
      <div className="grid two" style={{ marginTop: 12 }}>
        <div className="assetCard"><strong>安装与配置</strong><p className="hint">咨询本地环境、生成引擎连接和常见配置问题。</p></div>
        <div className="assetCard"><strong>技术支持</strong><p className="hint">提交可复现的问题描述，帮助排查应用使用问题。</p></div>
        <div className="assetCard"><strong>定制与集成</strong><p className="hint">沟通工作流适配、工作室流程或其他定制需求。</p></div>
        <div className="assetCard"><strong>开源项目支持</strong><p className="hint">欢迎通过公开反馈、贡献代码或赞助项目维护来支持 CinePilot。</p></div>
      </div>
      {supportEmail && <p className="hint" style={{ marginBottom: 0, marginTop: 12 }}>联系邮箱：<a href={`mailto:${encodeURIComponent(supportEmail)}`}>{supportEmail}</a></p>}
    </section>

    <section className="panel">
      <div className="row space"><h2>🧾 生成支持工单</h2><span className="tag">由你手动发送</span></div>
      <p className="hint">工单在本机生成并下载，不会自动发送。请检查内容后，通过你选择的联系方式提交；不要填写 API 密钥或粘贴创作素材。</p>
      <div className="grid two">
        <label className="field">咨询事项<select value={kind} onChange={e => setKind(e.target.value as SupportKind)}>{Object.entries(SUPPORT_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
        <label className="field">回复联系方式<input value={contact} maxLength={240} onChange={e => setContact(e.target.value)} placeholder="邮箱或你希望使用的联系方式" /></label>
      </div>
      {kind === 'order' && <label className="field">订单号 / 购买凭证编号<input value={orderRef} maxLength={160} onChange={e => setOrderRef(e.target.value)} placeholder="如涉及订单，请填写便于核对的信息" /></label>}
      <label className="field">问题或需求<textarea value={details} maxLength={3000} rows={5} onChange={e => setDetails(e.target.value)} placeholder="描述你遇到的问题、使用环境或希望讨论的服务内容。请勿粘贴 API 密钥。" /></label>
      <div className="row"><button type="button" className="primary" onClick={createTicket}>下载支持工单</button><span className="hint">发送前可自行检查或修改工单文件。</span></div>
    </section>
  </div>;
}
