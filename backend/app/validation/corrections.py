import re
from datetime import date
from decimal import Decimal
from typing import Any

from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..config import Settings
from ..extraction.schema import ExtractedField, StrictModel
from ..models import AuditLog, Correction, Invoice, LineItem, ValidationIssue
from ..models.base import utc_now
from .engine import minor_exponent
from .persistence import duplicate_key, refresh_group

HEADER = {
    "invoice_number": "invoice_number", "invoice_date": "invoice_date", "supplier_name": "supplier",
    "customer_name": "customer", "subtotal": "subtotal", "tax": "tax", "total": "total",
    "currency": "currency",
}
MONEY = {"subtotal", "tax", "total", "quantity", "unit_price", "amount"}
ITEM_FIELD = re.compile(r"line_items\.([1-9][0-9]{0,4})\.(description|quantity|unit_price|amount)")


class CorrectionError(Exception):
    """Safe correction error code."""


class CorrectionInput(StrictModel):
    field: str = Field(min_length=1, max_length=128)
    value: str | None = Field(max_length=240)
    actor: str = Field(min_length=1, max_length=128)


class CorrectionRecord(StrictModel):
    id: int
    field: str
    old_value: str | None
    new_value: str | None
    actor: str
    timestamp: str


def lock_invoice(session: Session, invoice_id: int) -> Invoice:
    result = session.execute(update(Invoice).where(Invoice.id == invoice_id)
                             .values(updated_at=Invoice.updated_at))
    if not result.rowcount:
        raise CorrectionError("INVOICE_NOT_FOUND")
    return session.get_one(Invoice, invoice_id)


def validated_value(field: str, value: str | None) -> str | date | Decimal | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        raise CorrectionError("INVALID_VALUE")
    if field in MONEY:
        if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", text):
            raise CorrectionError("INVALID_DECIMAL")
        return Decimal(text)
    if field == "invoice_date":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise CorrectionError("INVALID_DATE")
        try:
            return date.fromisoformat(text)
        except ValueError:
            raise CorrectionError("INVALID_DATE") from None
    if field == "currency":
        if minor_exponent(text.upper()) is None:
            raise CorrectionError("INVALID_CURRENCY")
        return text.upper()
    if field == "invoice_number" and len(text) > 128:
        raise CorrectionError("INVALID_VALUE")
    return text


def correction_target(
    session: Session, invoice: Invoice, name: str,
) -> tuple[Invoice | LineItem, str, str]:
    if name in HEADER:
        return invoice, name, HEADER[name]
    match = ITEM_FIELD.fullmatch(name)
    if not match:
        raise CorrectionError("UNSUPPORTED_FIELD")
    item = session.scalar(select(LineItem).where(
        LineItem.invoice_id == invoice.id, LineItem.position == int(match[1]),
    ))
    if item is None:
        raise CorrectionError("LINE_ITEM_NOT_FOUND")
    return item, match[2], match[2]


def field_value(row: Invoice | LineItem, attr: str) -> str | None:
    value = getattr(row, attr)
    return str(value) if value is not None else None


def apply_correction(
    session: Session, invoice_id: int, command: CorrectionInput, settings: Settings,
) -> Invoice:
    invoice = lock_invoice(session, invoice_id)
    actor = command.actor.strip()
    if not actor:
        raise CorrectionError("INVALID_ACTOR")
    row, name, attr = correction_target(session, invoice, command.field)
    value = validated_value(name, command.value)
    old = field_value(row, attr)
    new = str(value) if value is not None else None
    if old == new:
        return invoice

    old_key = duplicate_key(invoice.supplier, invoice.invoice_number)
    setattr(row, attr, value)
    metadata: dict[str, Any] = dict(row.field_metadata or {})
    previous = metadata.get(name, {})
    metadata[name] = {
        "value": new, "confidence": 0.0, "page_number": None, "evidence": None, "origin": "manual",
        "original": previous.get("original", previous),
    }
    row.field_metadata = metadata
    correction = Correction(invoice_id=invoice.id, field=command.field,
                            old_value=old, new_value=new, actor=actor)
    session.add(correction)
    for issue in session.scalars(select(ValidationIssue).where(
        ValidationIssue.invoice_id == invoice.id, ValidationIssue.field == command.field,
        ValidationIssue.rule_code.in_(("UNGROUNDED_VALUE", "AMBIGUOUS_DATE")),
        ValidationIssue.resolved.is_(False),
    )):
        if value is not None:
            issue.resolved = True
            issue.resolved_at = utc_now()
    session.flush()
    session.add(AuditLog(
        entity_type="invoice", entity_id=str(invoice.id), action="field_corrected", actor=actor,
        details={"field": command.field, "correction_id": correction.id},
    ))
    refresh_group(session, invoice, settings, previous_key=old_key)
    return invoice


def public_field(metadata: dict[str, Any], value: str | None) -> ExtractedField:
    return ExtractedField(
        value=value, confidence=metadata.get("confidence", 0.0),
        page_number=metadata.get("page_number"), evidence=metadata.get("evidence"),
    )
