# Assessment checklist

| Requirement | Verification |
| --- | --- |
| 1. PDF, image and spreadsheet processing | Upload format checks and worker tests cover digital and scanned PDF, JPEG/PNG/TIFF, XLSX and CSV. Legacy XLS is supported by xlrd. The reference evaluation exercises live Linux OCR. |
| 2. Structured AI extraction | A typed schema, optional Gemini SDK, offline rules, exact field evidence and null handling. The Gemini transport is mocked in the suite. A live Gemini key was not used. |
| 3. Validation | Decimal arithmetic, scoped duplicate checks, missing values, review flags and correction history. |
| 4. Backend API and background processing | Authenticated REST routes, a separate SQLite worker, atomic claims, retry and reprocessing. |
| 5. Storage and search | SQLite and migrations, keyword filtering via FTS5, and offline finance-concept search. Concept search uses an explicit English/Bengali synonym vocabulary and the FTS5 index. It has limited semantic coverage outside that vocabulary. |
| 6. Frontend | Upload, polling, review, correction, search and ledger comparison. The recorded browser walkthrough exercises these flows with synthetic data. |
| 7. Tests and evaluation | 88 backend tests passed with one optional live Gemini test skipped, five frontend tests passed, and the production build succeeded in the Linux verification environment. Evaluation uses separately generated development and held-out labels. |
| Cross-verification | Invoice-to-invoice comparison is available through the API. PDF-to-Excel/CSV reconciliation is available through the API and web interface. |

The recorded walkthrough accompanies the source archive as an MP4. The Git bundle can be cloned into a local repository and pushed to a new remote by its owner. See the README, architecture diagram, database schema, API reference, security review and AI usage disclosure.

## 1,000-page scope

The default PDF page limit is now 1,000 and is configurable through `DOCUMENT_MAX_PAGES`. The worker processes each page separately and extraction still uses a bounded segment. A synthetic text-only PDF with one invoice and 999 simple appendix pages completed all 1,000 page records. [Measured output](evaluation-results/large-pdf.json)

This is a local digital parsing check. It does not measure 1,000 scanned pages, automatic splitting into 1,000 invoices, concurrency at production scale, or performance on Windows. The assessment remains a single-admin localhost application.
