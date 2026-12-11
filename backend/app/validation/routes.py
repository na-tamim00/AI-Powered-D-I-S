from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from ..extraction.service import ExtractionRecord, read_record
from ..models import Correction, Invoice
from .corrections import (
    CorrectionError, CorrectionInput, CorrectionRecord, apply_correction, lock_invoice,
)
from .persistence import refresh_group

router = APIRouter(prefix="/api/v1/invoices", tags=["validation"])


def http_error(error: CorrectionError) -> HTTPException:
    code = str(error)
    return HTTPException(404 if code.endswith("_NOT_FOUND") else 422, code)


@router.post("/{invoice_id}/validate", response_model=ExtractionRecord)
def validate(invoice_id: int, request: Request) -> ExtractionRecord:
    try:
        with request.app.state.sessions.begin() as session:
            invoice = lock_invoice(session, invoice_id)
            refresh_group(session, invoice, request.app.state.settings)
            return read_record(session, invoice)
    except CorrectionError as exc:
        raise http_error(exc) from None


@router.post("/{invoice_id}/corrections", response_model=ExtractionRecord)
def correct(invoice_id: int, command: CorrectionInput, request: Request) -> ExtractionRecord:
    try:
        with request.app.state.sessions.begin() as session:
            invoice = apply_correction(session, invoice_id, command, request.app.state.settings)
            return read_record(session, invoice)
    except CorrectionError as exc:
        raise http_error(exc) from None


@router.get("/{invoice_id}/corrections", response_model=list[CorrectionRecord])
def history(invoice_id: int, request: Request) -> list[CorrectionRecord]:
    with request.app.state.sessions.begin() as session:
        if session.get(Invoice, invoice_id) is None:
            raise HTTPException(404, "INVOICE_NOT_FOUND")
        return [
            CorrectionRecord(id=row.id, field=row.field, old_value=row.old_value, new_value=row.new_value,
                             actor=row.actor, timestamp=row.timestamp.isoformat() + "Z")
            for row in session.scalars(select(Correction).where(
                Correction.invoice_id == invoice_id,
            ).order_by(Correction.id))
        ]
