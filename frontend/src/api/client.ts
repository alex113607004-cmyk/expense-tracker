import type {
  AnalyticsSummaryResponse,
  EmailDetailResponse,
  EmailImportFilesResponse,
  EmailPasteResponse,
  EmailRecordDTO,
  ExpenseDetailResponse,
  ExpenseDTO,
  ExpenseListResponse,
  ExpenseSortBy,
  FilterState,
  ImapAccountDTO,
  MatchingRulesDTO,
  MerchantAliasDTO,
  ReconciliationDTO,
  ReconciliationListResponse,
  SortDir,
  SyncStatusResponse,
} from '../types/api';

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let code = 'HTTP_ERROR';
    let message = `請求失敗 (${res.status})`;
    try {
      const body = await res.json();
      if (body?.error?.message) {
        code = body.error.code || code;
        message = body.error.message;
      }
    } catch {
      // ignore
    }
    throw new ApiError(res.status, code, message);
  }
  return res.json() as Promise<T>;
}

export function buildFilterParams(f: FilterState): URLSearchParams {
  const p = new URLSearchParams();
  if (f.startDate) p.set('startDate', f.startDate);
  if (f.endDate) p.set('endDate', f.endDate);
  if (f.categories.length) p.set('categories', f.categories.join(','));
  if (f.paymentMethods.length) p.set('paymentMethods', f.paymentMethods.join(','));
  if (f.reconciliationStates.length) p.set('reconciliationStates', f.reconciliationStates.join(','));
  if (f.search.trim()) p.set('search', f.search.trim());
  return p;
}

