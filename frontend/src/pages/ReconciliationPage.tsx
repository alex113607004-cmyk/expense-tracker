import React, { useCallback, useEffect, useMemo, useState } from 'react';
import DOMPurify from 'dompurify';
import {
  Check,
  Edit3,
  Eye,
  FileUp,
  Link2,
  Mail,
  Play,
  ShieldOff,
  Trash2,
  Unlink,
  X,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  EmailDetailResponse,
  EmailRecordDTO,
  ExpenseDTO,
  ReconciliationListResponse,
} from '../types/api';
import { DOC_TYPE_LABELS, formatTWD } from '../utils/format';

interface ReconciliationPageProps {
  refreshToken: number;
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void;
}

type ViewTab = 'pairs' | 'unmatched_expenses' | 'unmatched_emails';

export const ReconciliationPage: React.FC<ReconciliationPageProps> = ({ refreshToken, onToast }) => {
  const [data, setData] = useState<ReconciliationListResponse | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>('all');
  const [activeTab, setActiveTab] = useState<ViewTab>('pairs');
  const [search, setSearch] = useState<string>('');
  const [loading, setLoading] = useState<boolean>(false);

  // Import modal state
  const [showImport, setShowImport] = useState<boolean>(false);
  const [importMode, setImportMode] = useState<'file' | 'paste'>('file');
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [pasteSubject, setPasteSubject] = useState('');
  const [pasteSender, setPasteSender] = useState('');
  const [pasteContent, setPasteContent] = useState('');
  const [pastePreview, setPastePreview] = useState<Partial<EmailRecordDTO> | null>(null);
  const [importing, setImporting] = useState(false);

  // Email preview modal
  const [previewEmail, setPreviewEmail] = useState<EmailDetailResponse | null>(null);

  // Manual pair modal
  const [pairTargetExpense, setPairTargetExpense] = useState<ExpenseDTO | null>(null);
  const [pairTargetEmail, setPairTargetEmail] = useState<EmailRecordDTO | null>(null);

  // Inline edit email modal
  const [editEmail, setEditEmail] = useState<EmailRecordDTO | null>(null);
  const [editForm, setEditForm] = useState({
    txDate: '',
    amount: '',
    merchantRaw: '',
    invoiceNumber: '',
    bankName: '',
    cardLast4: '',
  });

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getReconciliations({
        status: statusFilter,
        search: search.trim() || undefined,
      });
      setData(res);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '載入核對資料失敗', 'error');
    } finally {
      setLoading(false);
    }
  }, [statusFilter, search, onToast]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshToken]);

  const handleRunAutoMatch = async () => {
    try {
      const res = await api.runReconciliation();
      onToast(`自動比對完成：${res.suggested} 筆建議配對、${res.discrepancies} 筆金額異常`, 'success');
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '自動比對失敗', 'error');
    }
  };

  const handleConfirm = async (reconId: number) => {
    try {
      await api.confirmReconciliation(reconId);
      onToast('已確認核對', 'success');
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '確認失敗', 'error');
    }
  };

  const handleReject = async (reconId: number) => {
    try {
      await api.rejectReconciliation(reconId);
      onToast('已拒絕此配對建議', 'info');
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '拒絕失敗', 'error');
    }
  };

  const handleUnpair = async (reconId: number) => {
    try {
      await api.deleteReconciliation(reconId);
      onToast('已解除配對', 'info');
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '解除配對失敗', 'error');
    }
  };

  const handleBatchExemptCash = async () => {
    const cashIds = (data?.unmatchedExpenses ?? [])
      .filter((e) => e.paymentMethod === '現金')
      .map((e) => e.id);
    if (!cashIds.length) {
      onToast('目前沒有未核對的現金支出', 'info');
      return;
    }
    try {
      const res = await api.batchExempt(cashIds, '現金消費免核對');
      onToast(`已將 ${res.updatedCount} 筆現金支出標記為免核對`, 'success');
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '批次標記失敗', 'error');
    }
  };

  const handleFileUpload = async () => {
    if (!selectedFiles.length) return;
    setImporting(true);
    try {
      const res = await api.importEmailFiles(selectedFiles);
      onToast(
        `匯入完成：成功 ${res.imported} 封、略過重複 ${res.duplicatesSkipped} 封、產生 ${res.newSuggestionsCount} 筆比對建議`,
        'success'
      );
      setSelectedFiles([]);
      setShowImport(false);
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '檔案匯入失敗', 'error');
    } finally {
      setImporting(false);
    }
  };

  const handlePastePreview = async () => {
    if (!pasteContent.trim()) return;
    try {
      const res = await api.importEmailPaste({
        subject: pasteSubject || undefined,
        sender: pasteSender || undefined,
        content: pasteContent,
        dryRun: true,
      });
      setPastePreview(res.parsed);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '解析預覽失敗', 'error');
    }
  };

  const handlePasteSave = async () => {
    if (!pasteContent.trim()) return;
    setImporting(true);
    try {
      const res = await api.importEmailPaste({
        subject: pasteSubject || undefined,
        sender: pasteSender || undefined,
        content: pasteContent,
        dryRun: false,
      });
      if (res.duplicate) {
        onToast('此封憑證已存在，已自動略過重複匯入', 'info');
      } else {
        onToast(`已匯入憑證並產生 ${res.newSuggestionsCount} 筆比對建議`, 'success');
      }
      setPasteSubject('');
      setPasteSender('');
      setPasteContent('');
      setPastePreview(null);
      setShowImport(false);
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '匯入失敗', 'error');
    } finally {
      setImporting(false);
    }
  };

  const openEmailPreview = async (emailId: number) => {
    try {
      const detail = await api.getEmailDetail(emailId);
      setPreviewEmail(detail);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '讀取郵件原文失敗', 'error');
    }
  };

  const openEditModal = (em: EmailRecordDTO) => {
    setEditEmail(em);
    setEditForm({
      txDate: em.txDate || '',
      amount: em.amount !== null ? String(em.amount) : '',
      merchantRaw: em.merchantRaw || '',
      invoiceNumber: em.invoiceNumber || '',
      bankName: em.bankName || '',
      cardLast4: em.cardLast4 || '',
    });
  };

  const handleSaveEdit = async () => {
    if (!editEmail) return;
    try {
      await api.patchEmail(editEmail.id, {
        txDate: editForm.txDate || null,
        amount: editForm.amount ? Number(editForm.amount) : null,
        merchantRaw: editForm.merchantRaw,
        invoiceNumber: editForm.invoiceNumber || null,
        bankName: editForm.bankName || null,
        cardLast4: editForm.cardLast4 || null,
      });
      onToast('已更新憑證欄位並重新比對', 'success');
      setEditEmail(null);
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '更新失敗', 'error');
    }
  };

  const handleManualPairSubmit = async (expenseId: number, emailId: number) => {
    try {
      await api.pairReconciliation(expenseId, emailId);
      onToast('手動配對完成', 'success');
      setPairTargetExpense(null);
      setPairTargetEmail(null);
      loadData();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '配對失敗', 'error');
    }
  };

  const sanitizedHtml = useMemo(() => {
    if (!previewEmail?.rawHtml) return '';
    return DOMPurify.sanitize(previewEmail.rawHtml);
  }, [previewEmail]);

  const summary = data?.summary;

  return (
    <div className="space-y-6">
      {/* Status KPI Strip */}
      <section className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: '已核對', val: summary?.matched ?? 0, color: 'text-emerald-700', onClick: () => { setActiveTab('pairs'); setStatusFilter('matched'); } },
          { label: '待確認建議', val: summary?.suggested ?? 0, color: 'text-amber-600', onClick: () => { setActiveTab('pairs'); setStatusFilter('suggested'); } },
          { label: '金額異常', val: summary?.discrepancy ?? 0, color: 'text-rose-600', onClick: () => { setActiveTab('pairs'); setStatusFilter('discrepancy'); } },
          { label: '未核對支出', val: summary?.unmatchedExpenses ?? 0, color: 'text-slate-700', onClick: () => setActiveTab('unmatched_expenses') },
          { label: '有通知未記帳', val: summary?.unmatchedEmails ?? 0, color: 'text-indigo-700', onClick: () => setActiveTab('unmatched_emails') },
          { label: '核對率', val: `${(summary?.reconciliationRatePct ?? 0).toFixed(1)}%`, color: 'text-blue-700', onClick: () => { setActiveTab('pairs'); setStatusFilter('all'); } },
        ].map((card) => (
          <button
            key={card.label}
            type="button"
            onClick={card.onClick}
            className="rounded-2xl border border-slate-200 bg-white p-4 text-left shadow-sm hover:border-blue-300 transition"
          >
            <p className="text-xs font-medium text-slate-500">{card.label}</p>
            <p className={`mt-1 text-xl font-bold ${card.color}`}>{card.val}</p>
          </button>
        ))}
      </section>

      {/* Action Toolbar */}
      <section className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveTab('pairs')}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium ${activeTab === 'pairs' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
          >
            比對配對 ({data?.pairs.length ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('unmatched_expenses')}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium ${activeTab === 'unmatched_expenses' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
          >
            未核對支出 ({data?.unmatchedExpenses.length ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('unmatched_emails')}
            className={`rounded-lg px-3 py-1.5 text-xs font-medium ${activeTab === 'unmatched_emails' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
          >
            有通知未記帳 ({data?.unmatchedEmails.length ?? 0})
          </button>
          {activeTab === 'pairs' && (
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="all">全部狀態</option>
              <option value="suggested">待確認</option>
              <option value="discrepancy">金額異常</option>
              <option value="matched">已核對</option>
            </select>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="搜尋品項、商家、發票號碼..."
            className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs focus:border-blue-500 focus:outline-none"
          />
          <button
            type="button"
            onClick={() => setShowImport(true)}
            className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
          >
            <FileUp className="h-3.5 w-3.5" />
            匯入憑證 / 貼上信件
          </button>
          <button
            type="button"
            onClick={handleRunAutoMatch}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Play className="h-3.5 w-3.5" />
            執行自動比對
          </button>
          <button
            type="button"
            onClick={handleBatchExemptCash}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <ShieldOff className="h-3.5 w-3.5" />
            現金批次免核對
          </button>
        </div>
      </section>

      {loading && <p className="text-center text-xs text-slate-400">更新核對清單中...</p>}

      {/* Tab 1: Side-by-side Pairs */}
      {activeTab === 'pairs' && (
        <section className="space-y-4">
          {(data?.pairs ?? []).length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 bg-white p-12 text-center">
              <Mail className="mx-auto h-8 w-8 text-slate-400" />
              <p className="mt-2 text-sm font-medium text-slate-700">目前沒有符合條件的核對配對</p>
              <p className="mt-1 text-xs text-slate-500">
                點擊右上角「匯入憑證 / 貼上信件」上傳電子發票、收據或銀行消費通知，系統會自動比對您的記帳紀錄。
              </p>
            </div>
          ) : (
            (data?.pairs ?? []).map(({ reconciliation: r, expense: exp, email: em }) => (
              <div key={r.id} className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-100">
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <span
                      className={`rounded-full px-2.5 py-0.5 font-semibold ${
                        r.status === 'matched'
                          ? 'bg-emerald-100 text-emerald-800'
                          : r.status === 'discrepancy'
                          ? 'bg-rose-100 text-rose-800'
                          : 'bg-amber-100 text-amber-800'
                      }`}
                    >
                      {r.status === 'matched' ? '已核對' : r.status === 'discrepancy' ? '金額異常' : '待確認建議'}
                    </span>
                    <span className="font-bold text-slate-700">匹配分數 {r.score} / 100</span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                      金額 +{r.scoreBreakdown.amountScore}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                      日期 +{r.scoreBreakdown.dateScore}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                      商家 +{r.scoreBreakdown.merchantScore}
                    </span>
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                      支付 +{r.scoreBreakdown.paymentScore}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => openEmailPreview(em.id)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      檢視原文
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditModal(em)}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                    >
                      <Edit3 className="h-3.5 w-3.5" />
                      編輯憑證
                    </button>
                    {r.status !== 'matched' ? (
                      <>
                        <button
                          type="button"
                          onClick={() => handleConfirm(r.id)}
                          className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-700"
                        >
                          <Check className="h-3.5 w-3.5" />
                          確認核對
                        </button>
                        <button
                          type="button"
                          onClick={() => handleReject(r.id)}
                          className="inline-flex items-center gap-1 rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-medium text-rose-700 hover:bg-rose-100"
                        >
                          <X className="h-3.5 w-3.5" />
                          拒絕
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        onClick={() => handleUnpair(r.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50"
                      >
                        <Unlink className="h-3.5 w-3.5" />
                        解除配對
                      </button>
                    )}
                  </div>
                </div>

                {r.discrepancyReason && (
                  <div className="mt-3 rounded-lg bg-rose-50 border border-rose-200 px-3 py-2 text-xs font-medium text-rose-700">
                    {r.discrepancyReason}
                  </div>
                )}

                <div className="mt-4 grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
                  <div className="rounded-xl bg-slate-50 p-3.5 space-y-1.5 border border-slate-200/70">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">記帳試算表紀錄</p>
                    <p className="text-sm font-semibold text-slate-900">{exp.item}</p>
                    <p className="text-base font-bold text-blue-700">{formatTWD(exp.amount)}</p>
                    <p className="text-slate-600">
                      日期：{exp.expenseDate} · 類型：{exp.category} · 支付：{exp.paymentMethod}
                    </p>
                    {exp.note && <p className="text-slate-500">備註：{exp.note}</p>}
                  </div>

                  <div className="rounded-xl bg-blue-50/40 p-3.5 space-y-1.5 border border-blue-200/60">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-blue-500">
                      Email 憑證（{DOC_TYPE_LABELS[em.docType]}）
                    </p>
                    <p className="text-sm font-semibold text-slate-900">
                      {em.merchantRaw || em.subject || '(無主旨)'}
                    </p>
                    <p className="text-base font-bold text-emerald-700">
                      {formatTWD(em.amount)}
                      {em.originalAmount && em.originalCurrency && (
                        <span className="ml-2 text-xs font-normal text-slate-500">
                          ({em.originalCurrency} {em.originalAmount})
                        </span>
                      )}
                    </p>
                    <p className="text-slate-600">
                      交易日：{em.txDate || '—'}
                      {em.invoiceNumber && ` · 發票：${em.invoiceNumber}`}
                      {em.bankName && ` · ${em.bankName}`}
                      {em.cardLast4 && ` (末四碼 ${em.cardLast4})`}
                    </p>
                    <p className="text-slate-500 truncate">主旨：{em.subject || '—'}</p>
                  </div>
                </div>
              </div>
            ))
          )}
        </section>
      )}

      {/* Tab 2: Unmatched Expenses */}
      {activeTab === 'unmatched_expenses' && (
        <section className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
          <table className="min-w-full divide-y divide-slate-200 text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3 text-left">日期</th>
                <th className="px-4 py-3 text-left">類型</th>
                <th className="px-4 py-3 text-left">品項</th>
                <th className="px-4 py-3 text-left">金額</th>
                <th className="px-4 py-3 text-left">支付方式</th>
                <th className="px-4 py-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.unmatchedExpenses ?? []).map((exp) => (
                <tr key={exp.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-mono">{exp.expenseDate}</td>
                  <td className="px-4 py-3">{exp.category}</td>
                  <td className="px-4 py-3 font-medium text-slate-900">{exp.item}</td>
                  <td className="px-4 py-3 font-semibold">{formatTWD(exp.amount)}</td>
                  <td className="px-4 py-3">{exp.paymentMethod}</td>
                  <td className="px-4 py-3 text-right space-x-2">
                    <button
                      type="button"
                      onClick={() => setPairTargetExpense(exp)}
                      className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-white hover:bg-blue-700"
                    >
                      <Link2 className="h-3 w-3" />
                      手動配對
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        await api.setExpenseExempt(exp.id, true, '手動標記免核對');
                        onToast('已標記免核對', 'success');
                        loadData();
                      }}
                      className="rounded-lg border border-slate-300 px-2.5 py-1 text-slate-700 hover:bg-slate-100"
                    >
                      免核對
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {/* Tab 3: Unmatched Emails */}
      {activeTab === 'unmatched_emails' && (
        <section className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
          <table className="min-w-full divide-y divide-slate-200 text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3 text-left">交易日</th>
                <th className="px-4 py-3 text-left">類型</th>
                <th className="px-4 py-3 text-left">商家 / 主旨</th>
                <th className="px-4 py-3 text-left">金額</th>
                <th className="px-4 py-3 text-left">發票 / 銀行</th>
                <th className="px-4 py-3 text-right">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.unmatchedEmails ?? []).map((em) => (
                <tr key={em.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-mono">{em.txDate || '—'}</td>
                  <td className="px-4 py-3">{DOC_TYPE_LABELS[em.docType]}</td>
                  <td className="px-4 py-3 font-medium text-slate-900">
                    {em.merchantRaw || em.subject || '(無主旨)'}
                  </td>
                  <td className="px-4 py-3 font-semibold">{formatTWD(em.amount)}</td>
                  <td className="px-4 py-3 text-slate-500">
                    {em.invoiceNumber || (em.bankName ? `${em.bankName} ${em.cardLast4 || ''}` : '—')}
                  </td>
                  <td className="px-4 py-3 text-right space-x-1.5 whitespace-nowrap">
                    <button
                      type="button"
                      onClick={() => openEmailPreview(em.id)}
                      className="rounded-lg border border-slate-200 px-2 py-1 text-slate-700 hover:bg-slate-100"
                    >
                      原文
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditModal(em)}
                      className="rounded-lg border border-slate-200 px-2 py-1 text-slate-700 hover:bg-slate-100"
                    >
                      編輯
                    </button>
                    <button
                      type="button"
                      onClick={() => setPairTargetEmail(em)}
                      className="rounded-lg bg-blue-600 px-2.5 py-1 text-white hover:bg-blue-700"
                    >
                      配對支出
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        await api.patchEmail(em.id, { isIgnored: true });
                        onToast('已忽略此憑證', 'info');
                        loadData();
                      }}
                      className="rounded-lg border border-slate-200 px-2 py-1 text-slate-500 hover:bg-slate-100"
                    >
                      忽略
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        await api.deleteEmail(em.id);
                        onToast('已刪除憑證', 'info');
                        loadData();
                      }}
                      className="rounded-lg border border-rose-200 p-1 text-rose-600 hover:bg-rose-50"
                      title="刪除"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}

      {/* Import Modal (File Upload + Raw Paste) */}
      {showImport && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-xl rounded-2xl bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-slate-900">匯入 Email 收據／電子發票／銀行通知</h3>
              <button type="button" onClick={() => setShowImport(false)} className="text-slate-400 hover:text-slate-700">
                <X className="h-5 w-5" />
              </button>
            </div>

            <div className="flex gap-2 border-b border-slate-200 pb-2 text-xs">
              <button
                type="button"
                onClick={() => setImportMode('file')}
                className={`rounded-lg px-3 py-1.5 font-medium ${importMode === 'file' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
              >
                檔案上傳 (.eml / .mbox / .html / .txt / .json)
              </button>
              <button
                type="button"
                onClick={() => setImportMode('paste')}
                className={`rounded-lg px-3 py-1.5 font-medium ${importMode === 'paste' ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
              >
                直接貼上信件內容
              </button>
            </div>

            {importMode === 'file' ? (
              <div className="space-y-4">
                <label className="flex flex-col items-center justify-center rounded-xl border-2 border-dashed border-slate-300 bg-slate-50 p-8 cursor-pointer hover:border-blue-400">
                  <FileUp className="h-8 w-8 text-blue-500 mb-2" />
                  <span className="text-sm font-medium text-slate-700">點擊選擇檔案或拖曳至此</span>
                  <span className="text-xs text-slate-400 mt-1">支援 .eml, .mbox, .html, .txt, .json（可一次選取多個檔案）</span>
                  <input
                    type="file"
                    multiple
                    accept=".eml,.mbox,.html,.htm,.txt,.json"
                    className="hidden"
                    onChange={(e) => setSelectedFiles(Array.from(e.target.files || []))}
                  />
                </label>
                {selectedFiles.length > 0 && (
                  <ul className="text-xs text-slate-600 space-y-1 max-h-32 overflow-y-auto">
                    {selectedFiles.map((f) => (
                      <li key={f.name}>• {f.name} ({Math.ceil(f.size / 1024)} KB)</li>
                    ))}
                  </ul>
                )}
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setShowImport(false)} className="rounded-lg border px-4 py-2 text-xs">
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={!selectedFiles.length || importing}
                    onClick={handleFileUpload}
                    className="rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white disabled:opacity-40"
                  >
                    {importing ? '匯入中...' : '開始匯入並比對'}
                  </button>
                </div>
              </div>
            ) : (
              <div className="space-y-3 text-xs">
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    placeholder="信件主旨（選填）"
                    value={pasteSubject}
                    onChange={(e) => setPasteSubject(e.target.value)}
                    className="rounded-lg border border-slate-300 px-3 py-2"
                  />
                  <input
                    type="text"
                    placeholder="寄件者（選填）"
                    value={pasteSender}
                    onChange={(e) => setPasteSender(e.target.value)}
                    className="rounded-lg border border-slate-300 px-3 py-2"
                  />
                </div>
                <textarea
                  rows={6}
                  placeholder="請貼上電子發票、收據或銀行刷卡通知的文字或 HTML 內容..."
                  value={pasteContent}
                  onChange={(e) => setPasteContent(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 p-3 font-mono text-xs"
                />
                {pastePreview && (
                  <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-3 space-y-1">
                    <p className="font-semibold text-emerald-800">即時解析預覽</p>
                    <p>
                      類型：{pastePreview.docType ? DOC_TYPE_LABELS[pastePreview.docType] : '—'} · 金額：
                      {formatTWD(pastePreview.amount)} · 日期：{pastePreview.txDate || '—'}
                    </p>
                    <p>
                      商家：{pastePreview.merchantRaw || '—'} · 發票：{pastePreview.invoiceNumber || '—'} · 銀行：
                      {pastePreview.bankName || '—'} {pastePreview.cardLast4 ? `(${pastePreview.cardLast4})` : ''}
                    </p>
                  </div>
                )}
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={handlePastePreview}
                    disabled={!pasteContent.trim()}
                    className="rounded-lg border border-slate-300 px-3 py-2 font-medium text-slate-700 disabled:opacity-40"
                  >
                    解析預覽
                  </button>
                  <button
                    type="button"
                    onClick={handlePasteSave}
                    disabled={!pasteContent.trim() || importing}
                    className="rounded-lg bg-blue-600 px-4 py-2 font-medium text-white disabled:opacity-40"
                  >
                    {importing ? '儲存中...' : '匯入並自動比對'}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Email Raw Content Modal */}
      {previewEmail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-2xl bg-white shadow-2xl overflow-hidden">
            <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
              <div>
                <h3 className="text-sm font-semibold text-slate-900">{previewEmail.email.subject || '(無主旨)'}</h3>
                <p className="text-xs text-slate-500">{previewEmail.email.sender}</p>
              </div>
              <button type="button" onClick={() => setPreviewEmail(null)} className="text-slate-400 hover:text-slate-700">
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="p-5 overflow-y-auto text-xs space-y-4">
              {sanitizedHtml ? (
                <div className="prose prose-sm max-w-none" dangerouslySetInnerHTML={{ __html: sanitizedHtml }} />
              ) : (
                <pre className="whitespace-pre-wrap font-sans text-slate-700">{previewEmail.rawText || '(無內文)'}</pre>
              )}
            </div>
          </div>
        </div>
      )}

      {/* Manual Pair Modal */}
      {(pairTargetExpense || pairTargetEmail) && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-2xl space-y-4">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-slate-900">手動配對</h3>
              <button
                type="button"
                onClick={() => {
                  setPairTargetExpense(null);
                  setPairTargetEmail(null);
                }}
              >
                <X className="h-5 w-5 text-slate-400" />
              </button>
            </div>
            {pairTargetExpense ? (
              <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
                <p className="text-slate-600">
                  為支出「<strong>{pairTargetExpense.item}</strong> ({formatTWD(pairTargetExpense.amount)})」選擇憑證：
                </p>
                {(data?.unmatchedEmails ?? []).map((em) => (
                  <button
                    key={em.id}
                    type="button"
                    onClick={() => handleManualPairSubmit(pairTargetExpense.id, em.id)}
                    className="w-full flex justify-between items-center rounded-xl border border-slate-200 p-3 hover:border-blue-400 hover:bg-blue-50/40 text-left"
                  >
                    <div>
                      <p className="font-semibold text-slate-900">{em.merchantRaw || em.subject}</p>
                      <p className="text-slate-500">{em.txDate || '—'} · {DOC_TYPE_LABELS[em.docType]}</p>
                    </div>
                    <span className="font-bold text-emerald-700">{formatTWD(em.amount)}</span>
                  </button>
                ))}
              </div>
            ) : (
              pairTargetEmail && (
                <div className="space-y-2 max-h-80 overflow-y-auto text-xs">
                  <p className="text-slate-600">
                    為憑證「<strong>{pairTargetEmail.merchantRaw || pairTargetEmail.subject}</strong> ({formatTWD(pairTargetEmail.amount)})」選擇支出：
                  </p>
                  {(data?.unmatchedExpenses ?? []).map((exp) => (
                    <button
                      key={exp.id}
                      type="button"
                      onClick={() => handleManualPairSubmit(exp.id, pairTargetEmail.id)}
                      className="w-full flex justify-between items-center rounded-xl border border-slate-200 p-3 hover:border-blue-400 hover:bg-blue-50/40 text-left"
                    >
                      <div>
                        <p className="font-semibold text-slate-900">{exp.item}</p>
                        <p className="text-slate-500">{exp.expenseDate} · {exp.category} · {exp.paymentMethod}</p>
                      </div>
                      <span className="font-bold text-blue-700">{formatTWD(exp.amount)}</span>
                    </button>
                  ))}
                </div>
              )
            )}
          </div>
        </div>
      )}

      {/* Edit Email Modal */}
      {editEmail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <div className="w-full max-w-md rounded-2xl bg-white p-6 shadow-2xl space-y-4 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-semibold text-slate-900">編輯解析憑證欄位</h3>
              <button type="button" onClick={() => setEditEmail(null)}>
                <X className="h-5 w-5 text-slate-400" />
              </button>
            </div>
            <div className="space-y-3">
              <div>
                <label className="block text-slate-600 mb-1">交易日期 (YYYY-MM-DD)</label>
                <input
                  type="date"
                  value={editForm.txDate}
                  onChange={(e) => setEditForm((f) => ({ ...f, txDate: e.target.value }))}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">金額 (TWD)</label>
                <input
                  type="number"
                  value={editForm.amount}
                  onChange={(e) => setEditForm((f) => ({ ...f, amount: e.target.value }))}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">商家名稱</label>
                <input
                  type="text"
                  value={editForm.merchantRaw}
                  onChange={(e) => setEditForm((f) => ({ ...f, merchantRaw: e.target.value }))}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2"
                />
              </div>
              <div className="grid grid-cols-2 gap-2">
                <div>
                  <label className="block text-slate-600 mb-1">發票號碼</label>
                  <input
                    type="text"
                    value={editForm.invoiceNumber}
                    onChange={(e) => setEditForm((f) => ({ ...f, invoiceNumber: e.target.value }))}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">銀行 / 卡號末四碼</label>
                  <input
                    type="text"
                    placeholder="末四碼"
                    value={editForm.cardLast4}
                    onChange={(e) => setEditForm((f) => ({ ...f, cardLast4: e.target.value }))}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2"
                  />
                </div>
              </div>
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditEmail(null)} className="rounded-lg border px-3 py-2">
                取消
              </button>
              <button type="button" onClick={handleSaveEdit} className="rounded-lg bg-blue-600 px-4 py-2 text-white font-medium">
                儲存並重新比對
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
