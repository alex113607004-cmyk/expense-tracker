import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  ArrowUpDown,
  Download,
  Filter,
  RotateCcw,
  Search,
  Sparkles,
  X,
  CheckCircle2,
  AlertTriangle,
  Link2,
  ShieldCheck,
} from 'lucide-react';
import { api, ApiError } from '../api/client';
import type {
  AnalyticsSummaryResponse,
  ExpenseDetailResponse,
  ExpenseDTO,
  ExpenseListResponse,
  ExpenseSortBy,
  FilterState,
  Granularity,
  ReconciliationState,
  SortDir,
} from '../types/api';
import {
  CHART_COLORS,
  DOC_TYPE_LABELS,
  DatePresetKey,
  formatPct,
  formatTWD,
  getDatePresetRange,
  RECON_STATE_META,
} from '../utils/format';

interface DashboardPageProps {
  refreshToken: number;
  newlySyncedIds: Set<number>;
  onToast: (msg: string, tone?: 'info' | 'success' | 'error') => void;
  onJumpToReconcile: () => void;
}

const PRESETS: { key: DatePresetKey; label: string }[] = [
  { key: 'thisMonth', label: '本月' },
  { key: 'lastMonth', label: '上月' },
  { key: 'last30', label: '近30天' },
  { key: 'last90', label: '近90天' },
  { key: 'thisYear', label: '今年' },
  { key: 'all', label: '全部' },
];

const RECON_FILTER_OPTIONS: { key: ReconciliationState; label: string }[] = [
  { key: 'matched', label: '已核對' },
  { key: 'suggested', label: '待確認' },
  { key: 'discrepancy', label: '金額異常' },
  { key: 'unmatched', label: '未核對' },
  { key: 'exempt', label: '免核對' },
];

