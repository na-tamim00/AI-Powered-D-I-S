from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import func, select, update

from ..config import PROJECT_ROOT
from ..extraction.schema import StrictModel
from ..extraction.service import ExtractionRecord, read_record
from ..ingestion.inspect_file import MIME_TYPES
from ..models import AuditLog, Document, Invoice, Job, ValidationIssue
from ..validation.corrections import CorrectionError, CorrectionInput, lock_invoice
from ..validation.persistence import refresh_group
from ..validation.routes import correct
from .documents import document_summary
from .queue import enqueue

router = APIRouter(prefix="/api/v1", tags=["workflow"])
PageNumber = Annotated[int, Query(ge=1, le=100_000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def job_summary(job: Job) -> dict[str, Any]:
    return {
        "id": job.id, "document_id": job.document_id, "status": job.status,
        "attempts": job.attempts, "max_attempts": job.max_attempts,
        "run_after": job.run_after, "last_error": job.error,
        "created_at": job.created_at, "updated_at": job.updated_at,
    }


@router.get("/documents")
def documents(request: Request, page: PageNumber = 1, page_size: PageSize = 20,
              status: Annotated[str | None, Query(max_length=32)] = None, batch_id: UUID | None = None,
              mime_type: Annotated[str | None, Query(max_length=128)] = None) -> dict[str, Any]:
    filters = []
    if status is not None:
        filters.append(Document.status == status)
    if batch_id is not None:
        filters.append(Document.batch_id == batch_id)
    if mime_type is not None:
        filters.append(Document.mime_type == mime_type)
    with request.app.state.sessions.begin() as session:
        total = session.scalar(select(func.count(Document.id)).where(*filters))
        rows = session.scalars(select(Document).where(*filters)
                               .order_by(Document.created_at.desc(), Document.id.desc())
                               .offset((page - 1) * page_size).limit(page_size))
        return {"items": [document_summary(row) for row in rows],
                "total": total, "page": page, "page_size": page_size}


@router.get("/documents/{document_id}/file")
def original_file(document_id: UUID, request: Request) -> FileResponse:
    with request.app.state.sessions.begin() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
        root = (PROJECT_ROOT / request.app.state.settings.upload_dir).resolve()
        if document.extension not in MIME_TYPES:
            raise HTTPException(404, "FILE_NOT_FOUND")
        target = root / f"{document.id}{document.extension}"
        stored = Path(document.stored_path)
        try:
            if target.is_symlink() or target.resolve() != stored.resolve() or not target.is_file():
                raise HTTPException(404, "FILE_NOT_FOUND")
        except (OSError, RuntimeError, ValueError):
            raise HTTPException(404, "FILE_NOT_FOUND") from None
        safe_name = "".join(c for c in document.original_filename if c.isprintable() and c not in '/\\')
        return FileResponse(target, filename=safe_name or target.name,
                            media_type=MIME_TYPES[document.extension],
                            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
                                     "Content-Security-Policy": "sandbox"})


@router.get("/documents/{document_id}/invoices", response_model=list[ExtractionRecord])
def doc_invoices(document_id: UUID, request: Request) -> list[ExtractionRecord]:
    with request.app.state.sessions.begin() as session:
        if session.get(Document, document_id) is None:
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
        rows = list(session.scalars(select(Invoice).where(Invoice.document_id == document_id)
                                    .order_by(Invoice.segment_start_page, Invoice.id)))
        return [read_record(session, row) for row in rows]


@router.get("/invoices/{invoice_id}", response_model=ExtractionRecord)
def invoice_details(invoice_id: int, request: Request) -> ExtractionRecord:
    with request.app.state.sessions.begin() as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None:
            raise HTTPException(404, "INVOICE_NOT_FOUND")
        return read_record(session, invoice)


@router.patch("/invoices/{invoice_id}", response_model=ExtractionRecord)
def patch_invoice(invoice_id: int, command: CorrectionInput, request: Request) -> ExtractionRecord:
    return correct(invoice_id, command, request)


class ReviewInput(StrictModel):
    action: Literal["approve", "request_changes"]
    actor: str = Field(min_length=1, max_length=128)


@router.post("/invoices/{invoice_id}/review", response_model=ExtractionRecord)
def review(invoice_id: int, command: ReviewInput, request: Request) -> ExtractionRecord:
    actor = command.actor.strip()
    if not actor:
        raise HTTPException(422, "INVALID_ACTOR")
    with request.app.state.sessions.begin() as session:
        try:
            invoice = lock_invoice(session, invoice_id)
        except CorrectionError as exc:
            raise HTTPException(404, str(exc)) from None
        if invoice.review_status == "pending":
            refresh_group(session, invoice, request.app.state.settings)
        if command.action == "approve":
            open_error = session.scalar(select(ValidationIssue.id).where(
                ValidationIssue.invoice_id == invoice_id, ValidationIssue.resolved.is_(False),
                ValidationIssue.severity == "error",
            ).limit(1))
            if open_error is not None:
                raise HTTPException(409, "UNRESOLVED_ERRORS")
        status = "approved" if command.action == "approve" else "needs_review"
        invoice.review_status = status
        session.add(AuditLog(entity_type="invoice", entity_id=str(invoice_id), action="reviewed",
                             actor=actor, details={"decision": command.action, "review_status": status}))
        session.flush()
        return read_record(session, invoice)


@router.post("/documents/{document_id}/reprocess", status_code=202)
def reprocess(document_id: UUID, request: Request) -> dict[str, Any]:
    with request.app.state.sessions.begin() as session:
        result = session.execute(update(Document).where(Document.id == document_id)
                                 .values(updated_at=Document.updated_at))
        if not result.rowcount:
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
        active = session.scalar(select(Job).where(
            Job.document_id == document_id, Job.status.in_(("queued", "running")),
        ).order_by(Job.id.desc()).limit(1))
        if active is not None:
            return job_summary(active)
        document = session.get_one(Document, document_id)
        job = enqueue(session, document, request.app.state.settings, reprocess=True)
        return job_summary(job)


@router.get("/jobs/{job_id}")
def job_status(job_id: int, request: Request) -> dict[str, Any]:
    with request.app.state.sessions.begin() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise HTTPException(404, "JOB_NOT_FOUND")
        return job_summary(job)


@router.get("/stats")
def stats(request: Request) -> dict[str, Any]:
    with request.app.state.sessions.begin() as session:
        docs = dict(session.execute(select(Document.status, func.count()).group_by(Document.status)).all())
        jobs = dict(session.execute(select(Job.status, func.count()).group_by(Job.status)).all())
        invoices = dict(session.execute(
            select(Invoice.review_status, func.count()).group_by(Invoice.review_status),
        ).all())
        return {"documents_by_status": docs, "jobs_by_status": jobs,
                "invoices_by_review_status": invoices}
