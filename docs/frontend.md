# Frontend MVP

The frontend uses the authenticated workflow and keyword-search APIs. The token stays in page memory and is cleared on sign-out or refresh. Store the server token in the project-root `.env`. The frontend API base URL is public and contains only the API address.

## Windows

From the project root:

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build
```

The component tests use TypeScript and Node’s built-in test runner. Expect five passing component tests and a successful Next.js build. The tests cover per-file upload feedback, a failed upload, correction retry with the draft preserved, and empty workspace rendering after sign-in.

In the project-root `.env`, configure `ADMIN_API_KEY`, `EXTRACTION_PROVIDER=rules`, and a CORS origin that matches the browser URL. The default allows `http://localhost:3000`. [Worker and API setup](worker-api.md) describes token generation and API authentication.

Start each command from the project root in a separate PowerShell terminal:

```powershell
# Terminal 1
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --host 127.0.0.1 --port 8001 --no-access-log
```

```powershell
# Terminal 2
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m app.ingestion.worker
```

```powershell
# Terminal 3
$env:NEXT_PUBLIC_API_BASE_URL = 'http://127.0.0.1:8001/api/v1'
npm.cmd --prefix frontend run dev
```

Open http://localhost:3000 and sign in with the API's admin token. If the API uses port 8000, change the URL in terminal 3 or use the default. Set the public URL before building when using a different port in a production build. On Linux/macOS use `.venv/bin/python` and `npm`. Use a shell environment assignment for the frontend URL.

## Manual verification

- Upload a valid invoice and fake PDF in one batch. Check that the valid document is queued and the fake is rejected with its reason.
- Open the queued document and check its reported page counts and status as the worker runs. A job ID returned in the current batch also exposes the real job state and attempt count.
- Open a parsed PDF or image preview, compare an extracted field with its source evidence, and verify that confidence is labeled as an estimate.
- Enter your name, edit an incorrect field, and save. Verify the new value and refreshed issues. Try an invalid decimal and verify that the draft remains. Cancel the discard prompt when leaving during an edit.
- Approve a review once the errors are resolved. Search for a known supplier or filename and open a result on a narrow screen.

PNG and JPEG preview inline. PDF preview depends on the browser viewer, and the original download remains available. TIFF and spreadsheets can be downloaded. State is local to the open page, and unsaved edits require confirmation before navigation. Saved records and audit history live in the backend.

The [ledger guide](ledger-reconciliation.md) covers the reconciliation screen.