function readInitialFilters(): FilterState {
  const sp = new URLSearchParams(window.location.search);
  const split = (k: string) =>
    (sp.get(k) || '')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
  const gran = sp.get('granularity');
  return {
    startDate: sp.get('startDate') || '',
    endDate: sp.get('endDate') || '',
    categories: split('categories'),
    paymentMethods: split('paymentMethods'),
    reconciliationStates: split('reconciliationStates'),
    search: sp.get('search') || '',
    granularity: gran === 'week' || gran === 'month' ? gran : 'day',
  };
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  refreshToken,
  newlySyncedIds,
  onToast,
  onJumpToReconcile,
}) => {
  const [filters, setFilters] = useState<FilterState>(readInitialFilters);
  const [searchDraft, setSearchDraft] = useState<string>(filters.search);
  const [activePreset, setActivePreset] = useState<DatePresetKey | null>(
    !filters.startDate && !filters.endDate ? 'all' : null
  );
  const [sortBy, setSortBy] = useState<ExpenseSortBy>('expenseDate');
  const [sortDir, setSortDir] = useState<SortDir>('desc');
  const [page, setPage] = useState<number>(1);

  const [summary, setSummary] = useState<AnalyticsSummaryResponse | null>(null);
  const [expenses, setExpenses] = useState<ExpenseListResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [dateError, setDateError] = useState<string | null>(null);

  const [detailId, setDetailId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ExpenseDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);

  // Debounce search input
  useEffect(() => {
    const t = setTimeout(() => {
      setFilters((prev) => (prev.search === searchDraft ? prev : { ...prev, search: searchDraft }));
      setPage(1);
    }, 250);
    return () => clearTimeout(t);
  }, [searchDraft]);

  // Sync filters to URL
  useEffect(() => {
    const sp = new URLSearchParams();
    if (filters.startDate) sp.set('startDate', filters.startDate);
    if (filters.endDate) sp.set('endDate', filters.endDate);
    if (filters.categories.length) sp.set('categories', filters.categories.join(','));
    if (filters.paymentMethods.length) sp.set('paymentMethods', filters.paymentMethods.join(','));
    if (filters.reconciliationStates.length)
      sp.set('reconciliationStates', filters.reconciliationStates.join(','));
    if (filters.search.trim()) sp.set('search', filters.search.trim());
    if (filters.granularity !== 'day') sp.set('granularity', filters.granularity);
    const qs = sp.toString();
    const newUrl = `${window.location.pathname}${qs ? `?${qs}` : ''}`;
    window.history.replaceState(null, '', newUrl);
  }, [filters]);

  const fetchData = useCallback(async () => {
    if (filters.startDate && filters.endDate && filters.startDate > filters.endDate) {
      setDateError('開始日期不可晚於結束日期');
      return;
    }
    setDateError(null);
    setLoading(true);
    try {
      const [sumRes, expRes] = await Promise.all([
        api.getAnalyticsSummary(filters),
        api.getExpenses(filters, sortBy, sortDir, page, 50),
      ]);
      setSummary(sumRes);
      setExpenses(expRes);
    } catch (err) {
      if (err instanceof ApiError && err.code === 'INVALID_DATE_RANGE') {
        setDateError(err.message);
      } else {
        onToast(err instanceof Error ? err.message : '載入資料失敗', 'error');
      }
    } finally {
      setLoading(false);
    }
  }, [filters, sortBy, sortDir, page, onToast]);

  useEffect(() => {
    fetchData();
  }, [fetchData, refreshToken]);

  const openDetail = async (id: number) => {
    setDetailId(id);
    setDetailLoading(true);
    try {
      const res = await api.getExpenseDetail(id);
      setDetail(res);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '無法讀取支出明細', 'error');
      setDetailId(null);
    } finally {
      setDetailLoading(false);
    }
  };

  const toggleArrayFilter = (key: 'categories' | 'paymentMethods' | 'reconciliationStates', value: string) => {
    setFilters((prev) => {
      const exists = prev[key].includes(value);
      const next = exists ? prev[key].filter((v) => v !== value) : [...prev[key], value];
      return { ...prev, [key]: next };
    });
    setPage(1);
  };

  const applyPreset = (preset: DatePresetKey) => {
    const range = getDatePresetRange(preset);
    setActivePreset(preset);
    setFilters((prev) => ({ ...prev, startDate: range.startDate, endDate: range.endDate }));
    setPage(1);
  };

  const resetFilters = () => {
    setActivePreset('all');
    setSearchDraft('');
    setFilters({
      startDate: '',
      endDate: '',
      categories: [],
      paymentMethods: [],
      reconciliationStates: [],
      search: '',
      granularity: 'day',
    });
    setPage(1);
  };

  const toggleSort = (col: ExpenseSortBy) => {
    if (sortBy === col) {
      setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
    } else {
      setSortBy(col);
      setSortDir('desc');
    }
    setPage(1);
  };

  const handleToggleExempt = async (exp: ExpenseDTO) => {
    try {
      await api.setExpenseExempt(exp.id, !exp.isExempt, !exp.isExempt ? '手動標記免核對' : undefined);
      onToast(!exp.isExempt ? '已標記為免核對' : '已取消免核對', 'success');
      fetchData();
      if (detailId === exp.id) openDetail(exp.id);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '操作失敗', 'error');
    }
  };

  const handleManualPair = async (expenseId: number, emailId: number) => {
    try {
      await api.pairReconciliation(expenseId, emailId);
      onToast('已完成配對核對', 'success');
      fetchData();
      openDetail(expenseId);
    } catch (err) {
      onToast(err instanceof Error ? err.message : '配對失敗', 'error');
    }
  };

  const hasActiveFilters = useMemo(
    () =>
      Boolean(
        filters.startDate ||
          filters.endDate ||
          filters.categories.length ||
          filters.paymentMethods.length ||
          filters.reconciliationStates.length ||
          filters.search.trim()
      ),
    [filters]
  );

  const kpis = summary?.kpis;
  const facets = summary?.facets;

  return (
    <div className="space-y-6">
      {/* Sticky Filter Bar */}
      <section className="sticky top-16 z-20 rounded-2xl border border-slate-200 bg-white/95 p-4 shadow-sm backdrop-blur">
        <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-slate-100">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-700 mr-1">
              <Filter className="h-4 w-4 text-blue-600" />
              日期範圍
            </span>
            {PRESETS.map((p) => (
              <button
                key={p.key}
                type="button"
                onClick={() => applyPreset(p.key)}
                className={`rounded-lg px-2.5 py-1 text-xs font-medium transition ${
                  activePreset === p.key
                    ? 'bg-blue-600 text-white shadow-sm'
                    : 'bg-slate-100 text-slate-700 hover:bg-slate-200'
                }`}
              >
                {p.label}
              </button>
            ))}
            <div className="flex items-center gap-1.5 ml-1">
              <input
                type="date"
                aria-label="開始日期"
                value={filters.startDate}
                onChange={(e) => {
                  setActivePreset(null);
                  setFilters((prev) => ({ ...prev, startDate: e.target.value }));
                  setPage(1);
                }}
                className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
              />
              <span className="text-slate-400 text-xs">至</span>
              <input
                type="date"
                aria-label="結束日期"
                value={filters.endDate}
                onChange={(e) => {
                  setActivePreset(null);
                  setFilters((prev) => ({ ...prev, endDate: e.target.value }));
                  setPage(1);
                }}
                className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs text-slate-800 focus:border-blue-500 focus:outline-none"
              />
            </div>
          </div>

          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-slate-400" />
              <input
                type="text"
                value={searchDraft}
                onChange={(e) => setSearchDraft(e.target.value)}
                placeholder="搜尋品項、備註、商家..."
                className="w-48 sm:w-56 rounded-lg border border-slate-300 pl-8 pr-3 py-1.5 text-xs focus:border-blue-500 focus:outline-none"
              />
            </div>
            {hasActiveFilters && (
              <button
                type="button"
                onClick={resetFilters}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                重設篩選
              </button>
            )}
          </div>
        </div>

        {dateError && (
          <div role="alert" className="mt-2 rounded-lg bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700 border border-rose-200">
            {dateError}
          </div>
        )}

        {/* Dynamic Multi-Select Facets */}
        <div className="mt-3 flex flex-col gap-2.5 text-xs">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="w-16 shrink-0 font-medium text-slate-500">支出類型</span>
            {(facets?.allCategories ?? []).map((cat) => {
              const active = filters.categories.includes(cat);
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => toggleArrayFilter('categories', cat)}
                  className={`rounded-full px-3 py-1 font-medium border transition ${
                    active
                      ? 'bg-blue-50 border-blue-500 text-blue-700'
                      : 'bg-white border-slate-200 text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  {cat}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="w-16 shrink-0 font-medium text-slate-500">支付方式</span>
            {(facets?.allPaymentMethods ?? []).map((pm) => {
              const active = filters.paymentMethods.includes(pm);
              return (
                <button
                  key={pm}
                  type="button"
                  onClick={() => toggleArrayFilter('paymentMethods', pm)}
                  className={`rounded-full px-3 py-1 font-medium border transition ${
                    active
                      ? 'bg-emerald-50 border-emerald-500 text-emerald-700'
                      : 'bg-white border-slate-200 text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  {pm}
                </button>
              );
            })}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            <span className="w-16 shrink-0 font-medium text-slate-500">核對狀態</span>
            {RECON_FILTER_OPTIONS.map((opt) => {
              const active = filters.reconciliationStates.includes(opt.key);
              return (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => toggleArrayFilter('reconciliationStates', opt.key)}
                  className={`rounded-full px-3 py-1 font-medium border transition ${
                    active
                      ? 'bg-slate-900 border-slate-900 text-white'
                      : 'bg-white border-slate-200 text-slate-700 hover:bg-slate-50'
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* KPI Cards */}
      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-medium text-slate-500">篩選總支出</p>
          <p className="mt-2 text-2xl font-bold tracking-tight text-slate-900" data-testid="kpi-filtered-total">
            {formatTWD(kpis?.filteredTotal ?? 0)}
          </p>
          <p className="mt-1.5 text-xs text-slate-500">
            佔全部總額 <span className="font-semibold text-blue-600">{formatPct(kpis?.shareOfAllTimePct ?? 0)}</span>
            {kpis?.periodChangePct !== null && kpis?.periodChangePct !== undefined && (
              <span className={`ml-2 font-medium ${kpis.periodChangePct > 0 ? 'text-rose-600' : 'text-emerald-600'}`}>
                ({kpis.periodChangePct > 0 ? '+' : ''}
                {kpis.periodChangePct.toFixed(1)}% 較前期)
              </span>
            )}
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-medium text-slate-500">筆數與平均單筆</p>
          <p className="mt-2 text-2xl font-bold tracking-tight text-slate-900" data-testid="kpi-count">
            {kpis?.count ?? 0} <span className="text-sm font-normal text-slate-500">筆</span>
          </p>
          <p className="mt-1.5 text-xs text-slate-500">
            平均每筆 <span className="font-semibold text-slate-700">{formatTWD(kpis?.averageAmount ?? 0)}</span>
          </p>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <p className="text-xs font-medium text-slate-500">最高單筆消費</p>
          <p className="mt-2 text-2xl font-bold tracking-tight text-slate-900">
            {kpis?.maxExpense ? formatTWD(kpis.maxExpense.amount) : '—'}
          </p>
          <p className="mt-1.5 truncate text-xs text-slate-500">
            {kpis?.maxExpense ? `${kpis.maxExpense.item} (${kpis.maxExpense.expenseDate})` : '無符合資料'}
          </p>
        </div>

        <div
          onClick={onJumpToReconcile}
          className="cursor-pointer rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition hover:border-blue-300"
        >
          <div className="flex items-center justify-between">
            <p className="text-xs font-medium text-slate-500">憑證核對完成率</p>
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
          </div>
          <p className="mt-2 text-2xl font-bold tracking-tight text-emerald-700">
            {formatPct(kpis?.reconciliationRatePct ?? 0)}
          </p>
          <p className="mt-1.5 text-xs text-slate-500">
            已核對 {kpis?.statusCounts.matched ?? 0} · 待確認 {kpis?.statusCounts.suggested ?? 0} · 異常{' '}
            <span className="text-rose-600 font-medium">{kpis?.statusCounts.discrepancy ?? 0}</span>
          </p>
        </div>
      </section>

      {/* Breakdown Doughnut Charts + Percentage Tables */}
      <section className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* Category Breakdown */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-base font-semibold text-slate-900">支出類型佔比</h2>
            <span className="text-xs text-slate-400">點擊項目可快速篩選</span>
          </div>
          {summary && summary.byCategory.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-center">
              <div className="h-52">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={summary.byCategory}
                      dataKey="amount"
                      nameKey="label"
                      innerRadius={52}
                      outerRadius={82}
                      paddingAngle={2}
                      onClick={(entry) => entry?.label && toggleArrayFilter('categories', entry.label)}
                    >
                      {summary.byCategory.map((item, idx) => (
                        <Cell
                          key={item.label}
                          fill={CHART_COLORS[idx % CHART_COLORS.length]}
                          className="cursor-pointer"
                        />
                      ))}
                    </Pie>
                    <Tooltip formatter={(v: number) => formatTWD(v)} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                {summary.byCategory.map((item, idx) => (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => toggleArrayFilter('categories', item.label)}
                    className="w-full flex items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-slate-50 transition"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="h-2.5 w-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: CHART_COLORS[idx % CHART_COLORS.length] }}
                      />
                      <span className="font-medium text-slate-800 truncate">{item.label}</span>
                      <span className="text-slate-400">({item.count})</span>
                    </div>
                    <div className="text-right shrink-0 ml-2">
                      <span className="font-semibold text-slate-900">{formatTWD(item.amount)}</span>
                      <span className="ml-2 inline-block w-12 text-right font-medium text-blue-600">
                        {formatPct(item.percentage)}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <p className="py-12 text-center text-sm text-slate-400">目前篩選條件下無支出資料</p>
          )}
        </div>

        {/* Payment Method Breakdown */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-base font-semibold text-slate-900">支付方式佔比</h2>
            <span className="text-xs text-slate-400">點擊項目可快速篩選</span>
          </div>
          {summary && summary.byPaymentMethod.length > 0 ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 items-center">
              <div className="h-52">
                <ResponsiveContainer width="100%" height="100%">
                  <PieChart>
                    <Pie
                      data={summary.byPaymentMethod}
                      dataKey="amount"
                      nameKey="label"
                      innerRadius={52}
                      outerRadius={82}
                      paddingAngle={2}
                      onClick={(entry) => entry?.label && toggleArrayFilter('paymentMethods', entry.label)}
                    >
                      {summary.byPaymentMethod.map((item, idx) => (
                        <Cell
                          key={item.label}
                          fill={CHART_COLORS[(idx + 2) % CHART_COLORS.length]}
                          className="cursor-pointer"
                        />
                      ))}
                    </Pie>
                    <Tooltip formatter={(v: number) => formatTWD(v)} />
                  </PieChart>
                </ResponsiveContainer>
              </div>
              <div className="space-y-2 max-h-56 overflow-y-auto pr-1">
                {summary.byPaymentMethod.map((item, idx) => (
                  <button
                    key={item.label}
                    type="button"
                    onClick={() => toggleArrayFilter('paymentMethods', item.label)}
                    className="w-full flex items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-slate-50 transition"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span
                        className="h-2.5 w-2.5 rounded-full shrink-0"
                        style={{ backgroundColor: CHART_COLORS[(idx + 2) % CHART_COLORS.length] }}
                      />
                      <span className="font-medium text-slate-800 truncate">{item.label}</span>
                      <span className="text-slate-400">({item.count})</span>
                    </div>
                    <div className="text-right shrink-0 ml-2">
                      <span className="font-semibold text-slate-900">{formatTWD(item.amount)}</span>
                      <span className="ml-2 inline-block w-12 text-right font-medium text-emerald-600">
                        {formatPct(item.percentage)}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <p className="py-12 text-center text-sm text-slate-400">目前篩選條件下無支出資料</p>
          )}
        </div>
      </section>

      {/* Trend Chart */}
      <section className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
        <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
          <h2 className="text-base font-semibold text-slate-900">支出趨勢</h2>
          <div className="inline-flex rounded-lg border border-slate-200 p-0.5 bg-slate-50 text-xs">
            {(
              [
                ['day', '每日'],
                ['week', '每週'],
                ['month', '每月'],
              ] as [Granularity, string][]
            ).map(([g, label]) => (
              <button
                key={g}
                type="button"
                onClick={() => setFilters((prev) => ({ ...prev, granularity: g }))}
                className={`rounded-md px-3 py-1 font-medium transition ${
                  filters.granularity === g ? 'bg-white text-blue-600 shadow-sm' : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        {summary && summary.timeSeries.length > 0 ? (
          <div className="h-64">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={summary.timeSeries} margin={{ top: 8, right: 16, left: 0, bottom: 8 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="bucket" tick={{ fontSize: 11, fill: '#64748b' }} />
                <YAxis tick={{ fontSize: 11, fill: '#64748b' }} tickFormatter={(v) => `$${v}`} />
                <Tooltip
                  formatter={(value: number) => [formatTWD(value), '總支出']}
                  labelFormatter={(label) => `期間：${label}`}
                />
                <Bar dataKey="total" fill="#2563eb" radius={[6, 6, 0, 0]} maxBarSize={42} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <p className="py-12 text-center text-sm text-slate-400">無趨勢資料</p>
        )}
      </section>

      {/* Expense Ledger Table */}
      <section className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4 border-b border-slate-100">
          <div>
            <h2 className="text-base font-semibold text-slate-900">支出明細表</h2>
            <p className="text-xs text-slate-500">
              共 {expenses?.total ?? 0} 筆符合條件的支出紀錄 {loading && '· 更新中...'}
            </p>
          </div>
          <a
            href={api.getExportCsvUrl(filters, sortBy, sortDir)}
            download="expenses.csv"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Download className="h-3.5 w-3.5" />
            匯出 CSV
          </a>
        </div>

        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-xs font-medium text-slate-600">
              <tr>
                {(
                  [
                    ['expenseDate', '支出日期'],
                    ['category', '支出類型'],
                    [null, '品項'],
                    ['amount', '金額(元)'],
                    ['paymentMethod', '支付方式'],
                    [null, '備註說明'],
                    ['reconciliationState', '核對狀態'],
                  ] as [ExpenseSortBy | null, string][]
                ).map(([col, label]) => (
                  <th key={label} className="px-4 py-3 text-left whitespace-nowrap">
                    {col ? (
                      <button
                        type="button"
                        onClick={() => toggleSort(col)}
                        className="inline-flex items-center gap-1 hover:text-slate-900"
                      >
                        {label}
                        <ArrowUpDown className="h-3 w-3 opacity-60" />
                      </button>
                    ) : (
                      label
                    )}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {expenses && expenses.items.length > 0 ? (
                expenses.items.map((row) => {
                  const meta = RECON_STATE_META[row.reconciliationState] ?? RECON_STATE_META.unmatched;
                  const isNew = row.isNewlySynced || newlySyncedIds.has(row.id);
                  return (
                    <tr
                      key={row.id}
                      onClick={() => openDetail(row.id)}
                      className={`cursor-pointer hover:bg-blue-50/50 transition ${isNew ? 'animate-new-row' : ''}`}
                    >
                      <td className="px-4 py-3 whitespace-nowrap font-mono text-xs text-slate-700">
                        {row.expenseDate}
                        {isNew && (
                          <span className="ml-1.5 inline-flex items-center rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-700">
                            <Sparkles className="h-2.5 w-2.5 mr-0.5" />新
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className="inline-block rounded-md bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
                          {row.category}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-medium text-slate-900 max-w-xs truncate">{row.item}</td>
                      <td className="px-4 py-3 whitespace-nowrap font-semibold text-slate-900">
                        {formatTWD(row.amount)}
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap text-xs text-slate-700">{row.paymentMethod}</td>
                      <td className="px-4 py-3 text-xs text-slate-500 max-w-[180px] truncate">{row.note || '—'}</td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}>
                          {meta.label}
                        </span>
                        {row.needsReview && (
                          <span className="ml-1 inline-flex items-center text-amber-600" title="試算表金額或日期曾變更，請覆核">
                            <AlertTriangle className="h-3.5 w-3.5" />
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })
              ) : (
                <tr>
                  <td colSpan={7} className="px-4 py-12 text-center text-sm text-slate-400">
                    找不到符合篩選條件的支出紀錄
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {expenses && expenses.total > expenses.pageSize && (
          <div className="flex items-center justify-between border-t border-slate-100 px-5 py-3 text-xs text-slate-600">
            <span>
              第 {expenses.page} 頁 / 共 {Math.ceil(expenses.total / expenses.pageSize)} 頁
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded-lg border border-slate-300 px-3 py-1 disabled:opacity-40 hover:bg-slate-50"
              >
                上一頁
              </button>
              <button
                type="button"
                disabled={page * expenses.pageSize >= expenses.total}
                onClick={() => setPage((p) => p + 1)}
                className="rounded-lg border border-slate-300 px-3 py-1 disabled:opacity-40 hover:bg-slate-50"
              >
                下一頁
              </button>
            </div>
          </div>
        )}
      </section>

      {/* Expense Detail Drawer */}
      {detailId !== null && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 backdrop-blur-xs">
          <div className="w-full max-w-lg bg-white h-full overflow-y-auto shadow-2xl p-6 flex flex-col gap-5">
            <div className="flex items-center justify-between border-b border-slate-200 pb-3">
              <h3 className="text-lg font-semibold text-slate-900">支出明細與憑證關聯</h3>
              <button
                type="button"
                onClick={() => {
                  setDetailId(null);
                  setDetail(null);
                }}
                className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-100"
              >
                <X className="h-5 w-5" />
              </button>
            </div>

            {detailLoading || !detail ? (
              <p className="py-10 text-center text-sm text-slate-400">載入中...</p>
            ) : (
              <>
                <div className="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-2 text-sm">
                  <div className="flex justify-between">
                    <span className="text-slate-500">品項</span>
                    <span className="font-semibold text-slate-900">{detail.expense.item}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">金額</span>
                    <span className="font-bold text-blue-700">{formatTWD(detail.expense.amount)}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">支出日期</span>
                    <span>{detail.expense.expenseDate}</span>
                  </div>
                  <div className="flex justify-between">
                    <span className="text-slate-500">類型 / 支付方式</span>
                    <span>
                      {detail.expense.category} · {detail.expense.paymentMethod}
                    </span>
                  </div>
                  {detail.expense.note && (
                    <div className="flex justify-between">
                      <span className="text-slate-500">備註</span>
                      <span>{detail.expense.note}</span>
                    </div>
                  )}
                  <div className="pt-2 border-t border-slate-200 flex items-center justify-between">
                    <span className="text-xs text-slate-500">狀態</span>
                    <button
                      type="button"
                      onClick={() => handleToggleExempt(detail.expense)}
                      className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    >
                      {detail.expense.isExempt ? '取消免核對' : '標記為免核對'}
                    </button>
                  </div>
                </div>

                <div>
                  <h4 className="text-sm font-semibold text-slate-800 mb-2">已關聯憑證 ({detail.links.length})</h4>
                  {detail.links.length === 0 ? (
                    <p className="text-xs text-slate-400">尚未關聯任何 Email 憑證</p>
                  ) : (
                    <div className="space-y-2">
                      {detail.links.map(({ reconciliation, email }) => (
                        <div key={reconciliation.id} className="rounded-xl border border-slate-200 p-3 text-xs space-y-1">
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-slate-900">
                              {DOC_TYPE_LABELS[email.docType]} · {email.merchantRaw || email.subject}
                            </span>
                            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-emerald-700 font-medium">
                              {reconciliation.status === 'matched' ? '已核對' : reconciliation.status}
                            </span>
                          </div>
                          <p className="text-slate-500">
                            金額：{formatTWD(email.amount)} · 日期：{email.txDate || '—'} · 分數：{reconciliation.score}
                          </p>
                          {email.invoiceNumber && <p className="text-slate-500">發票號碼：{email.invoiceNumber}</p>}
                          {email.bankName && (
                            <p className="text-slate-500">
                              銀行：{email.bankName} {email.cardLast4 ? `(末四碼 ${email.cardLast4})` : ''}
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {detail.candidates.length > 0 && (
                  <div>
                    <h4 className="text-sm font-semibold text-slate-800 mb-2">可能相符的候選憑證</h4>
                    <div className="space-y-2">
                      {detail.candidates.map((c) => (
                        <div key={c.email.id} className="rounded-xl border border-amber-200 bg-amber-50/50 p-3 text-xs space-y-1.5">
                          <div className="flex items-center justify-between">
                            <span className="font-semibold text-slate-900">{c.email.merchantRaw || c.email.subject}</span>
                            <span className="font-bold text-amber-700">{c.score} 分</span>
                          </div>
                          <p className="text-slate-600">
                            {formatTWD(c.email.amount)} · {c.email.txDate || '—'} · {DOC_TYPE_LABELS[c.email.docType]}
                          </p>
                          <button
                            type="button"
                            onClick={() => handleManualPair(detail.expense.id, c.email.id)}
                            className="inline-flex items-center gap-1 rounded-lg bg-blue-600 px-2.5 py-1 text-white font-medium hover:bg-blue-700"
                          >
                            <Link2 className="h-3 w-3" />
                            手動配對核對
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {detail.links.length > 0 && (
                  <div className="mt-auto pt-2 text-xs text-slate-400 flex items-center gap-1">
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-500" />
                    點選「憑證核對中心」可檢視完整郵件原文與差異處理
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
