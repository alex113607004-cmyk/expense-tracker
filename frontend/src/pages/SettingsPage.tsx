import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Database,
  Mail,
  Plus,
  RefreshCw,
  Save,
  Sliders,
  Tag,
  Trash2,
  Wifi,
} from 'lucide-react';
import { api } from '../api/client';
import type {
  ImapAccountDTO,
  MatchingRulesDTO,
  MerchantAliasDTO,
  SyncStatusResponse,
} from '../types/api';
import { formatTaipeiDateTime } from '../utils/format';

interface SettingsPageProps {
  syncStatus: SyncStatusResponse | null;
  onSyncUpdated: () => void;
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void;
}

export const SettingsPage: React.FC<SettingsPageProps> = ({
  syncStatus,
  onSyncUpdated,
  onToast,
}) => {
  const [autoSync, setAutoSync] = useState(syncStatus?.autoSyncEnabled ?? true);
  const [pollInterval, setPollInterval] = useState(syncStatus?.pollIntervalSec ?? 30);
  const [sheetId, setSheetId] = useState(syncStatus?.sheetId ?? '');
  const [targetTab, setTargetTab] = useState(syncStatus?.targetTab ?? '表單回覆 1');

  const [imapAccounts, setImapAccounts] = useState<ImapAccountDTO[]>([]);
  const [newImap, setNewImap] = useState({
    label: '',
    host: 'imap.gmail.com',
    port: 993,
    secure: true,
    username: '',
    password: '',
    lookbackDays: 60,
    subjectKeywords: '',
  });

  const [gmailStatus, setGmailStatus] = useState<{ connected: boolean; message: string } | null>(null);
  const [aliases, setAliases] = useState<MerchantAliasDTO[]>([]);
  const [newAlias, setNewAlias] = useState({ canonical: '', alias: '' });
  const [rules, setRules] = useState<MatchingRulesDTO | null>(null);

  useEffect(() => {
    if (syncStatus) {
      setAutoSync(syncStatus.autoSyncEnabled);
      setPollInterval(syncStatus.pollIntervalSec);
      setSheetId(syncStatus.sheetId);
      setTargetTab(syncStatus.targetTab);
    }
  }, [syncStatus]);

  const loadAll = useCallback(async () => {
    try {
      const [imapRes, gmRes, alRes, ruleRes] = await Promise.all([
        api.getImapAccounts(),
        api.getGmailStatus(),
        api.getAliases(),
        api.getMatchingRules(),
      ]);
      setImapAccounts(imapRes.accounts);
      setGmailStatus(gmRes);
      setAliases(alRes.aliases);
      setRules(ruleRes);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '載入設定失敗', 'error');
    }
  }, [onToast]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleSaveSync = async () => {
    try {
      await api.updateSyncConfig({
        autoSyncEnabled: autoSync,
        pollIntervalSec: Number(pollInterval),
        sheetId: sheetId.trim() || undefined,
        targetTab: targetTab.trim() || undefined,
      });
      onToast('已更新 Google 試算表同步設定', 'success');
      onSyncUpdated();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '儲存同步設定失敗', 'error');
    }
  };

  const handleAddImap = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.createImapAccount({
        ...newImap,
        port: Number(newImap.port),
        lookbackDays: Number(newImap.lookbackDays),
      });
      onToast('已新增 IMAP 信箱（密碼已使用 AES-256-GCM 加密儲存）', 'success');
      setNewImap({
        label: '',
        host: 'imap.gmail.com',
        port: 993,
        secure: true,
        username: '',
        password: '',
        lookbackDays: 60,
        subjectKeywords: '',
      });
      loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '新增 IMAP 失敗', 'error');
    }
  };

  const handleTestImap = async (id: number) => {
    try {
      const res = await api.testImapAccount(id);
      if (res.ok) {
        onToast(`IMAP 連線成功！偵測到 ${res.folders.length} 個資料夾、INBOX 共 ${res.messageCount} 封信`, 'success');
      } else {
        onToast(res.error || 'IMAP 連線失敗', 'error');
      }
    } catch (err) {
      onToast(err instanceof Error ? err.message : '測試失敗', 'error');
    }
  };

  const handleSyncImap = async (id: number) => {
    try {
      const res = await api.syncImapAccount(id);
      onToast(`IMAP 同步完成：擷取 ${res.fetched} 封、匯入 ${res.imported} 封、產生 ${res.newSuggestions} 筆建議`, 'success');
      loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : 'IMAP 同步失敗', 'error');
    }
  };

  const handleAddAlias = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newAlias.canonical.trim() || !newAlias.alias.trim()) return;
    try {
      await api.createAlias(newAlias.canonical, newAlias.alias);
      onToast('已新增商家別名', 'success');
      setNewAlias({ canonical: '', alias: '' });
      loadAll();
    } catch (err) {
      onToast(err instanceof Error ? err.message : '新增別名失敗', 'error');
    }
  };

  const handleSaveRules = async () => {
    if (!rules) return;
    try {
      await api.updateMatchingRules(rules);
      onToast('已更新核對比對規則', 'success');
    } catch (err) {
      onToast(err instanceof Error ? err.message : '儲存規則失敗', 'error');
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. Google Sheets Auto-Sync */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
        <div className="flex items-center gap-2">
          <Database className="h-5 w-5 text-blue-600" />
          <h2 className="text-base font-semibold text-slate-900">Google 試算表自動同步設定</h2>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-4 text-xs">
          <div>
            <label className="block font-medium text-slate-600 mb-1">試算表 ID</label>
            <input
              type="text"
              value={sheetId}
              onChange={(e) => setSheetId(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">工作表名稱</label>
            <input
              type="text"
              value={targetTab}
              onChange={(e) => setTargetTab(e.target.value)}
              className="w-full rounded-lg border border-slate-300 px-3 py-2"
            />
          </div>
          <div>
            <label className="block font-medium text-slate-600 mb-1">自動輪詢間隔（秒，5–3600）</label>
            <input
              type="number"
              min={5}
              max={3600}
              value={pollInterval}
              onChange={(e) => setPollInterval(Number(e.target.value))}
              className="w-full rounded-lg border border-slate-300 px-3 py-2"
            />
          </div>
          <div className="flex items-end pb-1.5">
            <label className="inline-flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={autoSync}
                onChange={(e) => setAutoSync(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-blue-600"
              />
              <span className="font-medium text-slate-700">啟用背景自動同步（新增紀錄時即時推播更新）</span>
            </label>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={handleSaveSync}
            className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-medium text-white hover:bg-blue-700"
          >
            <Save className="h-3.5 w-3.5" />
            儲存同步設定
          </button>
        </div>

        {/* Recent Sync Runs */}
        {syncStatus && syncStatus.recentRuns.length > 0 && (
          <div className="pt-3 border-t border-slate-100">
            <h3 className="text-xs font-semibold text-slate-600 mb-2">最近同步紀錄</h3>
            <div className="overflow-x-auto">
              <table className="min-w-full text-xs divide-y divide-slate-100">
                <thead className="bg-slate-50 text-slate-500">
                  <tr>
                    <th className="px-3 py-2 text-left">時間</th>
                    <th className="px-3 py-2 text-left">觸發</th>
                    <th className="px-3 py-2 text-left">狀態</th>
                    <th className="px-3 py-2 text-left">總筆數 / 新增 / 更新</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {syncStatus.recentRuns.slice(0, 8).map((r) => (
                    <tr key={r.id}>
                      <td className="px-3 py-2 font-mono">{formatTaipeiDateTime(r.startedAt)}</td>
                      <td className="px-3 py-2">{r.trigger}</td>
                      <td className="px-3 py-2">
                        <span
                          className={`rounded-full px-2 py-0.5 font-medium ${
                            r.status === 'error'
                              ? 'bg-rose-100 text-rose-700'
                              : r.status === 'success'
                              ? 'bg-emerald-100 text-emerald-700'
                              : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          {r.status}
                        </span>
                      </td>
                      <td className="px-3 py-2">
                        {r.rowsTotal} / +{r.rowsAdded} / ~{r.rowsUpdated}
                        {r.errorMessage && <span className="ml-2 text-rose-600">{r.errorMessage}</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </section>

      {/* 2. Email Sources: Gmail Adapter & IMAP */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-5">
        <div className="flex items-center gap-2">
          <Mail className="h-5 w-5 text-emerald-600" />
          <h2 className="text-base font-semibold text-slate-900">信箱同步來源（Gmail 外掛 / IMAP）</h2>
        </div>

        {/* Gmail Status */}
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div>
            <p className="font-semibold text-slate-900 flex items-center gap-1.5">
              <CheckCircle2 className={`h-4 w-4 ${gmailStatus?.connected ? 'text-emerald-600' : 'text-slate-400'}`} />
              Gmail 外掛狀態：{gmailStatus?.connected ? '已連接' : '未連接'}
            </p>
            <p className="text-slate-500 mt-1">{gmailStatus?.message}</p>
          </div>
          {gmailStatus?.connected && (
            <button
              type="button"
              onClick={async () => {
                try {
                  const res = await api.syncGmail();
                  onToast(`Gmail 同步完成：匯入 ${res.imported} 封憑證`, 'success');
                } catch (err) {
                  onToast(err instanceof Error ? err.message : 'Gmail 同步失敗', 'error');
                }
              }}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-white font-medium hover:bg-emerald-700"
            >
              立即同步 Gmail
            </button>
          )}
        </div>

        {/* Existing IMAP Accounts */}
        {imapAccounts.length > 0 && (
          <div className="space-y-2">
            {imapAccounts.map((acc) => (
              <div
                key={acc.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 p-3 text-xs"
              >
                <div>
                  <p className="font-semibold text-slate-900">
                    {acc.label} ({acc.username})
                  </p>
                  <p className="text-slate-500">
                    {acc.host}:{acc.port} · 上次同步：{formatTaipeiDateTime(acc.lastSyncedAt)}
                  </p>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => handleTestImap(acc.id)}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-300 px-2.5 py-1 hover:bg-slate-50"
                  >
                    <Wifi className="h-3.5 w-3.5" />
                    測試連線
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSyncImap(acc.id)}
                    className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-white hover:bg-blue-700"
                  >
                    <RefreshCw className="h-3.5 w-3.5" />
                    立即同步
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      await api.deleteImapAccount(acc.id);
                      onToast('已刪除 IMAP 帳號', 'info');
                      loadAll();
                    }}
                    className="rounded-lg border border-rose-200 p-1.5 text-rose-600 hover:bg-rose-50"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Add IMAP Form */}
        <form onSubmit={handleAddImap} className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs pt-2 border-t border-slate-100">
          <input
            required
            placeholder="信箱名稱（例：個人 Gmail）"
            value={newImap.label}
            onChange={(e) => setNewImap((s) => ({ ...s, label: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <input
            required
            placeholder="IMAP 主機（例：imap.gmail.com）"
            value={newImap.host}
            onChange={(e) => setNewImap((s) => ({ ...s, host: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <input
            required
            type="number"
            placeholder="連接埠 (993)"
            value={newImap.port}
            onChange={(e) => setNewImap((s) => ({ ...s, port: Number(e.target.value) }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <input
            required
            placeholder="帳號 / Email"
            value={newImap.username}
            onChange={(e) => setNewImap((s) => ({ ...s, username: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <input
            required
            type="password"
            placeholder="應用程式密碼（加密儲存）"
            value={newImap.password}
            onChange={(e) => setNewImap((s) => ({ ...s, password: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <button
            type="submit"
            className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 font-medium text-white hover:bg-slate-800"
          >
            <Plus className="h-3.5 w-3.5" />
            新增 IMAP 信箱
          </button>
        </form>
      </section>

      {/* 3. Matching Rules */}
      {rules && (
        <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
          <div className="flex items-center gap-2">
            <Sliders className="h-5 w-5 text-indigo-600" />
            <h2 className="text-base font-semibold text-slate-900">憑證核對比對規則</h2>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 lg:grid-cols-5 gap-3 text-xs">
            <div>
              <label className="block text-slate-600 mb-1">日期誤差天數 (±天)</label>
              <input
                type="number"
                value={rules.dateWindowDays}
                onChange={(e) => setRules({ ...rules, dateWindowDays: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-1">金額容許固定差 (NT$)</label>
              <input
                type="number"
                value={rules.amountToleranceFixed}
                onChange={(e) => setRules({ ...rules, amountToleranceFixed: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-1">金額容許比例 (%)</label>
              <input
                type="number"
                step="0.5"
                value={rules.amountTolerancePct}
                onChange={(e) => setRules({ ...rules, amountTolerancePct: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-1">建議配對最低分數</label>
              <input
                type="number"
                value={rules.autoSuggestMinScore}
                onChange={(e) => setRules({ ...rules, autoSuggestMinScore: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2"
              />
            </div>
            <div>
              <label className="block text-slate-600 mb-1">異常標記最低分數</label>
              <input
                type="number"
                value={rules.discrepancyMinScore}
                onChange={(e) => setRules({ ...rules, discrepancyMinScore: Number(e.target.value) })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2"
              />
            </div>
          </div>
          <button
            type="button"
            onClick={handleSaveRules}
            className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-700"
          >
            <Save className="h-3.5 w-3.5" />
            儲存比對規則
          </button>
        </section>
      )}

      {/* 4. Merchant Aliases */}
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
        <div className="flex items-center gap-2">
          <Tag className="h-5 w-5 text-amber-600" />
          <h2 className="text-base font-semibold text-slate-900">台灣商家別名字典 ({aliases.length})</h2>
        </div>

        <form onSubmit={handleAddAlias} className="flex flex-wrap gap-2 text-xs">
          <input
            required
            placeholder="標準商家鍵值（例：foodpanda）"
            value={newAlias.canonical}
            onChange={(e) => setNewAlias((a) => ({ ...a, canonical: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <input
            required
            placeholder="別名 / 公司全稱（例：富胖達）"
            value={newAlias.alias}
            onChange={(e) => setNewAlias((a) => ({ ...a, alias: e.target.value }))}
            className="rounded-lg border border-slate-300 px-3 py-2"
          />
          <button
            type="submit"
            className="inline-flex items-center gap-1 rounded-lg bg-slate-900 px-3 py-2 text-white font-medium hover:bg-slate-800"
          >
            <Plus className="h-3.5 w-3.5" />
            新增別名
          </button>
        </form>

        <div className="max-h-60 overflow-y-auto flex flex-wrap gap-2 text-xs pt-2">
          {aliases.map((al) => (
            <span
              key={al.id}
              className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-slate-50 px-3 py-1"
            >
              <span className="font-semibold text-slate-700">{al.canonical}</span>
              <span className="text-slate-400">←</span>
              <span className="text-slate-600">{al.alias}</span>
              {!al.isBuiltin && (
                <button
                  type="button"
                  onClick={async () => {
                    await api.deleteAlias(al.id);
                    onToast('已刪除別名', 'info');
                    loadAll();
                  }}
                  className="text-rose-500 hover:text-rose-700"
                >
                  ×
                </button>
              )}
            </span>
          ))}
        </div>
      </section>
    </div>
  );
};
