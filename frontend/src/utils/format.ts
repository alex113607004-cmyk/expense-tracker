import type { EmailDocType, ReconciliationState } from '../types/api';

export function formatTWD(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return '—';
  return `NT$ ${Math.round(amount).toLocaleString('zh-TW')}`;
}

export function formatPct(pct: number | null | undefined): string {
  if (pct === null || pct === undefined || Number.isNaN(pct)) return '—';
  return `${pct.toFixed(1)}%`;
}

export function formatTaipeiDateTime(iso: string | null | undefined): string {
  if (!iso) return '尚未同步';
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return new Intl.DateTimeFormat('zh-TW', {
      timeZone: 'Asia/Taipei',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(d);
  } catch {
    return iso;
  }
}

export function getTaipeiToday(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Taipei',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(new Date());
  const y = parts.find((p) => p.type === 'year')?.value ?? '2026';
  const m = parts.find((p) => p.type === 'month')?.value ?? '01';
  const d = parts.find((p) => p.type === 'day')?.value ?? '01';
  return `${y}-${m}-${d}`;
}

function addDays(isoDate: string, delta: number): string {
  const [y, m, d] = isoDate.split('-').map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + delta));
  return dt.toISOString().slice(0, 10);
}

export type DatePresetKey = 'thisMonth' | 'lastMonth' | 'last30' | 'last90' | 'thisYear' | 'all';

export function getDatePresetRange(preset: DatePresetKey): { startDate: string; endDate: string } {
  const today = getTaipeiToday();
  const [y, m] = today.split('-').map(Number);

  switch (preset) {
    case 'thisMonth': {
      const start = `${y}-${String(m).padStart(2, '0')}-01`;
      return { startDate: start, endDate: today };
    }
    case 'lastMonth': {
      const prevYear = m === 1 ? y - 1 : y;
      const prevMonth = m === 1 ? 12 : m - 1;
      const lastDay = new Date(Date.UTC(prevYear, prevMonth, 0)).getUTCDate();
      return {
        startDate: `${prevYear}-${String(prevMonth).padStart(2, '0')}-01`,
        endDate: `${prevYear}-${String(prevMonth).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`,
      };
    }
    case 'last30':
      return { startDate: addDays(today, -29), endDate: today };
    case 'last90':
      return { startDate: addDays(today, -89), endDate: today };
    case 'thisYear':
      return { startDate: `${y}-01-01`, endDate: today };
    case 'all':
      return { startDate: '', endDate: '' };
  }
}

export const RECON_STATE_META: Record<
  ReconciliationState,
  { label: string; badgeClass: string }
> = {
  matched: { label: '已核對', badgeClass: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  suggested: { label: '待確認', badgeClass: 'bg-amber-100 text-amber-800 border-amber-200' },
  discrepancy: { label: '金額異常', badgeClass: 'bg-rose-100 text-rose-800 border-rose-200' },
  unmatched: { label: '未核對', badgeClass: 'bg-slate-100 text-slate-700 border-slate-200' },
  exempt: { label: '免核對', badgeClass: 'bg-indigo-50 text-indigo-700 border-indigo-200' },
};

export const DOC_TYPE_LABELS: Record<EmailDocType, string> = {
  e_invoice: '電子發票',
  receipt: '數位收據',
  bank_notification: '銀行通知',
  unknown: '其他憑證',
};

export const CHART_COLORS = [
  '#2563eb',
  '#10b981',
  '#f59e0b',
  '#8b5cf6',
  '#ec4899',
  '#06b6d4',
  '#f97316',
  '#64748b',
];
