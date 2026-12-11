export type DocumentRecord = {
  id: string; job_id?: number | null; filename: string; status: string; mime_type: string; size_bytes: number;
  batch_id: string | null; page_count: number | null; pages_done: number;
  error_code: string | null; error_message: string | null; created_at: string;
};
export type Page<T> = { items: T[]; total: number; page: number; page_size: number };
export type Stats = {
  documents_by_status: Record<string, number>;
  jobs_by_status: Record<string, number>;
  invoices_by_review_status: Record<string, number>;
};
export type UploadEntry = {
  filename: string; status: "queued" | "duplicate" | "rejected";
  document_id: string | null; job_id: number | null;
  error_code: string | null; error_message: string | null;
};
export type Batch = { batch_id: string; files: UploadEntry[] };
export type Evidence = { value: string | null; confidence: number; page_number: number | null; evidence: string | null };
export const fieldLabels = {
  invoice_number: "Invoice number", invoice_date: "Invoice date", supplier_name: "Supplier",
  customer_name: "Customer", subtotal: "Subtotal", tax: "Tax", total: "Total", currency: "Currency",
};
export type HeaderField = keyof typeof fieldLabels;
export const lineLabels = { description: "Description", quantity: "Quantity", unit_price: "Unit price", amount: "Amount" };
export type LineField = keyof typeof lineLabels;
export type LineItem = Record<LineField, Evidence>;
export type Invoice = {
  invoice_id: number; document_id: string; extractor: string; review_status: string;
  manual_fields: string[]; extraction: Record<HeaderField, Evidence> & { line_items: LineItem[] };
  issues: { code: string; field: string; severity: string; expected: string | null; actual: string | null; message: string }[];
};
export type Job = { id: number; status: string; attempts: number; max_attempts: number; last_error: string | null };

export const ledgerFields = {
  invoice_number: "Invoice number", supplier: "Supplier", date: "Date",
  subtotal: "Subtotal", tax: "Tax", total: "Total", currency: "Currency",
};
export type LedgerField = keyof typeof ledgerFields;
export type LedgerRequest = {
  ledger_document_id: string; invoice_ids: number[]; sheet_page: number;
  header_row?: number; mapping: Partial<Record<LedgerField, number>>;
};
export type LedgerStatus = "matched" | "mismatch" | "missing-in-document" | "missing-in-ledger";
export type LedgerReport = {
  sheet_name: string; sheet_page: number; header_row: number;
  mapping: Partial<Record<LedgerField, number>>;
  counts: Record<LedgerStatus, number>;
  records: {
    status: LedgerStatus; invoice_id: number | null; invoice_number: string | null;
    ledger_row: number | null; match_method: string | null; reason: string | null;
    differences: { field: LedgerField; status: string; document_value: string | null;
      ledger_value: string | null; difference: string | null; tolerance: string | null }[];
  }[];
};

