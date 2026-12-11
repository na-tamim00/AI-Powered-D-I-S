# Financial validation and corrections

For the current authenticated workflow and two-terminal startup, follow the [worker and API guide](worker-api.md). In these examples, use the bearer header defined there. Use the one-shot worker command only when the continuous worker is stopped.

Validation runs when a new extraction is saved. Invoices extracted before Phase 4 can be refreshed with `POST /api/v1/invoices/{invoice_id}/validate`. The validation engine reads stored values and bounded source text locally. It never calls Gemini.

## Windows PowerShell

From the project root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
```

Expect 79 passing tests with one opt-in Gemini test skipped. Apply the current migration before starting the API.

Start the API with `EXTRACTION_PROVIDER=rules` in terminal 1:

```powershell
$env:EXTRACTION_PROVIDER = 'rules'
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

In terminal 2, make a fresh synthetic invoice with an incorrect total and correct it through the API:

```powershell
$reference = 'VAL-' + [guid]::NewGuid().ToString('N')
$sample = Join-Path $env:TEMP ($reference + '.csv')
@("Invoice No,$reference", 'Invoice Date,2026-05-13', 'Supplier,Example Supplies', 'Subtotal,BDT 100.00', 'Tax,BDT 5.00', 'Total,BDT 113.00') |
    Set-Content -Encoding utf8 -LiteralPath $sample
$batch = $curlAuth | curl.exe --config - --fail-with-body -sS -F "files=@$sample" http://127.0.0.1:8000/api/v1/documents/upload | ConvertFrom-Json
$id = $batch.files[0].document_id
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker --once
$before = Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/documents/$id/extract" -Headers $headers
$before.review_status
$before.issues | Format-Table

$path = "http://127.0.0.1:8000/api/v1/invoices/$($before.invoice_id)/corrections"
$body = @{field='total'; value='105.00'; actor='Local reviewer'} | ConvertTo-Json
$after = Invoke-RestMethod -Method Post $path -ContentType 'application/json' -Body $body -Headers $headers
$after.review_status
$after.issues | Format-Table
Invoke-RestMethod $path -Headers $headers | Format-Table
```

Expected before correction is `needs_review` with `TOTAL_MISMATCH`. Expected after correction is `ready`, with only missing optional field notices and a correction showing `113.00` changed to `105.00`. The source’s original evidence remains in stored metadata. The response identifies human edits via `manual_fields` and leaves the corrected field’s source page and evidence null.

On Linux/macOS use `.venv/bin/python`, `curl`, and `PYTHONPATH=backend` for the worker command.

## Rule behavior

| Rule | Severity | Check |
| --- | --- | --- |
| MISSING_REQUIRED | Error | Invoice number, date, supplier, total, currency |
| MISSING_OPTIONAL | Info | Customer, tax, line items |
| SUBTOTAL_MISMATCH | Error | Complete sum of line amounts differs from subtotal |
| TOTAL_MISMATCH | Error | Stated total differs from the calculations allowed by the source convention |
| LINE_MATH | Error | Quantity multiplied by unit price differs from the stated line amount |
| DUPLICATE_INVOICE | Warning | Case-folded and Unicode-normalized supplier and invoice number match another stored invoice, including across upload batches |
| LOW_CONFIDENCE | Warning | Extracted critical field has confidence below the configured threshold |
| UNGROUNDED_VALUE | Warning | Phase 3 grounding rejected the proposed field value |
| BAD_DATE | Error | Labeled source date is invalid, unsupported, or ambiguous |
| BAD_CURRENCY | Error | Currency has undefined minor units, an unrecognized marker, or conflicting codes |
| OCR_QUALITY | Warning | A segment OCR page scored below the configured threshold or returned no scored words |

An invoice is `ready` when it has no open errors or warnings. Missing optional fields are informational. Warnings inherited from extraction can also require review. A human correction can replace an unsupported or ambiguous value using an explicit value. New corrections, audit events, status changes, and issue changes commit together. Open issues are returned by the API. Resolved issues remain in storage with their resolution time.

The default absolute tolerance is one ISO 4217 minor unit in the invoice currency. The boundary is inclusive. For example, USD accepts an exact difference of 0.01. Configurable values in `.env` include:

```dotenv
VALIDATION_CONFIDENCE_THRESHOLD=0.70
VALIDATION_OCR_THRESHOLD=0.65
VALIDATION_MONEY_TOLERANCES={"BDT":"0.01","JPY":"0"}
```

Monetary comparisons use `Decimal` and currency-specific tolerances without intermediate rounding. Arithmetic is skipped when currency is missing, unknown, or conflicting. A tax-inclusive label compares the adjusted subtotal directly with the total. A tax-exclusive label requires a stated tax. Without a convention, either explicitly computable inclusive or exclusive total can reconcile. Missing tax is never replaced with zero. Amounts for one explicitly stated discount and one explicitly stated charge may be applied. Unparsed, repeated, or unsupported adjustment shapes suppress the total check. Incomplete source segments suppress aggregate checks. Signed credit-note figures can pass under the same rules.

Duplicate lookup scans candidate identifiers and uses the exact same normalization for historical records. For large datasets, add an indexed canonical identifier. The correction actor is supplied by the caller for the local assessment. It is an audit label without authenticated identity.
