from decimal import Decimal, localcontext
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..extraction.schema import StrictModel
from ..models import Invoice, ValidationIssue
from ..validation.engine import minor_exponent
from ..validation.persistence import duplicate_key


class ReconcileInput(StrictModel):
    left_invoice_id: int = Field(gt=0)
    right_invoice_id: int = Field(gt=0)


class Comparison(BaseModel):
    field: str
    status: Literal["match", "mismatch", "missing", "incomparable"]
    left: str | None
    right: str | None
    difference: str | None = None
    tolerance: str | None = None


def display(value: object) -> str | None:
    return None if value is None else str(value)


def reconcile(session: Session, left: Invoice, right: Invoice, settings: Settings) -> dict:
    result = []
    bad_currency = session.scalar(select(ValidationIssue.id).where(
        ValidationIssue.invoice_id.in_([left.id, right.id]),
        ValidationIssue.rule_code == "BAD_CURRENCY", ValidationIssue.resolved.is_(False),
    ).limit(1))
    exponent = minor_exponent(left.currency)
    same_currency = left.currency == right.currency and exponent is not None and bad_currency is None
    identifiers = [duplicate_key(invoice.supplier or "_", invoice.invoice_number or "_")
                   for invoice in (left, right)]
    for field in ("invoice_number", "supplier", "invoice_date", "currency", "subtotal", "tax", "total"):
        a, b = getattr(left, field), getattr(right, field)
        values = {"field": field, "left": display(a), "right": display(b)}
        if a is None or b is None:
            result.append(Comparison(**values, status="missing"))
        elif field in {"subtotal", "tax", "total"}:
            if not same_currency:
                result.append(Comparison(**values, status="incomparable"))
                continue
            override = settings.validation_money_tolerances.get(left.currency)
            tolerance = Decimal(override) if override is not None else Decimal(f"1e-{exponent}")
            with localcontext(prec=1100):
                delta = a - b
                status = "match" if abs(delta) <= tolerance else "mismatch"
            result.append(Comparison(**values, status=status, difference=str(delta), tolerance=str(tolerance)))
        else:
            if field in {"supplier", "invoice_number"} and all(identifiers):
                position = 0 if field == "supplier" else 1
                equal = identifiers[0][position] == identifiers[1][position]
            else:
                equal = a == b and (field != "currency" or same_currency)
            result.append(Comparison(**values, status="match" if equal else "mismatch"))

    required = {"invoice_number", "supplier", "invoice_date", "currency", "total"}
    statuses = {item.status for item in result if item.field in required or item.status != "missing"}
    overall = ("mismatch" if "mismatch" in statuses else
               "incomplete" if statuses & {"missing", "incomparable"} else "match")
    return {"status": overall, "left_invoice_id": left.id, "right_invoice_id": right.id,
            "comparisons": result}
