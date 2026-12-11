import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from threading import Event
from uuid import UUID

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL, func, select

from app.config import Settings
from app.extraction.providers import GeminiClient, ProviderError, RuleBasedExtractor
from app.ingestion.types import OcrResult
from app.ingestion.worker import drain_queue, process_job, save_page
from app.main import create_app
from app.models import AuditLog, Document, Invoice, Job, Page, ProcessingEvent
from app.models.base import utc_now
from app.workflow.queue import LeaseLost, claim_job, recover_stale

TOKEN = "synthetic-admin-token"
FIXTURE = (
    b"Invoice No,WORKFLOW-42\nInvoice Date,2026-05-13\nSupplier,Example Supplies\n"
    b"Subtotal,BDT 100.00\nTax,BDT 5.00\nTotal,BDT 113.00\n"
)


@pytest.fixture
def app(tmp_path: Path) -> Iterator[FastAPI]:
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "worker.sqlite3"))
    settings = Settings(
        _env_file=None, database_url=url.render_as_string(), upload_dir=tmp_path / "uploads",
        admin_api_key=TOKEN, extraction_provider="rules", worker_retry_base_seconds=2,
        worker_max_attempts=3, worker_stale_seconds=30, cors_origins=["http://localhost:3000"],
    )
    instance = create_app(settings)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with instance.state.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield instance
    finally:
        instance.state.engine.dispose()


@asynccontextmanager
async def client_for(app: FastAPI, *, authorized: bool = True) -> AsyncIterator[AsyncClient]:
    headers = {"Authorization": f"Bearer {TOKEN}"} if authorized else {}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                           headers=headers) as client:
        yield client


def work(app: FastAPI, stop: Event | None = None) -> int:
    return drain_queue(app.state.settings, app.state.sessions, lambda _: OcrResult("", None), stop)


async def upload(client: AsyncClient) -> dict:
    response = await client.post("/api/v1/documents", files=[
        ("files", ("invoice.csv", FIXTURE)), ("files", ("fake.pdf", b"not a PDF")),
    ])
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["files"][0]["status"] in ("queued", "duplicate")
    assert payload["files"][1]["error_code"] == "TYPE_MISMATCH"
    return payload


def test_authentication_and_cors(app: FastAPI) -> None:
    async def verify() -> None:
        async with client_for(app, authorized=False) as client:
            assert (await client.get("/api/v1/health")).status_code == 200
            paths = [
                ("POST", "/api/v1/documents"), ("GET", "/api/v1/documents"),
                ("GET", "/api/v1/documents/00000000-0000-0000-0000-000000000000/file"),
                ("PATCH", "/api/v1/invoices/1"), ("POST", "/api/v1/invoices/1/review"),
                ("GET", "/api/v1/jobs/1"), ("GET", "/api/v1/stats"), ("GET", "/openapi.json"),
            ]
            for method, path in paths:
                response = await client.request(method, path)
                assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
            assert (await client.get("/api/v1/stats", headers={
                "Authorization": "Bearer wrong-token",
            })).status_code == 401
            for origin, code in (("http://localhost:3000", 200), ("https://untrusted.example", 400)):
                preflight = await client.options("/api/v1/invoices/1", headers={
                    "Origin": origin, "Access-Control-Request-Method": "PATCH",
                    "Access-Control-Request-Headers": "Authorization, Content-Type",
                })
                assert preflight.status_code == code
        async with client_for(app) as client:
            app.state.settings.admin_api_key = None
            assert (await client.get("/api/v1/stats")).status_code == 401

    asyncio.run(verify())


