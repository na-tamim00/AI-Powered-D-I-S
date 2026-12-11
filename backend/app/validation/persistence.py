import unicodedata
from collections.abc import Iterator

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import Settings
from ..extraction.interpret import DIGITS
from ..extraction.schema import MAX_ITEMS
from ..models import Invoice, LineItem, Page, ValidationIssue
from ..models.base import utc_now
from .engine import review_status, validate_invoice
from .source import inspect_source

MANAGED_RULES = frozenset({
    "MISSING_REQUIRED", "MISSING_OPTIONAL", "SUBTOTAL_MISMATCH", "TOTAL_MISMATCH",
    "LINE_MATH", "DUPLICATE_INVOICE", "LOW_CONFIDENCE", "UNGROUNDED_VALUE",
    "BAD_DATE", "BAD_CURRENCY", "OCR_QUALITY",
})


def duplicate_key(supplier: str | None, number: str | None) -> tuple[str, str] | None:
    if not supplier or not number:
        return None
    name = " ".join(unicodedata.normalize("NFKC", supplier).casefold().split())
    identifier = "".join(unicodedata.normalize("NFKC", number).translate(DIGITS).casefold().split())
    return (name, identifier) if name and identifier else None


def matching_ids(session: Session, key: tuple[str, str] | None) -> set[int]:
    if key is None:
        return set()
    candidates = session.execute(select(Invoice.id, Invoice.supplier, Invoice.invoice_number).where(
        Invoice.supplier.is_not(None), Invoice.invoice_number.is_not(None),
    ).execution_options(yield_per=200))
    return {identifier for identifier, supplier, number in candidates if duplicate_key(supplier, number) == key}


def source_texts(session: Session, invoice: Invoice, settings: Settings) -> Iterator[str]:
    remaining = settings.extraction_max_chars
    for number in range(invoice.segment_start_page or 1, (invoice.segment_end_page or 0) + 1):
        text = session.scalar(select(func.substr(Page.extracted_text, 1, remaining + 1)).where(
            Page.document_id == invoice.document_id, Page.page_number == number,
            Page.extraction_method != "failed",
        ))
        if text is None:
            continue
        if len(text) > remaining:
            yield text[:remaining].rpartition("\n")[0]
            return
        remaining -= len(text)
        yield text


def refresh_validation(session: Session, invoice: Invoice, settings: Settings, *, duplicate: bool) -> None:
    items = list(session.scalars(select(LineItem).where(
        LineItem.invoice_id == invoice.id,
    ).order_by(LineItem.position)))
    active = list(session.scalars(select(ValidationIssue).where(
        ValidationIssue.invoice_id == invoice.id, ValidationIssue.resolved.is_(False),
    ).order_by(ValidationIssue.id)))
    facts = inspect_source(source_texts(session, invoice, settings))
    facts.incomplete_segment = len(items) >= MAX_ITEMS or any(issue.rule_code == "SEGMENT_LIMIT" for issue in active)
    facts.grounding_failures = tuple(issue.field or "extraction" for issue in active
                                    if issue.rule_code == "UNGROUNDED_VALUE")
    facts.ambiguous_date |= any(issue.rule_code == "AMBIGUOUS_DATE" for issue in active)
    facts.ocr_pages = dict(session.execute(select(Page.page_number, Page.ocr_confidence).where(
        Page.document_id == invoice.document_id,
        Page.page_number.between(invoice.segment_start_page or 1, invoice.segment_end_page or 0),
        Page.extraction_method == "ocr",
    )).all())
    findings = validate_invoice(invoice, items, facts, settings, duplicate=duplicate)
    current: dict[tuple[str, str | None], ValidationIssue] = {}
    desired = {(item.code, item.field): item for item in findings}
    for existing in active:
        if existing.rule_code not in MANAGED_RULES:
            continue
        key = (existing.rule_code, existing.field)
        if key in desired and key not in current:
            current[key] = existing
        else:
            existing.resolved = True
            existing.resolved_at = utc_now()
    for key, item in desired.items():
        stored = current.get(key)
        if stored is None:
            stored = ValidationIssue(invoice_id=invoice.id, rule_code=item.code, field=item.field)
            session.add(stored)
        stored.message = item.message
        stored.severity = item.severity
        stored.expected = item.expected
        stored.actual = item.actual

    state = review_status(findings)
    if any(issue.rule_code not in MANAGED_RULES and issue.severity != "info" for issue in active):
        state = "needs_review"
    invoice.review_status = state


def refresh_group(
    session: Session, invoice: Invoice, settings: Settings,
    previous_key: tuple[str, str] | None = None,
) -> None:
    new_key = duplicate_key(invoice.supplier, invoice.invoice_number)
    new_group = matching_ids(session, new_key)
    old_group = matching_ids(session, previous_key) if previous_key and previous_key != new_key else set()
    for identifier in sorted(new_group | old_group | {invoice.id}):
        member = invoice if identifier == invoice.id else session.get_one(Invoice, identifier)
        group = new_group if identifier in new_group else old_group if identifier in old_group else set()
        refresh_validation(session, member, settings, duplicate=len(group) > 1)
    session.flush()