const base = (process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");
const errors: Record<string, string> = {
  UNAUTHORIZED: "The admin token was rejected. Sign in with the token configured in the API.",
  UNRESOLVED_ERRORS: "Resolve the open errors before approving this invoice.",
  INVALID_DECIMAL: "Use digits and a decimal point, for example 105.00.",
  INVALID_DATE: "Enter a valid date in YYYY-MM-DD format.",
  INVALID_CURRENCY: "Enter a supported three-letter currency code.",
  FILE_NOT_FOUND: "The stored original file is unavailable.",
  MISSING_LEDGER_COLUMNS: "Map the total, currency, and either invoice number or supplier and date.",
  INVALID_COLUMN_MAPPING: "Use distinct column numbers present in the selected sheet.",
  HEADER_ROW_REQUIRED: "Enter the header row number, or set it to 0 for a sheet without headers.",
  HEADER_ROW_NOT_FOUND: "The specified header row was not found.",
  LEDGER_SHEET_NOT_PARSED: "The selected sheet has no parsed spreadsheet data.",
  SPREADSHEET_REQUIRED: "Select the document ID for a CSV or Excel file.",
  LEDGER_NOT_FOUND: "The ledger document was not found.",
  MISSING_OR_NON_PDF_INVOICE_IDS: "Select invoice IDs from reviewed or extracted PDF records.",
  INVALID_INVOICE_IDS: "Enter distinct invoice IDs.",
  BATCH_TOO_LARGE: "The upload exceeds the server's batch size limit.",
};

export function createApi(token: string) {
  async function request(path: string, init: RequestInit = {}) {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${token}`);
    let response: Response;
    try {
      response = await fetch(base + path, { ...init, headers, cache: "no-store" });
    } catch (error) {
      if (init.signal?.aborted) throw error;
      throw new Error("Could not reach the API. Check that the backend is running and that the frontend API URL and CORS origin are correct.");
    }
    if (!response.ok) {
      const body = await response.json().catch(() => null) as { detail?: unknown } | null;
      const detail = body?.detail;
      if (detail && typeof detail === "object" && "code" in detail) {
        const fieldError = detail as { code: string; fields?: LedgerField[] };
        if (fieldError.code === "AMBIGUOUS_MAPPING") {
          throw new Error("Choose column numbers for: " + (fieldError.fields ?? []).map(field => ledgerFields[field]).join(", ") + ".");
        }
        throw new Error(errors[fieldError.code] ?? "The ledger mapping is invalid.");
      }
      throw new Error(typeof detail === "string" && errors[detail] || `Request failed (HTTP ${response.status}).`);
    }
    return response;
  }
  const json = async <T>(path: string, init?: RequestInit): Promise<T> => (await request(path, init)).json();
  const write = (method: string, body: object): RequestInit => ({
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  return {
    stats: (signal?: AbortSignal) => json<Stats>("/stats", { signal }),
    documents: (page: number, status: string, signal?: AbortSignal) =>
      json<Page<DocumentRecord>>(`/documents?${new URLSearchParams({ page: String(page), page_size: "20", ...(status ? { status } : {}) })}`, { signal }),
    document: (id: string, signal?: AbortSignal) => json<DocumentRecord>(`/documents/${encodeURIComponent(id)}`, { signal }),
    invoices: (id: string, signal?: AbortSignal) => json<Invoice[]>(`/documents/${encodeURIComponent(id)}/invoices`, { signal }),
    file: async (id: string, signal?: AbortSignal) => (await request(`/documents/${encodeURIComponent(id)}/file`, { signal })).blob(),
    job: (id: number, signal?: AbortSignal) => json<Job>(`/jobs/${id}`, { signal }),
    upload: (files: File[]) => {
      const body = new FormData();
      files.forEach(file => body.append("files", file));
      return json<Batch>("/documents", { method: "POST", body });
    },
    correct: (id: number, field: string, value: string | null, actor: string) =>
      json<Invoice>(`/invoices/${id}`, write("PATCH", { field, value, actor })),
    review: (id: number, action: "approve" | "request_changes", actor: string) =>
      json<Invoice>(`/invoices/${id}/review`, write("POST", { action, actor })),
    ledger: (input: LedgerRequest) => json<LedgerReport>("/reconciliation/ledger", write("POST", input)),
    ledgerCsv: async (input: LedgerRequest) => (await request("/reconciliation/ledger?csv=true", write("POST", input))).blob(),
    search: (q: string, page: number, signal?: AbortSignal, mode = "keyword") =>
      json<Page<DocumentRecord>>(`/search?${new URLSearchParams({ q, mode, scope: "documents", page: String(page), page_size: "20" })}`, { signal }),
  };
}
export type Api = ReturnType<typeof createApi>;
export const message = (error: unknown) => error instanceof Error ? error.message : "An unexpected error occurred.";
export const label = (value: string) => value.replace(/[_-]/g, " ").replace(/^./, char => char.toUpperCase());
export const terminal = (status: string) => ["extracted", "partial", "failed"].includes(status);
