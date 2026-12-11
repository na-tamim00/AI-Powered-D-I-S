from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request

from .providers import ProviderError
from .service import ExtractionError, ExtractionRecord, extract_document, find_invoice, read_record

router = APIRouter(prefix="/api/v1/documents", tags=["extraction"])
StartPage = Annotated[int, Query(ge=1)]


@router.post("/{document_id}/extract", response_model=ExtractionRecord)
def extract(document_id: UUID, request: Request, start_page: StartPage = 1) -> ExtractionRecord:
    try:
        return extract_document(request.app.state.sessions, request.app.state.settings,
                                document_id, start_page)
    except ExtractionError as exc:
        code = str(exc)
        raise HTTPException(404 if code == "DOCUMENT_NOT_FOUND" else 409, code) from None
    except ProviderError as exc:
        code = str(exc)
        raise HTTPException(502 if code == "MALFORMED_OUTPUT" else 503, code) from None


@router.get("/{document_id}/extraction", response_model=ExtractionRecord)
def result(document_id: UUID, request: Request, start_page: StartPage = 1) -> ExtractionRecord:
    with request.app.state.sessions.begin() as session:
        invoice = find_invoice(session, document_id, start_page)
        if invoice is None:
            raise HTTPException(404, "EXTRACTION_NOT_FOUND")
        return read_record(session, invoice)
