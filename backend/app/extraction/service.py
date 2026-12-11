from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, sessionmaker

from ..config import Settings
from ..models import AuditLog, Correction, Document, Invoice, LineItem, Page, ProcessingEvent, ValidationIssue
from ..models.base import utc_now
from ..validation.corrections import HEADER, field_value, public_field
from ..validation.persistence import refresh_group
from ..workflow.queue import Lease, assert_lease
from .grounding import EvidenceIndex, ground
from .prompt import PROMPT_VERSION
from .providers import GeminiClient, LLMClient, ProviderError, RuleBasedExtractor
from .schema import (
    HEADER_FIELDS, ITEM_FIELDS, ExtractedLineItem, ExtractionIssue, InvoiceExtraction, SourcePage, StrictModel,
)

MESSAGES = {
    "UNGROUNDED_VALUE": "The proposed value is unsupported by evidence on the cited page.",
    "AMBIGUOUS_DATE": "The date allows multiple valid day/month interpretations.",
    "GEMINI_FALLBACK": "Gemini extraction failed. Offline rules provided this result.",
    "SEGMENT_LIMIT": "Extraction covered only the bounded page segment.",
}


class ExtractionError(Exception):
    """Safe error code for an unavailable extraction."""


class StoredIssue(StrictModel):
    code: str
    field: str
    severity: str
    expected: str | None
    actual: str | None
    message: str


class ExtractionRecord(StrictModel):
    invoice_id: int
    document_id: UUID
    extractor: str
    model: str | None
    prompt_version: str | None
    review_status: str
    manual_fields: list[str]
    segment_start_page: int | None
    segment_end_page: int | None
    extraction: InvoiceExtraction
    issues: list[StoredIssue]


def find_invoice(session: Session, document_id: UUID, start_page: int) -> Invoice | None:
    return session.scalars(select(Invoice).where(
        Invoice.document_id == document_id, Invoice.segment_start_page == start_page,
    ).order_by(Invoice.id).limit(1)).first()


def read_record(session: Session, invoice: Invoice) -> ExtractionRecord:
    items = list(session.scalars(select(LineItem).where(
        LineItem.invoice_id == invoice.id,
    ).order_by(LineItem.position)))
    issues = session.scalars(select(ValidationIssue).where(
        ValidationIssue.invoice_id == invoice.id, ValidationIssue.resolved.is_(False),
    ).order_by(ValidationIssue.id))
    return ExtractionRecord(
        invoice_id=invoice.id, document_id=invoice.document_id, extractor=invoice.extractor,
        model=invoice.model, prompt_version=invoice.prompt_version, review_status=invoice.review_status,
        manual_fields=[
            name for name in HEADER_FIELDS
            if invoice.field_metadata.get(name, {}).get("origin") == "manual"
        ] + [
            f"line_items.{item.position}.{name}" for item in items for name in ITEM_FIELDS
            if item.field_metadata.get(name, {}).get("origin") == "manual"
        ],
        segment_start_page=invoice.segment_start_page, segment_end_page=invoice.segment_end_page,
        extraction=InvoiceExtraction(
            **{name: public_field(invoice.field_metadata.get(name, {}), field_value(invoice, HEADER[name]))
               for name in HEADER_FIELDS},
            line_items=[ExtractedLineItem(**{
                name: public_field(item.field_metadata.get(name, {}), field_value(item, name))
                for name in ITEM_FIELDS
            }) for item in items],
        ),
        issues=[StoredIssue(code=issue.rule_code, field=issue.field or "extraction", message=issue.message,
                            severity=issue.severity, expected=issue.expected, actual=issue.actual)
                for issue in issues],
    )


def load_segment(
    session: Session, document: Document, start_page: int, settings: Settings,
) -> tuple[tuple[SourcePage, ...], bool]:
    remaining = settings.extraction_max_chars
    last = min(document.page_count or 0, start_page + settings.extraction_max_pages - 1)
    if last < start_page:
        raise ExtractionError("NO_SOURCE_PAGES")
    pages = []
    clipped = last < (document.page_count or 0)
    for number in range(start_page, last + 1):
        text = session.scalar(select(func.substr(Page.extracted_text, 1, remaining + 1)).where(
            Page.document_id == document.id, Page.page_number == number,
            Page.extraction_method != "failed",
        ))
        if text is None:
            continue
        if len(text) > remaining:
            # Exclude the incomplete final line so a clipped number cannot become evidence.
            text = text[:remaining].rpartition("\n")[0]
            clipped = True
            if text.strip():
                pages.append(SourcePage(number, text))
            break
        remaining -= len(text)
        if text.strip():
            pages.append(SourcePage(number, text))
    if not pages:
        raise ExtractionError("NO_SOURCE_TEXT")
    return tuple(pages), clipped


