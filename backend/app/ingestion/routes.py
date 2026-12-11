from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException
from starlette.types import Message

from ..config import Settings
from ..models import Document, Job, Page
from ..workflow.documents import document_summary
from .upload import UploadResult, upload_file

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])
BATCH_LIMIT = "BATCH_TOO_LARGE"


class BatchResponse(BaseModel):
    batch_id: UUID
    files: list[UploadResult]


@router.post("/upload", response_model=BatchResponse, include_in_schema=False)
@router.post("", response_model=BatchResponse)
async def upload(request: Request) -> BatchResponse:
    settings: Settings = request.app.state.settings
    if request.headers.get("content-type", "").split(";", 1)[0].lower() != "multipart/form-data":
        raise HTTPException(415, "EXPECTED_MULTIPART")
    received = 0

    async def receive() -> Message:
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > settings.upload_batch_max_bytes:
            raise MultiPartException(BATCH_LIMIT)
        return message

    bounded = Request(request.scope, receive)
    batch_id = uuid4()
    try:
        async with bounded.form(max_files=settings.upload_max_files, max_fields=0) as form:
            files = form.getlist("files")
            if not files or any(key != "files" for key in form):
                raise HTTPException(422, "EXPECTED_FILES")
            results = []
            for file in files:
                if not isinstance(file, UploadFile):
                    raise HTTPException(422, "EXPECTED_FILES")
                results.append(await run_in_threadpool(
                    upload_file, file.filename or "", file.file, batch_id,
                    settings, request.app.state.sessions,
                ))
    except StarletteHTTPException as exc:
        if exc.detail == BATCH_LIMIT:
            raise HTTPException(413, BATCH_LIMIT) from None
        if exc.status_code == 400:
            raise HTTPException(400, "INVALID_MULTIPART") from None
        raise
    return BatchResponse(batch_id=batch_id, files=results)


@router.get("/{document_id}")
def document_status(document_id: UUID, request: Request) -> dict[str, Any]:
    with request.app.state.sessions.begin() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise HTTPException(404, "DOCUMENT_NOT_FOUND")
        latest_job_id = session.scalar(select(Job.id).where(
            Job.document_id == document_id,
        ).order_by(Job.id.desc()).limit(1))
        return {**document_summary(document), "job_id": latest_job_id}


@router.get("/{document_id}/pages/{page_number}")
def document_page(document_id: UUID, page_number: int, request: Request) -> dict[str, Any]:
    with request.app.state.sessions.begin() as session:
        page = session.scalar(select(Page).where(
            Page.document_id == document_id, Page.page_number == page_number,
        ))
        if page is None:
            raise HTTPException(404, "PAGE_NOT_FOUND")
        return {
            "page_number": page.page_number, "method": page.extraction_method,
            "text": page.extracted_text, "confidence": page.ocr_confidence,
            "flags": page.flags, "source_metadata": page.source_metadata,
        }
