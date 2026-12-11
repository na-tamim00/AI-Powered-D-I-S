# Ingestion and parsing

For the current authenticated workflow and two-terminal startup, follow the [worker and API guide](worker-api.md). In these examples, use the bearer header defined there. Use the one-shot worker command only when the continuous worker is stopped.

## Windows setup

From the project root, using the existing Python 3.12 virtual environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r .\backend\requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
```

For scanned PDFs and images, download the 64-bit installer from [UB Mannheim's Tesseract for Windows page](https://github.com/UB-Mannheim/tesseract/wiki). In the installer, select English and, for Bengali documents, expand **Additional language data** and select Bengali. With the default install directory, verify both the executable and the language packs:

```powershell
$tesseract = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
$tessdata = 'C:\Program Files\Tesseract-OCR\tessdata'
& $tesseract --version
& $tesseract --list-langs --tessdata-dir $tessdata
```

If Bengali is missing, download [ben.traineddata](https://github.com/tesseract-ocr/tessdata/raw/refs/heads/main/ben.traineddata) from the Tesseract language repository and copy it into the configured tessdata directory. Recheck for `eng` and `ben`. Add or edit these keys in the project-root `.env`. Use the actual paths if you installed elsewhere:

```dotenv
TESSERACT_CMD=C:/Program Files/Tesseract-OCR/tesseract.exe
TESSERACT_DATA_DIR=C:/Program Files/Tesseract-OCR/tessdata
TESSERACT_LANGUAGES=eng
```

Use `TESSERACT_LANGUAGES=eng+ben` when both packs are installed. Missing requested packs yield `OCR_LANGUAGE_MISSING` on affected pages. An unavailable executable yields `OCR_UNAVAILABLE`. Embedded PDF text and spreadsheet parsing work without Tesseract. The default page segmentation mode is 3 (automatic layout). Set `TESSERACT_PSM=6` for a cropped image containing one block of text. A result with empty text and null confidence means OCR returned no scored words.

## Try a mixed upload

Start the API from the project root in terminal 1:

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8000 --no-access-log
```

In terminal 2, create a synthetic spreadsheet and a fake PDF, upload them together, and drain the queue:

```powershell
$fixtureDir = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $fixtureDir | Out-Null
$valid = Join-Path $fixtureDir valid.csv
$invalid = Join-Path $fixtureDir fake.pdf
@('Invoice;Amount', 'INV-001;12.30') | Set-Content -Encoding utf8 -LiteralPath $valid
'not a PDF' | Set-Content -Encoding utf8 -LiteralPath $invalid
$batch = $curlAuth | curl.exe --config - --fail-with-body -sS -F "files=@$valid" -F "files=@$invalid" http://127.0.0.1:8000/api/v1/documents/upload | ConvertFrom-Json
$batch.files | Format-Table
$id = ($batch.files | Where-Object { $_.status -in @('queued', 'duplicate') }).document_id
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker --once
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/documents/$id" -Headers $headers
Invoke-RestMethod "http://127.0.0.1:8000/api/v1/documents/$id/pages/1" -Headers $headers | ConvertTo-Json -Depth 10
```

Expect the CSV to be `queued` on its first upload and `duplicate` with the same document ID on an identical upload. Expect `TYPE_MISMATCH` for the fake PDF. After the worker exits, the CSV status should be `extracted` with `pages_done=1`, and the page response should show column names, physical row numbers, and cells. To check OCR manually, upload a scanned PDF or image using the same `files` field and run the worker again. Its page response should show method `ocr` with recognized text and a word-confidence mean between zero and one when Tesseract returns scored words.

On Linux/macOS, use `.venv/bin/python`, `curl`, and `PYTHONPATH=backend .venv/bin/python -m app.ingestion.worker` from the root. Install Tesseract with your OS package manager.

## Validation and limits

| Format | Checks and behavior |
| --- | --- |
| PDF | PDF signature, readable document, no encryption or repair, bounded page count. A page with embedded text is digital, a page with no drawing commands is blank, and other pages are rendered for OCR individually. |
| JPG/JPEG, PNG, TIF/TIFF | Matching signatures and Pillow formats, bounded dimensions and pixels. TIFF frames are counted with the configured limit and OCR runs frame by frame. |
| XLSX | ZIP with workbook structure, bounded expansion, unencrypted ZIP members. Reads worksheets in streaming mode. Formulas are preserved as source without evaluating or trusting cached results. |
| XLS | Legacy OLE workbook via xlrd. xlrd exposes saved formula results without formula expressions. Cached results may be stale or absent. Legacy raw BIFF streams without an OLE container are outside the allowlist. |
| CSV | Text decoding and strict CSV record parsing. Supports UTF-8 with or without BOM, UTF-16 with BOM, and Windows-1252 fallback detected from the sample. Tries comma, semicolon, tab, and pipe. Header detection is heuristic. |

Defaults cap a file at 20 MiB, a multipart request at 48 MiB including overhead, and a batch at 10 files. PDFs, TIFFs and workbooks are capped at 1,000 pages, frames or worksheets by default. Sheets are capped at 5,000 rows, 128 columns and a 500,000-character serialization budget. ZIP expansion is capped at 32 MiB. Stored source cells retain column positions. Numeric cells exposed as floats by the spreadsheet library are serialized as strings for downstream interpretation. CSV cells retain their original string values. One database page represents one sheet or CSV file.

Rejected files return per-file codes such as `EMPTY_FILE`, `FILE_TOO_LARGE`, `UNSUPPORTED_EXTENSION`, `TYPE_MISMATCH`, `MALFORMED_FILE`, `ENCRYPTED_PDF`, `PAGE_LIMIT`, `IMAGE_LIMIT`, `WORKBOOK_LIMIT`, `SHEET_LIMIT`, or `STORAGE_ERROR`. Entire malformed multipart requests return `INVALID_MULTIPART`, and requests that exceed the body cap return HTTP 413 with `BATCH_TOO_LARGE`. Failed page or sheet results have a `flags` error code. `pages_done` counts attempted units, including failures. `partial` means at least one unit succeeded and another failed. Result endpoints are for the local assessment environment.

Run one worker process at a time. Use `--once` for these examples. The continuous worker recovers expired claims according to the attempt budget. The worker stores one parsed unit at a time, and XLSX shared strings and legacy XLS workbook data can still occupy memory. Mixed PDF pages with any readable embedded text take the digital path. Large-batch performance and Bengali recognition accuracy have not been measured.
