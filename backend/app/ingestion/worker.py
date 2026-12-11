import argparse
import logging
import signal
from collections.abc import Iterator
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from sqlalchemy import String, cast, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..db import create_database_engine, create_session_factory
from ..extraction.providers import ProviderError
from ..extraction.service import ExtractionError, extract_document
from ..logging_config import APP_LOGGER, configure_logging
from ..models import AuditLog, Correction, Document, Invoice, Job, Page, ProcessingEvent
from ..workflow.queue import Lease, LeaseLost, assert_lease, claim_job, fail_job, recover_stale
from .ocr import TesseractOCR
from .sheets import spreadsheet_pages
from .types import ERROR_MESSAGES, IngestionError, ParsedPage
from .visual import OCR, image_pages, pdf_pages

RETRYABLE = {
    "OCR_FAILED", "PAGE_FAILED", "PROCESSING_FAILED", "GEMINI_RATE_LIMIT", "GEMINI_REQUEST_FAILED",
}


def source_pages(path: Path, extension: str, count: int, settings: Settings, ocr: OCR) -> Iterator[ParsedPage]:
    if extension == ".pdf":
        return pdf_pages(path, settings, ocr)
    if extension in {".xlsx", ".xls", ".csv"}:
        return spreadsheet_pages(path, extension, settings)
    return image_pages(path, count, settings, ocr)


def protected_evidence_page(session: Session, lease: Lease, number: int) -> bool:
    correction = select(Correction.id).where(Correction.invoice_id == Invoice.id).exists()
    review = select(AuditLog.id).where(
        AuditLog.entity_type == "invoice",
        AuditLog.entity_id == cast(Invoice.id, String),
        AuditLog.action == "reviewed",
    ).exists()
    return session.scalar(select(Invoice.id).where(
        Invoice.document_id == lease.document_id,
        Invoice.segment_start_page <= number,
        Invoice.segment_end_page >= number,
        or_(correction, review),
    ).limit(1)) is not None


def save_page(session: Session, lease: Lease, result: ParsedPage, progress: int) -> str | None:
    assert_lease(session, lease)
    row = session.scalar(select(Page).where(
        Page.document_id == lease.document_id, Page.page_number == result.number,
    ))
    preserved = row is not None and protected_evidence_page(session, lease, result.number)
    if preserved:
        error = row.flags[0] if row.flags else None
    else:
        if row is None:
            row = Page(document_id=lease.document_id, page_number=result.number)
            session.add(row)
        row.extraction_method = result.method
        row.extracted_text = result.text
        row.char_count = len(result.text)
        row.ocr_confidence = result.confidence
        row.flags = [result.error] if result.error else []
        row.source_metadata = result.metadata
        error = result.error

    session.get_one(Document, lease.document_id).pages_done = progress
    event = "page_preserved" if preserved else "page_failed" if error else "page_parsed"
    session.add(ProcessingEvent(
        document_id=lease.document_id, job_id=lease.job_id, event_type=event,
        details={"page_number": result.number, "error_code": error},
    ))
    return error


def parse_document(
    lease: Lease, settings: Settings, sessions: sessionmaker[Session], ocr: OCR,
) -> str | None:
    with sessions.begin() as session:
        document = session.get_one(Document, lease.document_id)
        path, extension, count = Path(document.stored_path), document.extension, document.page_count or 0
    if not path.is_file():
        raise ExtractionError("SOURCE_MISSING")
    done = successes = 0
    first_error = None
    try:
        for result in source_pages(path, extension, count, settings, ocr):
            with sessions.begin() as session:
                page_error = save_page(session, lease, result, done + 1)
            done += 1
            successes += page_error is None
            first_error = first_error or page_error
    except IngestionError as exc:
        first_error = first_error or exc.code

    if done != count or not count:
        first_error = first_error or "PROCESSING_FAILED"
    if not successes:
        raise ExtractionError(first_error or "NO_SOURCE_PAGES")
    with sessions.begin() as session:
        assert_lease(session, lease)
        document = session.get_one(Document, lease.document_id)
        document.status = "partial" if first_error else "parsed"
        document.error_code = first_error
        document.error_message = ERROR_MESSAGES.get(first_error) if first_error else None
    return first_error


