import React, { useCallback, useEffect, useState } from 'react';
import {
  BarChart3,
  CheckCircle2,
  FileCheck2,
  RefreshCw,
  Settings,
  Wifi,
  WifiOff,
} from 'lucide-react';
import { api } from './api/client';
import { DashboardPage } from './pages/DashboardPage';
import { ReconciliationPage } from './pages/ReconciliationPage';
import { SettingsPage } from './pages/SettingsPage';
import type { SyncStatusResponse } from './types/api';
import { formatTaipeiDateTime } from './utils/format';

type NavTab = 'dashboard' | 'reconciliation' | 'settings';

interface ToastItem {
  id: number;
  message: string;
  tone: 'info' | 'success' | 'error';
}

export const App: React.FC = () => {
  const [tab, setTab] = useState<NavTab>('dashboard');
  const [syncStatus, setSyncStatus] = useState<SyncStatusResponse | null>(null);
  const [sseConnected, setSseConnected] = useState<boolean>(false);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [refreshToken, setRefreshToken] = useState<number>(0);
  const [newlySyncedIds, setNewlySyncedIds] = useState<Set<number>>(new Set());
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const addToast = useCallback((message: string, tone: 'info' | 'success' | 'error' = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev.slice(-3), { id, message, tone }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const loadSyncStatus = useCallback(async () => {
    try {
      const st = await api.getSyncStatus();
      setSyncStatus(st);
    } catch {
      // ignore transient error
    }
  }, []);

  useEffect(() => {
    loadSyncStatus();
  }, [loadSyncStatus]);

  // Live Server-Sent Events (SSE) subscription for zero-reload updates
  useEffect(() => {
    const es = new EventSource('/api/events');

    es.addEventListener('connected', () => {
      setSseConnected(true);
    });

    es.addEventListener('sync_started', () => {
      setSyncing(true);
    });

    es.addEventListener('sync_completed', (ev: MessageEvent) => {
      setSyncing(false);
      loadSyncStatus();
      try {
        const data = JSON.parse(ev.data);
        const added: number[] = Array.isArray(data.addedIds) ? data.addedIds : [];
        const updated: number[] = Array.isArray(data.updatedIds) ? data.updatedIds : [];
        if (added.length > 0 || updated.length > 0 || (data.rowsDeleted ?? 0) > 0) {
          if (added.length > 0) {
            setNewlySyncedIds(new Set(added));
          }
          setRefreshToken((n) => n + 1);
          addToast(
            `已自動同步試算表：新增 ${data.rowsAdded ?? added.length} 筆、更新 ${data.rowsUpdated ?? updated.length} 筆`,
            'success'
          );
        }
      } catch {
        setRefreshToken((n) => n + 1);
      }
    });

    es.addEventListener('sync_error', (ev: MessageEvent) => {
      setSyncing(false);
      loadSyncStatus();
      try {
        const data = JSON.parse(ev.data);
        addToast(`同步失敗：${data.message || '請稍後再試'}`, 'error');
      } catch {
        addToast('試算表同步發生錯誤', 'error');
      }
    });

    es.addEventListener('reconciliation_updated', () => {
      setRefreshToken((n) => n + 1);
    });

    es.onerror = () => {
      setSseConnected(false);
    };

    return () => {
      es.close();
    };
  }, [loadSyncStatus, addToast]);

  const handleManualSync = async () => {
    setSyncing(true);
    try {
      const res = await api.triggerSync(true);
      await loadSyncStatus();
      if (res.addedIds.length > 0) {
        setNewlySyncedIds(new Set(res.addedIds));
      }
      setRefreshToken((n) => n + 1);
      addToast(
        `同步完成：共 ${res.run.rowsTotal} 筆（新增 ${res.run.rowsAdded}、更新 ${res.run.rowsUpdated}）`,
        'success'
      );
    } catch (err) {
      addToast(err instanceof Error ? err.message : '手動同步失敗', 'error');
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-slate-50">
      {/* Header */}
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
        <div className="mx-auto flex h-16 max-w-7xl items-center justify-between px-4 sm:px-6 lg:px-8 gap-4">
          <div className="flex items-center gap-6">
            <div className="flex items-center gap-2">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white font-bold shadow-sm">
                NT
              </div>
              <div>
                <h1 className="text-sm sm:text-base font-bold text-slate-900 leading-tight">
                  記帳分析與憑證核對系統
                </h1>
                <p className="text-[11px] text-slate-500 hidden sm:block">
                  {syncStatus?.sheetName || '記帳表單 (回覆)'} · {syncStatus?.totalExpenses ?? 0} 筆紀錄
                </p>
              </div>
            </div>

            <nav className="flex items-center gap-1" aria-label="主導覽">
              {(
                [
                  ['dashboard', '支出儀表板', BarChart3],
                  ['reconciliation', '憑證核對中心', FileCheck2],
                  ['settings', '系統設定', Settings],
                ] as [NavTab, string, React.ElementType][]
              ).map(([key, label, Icon]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setTab(key)}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-2 text-xs sm:text-sm font-medium transition ${
                    tab === key
                      ? 'bg-blue-50 text-blue-700'
                      : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  <span>{label}</span>
                </button>
              ))}
            </nav>
          </div>

          {/* Live Sync Widget */}
          <div className="flex items-center gap-2.5 text-xs">
            <div className="hidden md:flex items-center gap-1.5 text-slate-500" title="即時更新連線狀態">
              {sseConnected ? (
                <Wifi className="h-3.5 w-3.5 text-emerald-500" />
              ) : (
                <WifiOff className="h-3.5 w-3.5 text-slate-400" />
              )}
              <span>上次同步：{formatTaipeiDateTime(syncStatus?.lastSyncAt)}</span>
            </div>
            <button
              type="button"
              onClick={handleManualSync}
              disabled={syncing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${syncing ? 'animate-spin text-blue-600' : ''}`} />
              <span>{syncing ? '同步中...' : '立即同步'}</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-7xl flex-1 px-4 sm:px-6 lg:px-8 py-6">
        {tab === 'dashboard' && (
          <DashboardPage
            refreshToken={refreshToken}
            newlySyncedIds={newlySyncedIds}
            onToast={addToast}
            onJumpToReconcile={() => setTab('reconciliation')}
          />
        )}
        {tab === 'reconciliation' && (
          <ReconciliationPage refreshToken={refreshToken} onToast={addToast} />
        )}
        {tab === 'settings' && (
          <SettingsPage
            syncStatus={syncStatus}
            onSyncUpdated={() => {
              loadSyncStatus();
              setRefreshToken((n) => n + 1);
            }}
            onToast={addToast}
          />
        )}
      </main>

      {/* Global Toast Notifications */}
      <div className="fixed bottom-4 right-4 z-50 flex flex-col gap-2 max-w-sm">
        {toasts.map((t) => (
          <div
            key={t.id}
            role="status"
            className={`flex items-center gap-2 rounded-xl px-4 py-3 text-xs font-medium shadow-lg border ${
              t.tone === 'success'
                ? 'bg-emerald-50 border-emerald-200 text-emerald-900'
                : t.tone === 'error'
                ? 'bg-rose-50 border-rose-200 text-rose-900'
                : 'bg-slate-900 border-slate-800 text-white'
            }`}
          >
            {t.tone === 'success' && <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />}
            <span>{t.message}</span>
          </div>
        ))}
      </div>
    </div>
  );
};

export default App;