def test_mixed_batch_pipeline_duplicate_files_review_and_reprocess(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def verify() -> None:
        async with client_for(app) as client:
            batch = await upload(client)
            valid = batch["files"][0]
            doc, job_id = valid["document_id"], valid["job_id"]
            url = f"/api/v1/documents/{doc}"
            initial = (await client.get(url)).json()
            assert initial["status"] == "queued" and initial["pages_done"] == 0
            assert initial["job_id"] == job_id
            assert (await client.get(f"/api/v1/jobs/{job_id}")).json()["status"] == "queued"
            same = (await upload(client))["files"][0]
            assert (same["status"], same["document_id"], same["job_id"]) == ("duplicate", doc, job_id)

            pending = await client.post(f"{url}/reprocess")
            assert pending.status_code == 202 and pending.json()["id"] == job_id
            stopped = Event()
            stopped.set()
            assert work(app, stopped) == 0
            lease = claim_job(app.state.sessions)
            assert lease is not None and lease.job_id == job_id
            assert claim_job(app.state.sessions) is None
            assert (await client.get(url)).json()["status"] == "processing"
            process_job(lease, app.state.settings, app.state.sessions, lambda _: OcrResult("", None))
            assert (await client.get(f"/api/v1/jobs/{job_id}")).json()["status"] == "succeeded"
            detail = (await client.get(url)).json()
            assert detail["status"] == "extracted" and detail["pages_done"] == 1
            assert "stored_path" not in detail
            listing = (await client.get("/api/v1/documents", params={
                "page_size": 1, "status": "extracted", "batch_id": batch["batch_id"],
            })).json()
            assert listing["total"] == 1 and listing["items"][0]["id"] == doc
            assert (await client.get("/api/v1/documents", params={"page": 2, "page_size": 1})).json()["items"] == []

            file = await client.get(f"{url}/file")
            assert file.content == FIXTURE and "attachment" in file.headers["content-disposition"]
            assert file.headers["x-content-type-options"] == "nosniff"
            assert file.headers["cache-control"] == "no-store"
            invoice, = (await client.get(f"{url}/invoices")).json()
            invoice_url = f"/api/v1/invoices/{invoice['invoice_id']}"
            assert invoice["review_status"] == "needs_review"
            assert "TOTAL_MISMATCH" in {i["code"] for i in invoice["issues"]}
            command = {"actor": "Reviewer", "action": "approve"}
            assert (await client.post(f"{invoice_url}/review", json=command)).status_code == 409
            fixed = await client.patch(invoice_url, json={"actor": "Reviewer", "field": "total", "value": "105.00"})
            assert fixed.status_code == 200
            assert fixed.json()["review_status"] == "ready"
            reviewed = await client.post(f"{invoice_url}/review", json=command)
            assert reviewed.json()["review_status"] == "approved"

            from app.ingestion import worker
            from app.ingestion.types import ParsedPage

            before = (await client.get(f"{url}/pages/1")).json()["text"]
            monkeypatch.setattr(worker, "source_pages", lambda *args: iter([
                ParsedPage(1, "spreadsheet", "Different text from the new parse"),
            ]))
            new_job = (await client.post(f"{url}/reprocess")).json()["id"]
            assert new_job != job_id
            assert (await client.get(url)).json()["job_id"] == new_job
            assert work(app) == 1
            assert (await client.get(f"{url}/pages/1")).json()["text"] == before
            saved = (await client.get(invoice_url)).json()
            assert saved["extraction"]["total"]["value"] == "105.00"
            assert saved["review_status"] == "approved"
            summary = (await client.get("/api/v1/stats")).json()
            assert summary["documents_by_status"] == {"extracted": 1}
            assert summary["jobs_by_status"] == {"succeeded": 2}

    asyncio.run(verify())
    with app.state.sessions.begin() as session:
        assert session.scalar(select(func.count(Page.id))) == 1
        assert session.scalar(select(func.count(Invoice.id))) == 1
        assert list(session.scalars(select(AuditLog.action).order_by(AuditLog.id))) == [
            "field_corrected", "reviewed",
        ]


def test_retry_backoff_exhaustion_and_reprocess_failed_document(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    app.state.settings.extraction_provider = "gemini"

    def unavailable(*_):
        raise ProviderError("GEMINI_RATE_LIMIT")

    monkeypatch.setattr(GeminiClient, "extract", unavailable)

    async def verify() -> None:
        async with client_for(app) as client:
            valid = (await upload(client))["files"][0]
            doc, job_id = valid["document_id"], valid["job_id"]
            for attempt, delay in ((1, 2), (2, 4), (3, None)):
                start = utc_now()
                assert work(app) == 1
                with app.state.sessions.begin() as session:
                    job = session.get_one(Job, job_id)
                    assert job.attempts == attempt
                    assert job.error == "GEMINI_RATE_LIMIT"
                    if delay:
                        assert job.status == "queued"
                        assert job.run_after >= start + timedelta(seconds=delay)
                        job.run_after = utc_now() - timedelta(seconds=1)
                    else:
                        assert job.status == "failed"
            assert (await client.get(f"/api/v1/documents/{doc}")).json()["status"] == "failed"
            monkeypatch.setattr(GeminiClient, "extract", lambda _, pages: RuleBasedExtractor().extract(pages))
            requeued = await client.post(f"/api/v1/documents/{doc}/reprocess")
            assert requeued.status_code == 202 and requeued.json()["id"] != job_id
            assert work(app) == 1
            assert (await client.get(f"/api/v1/documents/{doc}")).json()["status"] == "extracted"

    asyncio.run(verify())
    with app.state.sessions.begin() as session:
        assert session.scalar(select(func.count(Page.id))) == 1
        assert session.scalar(select(func.count(Invoice.id))) == 1
        assert list(session.scalars(select(ProcessingEvent.event_type).where(
            ProcessingEvent.event_type == "retry_scheduled",
        ))) == ["retry_scheduled", "retry_scheduled"]


def test_stale_recovery_fences_old_worker(app: FastAPI) -> None:
    from app.ingestion.types import ParsedPage

    async def setup() -> UUID:
        async with client_for(app) as client:
            return UUID((await upload(client))["files"][0]["document_id"])

    document_id = asyncio.run(setup())
    old = claim_job(app.state.sessions)
    assert old is not None
    with app.state.sessions.begin() as session:
        session.get_one(Job, old.job_id).locked_at = utc_now() - timedelta(minutes=1)
    assert recover_stale(app.state.sessions, app.state.settings) == 1
    assert claim_job(app.state.sessions) is None
    with app.state.sessions.begin() as session:
        job = session.get_one(Job, old.job_id)
        assert job.status == "queued" and job.error == "STALE_JOB"
        job.run_after = utc_now() - timedelta(seconds=1)
    lease = claim_job(app.state.sessions)
    assert lease is not None and lease.token != old.token
    with pytest.raises(LeaseLost):
        with app.state.sessions.begin() as session:
            save_page(session, old, ParsedPage(1, "digital", "obsolete output"), 1)
    process_job(lease, app.state.settings, app.state.sessions, lambda _: OcrResult("", None))
    with app.state.sessions.begin() as session:
        assert session.get_one(Document, document_id).status == "extracted"
        assert session.get_one(Job, old.job_id).attempts == 2
        assert session.scalars(select(Page)).one().extracted_text.startswith("Invoice No")
        assert session.scalar(select(func.count(Invoice.id))) == 1
        assert session.scalar(select(func.count()).select_from(ProcessingEvent).where(
            ProcessingEvent.event_type == "stale_lock_recovered",
        )) == 1


def test_unreviewed_reprocess_replaces_extraction_in_place(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    async def verify() -> None:
        async with client_for(app) as client:
            doc = (await upload(client))["files"][0]["document_id"]
            assert work(app) == 1
            before, = (await client.get(f"/api/v1/documents/{doc}/invoices")).json()
            assert before["extractor"] == "rules"
            app.state.settings.extraction_provider = "gemini"
            monkeypatch.setattr(GeminiClient, "extract", lambda _, pages: RuleBasedExtractor().extract(pages))
            response = await client.post(f"/api/v1/documents/{doc}/reprocess")
            assert response.status_code == 202
            assert work(app) == 1
            after, = (await client.get(f"/api/v1/documents/{doc}/invoices")).json()
            assert after["invoice_id"] == before["invoice_id"]
            assert after["extractor"] == "gemini"

    asyncio.run(verify())
    with app.state.sessions.begin() as session:
        assert session.scalar(select(func.count(Page.id))) == 1
        assert session.scalar(select(func.count(Invoice.id))) == 1


def test_exhausted_stale_job_fails_without_requeue(app: FastAPI) -> None:
    app.state.settings.worker_max_attempts = 1

    async def submit_once() -> None:
        async with client_for(app) as client:
            await upload(client)

    asyncio.run(submit_once())
    lease = claim_job(app.state.sessions)
    assert lease is not None
    with app.state.sessions.begin() as session:
        session.get_one(Job, lease.job_id).locked_at = utc_now() - timedelta(minutes=1)
    assert recover_stale(app.state.sessions, app.state.settings) == 1
    assert claim_job(app.state.sessions) is None
    with app.state.sessions.begin() as session:
        assert session.get_one(Job, lease.job_id).status == "failed"
        assert session.get_one(Document, lease.document_id).error_code == "STALE_JOB"


def test_two_workers_cannot_claim_same_job(app: FastAPI) -> None:
    from concurrent.futures import ThreadPoolExecutor

    async def submit_once() -> None:
        async with client_for(app) as client:
            await upload(client)

    asyncio.run(submit_once())
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim_job, app.state.sessions) for _ in range(2)]
        leases = [future.result() for future in futures]
    assert sum(lease is not None for lease in leases) == 1


def test_worker_startup_exits_when_queue_schema_is_missing(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    backend = Path(__file__).resolve().parents[1]
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "unmigrated.sqlite3"))
    result = subprocess.run(
        [sys.executable, "-m", "app.ingestion.worker", "--once"],
        env={**os.environ, "PYTHONPATH": str(backend), "DATABASE_URL": url.render_as_string(),
             "LOG_LEVEL": "INFO"},
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode != 0
    assert '"event": "worker_database_not_ready"' in result.stderr
    assert "Run Alembic against the same database as the API" in result.stderr
    assert "Traceback" not in result.stderr
