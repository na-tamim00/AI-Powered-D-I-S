# AI Document Intelligence and Financial Reconciliation

A localhost assessment app for uploading business documents, reviewing evidence-backed invoice data, validating amounts, correcting fields, searching saved records, and reconciling PDF invoices with spreadsheet ledgers.

## Windows PowerShell setup

Use Python 3.12, Node.js 24 LTS, Git, and PowerShell. Extract the delivery archive or clone your repository, then open PowerShell at the project root.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
npm.cmd --prefix frontend ci
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
```

Generate a private token with `.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"`. Open the project-root `.env` in Notepad and replace the blank `ADMIN_API_KEY=` value with that token. Keep `EXTRACTION_PROVIDER=rules` for a fully local demo. Save the settings and restart any running API. Each reviewer generates their own token. If you previously set `ADMIN_API_KEY` as a PowerShell environment variable in the API terminal, clear it with `Remove-Item Env:ADMIN_API_KEY -ErrorAction SilentlyContinue` before starting the API so the `.env` value is used.

For image or scan OCR, install Tesseract and English language data. Point `TESSERACT_CMD` at the executable and, when needed, `TESSERACT_DATA_DIR` at its language directory. The [ingestion guide](docs/ingestion.md) includes Windows and Bengali pack instructions. Text PDFs and spreadsheets work without OCR.

Run these commands from the project root in three separate terminals.

**Terminal 1 — API**

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8001 --no-access-log
```

**Terminal 2 — worker**

```powershell
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker
```

**Terminal 3 — frontend**

```powershell
$env:NEXT_PUBLIC_API_BASE_URL = 'http://127.0.0.1:8001/api/v1'
npm.cmd --prefix frontend run dev
```

Open [http://localhost:3000](http://localhost:3000) and paste the exact value after `ADMIN_API_KEY=` into **Admin token**, then select **Sign in**. For API calls, send the same value in the `Authorization: Bearer <token>` header. If sign-in returns `401 Unauthorized`, check that the API has been restarted and that the token matches the value loaded by the API. The worker stays open while waiting for jobs. From a fourth terminal you can also run `Invoke-RestMethod http://127.0.0.1:8001/api/v1/health` or execute the automated smoke check below. It stores synthetic PDF and ledger records in the configured database and applies a synthetic correction. Use a development database.

```powershell
.\.venv\Scripts\python.exe scripts\smoke_delivery.py
```

## Configuration

| Setting | Purpose |
| --- | --- |
| `ADMIN_API_KEY` | Private bearer token for all non-health API routes |
| `CORS_ORIGINS` | JSON array of exact frontend origins. The default includes localhost:3000 |
| `DATABASE_URL`, `UPLOAD_DIR` | Override SQLite and upload locations. Defaults are under `data/` |
| `EXTRACTION_PROVIDER` | `rules` for local extraction, `auto` for Gemini when configured with a local fallback, or `gemini` to require it |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Optional live credentials and user-selected structured-output model |
| `TESSERACT_CMD`, `TESSERACT_DATA_DIR`, `TESSERACT_LANGUAGES`, `TESSERACT_PSM` | Local OCR executable, packs, and layout mode |
| `UPLOAD_*`, `DOCUMENT_MAX_PAGES`, `IMAGE_MAX_PIXELS`, `SPREADSHEET_*` | Upload and parsing bounds |
| `WORKER_*`, `VALIDATION_*` | Queue retry/recovery and validation thresholds |
| `NEXT_PUBLIC_API_BASE_URL` | Public frontend API address. Set before starting or building the frontend when using port 8001 |

See `.env.example` for exact names and defaults. Process environment variables override `.env`. Secrets belong in the backend configuration and must stay out of Git.

## Tests and evaluation

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini current
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe scripts\evaluate.py --split dev --output .evaluation-runs\dev-local
.\.venv\Scripts\python.exe scripts\evaluate.py --split test --output .evaluation-runs\test-local
```

Expect migration `0003 (head)`. The ordinary suite skips the opt-in live Gemini test. See the [evaluation report](docs/evaluation_report.md) for metric definitions, reference output, and reproducibility instructions.

On Linux/macOS use `python3.12 -m venv .venv`, `.venv/bin/python`, forward slashes, and `npm`. Prefix the worker command with `PYTHONPATH=backend` and the frontend command with `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8001/api/v1`.

## Architecture and review

FastAPI stores jobs, pages, extracts, and audit history in SQLite. The sequential worker uses PyMuPDF, local Tesseract, and spreadsheet parsers. Extraction is grounded against source-page evidence before deterministic validation. The Next.js frontend polls stored job status and exposes corrections and reconciliation.

- [Architecture](docs/architecture.md), [database schema and local reset](docs/database_schema.md), and [API routes](docs/api.md)
- [Worker and auth](docs/worker-api.md), [frontend](docs/frontend.md), and [ledger reconciliation](docs/ledger-reconciliation.md)
- [Security review](docs/security_review.md), [AI usage](AI_USAGE.md), and [seven-minute demo](docs/walkthrough_script.md)

The app is a single-admin localhost assessment. The bearer token grants full access. Rule extraction handles a limited range of labels and layouts, and OCR accuracy depends on the source and language packs. One reconciliation run compares a selected ledger sheet with selected PDF invoices. Synthetic runs measure the supplied cases. Production load, deployment hardening, and live Gemini performance are outside the verified scope.

See [submission review](docs/submission_review.md) for the clean source handoff, targeted fixes, and worker startup checks.

## Assessment submission

See the [assessment checklist](docs/assessment_checklist.md) for the PDF requirement mapping and the 1,000-page digital parsing result. In the document search, choose **Finance concepts** to expand curated finance synonyms locally. The separate MP4 is a captioned recording of actual browser screens. The separate Git bundle can be cloned with `git clone Care_Guide_BD_Assessment.bundle Care_Guide_BD_Assessment`.
