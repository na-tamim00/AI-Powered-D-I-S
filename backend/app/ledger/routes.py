import csv
import io
import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from sqlalchemy import select

from ..models import Document, Invoice, Page, ValidationIssue
from .engine import reconcile_ledger
from .parse import MappingError, parse_ledger
from .schema import LedgerReport, LedgerRequest

router = APIRouter(prefix="/api/v1/reconciliation", tags=["ledger reconciliation"])


def safe_cell(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    if text.lstrip().startswith(("=", "+", "-", "@")) and not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", text):
        return "'" + text
    return text


def export_csv(report: LedgerReport) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(["status", "invoice_id", "invoice_number", "sheet_name", "sheet_page", "ledger_row",
                     "match_method", "reason", "field", "field_status", "document_value", "ledger_value",
                     "difference", "tolerance"])
    for record in report.records:
        shared = [record.status, record.invoice_id, record.invoice_number, report.sheet_name, report.sheet_page,
                  record.ledger_row, record.match_method, record.reason]
        for field in record.differences or [None]:
            values = [field.field, field.status, field.document_value, field.ledger_value,
                      field.difference, field.tolerance] if field else [""] * 6
            writer.writerow(map(safe_cell, shared + values))
    return "\ufeff" + buffer.getvalue()


@router.post("/ledger", response_model=LedgerReport)
def reconcile_endpoint(body: LedgerRequest, request: Request,
                       csv_export: Annotated[bool, Query(alias="csv")] = False):
    if len(set(body.invoice_ids)) != len(body.invoice_ids) or min(body.invoice_ids) < 1:
        raise HTTPException(422, "INVALID_INVOICE_IDS")
    with request.app.state.sessions.begin() as session:
        document = session.get(Document, body.ledger_document_id)
        if document is None:
            raise HTTPException(404, "LEDGER_NOT_FOUND")
        if document.extension not in {".xlsx", ".xls", ".csv"}:
            raise HTTPException(422, "SPREADSHEET_REQUIRED")
        page = session.scalar(select(Page).where(Page.document_id == document.id, Page.page_number == body.sheet_page))
        if page is None or page.extraction_method != "spreadsheet":
            raise HTTPException(409, "LEDGER_SHEET_NOT_PARSED")
        invoices = list(session.scalars(select(Invoice).join(Document).where(
            Invoice.id.in_(body.invoice_ids), Document.mime_type == "application/pdf",
        ).order_by(Invoice.id)))
        if len(invoices) != len(body.invoice_ids):
            raise HTTPException(422, "MISSING_OR_NON_PDF_INVOICE_IDS")
        conflicts = set(session.scalars(select(ValidationIssue.invoice_id).where(
            ValidationIssue.invoice_id.in_(body.invoice_ids), ValidationIssue.resolved.is_(False),
            ValidationIssue.rule_code == "BAD_CURRENCY",
        )))
        try:
            ledger = parse_ledger(page.source_metadata, body)
        except MappingError as exc:
            raise HTTPException(422, {"code": exc.code, "fields": exc.fields}) from None
        report = reconcile_ledger(invoices, ledger, body.sheet_page, request.app.state.settings, conflicts)
    if csv_export:
        return Response(export_csv(report), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="reconciliation.csv"',
                                 "X-Content-Type-Options": "nosniff"})
    return report