def run_extractor(
    pages: tuple[SourcePage, ...], settings: Settings, client: LLMClient | None = None,
) -> tuple[InvoiceExtraction, list[ExtractionIssue], str, str | None]:
    key = settings.gemini_api_key.get_secret_value().strip() if settings.gemini_api_key else ""
    model = settings.gemini_model.strip()
    use_gemini = settings.extraction_provider == "gemini" or (
        settings.extraction_provider == "auto" and bool(key and model)
    )
    issues: list[ExtractionIssue] = []
    index = EvidenceIndex.build(pages)
    extractor = "mock" if client is not None else "gemini" if use_gemini else "rules"
    try:
        if client is not None:
            draft = client.extract(pages)
        elif use_gemini:
            draft = GeminiClient(settings).extract(pages)
        else:
            draft = RuleBasedExtractor().extract(pages)
    except ProviderError:
        if settings.extraction_provider != "auto" or extractor != "gemini":
            raise
        draft = RuleBasedExtractor().extract(pages)
        extractor = "rules"
        issues.append(ExtractionIssue(code="GEMINI_FALLBACK"))
    result, grounding_issues = ground(draft, index)
    return result, issues + grounding_issues, extractor, model if extractor == "gemini" else None


def decimal_value(value: str | None) -> Decimal | None:
    return Decimal(value) if value is not None else None


def store_record(
    session: Session, document_id: UUID, start_page: int, pages: tuple[SourcePage, ...],
    data: InvoiceExtraction, issues: list[ExtractionIssue], extractor: str, model: str | None,
    settings: Settings, existing: Invoice | None = None, job_id: int | None = None,
) -> ExtractionRecord:
    values = dict(
        document_id=document_id, segment_start_page=start_page, segment_end_page=pages[-1].number,
        invoice_number=data.invoice_number.value,
        invoice_date=date.fromisoformat(data.invoice_date.value) if data.invoice_date.value else None,
        supplier=data.supplier_name.value, customer=data.customer_name.value,
        subtotal=decimal_value(data.subtotal.value), tax=decimal_value(data.tax.value),
        total=decimal_value(data.total.value), currency=data.currency.value, extractor=extractor,
        model=model, prompt_version=PROMPT_VERSION if extractor == "gemini" else None,
        field_metadata={name: getattr(data, name).model_dump() for name in HEADER_FIELDS},
    )
    if existing is None:
        invoice = Invoice(**values)
        session.add(invoice)
    else:
        invoice = existing
        for name, value in values.items():
            setattr(invoice, name, value)
        session.execute(delete(LineItem).where(LineItem.invoice_id == invoice.id))
        session.execute(update(ValidationIssue).where(
            ValidationIssue.invoice_id == invoice.id,
            ValidationIssue.rule_code.in_(MESSAGES),
            ValidationIssue.resolved.is_(False),
        ).values(resolved=True, resolved_at=utc_now()))
    session.flush()
    for position, item in enumerate(data.line_items, 1):
        anchor = next(field for field in (item.description, item.quantity, item.unit_price, item.amount)
                      if field.value is not None)
        session.add(LineItem(
            invoice_id=invoice.id, position=position, description=item.description.value,
            quantity=decimal_value(item.quantity.value), unit_price=decimal_value(item.unit_price.value),
            amount=decimal_value(item.amount.value), page=anchor.page_number, evidence=anchor.evidence,
            confidence=anchor.confidence, field_metadata=item.model_dump(),
        ))
    for issue in issues:
        session.add(ValidationIssue(
            invoice_id=invoice.id, rule_code=issue.code, field=issue.field or "extraction",
            severity="warning", message=MESSAGES[issue.code],
        ))
    session.add(ProcessingEvent(
        document_id=document_id, job_id=job_id, event_type="invoice_extracted", details={
            "invoice_id": invoice.id, "extractor": extractor, "issue_count": len(issues),
        },
    ))
    session.flush()
    refresh_group(session, invoice, settings)
    return read_record(session, invoice)


def may_replace(session: Session, invoice: Invoice | None, lease: Lease | None) -> bool:
    if invoice is None or lease is None or not lease.reprocess:
        return False
    corrected = session.scalar(select(Correction.id).where(Correction.invoice_id == invoice.id).limit(1))
    reviewed = session.scalar(select(AuditLog.id).where(
        AuditLog.entity_type == "invoice", AuditLog.entity_id == str(invoice.id),
        AuditLog.action == "reviewed",
    ).limit(1))
    return corrected is None and reviewed is None


def extract_document(
    sessions: sessionmaker[Session], settings: Settings, document_id: UUID, start_page: int,
    client: LLMClient | None = None, *, lease: Lease | None = None,
) -> ExtractionRecord:
    with sessions.begin() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise ExtractionError("DOCUMENT_NOT_FOUND")
        existing = find_invoice(session, document_id, start_page)
        if existing is not None and not may_replace(session, existing, lease):
            return read_record(session, existing)
        if document.status not in {"parsed", "partial", "extracted"}:
            raise ExtractionError("DOCUMENT_NOT_PARSED")
        pages, clipped = load_segment(session, document, start_page, settings)

    data, issues, extractor, model = run_extractor(pages, settings, client)
    if clipped:
        issues.append(ExtractionIssue(code="SEGMENT_LIMIT"))

    with sessions.begin() as session:
        if lease is not None:
            assert_lease(session, lease)
        # Serialize writes for this document before checking for an existing segment again.
        updated = session.execute(update(Document).where(Document.id == document_id)
                                  .values(updated_at=Document.updated_at))
        if not updated.rowcount:
            raise ExtractionError("DOCUMENT_NOT_FOUND")
        existing = find_invoice(session, document_id, start_page)
        if existing is not None and not may_replace(session, existing, lease):
            return read_record(session, existing)
        return store_record(session, document_id, start_page, pages, data, issues, extractor, model, settings,
                            existing=existing, job_id=lease.job_id if lease else None)
