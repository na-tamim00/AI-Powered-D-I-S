# API overview

Base URL defaults to `http://127.0.0.1:8000/api/v1`. The Windows walkthrough uses 8001 to avoid a local port conflict. Set `Authorization: Bearer <ADMIN_API_KEY>` for all requests except health. Unauthorized requests return HTTP 401. Configure exact browser origins in `CORS_ORIGINS`. No personal login or secret belongs in frontend public environment variables.

| Method | Path under /api/v1 | Contract |
| --- | --- | --- |
| GET | /health | Public API availability |
| POST | /documents | Multipart repeated `files` fields. Returns batch ID and per-file queued, duplicate, or rejected results with document and job IDs when available |
| GET | /documents | Paginated `items` and `total`. Optional `page`, `page_size`, `status`, `batch_id`, `mime_type` |
| GET | /documents/{id} | Document state, latest job ID, page counts, and safe error code |
| GET | /documents/{id}/file | Authenticated original-file attachment |
| GET | /documents/{id}/pages/{number} | Stored parsed text, confidence, flags and source metadata |
| GET | /documents/{id}/invoices | Stored invoices for the document |
| POST | /documents/{id}/reprocess | Returns active job or queues processing of the original bytes |
| GET | /jobs/{id} | Job status, attempts and last safe error |
| GET | /invoices/{id} | Invoice, nullable fields, evidence, line items, and open findings |
| PATCH | /invoices/{id} | JSON `field`, string or null `value`, and `actor`. Returns the corrected and revalidated invoice |
| POST | /invoices/{id}/review | JSON `action` of `approve` or `request_changes` and `actor` |
| POST | /invoices/{id}/validate | Refresh deterministic validation |
| GET | /invoices/{id}/corrections | Saved correction history |
| GET | /stats | Counts by document, job, and review state |
| GET | /search | Literal keyword `q`, optional documents or invoices scope, keyword or semantic mode, and pagination |
| POST | /reconciliation | JSON `left_invoice_id` and `right_invoice_id` |
| POST | /reconciliation/ledger | JSON `ledger_document_id`, selected `invoice_ids`, optional `sheet_page`, `header_row`, and 1-based `mapping`. Add `?csv=true` for an attachment |

The earlier upload alias `POST /documents/upload`, manual segment extraction and retrieval routes, and original correction endpoint remain available. Workflow errors report stable codes in `detail`. A successful upload may contain rejected files. Poll the real job or document state before reading the invoices. Amounts and quantities are decimal strings in API records. Confidence is an estimate. Read the evidence and open findings before approval.

See [worker and API](worker-api.md), [frontend](frontend.md), and [ledger reconciliation](ledger-reconciliation.md) for runnable examples.