def keep_lease(
    stop: Event, lease: Lease, settings: Settings, sessions: sessionmaker[Session],
) -> None:
    interval = min(10, settings.worker_stale_seconds / 3)
    while not stop.wait(interval):
        try:
            with sessions.begin() as session:
                assert_lease(session, lease)
        except LeaseLost:
            return
        except SQLAlchemyError:
            logging.getLogger(APP_LOGGER).warning("worker_heartbeat_unavailable")


def process_job(lease: Lease, settings: Settings, sessions: sessionmaker[Session], ocr: OCR) -> None:
    stop = Event()
    heartbeat = Thread(target=keep_lease, args=(stop, lease, settings, sessions), daemon=True)
    heartbeat.start()
    try:
        execute_job(lease, settings, sessions, ocr)
    finally:
        stop.set()
        heartbeat.join()


def execute_job(lease: Lease, settings: Settings, sessions: sessionmaker[Session], ocr: OCR) -> None:
    started = monotonic()
    try:
        page_error = parse_document(lease, settings, sessions, ocr)
        extract_document(sessions, settings, lease.document_id, 1, lease=lease)
        with sessions.begin() as session:
            assert_lease(session, lease)
            job = session.get_one(Job, lease.job_id)
            document = session.get_one(Document, lease.document_id)
            document.status = "partial" if page_error else "extracted"
            document.processing_ms = int((monotonic() - started) * 1000)
            job.status = "succeeded"
            if page_error:
                job.error = page_error
            job.locked_at = job.locked_by = None
            session.add(ProcessingEvent(document_id=document.id, job_id=job.id,
                                        event_type="succeeded", details={"partial": bool(page_error)}))
    except LeaseLost:
        return
    except (ExtractionError, ProviderError) as exc:
        finish_failure(lease, settings, sessions, str(exc))
    except Exception:
        logging.getLogger(APP_LOGGER).warning("worker_processing_error")
        finish_failure(lease, settings, sessions, "PROCESSING_FAILED")


def finish_failure(lease: Lease, settings: Settings, sessions: sessionmaker[Session], code: str) -> None:
    try:
        with sessions.begin() as session:
            assert_lease(session, lease)
            job = session.get_one(Job, lease.job_id)
            fail_job(session, job, settings, code, retry=code in RETRYABLE)
    except LeaseLost:
        return


def drain_queue(
    settings: Settings, sessions: sessionmaker[Session], ocr: OCR, stop: Event | None = None,
) -> int:
    processed = 0
    while stop is None or not stop.is_set():
        recover_stale(sessions, settings)
        lease = claim_job(sessions)
        if lease is None:
            break
        process_job(lease, settings, sessions, ocr)
        processed += 1
    return processed


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the SQLite document worker.")
    parser.add_argument("--once", action="store_true", help="Process currently eligible jobs and exit.")
    args = parser.parse_args()
    settings = Settings()
    configure_logging(settings.log_level)
    engine = create_database_engine(settings)
    sessions = create_session_factory(engine)
    ocr = TesseractOCR(settings)
    stop = Event()

    def request_stop(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    try:
        logger = logging.getLogger(APP_LOGGER)
        try:
            with sessions.begin() as session:
                session.execute(select(Job).limit(0))
                session.execute(select(Document).limit(0))
        except SQLAlchemyError:
            logger.error("worker_database_not_ready")
            raise SystemExit(
                "Worker cannot access its queue schema. Run Alembic against the same database as the API."
            ) from None
        logger.info("worker_started")
        if args.once:
            print(f"Processed jobs: {drain_queue(settings, sessions, ocr, stop)}")
            return
        while not stop.is_set():
            try:
                drain_queue(settings, sessions, ocr, stop)
            except SQLAlchemyError:
                logging.getLogger(APP_LOGGER).warning("worker_database_unavailable")
            stop.wait(settings.worker_poll_seconds)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
