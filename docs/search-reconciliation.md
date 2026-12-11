# Keyword search and invoice reconciliation

Phase 6 adds authenticated SQLite FTS5 search and read-only comparison of two saved invoices. It runs locally without an AI provider.

## Verify on Windows

From the existing project root, apply the migration before starting the API and worker:

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini current
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
```

Expect `0003 (head)` and 80 passing tests with one opt-in Gemini test skipped. On Linux/macOS use `.venv/bin/python` and forward slashes.

Use the bearer header from the [worker and API guide](worker-api.md). Set `$base` to the API address and port you are running, for example `http://127.0.0.1:8001/api/v1`.

```powershell
Invoke-RestMethod "$base/search?q=Example&scope=documents&page=1&page_size=10" -Headers $headers
Invoke-RestMethod "$base/search?q=Example&scope=invoices&page=1&page_size=10" -Headers $headers
```

Search by a phrase that appears in your own data. Document scope searches filenames, parsed page text and saved invoice metadata. Invoice scope searches saved invoice number, supplier, customer and currency. Search is paginated and literal. Terms must match within an indexed entry. Results use newest-first ordering.

To compare two stored invoice IDs:

```powershell
$leftId = [int](Read-Host 'First invoice ID')
$rightId = [int](Read-Host 'Second invoice ID')
$body = @{ left_invoice_id=$leftId; right_invoice_id=$rightId } | ConvertTo-Json
$comparison = Invoke-RestMethod "$base/reconciliation" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
$comparison.status
$comparison.comparisons | Format-Table
```

Try two same-currency invoices and one pair with different currencies. Monetary fields in the cross-currency comparison are `incomparable` and have no numeric difference. Same-currency differences use exact Decimal arithmetic and the configured currency tolerance. The amount difference is left minus right. Optional missing subtotal or tax appears on its own row. The overall status reflects required fields, available comparisons, and differences.

SQLite migration `0003` backfills current records and maintains the indexes through database triggers. Search does not return file paths or extracted page text. PostgreSQL needs a separate full-text implementation. Spreadsheet row matching, line-item reconciliation and the frontend are outside this increment.