export const api = {
  getAnalyticsSummary(f: FilterState) {
    const p = buildFilterParams(f);
    p.set('granularity', f.granularity);
    return request<AnalyticsSummaryResponse>(`/api/analytics/summary?${p.toString()}`);
  },

  getExpenses(f: FilterState, sortBy: ExpenseSortBy, sortDir: SortDir, page = 1, pageSize = 50) {
    const p = buildFilterParams(f);
    p.set('sortBy', sortBy);
    p.set('sortDir', sortDir);
    p.set('page', String(page));
    p.set('pageSize', String(pageSize));
    return request<ExpenseListResponse>(`/api/expenses?${p.toString()}`);
  },

  getExportCsvUrl(f: FilterState, sortBy: ExpenseSortBy, sortDir: SortDir) {
    const p = buildFilterParams(f);
    p.set('sortBy', sortBy);
    p.set('sortDir', sortDir);
    return `/api/expenses/export.csv?${p.toString()}`;
  },

  getExpenseDetail(id: number) {
    return request<ExpenseDetailResponse>(`/api/expenses/${id}`);
  },

  setExpenseExempt(id: number, isExempt: boolean, reason?: string) {
    return request<{ expense: ExpenseDTO }>(`/api/expenses/${id}/exempt`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ isExempt, reason }),
    });
  },

  batchExempt(expenseIds: number[], reason?: string) {
    return request<{ updatedCount: number }>('/api/expenses/batch-exempt', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expenseIds, reason }),
    });
  },

  getSyncStatus() {
    return request<SyncStatusResponse>('/api/sync/status');
  },

  triggerSync(force = true) {
    return request<{
      run: SyncStatusResponse['recentRuns'][number];
      addedIds: number[];
      updatedIds: number[];
      deletedIds: number[];
    }>('/api/sync/trigger', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ force }),
    });
  },

  updateSyncConfig(payload: {
    autoSyncEnabled?: boolean;
    pollIntervalSec?: number;
    sheetId?: string;
    targetTab?: string;
  }) {
    return request<SyncStatusResponse>('/api/sync/config', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },

  getReconciliations(params?: { status?: string; startDate?: string; endDate?: string; search?: string }) {
    const p = new URLSearchParams();
    if (params?.status && params.status !== 'all') p.set('status', params.status);
    if (params?.startDate) p.set('startDate', params.startDate);
    if (params?.endDate) p.set('endDate', params.endDate);
    if (params?.search) p.set('search', params.search);
    const qs = p.toString();
    return request<ReconciliationListResponse>(`/api/reconciliations${qs ? `?${qs}` : ''}`);
  },

  runReconciliation() {
    return request<{ suggested: number; discrepancies: number; durationMs: number }>('/api/reconciliations/run', {
      method: 'POST',
    });
  },

  pairReconciliation(expenseId: number, emailId: number, userNote?: string) {
    return request<{ reconciliation: ReconciliationDTO }>('/api/reconciliations/pair', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ expenseId, emailId, userNote }),
    });
  },

  confirmReconciliation(id: number, userNote?: string) {
    return request<{ reconciliation: ReconciliationDTO }>(`/api/reconciliations/${id}/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userNote }),
    });
  },

  rejectReconciliation(id: number) {
    return request<{ reconciliation: ReconciliationDTO }>(`/api/reconciliations/${id}/reject`, {
      method: 'POST',
    });
  },

  deleteReconciliation(id: number) {
    return request<{ deleted: boolean }>(`/api/reconciliations/${id}`, { method: 'DELETE' });
  },

  importEmailFiles(files: File[]) {
    const form = new FormData();
    files.forEach((f) => form.append('files', f));
    return request<EmailImportFilesResponse>('/api/emails/import/files', {
      method: 'POST',
      body: form,
    });
  },

  importEmailPaste(payload: {
    subject?: string;
    sender?: string;
    receivedAt?: string;
    content: string;
    dryRun?: boolean;
  }) {
    return request<EmailPasteResponse>('/api/emails/import/paste', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },

  getEmailDetail(id: number) {
    return request<EmailDetailResponse>(`/api/emails/${id}`);
  },

  patchEmail(id: number, payload: Record<string, unknown>) {
    return request<{ email: EmailRecordDTO; recomputedSuggestions: number }>(`/api/emails/${id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },

  deleteEmail(id: number) {
    return request<{ deleted: boolean }>(`/api/emails/${id}`, { method: 'DELETE' });
  },

  getImapAccounts() {
    return request<{ accounts: ImapAccountDTO[] }>('/api/settings/imap');
  },

  createImapAccount(payload: Record<string, unknown>) {
    return request<{ account: ImapAccountDTO }>('/api/settings/imap', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },

  deleteImapAccount(id: number) {
    return request<{ deleted: boolean }>(`/api/settings/imap/${id}`, { method: 'DELETE' });
  },

  testImapAccount(id: number) {
    return request<{ ok: boolean; folders: string[]; messageCount: number; error?: string }>(
      `/api/settings/imap/${id}/test`,
      { method: 'POST' }
    );
  },

  syncImapAccount(id: number) {
    return request<{ fetched: number; imported: number; duplicatesSkipped: number; newSuggestions: number }>(
      `/api/settings/imap/${id}/sync`,
      { method: 'POST' }
    );
  },

  getGmailStatus() {
    return request<{ connected: boolean; message: string }>('/api/settings/gmail/status');
  },

  syncGmail() {
    return request<{ fetched: number; imported: number; duplicatesSkipped: number; newSuggestions: number }>(
      '/api/settings/gmail/sync',
      { method: 'POST' }
    );
  },

  getAliases() {
    return request<{ aliases: MerchantAliasDTO[] }>('/api/settings/aliases');
  },

  createAlias(canonical: string, alias: string) {
    return request<{ alias: MerchantAliasDTO }>('/api/settings/aliases', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ canonical, alias }),
    });
  },

  deleteAlias(id: number) {
    return request<{ deleted: boolean }>(`/api/settings/aliases/${id}`, { method: 'DELETE' });
  },

  getMatchingRules() {
    return request<MatchingRulesDTO>('/api/settings/matching');
  },

  updateMatchingRules(payload: Partial<MatchingRulesDTO>) {
    return request<MatchingRulesDTO>('/api/settings/matching', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  },
};
