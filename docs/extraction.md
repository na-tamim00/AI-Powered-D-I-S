# Invoice extraction

For the current authenticated workflow and two-terminal startup, follow the [worker and API guide](worker-api.md). In these examples, use the bearer header defined there. Use the one-shot worker command only when the continuous worker is stopped.

Phase 3 extracts invoice data from text already stored by the parsing worker. It saves the invoice, line items, evidence and warnings together using the existing schema. It supports one invoice per explicitly selected segment. Repeat requests for the same document and starting page return the saved result. To compare a different provider, use a fresh synthetic document.

## Windows PowerShell

Run from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
```

The regular test suite uses a mock HTTP transport for SDK contracts and quota behavior. It runs without a key or network access and skips the opt-in live synthetic test.

### Verify the offline API

Start the API in terminal 1:

```powershell
$env:EXTRACTION_PROVIDER = 'rules'
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

In terminal 2, upload and parse a synthetic invoice fixture:

```powershell
$sample = Join-Path $env:TEMP ("phase3-" + [guid]::NewGuid() + ".csv")
@('Invoice No,INV-42', 'Invoice Date,03/04/2026', 'Supplier,Example Supplies', 'Total,BDT 100.00') |
    Set-Content -Encoding utf8 -LiteralPath $sample
$batch = $curlAuth | curl.exe --config - --fail-with-body -sS -F "files=@$sample" http://127.0.0.1:8000/api/v1/documents/upload | ConvertFrom-Json
$id = $batch.files[0].document_id
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker --once
Invoke-RestMethod -Method Post "http://127.0.0.1:8000/api/v1/documents/$id/extract" -Headers $headers | ConvertTo-Json -Depth 12
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/documents/$id/extraction" -Headers $headers | ConvertTo-Json -Depth 12
```

Expect `extractor=rules`, total `100.00`, currency `BDT`, null customer, and a null date with original evidence and `AMBIGUOUS_DATE`. Both calls return the same invoice ID. An optional `?start_page=2` selects a different 1-based segment start when the parsed document has multiple pages or sheets.

### Run the opt-in Gemini smoke test

Copy the Gemini keys from `.env.example` into the existing project-root `.env`. Set `GEMINI_API_KEY` locally and set `GEMINI_MODEL` to a model ID with structured-output support and access for your key. Choose it from the [official model list](https://ai.google.dev/gemini-api/docs/models) or Google AI Studio. Keep `.env` out of Git.

```powershell
$env:RUN_GEMINI_INTEGRATION = '1'
.\.venv\Scripts\python.exe -m pytest backend\tests\test_extraction.py -q -o pythonpath=backend -k live_gemini
Remove-Item Env:RUN_GEMINI_INTEGRATION
```

Only the synthetic test invoice is sent by this command. Expect one passing test with a valid key, compatible model, network, and available quota. Run the application with `EXTRACTION_PROVIDER=auto` to prefer configured Gemini and use rules if the provider fails. A fallback adds `GEMINI_FALLBACK`. Use `rules` to keep extraction local. Use `gemini` to surface provider errors to the caller.

On Linux/macOS, use `.venv/bin/python`, forward slashes in paths, and `RUN_GEMINI_INTEGRATION=1` before the live pytest command. For the parsing worker, use `PYTHONPATH=backend .venv/bin/python -m app.ingestion.worker`.

## Evidence and bounds

The standard segment begins at page one and covers at most six pages or sheets and 16,000 source characters by default. Text is read from the database within those limits. A clipping warning identifies limited coverage, and a text budget cut discards an incomplete trailing line. The provider receives numbered page text as data, separate from the system instruction. It receives no tools. Requests time out per attempt, and transient HTTP failures, including quota responses, allow at most one retry.

Every field has a nullable value, confidence, page, and verbatim evidence. Missing fields use zero confidence. Money and quantity use decimal strings in JSON and exact Python `Decimal` values in persistence. Grounding requires a complete source line on the cited page and a field-specific label or column that supports the value. Unsupported proposals become null and create `UNGROUNDED_VALUE`. A date such as `03/04/2026` remains null with original evidence if both day/month orders are valid. The extraction stage records the amounts printed in the source. Arithmetic validation belongs in the next stage.

Labels, numeric formats, dates, and line-item tables outside the current rules can produce nulls even if a human could read them. Supported tables use recognizable headers and pipe or tab separators. Confidence is a provider or rule estimate and is uncalibrated. Grounding checks source support, while the truth of the underlying document still requires review. Text submitted in live mode goes to Gemini. Only enable live mode for documents authorized for that provider.
