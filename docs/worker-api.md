# Worker and authenticated API

## Windows setup

From the project root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
```

Expect 79 passing tests and one skipped optional live Gemini test. Alembic revision `0002` normalizes historical job statuses.

Generate a private token with the following command, then add it as `ADMIN_API_KEY=<your generated value>` in the project-root `.env`. Keep the key private and keep `.env` out of Git. Existing projects can keep their other settings. Set `EXTRACTION_PROVIDER=rules` for a keyless, local extraction workflow.

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
notepad .env
```

**Terminal 1 — API**

```powershell
Set-Location E:\Care_Guide_BD_Phase_0
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

**Terminal 2 — worker**

```powershell
Set-Location E:\Care_Guide_BD_Phase_0
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker
```

The worker polls until stopped. Press Ctrl+C to stop accepting jobs and finish the current job before exiting. Add `--once` to drain immediately eligible work and exit. Run one worker process for the local demo.

On Linux/macOS use `.venv/bin/python`, the same Uvicorn options, and `PYTHONPATH=backend .venv/bin/python -m app.ingestion.worker`.

## API smoke check

In a third terminal, enter your admin token privately and use a synthetic CSV. Curl reads the authorization header from stdin so the bearer token stays out of its command arguments.

```powershell
$base = 'http://127.0.0.1:8000/api/v1'
Invoke-RestMethod "$base/health"
$secure = Read-Host 'Admin API key' -AsSecureString
$headers = @{ Authorization = 'Bearer ' + ([System.Net.NetworkCredential]::new('', $secure)).Password }

$reference = 'JOB-' + [guid]::NewGuid().ToString('N')
$sample = Join-Path $env:TEMP ($reference + '.csv')
@("Invoice No,$reference", 'Invoice Date,2026-05-13', 'Supplier,Example Supplies', 'Subtotal,BDT 100.00', 'Tax,BDT 5.00', 'Total,BDT 113.00') |
    Set-Content -Encoding utf8 -LiteralPath $sample
$curlAuth = 'header = "Authorization: ' + $headers.Authorization + '"'
$batch = $curlAuth | curl.exe --config - --fail-with-body -sS -F "files=@$sample" "$base/documents" | ConvertFrom-Json
$doc = $batch.files[0].document_id
$job = $batch.files[0].job_id
$batch.files | Format-Table
Invoke-RestMethod "$base/documents/$doc" -Headers $headers
Invoke-RestMethod "$base/jobs/$job" -Headers $headers
```

Poll the job endpoint until it reports `succeeded`. Then use the following commands:

```powershell
$invoices = Invoke-RestMethod "$base/documents/$doc/invoices" -Headers $headers
$invoice = $invoices[0]
$invoice.issues | Format-Table
$invoiceUrl = "$base/invoices/$($invoice.invoice_id)"
$correction = @{ field='total'; value='105.00'; actor='Local reviewer' } | ConvertTo-Json
Invoke-RestMethod $invoiceUrl -Method Patch -Headers $headers -ContentType 'application/json' -Body $correction
$review = @{ action='approve'; actor='Local reviewer' } | ConvertTo-Json
Invoke-RestMethod "$invoiceUrl/review" -Method Post -Headers $headers -ContentType 'application/json' -Body $review
Invoke-RestMethod "$base/stats" -Headers $headers
```

Expect a queued upload, a successful job, document status `extracted`, and an initial `TOTAL_MISMATCH`. The patch should make the invoice `ready` and the review should make it `approved`. Confirm an identical repeat upload returns the original document and current job IDs. Without the bearer header, all routes except health deny access. Browser CORS preflights contain no protected data.

## Route reference

| Method | Route under /api/v1 | Behavior |
| --- | --- | --- |
| POST | /documents | Multipart `files` batch with per-file results and job IDs |
| GET | /documents | `page`, `page_size`, `status`, `batch_id`, `mime_type` |
| GET | /documents/{id} | Document status and progress |
| GET | /documents/{id}/file | Original file as an authenticated attachment |
| GET | /documents/{id}/invoices | Stored extraction and validation results |
| GET | /invoices/{id} | One invoice, field evidence, open issues and review status |
| PATCH | /invoices/{id} | One audited correction with immediate revalidation |
| POST | /invoices/{id}/review | Audit `approve` or `request_changes`. Approval requires zero open errors |
| POST | /documents/{id}/reprocess | Return the live job or enqueue a new run for the same stored bytes |
| GET | /jobs/{id} | State, attempt counts, next eligible time and last safe error code |
| GET | /stats | Counts by document, job and review state |
| GET | /health | Public availability check |

Earlier endpoints remain available with the same bearer header. The worker runs the normal extraction segment at page one. Explicitly selected additional segments remain accessible through the extraction API.

## Reliability and trade-offs

The worker atomically claims eligible SQLite jobs in a short transaction, processes pages individually, and refreshes a lease while work runs. Only the current claim token may persist results. Transient provider, parser, and OCR errors can retry with exponential backoff. Permanent errors fail immediately. A partial document can succeed with a `partial` document status when it still yields an invoice. The next worker recovers expired leases subject to the remaining attempt budget. Defaults are three attempts, five-second base backoff, and a 300-second stale threshold. Set the threshold comfortably above normal storage stalls. An intentional reprocess refreshes an untouched primary invoice in place. Corrected and reviewed invoices retain their saved review records and corrections.

The fixed bearer token is suitable for a localhost, single-admin assessment. Everyone holding it shares the same access, and caller-supplied audit names are labels. Keep the token out of frontend public environment variables. The protected file route returns attachment, no-sniff, and no-store headers and the API omits local paths. The app uses explicit configured CORS origins, bounded uploads, and redacted structured logging. Rate limiting is outside this localhost implementation.
