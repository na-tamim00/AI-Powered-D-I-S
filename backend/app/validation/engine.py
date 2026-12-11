from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Literal

from iso4217 import Currency

from ..config import Settings
from ..models import Invoice, LineItem

REQUIRED = {
    "invoice_number": "invoice_number", "invoice_date": "invoice_date",
    "supplier_name": "supplier", "total": "total", "currency": "currency",
}
OPTIONAL = {"customer_name": "customer", "tax": "tax"}


@dataclass(frozen=True)
class Finding:
    code: str
    severity: Literal["error", "warning", "info"]
    field: str
    message: str
    expected: str | None = None
    actual: str | None = None


@dataclass
class SourceFacts:
    currency_codes: set[str] = field(default_factory=set)
    invalid_currency: bool = False
    invalid_date: bool = False
    ambiguous_date: bool = False
    tax_mode: Literal["inclusive", "exclusive", "unspecified", "conflicting"] = "unspecified"
    discount: Decimal | None = None
    charge: Decimal | None = None
    unsupported_adjustment: bool = False
    incomplete_segment: bool = False
    ocr_pages: dict[int, float | None] = field(default_factory=dict)
    grounding_failures: tuple[str, ...] = ()


def minor_exponent(code: str | None) -> int | None:
    return Currency.__members__[code].exponent if code in Currency.__members__ else None


def review_status(findings: list[Finding]) -> str:
    return "needs_review" if any(item.severity != "info" for item in findings) else "ready"


def mismatch(
    code: str, field_name: str, message: str, expected: Decimal, actual: Decimal, tolerance: Decimal,
) -> Finding | None:
    if abs(expected - actual) > tolerance:
        return Finding(code, "error", field_name, message, str(expected), str(actual))
    return None


def validate_invoice(
    invoice: Invoice, items: list[LineItem], source: SourceFacts, settings: Settings, *,
    duplicate: bool = False,
) -> list[Finding]:
    findings = []
    for name, attr in REQUIRED.items():
        value = getattr(invoice, attr)
        if value is None or (isinstance(value, str) and not value.strip()):
            findings.append(Finding("MISSING_REQUIRED", "error", name, "Required field is missing."))
            continue
        metadata = (invoice.field_metadata or {}).get(name, {})
        confidence = metadata.get("confidence")
        if (metadata.get("origin") != "manual" and isinstance(confidence, (int, float))
                and confidence < settings.validation_confidence_threshold):
            findings.append(Finding("LOW_CONFIDENCE", "warning", name,
                                    "Critical field is below the configured confidence threshold."))

    for name, attr in OPTIONAL.items():
        if getattr(invoice, attr) is None:
            findings.append(Finding("MISSING_OPTIONAL", "info", name, "Optional field is missing."))
    if not items or all(not any(value is not None for value in (
            item.description, item.quantity, item.unit_price, item.amount)) for item in items):
        findings.append(Finding("MISSING_OPTIONAL", "info", "line_items", "Line items are missing."))

    if duplicate:
        findings.append(Finding("DUPLICATE_INVOICE", "warning", "invoice_number",
                                "Another invoice has the same normalized supplier and invoice number."))
    for name in sorted(set(source.grounding_failures)):
        findings.append(Finding("UNGROUNDED_VALUE", "warning", name,
                                "The proposed value is unsupported by evidence on the cited page."))
    manual_date = (invoice.field_metadata or {}).get("invoice_date", {}).get("origin") == "manual"
    if (source.ambiguous_date or source.invalid_date) and not (manual_date and invoice.invoice_date):
        reason = ("The source date has multiple valid day/month interpretations." if source.ambiguous_date
                  else "The labeled source date is invalid or unsupported.")
        findings.append(Finding("BAD_DATE", "error", "invoice_date", reason))

    for page, confidence in sorted(source.ocr_pages.items()):
        if confidence is None or confidence < settings.validation_ocr_threshold:
            findings.append(Finding("OCR_QUALITY", "warning", f"pages.{page}",
                                    "OCR returned no scored words or scored below the configured threshold."))

    codes = source.currency_codes | ({invoice.currency} if invoice.currency else set())
    exponent = minor_exponent(invoice.currency)
    bad_currency = source.invalid_currency or len(codes) > 1 or (
        invoice.currency is not None and exponent is None
    )
    if bad_currency:
        findings.append(Finding("BAD_CURRENCY", "error", "currency",
                                "Currency evidence contains an unknown code or conflicting currencies."))
    if not bad_currency and exponent is not None:
        override = settings.validation_money_tolerances.get(invoice.currency)
        tolerance = Decimal(override) if override is not None else Decimal(f"1e-{exponent}")
        # Source fields are at most 240 characters. This covers products and sums exactly.
        with localcontext(prec=1100):
            findings.extend(arithmetic(invoice, items, source, tolerance))
    return findings


def arithmetic(
    invoice: Invoice, items: list[LineItem], source: SourceFacts, tolerance: Decimal,
) -> list[Finding]:
    results: list[Finding | None] = []
    for item in items:
        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            results.append(mismatch("LINE_MATH", f"line_items.{item.position}.amount",
                                    "Quantity multiplied by unit price differs from the stated line amount.",
                                    item.quantity * item.unit_price, item.amount, tolerance))
    amounts = [item.amount for item in items if item.amount is not None]
    if (not source.incomplete_segment and invoice.subtotal is not None
            and amounts and len(amounts) == len(items)):
        results.append(mismatch("SUBTOTAL_MISMATCH", "subtotal",
                                "The complete sum of line amounts differs from the stated subtotal.",
                                sum(amounts, Decimal(0)), invoice.subtotal, tolerance))

    subtotal, tax, total = invoice.subtotal, invoice.tax, invoice.total
    if (subtotal is not None and total is not None and not source.unsupported_adjustment
            and source.tax_mode != "conflicting" and not source.incomplete_segment):
        # Unmarked adjustments are magnitudes. An explicit minus sign supplies direction.
        direction = -1 if subtotal < 0 else 1
        discount_delta = (source.discount if source.discount is not None and source.discount < 0
                          else -direction * source.discount if source.discount is not None else Decimal(0))
        charge_delta = (source.charge if source.charge is not None and source.charge < 0
                        else direction * source.charge if source.charge is not None else Decimal(0))
        base = subtotal + discount_delta + charge_delta
        if source.tax_mode == "inclusive":
            candidates = [base]
        elif tax is None:
            candidates = []
        elif source.tax_mode == "exclusive":
            candidates = [base + tax]
        else:
            # With an unstated convention, either tax presentation may be legitimate.
            candidates = [base + tax, base]
        if candidates and all(abs(expected - total) > tolerance for expected in candidates):
            results.append(Finding("TOTAL_MISMATCH", "error", "total",
                                   "The stated total differs from every supported subtotal, tax and adjustment calculation.",
                                   " or ".join(map(str, dict.fromkeys(candidates))), str(total)))
    return [result for result in results if result is not None]
