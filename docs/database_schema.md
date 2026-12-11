# Database schema

Alembic revision `0003` is the current head. Run migrations before starting the API or worker. SQLite enables foreign keys, WAL, and a five-second busy timeout. The default database is `data/document_intelligence.sqlite3`.

| Table | Purpose and associations |
| --- | --- |
| documents | UUID file identity, unique SHA-256, internal storage metadata, batch ID, parse status and progress |
| pages | Per-document page or sheet source text, OCR confidence and source metadata. Unique document/page position |
| invoices | Extracted header values, document and segment references, field evidence, provider metadata, and review status |
| line_items | Per-invoice position, exact quantity and amounts, field-level evidence |
| validation_issues | Per-invoice open and resolved findings, safe descriptions, expected and observed values |
| jobs | Document queue entries with status, attempts, eligibility time and claim lease |
| corrections | Audited field changes linked to invoices. Correction history restricts invoice deletion |
| processing_events | Per-document processing events with optional job ID |
| audit_log | Human corrections and review decisions using logical entity identifiers |
| document_fts, page_fts, invoice_fts | SQLite-only keyword search projections, maintained by migration triggers |

SQLite stores financial values as exact decimal strings. The ORM exposes Python `Decimal`, and financial arithmetic runs in Python. Date and time values are stored under the application's UTC convention. Claim updates, page progress, and correction/revalidation use explicit short transactions. For a PostgreSQL move, recheck claim semantics, add PostgreSQL full-text indexes, and verify decimal round trips and constraints after transfer.

### Reset the default local database

Stop local API processes, workers, and database viewers before touching SQLite files. These commands are for the default development database. Confirm `DATABASE_URL` is unset in the PowerShell environment and in the root `.env` before running them. Keep the backup until the new database is verified.

```powershell
if ((Test-Path Env:DATABASE_URL) -or
    ((Test-Path .env) -and (Select-String -Path .env -Pattern '^\s*(?:export\s+)?DATABASE_URL\s*=' -Quiet))) {
    throw "A DATABASE_URL override is present. Review it before resetting the default database."
}
$backup = Join-Path .\data ("db-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Path $backup -ErrorAction Stop | Out-Null
foreach ($file in @("document_intelligence.sqlite3", "document_intelligence.sqlite3-wal", "document_intelligence.sqlite3-shm")) {
    $path = Join-Path .\data $file
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        Move-Item -LiteralPath $path -Destination $backup -ErrorAction Stop
    }
}
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
```

The backup contains only the database and any SQLite sidecars. Uploaded files under `data/uploads` are outside the reset. A reset clears their database records, so keep the backup if you may need those records later.
