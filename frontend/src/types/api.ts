export type ReconciliationState = 'unmatched' | 'suggested' | 'matched' | 'discrepancy' | 'exempt';
export type ReconciliationLinkStatus = 'suggested' | 'matched' | 'discrepancy' | 'rejected';
export type EmailDocType = 'e_invoice' | 'receipt' | 'bank_notification' | 'unknown';
export type EmailReconciliationStatus = 'matched' | 'suggested' | 'discrepancy' | 'unmatched' | 'ignored';
export type Granularity = 'day' | 'week' | 'month';
export type ExpenseSortBy = 'expenseDate' | 'amount' | 'category' | 'paymentMethod' | 'reconciliationState';
export type SortDir = 'asc' | 'desc';

export interface ScoreBreakdown {
  amountScore: number;
  dateScore: number;
  merchantScore: number;
  paymentScore: number;
  notes: string[];
}

export interface LinkedEmailSummary {
  reconciliationId: number;
  emailId: number;
  status: ReconciliationLinkStatus;
  matchSource: 'auto' | 'manual';
  score: number;
  docType: EmailDocType;
  merchantRaw: string;
  merchantNorm: string;
  amount: number | null;
  txDate: string | null;
  invoiceNumber: string | null;
  bankName: string | null;
  cardLast4: string | null;
  discrepancyReason: string | null;
}

export interface ExpenseDTO {
  id: number;
  sourceKey: string;
  sheetRowNumber: number | null;
  submittedAt: string | null;
  expenseDate: string;
  category: string;
  item: string;
  amount: number;
  currency: string;
  paymentMethod: string;
  note: string;
  isExempt: boolean;
  exemptReason: string | null;
  needsReview: boolean;
  reconciliationState: ReconciliationState;
  linkedEmails: LinkedEmailSummary[];
  isNewlySynced: boolean;
  firstSyncedAt: string | null;
  lastSyncedAt: string | null;
}

export interface EmailRecordDTO {
  id: number;
  ingestSource: string;
  sourceFilename: string | null;
  messageId: string | null;
  sender: string;
  subject: string;
  receivedAt: string | null;
  docType: EmailDocType;
  txDate: string | null;
  amount: number | null;
  currency: string;
  originalAmount: number | null;
  originalCurrency: string | null;
  merchantRaw: string;
  merchantNorm: string;
  invoiceNumber: string | null;
  sellerTaxId: string | null;
  bankName: string | null;
  cardLast4: string | null;
  paymentHint: string | null;
  orderId: string | null;
  parseConfidence: number;
  isIgnored: boolean;
  manuallyEdited: boolean;
  reconciliationStatus: EmailReconciliationStatus;
  createdAt: string | null;
  updatedAt: string | null;
}

export interface ReconciliationDTO {
  id: number;
  expenseId: number;
  emailId: number;
  status: ReconciliationLinkStatus;
  matchSource: 'auto' | 'manual';
  score: number;
  scoreBreakdown: ScoreBreakdown;
  amountDelta: number | null;
  dateDeltaDays: number | null;
  discrepancyReason: string | null;
  userNote: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface ExpenseListResponse {
  items: ExpenseDTO[];
  total: number;
  page: number;
  pageSize: number;
}

export interface ExpenseDetailResponse {
  expense: ExpenseDTO;
  links: { reconciliation: ReconciliationDTO; email: EmailRecordDTO }[];
  candidates: {
    email: EmailRecordDTO;
    score: number;
    scoreBreakdown: ScoreBreakdown;
    amountDelta: number | null;
    dateDeltaDays: number | null;
    discrepancyReason: string | null;
  }[];
}

export interface AnalyticsSummaryResponse {
  kpis: {
    filteredTotal: number;
    allTimeTotal: number;
    shareOfAllTimePct: number;
    count: number;
    averageAmount: number;
    maxExpense: { id: number; item: string; amount: number; expenseDate: string } | null;
    previousPeriodTotal: number | null;
    periodChangePct: number | null;
    reconciliationRatePct: number;
    statusCounts: {
      matched: number;
      suggested: number;
      unmatched: number;
      discrepancy: number;
      exempt: number;
      unmatchedEmails: number;
    };
  };
  byCategory: { label: string; amount: number; percentage: number; count: number }[];
  byPaymentMethod: { label: string; amount: number; percentage: number; count: number }[];
  timeSeries: {
    bucket: string;
    total: number;
    count: number;
    byCategory: Record<string, number>;
    byPaymentMethod: Record<string, number>;
  }[];
  facets: {
    allCategories: string[];
    allPaymentMethods: string[];
    minDate: string | null;
    maxDate: string | null;
  };
}

export interface SyncRunDTO {
  id: number;
  sourceType: string;
  trigger: string;
  status: 'running' | 'success' | 'no_change' | 'error';
  remoteModifiedTime: string | null;
  rowsTotal: number;
  rowsAdded: number;
  rowsUpdated: number;
  rowsDeleted: number;
  errorMessage: string | null;
  startedAt: string;
  finishedAt: string | null;
}

export interface SyncStatusResponse {
  sheetId: string;
  sheetName: string;
  targetTab: string;
  autoSyncEnabled: boolean;
  pollIntervalSec: number;
  state: 'idle' | 'syncing' | 'error';
  lastSyncAt: string | null;
  lastModifiedTime: string | null;
  totalExpenses: number;
  lastError: string | null;
  recentRuns: SyncRunDTO[];
}

export interface ReconciliationPairDTO {
  reconciliation: ReconciliationDTO;
  expense: ExpenseDTO;
  email: EmailRecordDTO;
}

export interface ReconciliationListResponse {
  summary: {
    matched: number;
    suggested: number;
    discrepancy: number;
    unmatchedExpenses: number;
    unmatchedEmails: number;
    exempt: number;
    ignoredEmails: number;
    reconciliationRatePct: number;
  };
  pairs: ReconciliationPairDTO[];
  unmatchedExpenses: ExpenseDTO[];
  unmatchedEmails: EmailRecordDTO[];
}

export interface EmailDetailResponse {
  email: EmailRecordDTO;
  rawText: string;
  rawHtml: string;
  links: { reconciliation: ReconciliationDTO; expense: ExpenseDTO }[];
}

export interface EmailImportFilesResponse {
  imported: number;
  duplicatesSkipped: number;
  failed: number;
  failedFiles: { filename: string; error: string }[];
  emails: EmailRecordDTO[];
  newSuggestionsCount: number;
}

export interface EmailPasteResponse {
  parsed: Partial<EmailRecordDTO>;
  savedEmail: EmailRecordDTO | null;
  duplicate: boolean;
  newSuggestionsCount: number;
}

export interface ImapAccountDTO {
  id: number;
  label: string;
  host: string;
  port: number;
  secure: boolean;
  username: string;
  hasPassword: boolean;
  folders: string[];
  lookbackDays: number;
  subjectKeywords: string;
  lastUid: number;
  lastSyncedAt: string | null;
  enabled: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface MerchantAliasDTO {
  id: number;
  canonical: string;
  alias: string;
  isBuiltin: boolean;
}

export interface MatchingRulesDTO {
  dateWindowDays: number;
  amountToleranceFixed: number;
  amountTolerancePct: number;
  autoSuggestMinScore: number;
  discrepancyMinScore: number;
}

export interface FilterState {
  startDate: string;
  endDate: string;
  categories: string[];
  paymentMethods: string[];
  reconciliationStates: string[];
  search: string;
  granularity: Granularity;
}
