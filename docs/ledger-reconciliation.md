# PDF invoice to spreadsheet reconciliation

Upload one or more invoices as PDFs and the ledger as CSV, XLSX or XLS. Wait for the API worker to parse the files. Open each PDF to find its invoice ID. Open the spreadsheet in the dashboard to find its document ID.

Choose **Reconcile ledger**, enter the spreadsheet document ID and the selected PDF invoice IDs. Enter the sheet page, starting at 1, or leave it at 1 for CSV. Run reconciliation. If automatic mapping is ambiguous, open **Override column mapping** and enter the 1-based position of the correct column. If the inferred header row is wrong, set the physical row explicitly. Use 0 for a headerless sheet with explicit mapping.

The report lists matches, mismatches, missing document records and missing ledger rows. Duplicate normalized references appear as mismatch records with the corresponding source IDs or ledger row numbers. Supplier and date may pair two otherwise unmatched records only when the group is one-to-one and at least one invoice number is absent. A mismatch can remain on that pair when a field is missing. Different explicit references are kept apart. Mixed or unsupported currencies never produce numeric differences. The tolerance follows the existing currency validation configuration and uses exact decimal arithmetic. CSV export recomputes with the same mapping and selected IDs using the latest saved records.

Supported inputs are already parsed sheets. An XLSX formula string cannot supply a numeric value. Legacy XLS may have stale cached results. Optional columns omitted by the mapping are not compared. The API compares one sheet at a time with at most 500 explicitly selected PDF invoice records. Search is the existing SQLite FTS5 feature. Invoice-to-invoice comparison remains available through its existing API.

## Windows checks

From the existing project root:

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests -q -o pythonpath=backend
.\.venv\Scripts\python.exe -m pytest backend\tests\test_ledger.py -q -s -o pythonpath=backend
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

Expect 84 backend tests passed, one optional live Gemini test skipped, and five frontend tests passed. Use `.venv/bin/python` and `npm` on Linux/macOS. The [frontend guide](frontend.md) has the API, worker, and frontend startup commands.

The synthetic oracle fixture runs PDFs and a CSV through the upload, worker and reconciliation APIs. A discrepancy identity is its status, PDF invoice ID when present, and spreadsheet row number when present. The run measured seven true positives, zero false positives, and zero false negatives, giving precision and recall of 1.000. The fixtures are synthetic and do not measure real-world accuracy. A second fixture verifies named XLSX sheets and an Excel date cell.

For a manual check, upload a PDF with a known total and a CSV with the same reference but a different total. Confirm the difference and tolerance in the report, then download the CSV and confirm the same rows are present. Change the ledger currency on another run and confirm the total becomes incomparable.
