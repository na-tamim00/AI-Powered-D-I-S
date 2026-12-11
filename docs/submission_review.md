# Submission review

The delivery source comes from the supplied complete project folder. The source archive excludes the live .env, Git internals, uploaded records, databases, generated evaluation PDFs, dependency directories, and caches. The reference evaluation JSON is synthetic. Keep your original working folder as a backup, and use a fresh local admin token for the sanitized copy.

## Corrections

- Worker startup now probes the job and document tables before polling. An unavailable schema produces a named safe error and exits. A ready worker reports a named startup event. The exact cause of the earlier Windows timeout requires the local worker/API configuration and remains open until the smoke test succeeds there.
- Reprocessing retains the stored source pages for corrected and reviewed invoice segments. Those pages back the original evidence. The worker can still process other pages.
- The document API now provides the latest job ID. The detail screen checks that job before stopping its polling, including when a partial result already exists.
- The offline extractor recognizes explicit English and Bengali receipt number and date labels.
- A delivery smoke failure now reports job IDs, attempt counts, and safe API error codes where available.

Focused checks on Windows, from the project root:

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m pytest backend\tests\test_workflow.py -q -o pythonpath=backend
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

Start API, worker, and frontend in separate terminals as described in [README](../README.md). Look for `worker_started`, then run `.\.venv\Scripts\python.exe scripts\smoke_delivery.py`. A worker database error means its configured database needs checking and migrating. For the default SQLite setup, API and worker should launch from this same project folder. Use a newly migrated database in the cleaned checkout.

## Remaining limits

Mixed PDFs with an embedded text layer can bypass OCR on an image containing additional data. Legacy workbook libraries may supply already-rounded binary cell values, which are converted to decimal text before reconciliation. The offline provider supports a limited set of labels and layouts. Reference results describe the synthetic corpus and a prior measured run. Live Gemini and Windows end-to-end smoke verification remain pending. Keep the assessment bound to localhost.

## Verification and file list

The new worker-startup regression fails against the uploaded worker and passes after the fix. The reviewed Linux source passed 87 backend tests with the optional Gemini test skipped, five frontend tests, the production build, and the local delivery smoke check. The [reviewed Linux rerun](evaluation-results/reviewed-linux-test/metrics.json) extracted all 36 held-out documents with 79.85% normalized field accuracy. Windows remains pending.

Changed source files are `backend/app/ingestion/{ocr,routes,worker}.py`, `backend/app/extraction/interpret.py`, `backend/app/logging_config.py`, `frontend/app/{components/document.tsx,lib/api.ts}`, `scripts/{evaluate,smoke_delivery}.py`, and `backend/tests/{test_extraction,test_ingestion,test_workflow}.py`. Changes to documentation and measured JSON appear in `README.md` and `docs/`. The ZIP contains the full contents of these files and the other project source.
