from collections import defaultdict
from decimal import Decimal, localcontext

from ..config import Settings
from ..models import Invoice
from ..validation.engine import minor_exponent
from ..validation.persistence import duplicate_key
from .parse import Ledger, LedgerRow
from .schema import AMOUNTS, FIELDS, Difference, LedgerReport, Record


def identity(field: str, value: object) -> str | None:
    if value is None or not str(value).strip():
        return None
    key = duplicate_key(str(value), "_") if field == "supplier" else duplicate_key("_", str(value))
    return key[0 if field == "supplier" else 1] if key else None


def ref(value: object) -> str | None:
    return identity("invoice_number", value)


def context(supplier: object, date: object) -> tuple[str, object] | None:
    name = identity("supplier", supplier)
    return (name, date) if name and date else None


def show(value: object) -> str | None:
    return str(value) if value is not None else None


def compare(
    invoice: Invoice, row: LedgerRow, ledger: Ledger, settings: Settings, conflicting_document: bool,
) -> list[Difference]:
    result = []
    currency = invoice.currency
    exponent = minor_exponent(currency)
    comparable = (
        not conflicting_document and exponent is not None and row.values.get("currency") == currency
    )
    override = settings.validation_money_tolerances.get(currency) if currency is not None else None
    tolerance = Decimal(override) if override is not None else Decimal(f"1e-{exponent}") if exponent is not None else None
    for field in FIELDS:
        if field not in ledger.mapping:
            continue
        left = invoice.invoice_date if field == "date" else getattr(invoice, field)
        right = row.values.get(field)
        values = {"field": field, "document_value": show(left), "ledger_value": row.raw.get(field)}
        if field in row.invalid:
            result.append(Difference(**values, status="invalid"))
        elif field == "currency" and conflicting_document:
            result.append(Difference(**values, status="incomparable"))
        elif left is None or right is None:
            if (left is not None or right is not None or field in {"currency", "total"}):
                result.append(Difference(**values, status="missing"))
        elif field in AMOUNTS:
            if not comparable or tolerance is None:
                result.append(Difference(**values, status="incomparable"))
                continue
            assert isinstance(left, Decimal) and isinstance(right, Decimal)
            with localcontext(prec=1100):
                delta = left - right
                differs = abs(delta) > tolerance
            if differs:
                result.append(Difference(**values, status="mismatch",
                                         difference=str(delta), tolerance=str(tolerance)))
        elif field in {"supplier", "invoice_number"}:
            if identity(field, left) != identity(field, right):
                result.append(Difference(**values, status="mismatch"))
        elif left != right:
            result.append(Difference(**values, status="mismatch"))
    return result


def reconcile_ledger(
    invoices: list[Invoice], ledger: Ledger, sheet_page: int, settings: Settings,
    currency_conflicts: set[int],
) -> LedgerReport:
    docs = {invoice.id: invoice for invoice in invoices}
    rows = {row.number: row for row in ledger.rows}
    doc_refs: dict[str, list[int]] = defaultdict(list)
    row_refs: dict[str, list[int]] = defaultdict(list)
    for invoice in invoices:
        if key := ref(invoice.invoice_number):
            doc_refs[key].append(invoice.id)
    for row in ledger.rows:
        if key := ref(row.values.get("invoice_number")):
            row_refs[key].append(row.number)

    records = []
    used_docs: set[int] = set()
    used_rows: set[int] = set()

    def pair(doc_id: int, row_id: int, method: str) -> None:
        doc, row = docs[doc_id], rows[row_id]
        differences = compare(doc, row, ledger, settings, doc.id in currency_conflicts)
        records.append(Record(
            status="mismatch" if differences else "matched", invoice_id=doc.id,
            invoice_number=doc.invoice_number or row.raw.get("invoice_number"), ledger_row=row.number,
            match_method=method, differences=differences,
        ))
        used_docs.add(doc_id)
        used_rows.add(row_id)

    for key in sorted(doc_refs.keys() | row_refs.keys()):
        doc_ids, row_ids = doc_refs.get(key, []), row_refs.get(key, [])
        if len(doc_ids) > 1 or len(row_ids) > 1:
            reason = ("duplicate-ledger-invoice-number" if len(row_ids) > 1
                      else "duplicate-document-invoice-number")
            for doc_id in doc_ids:
                records.append(Record(status="mismatch", invoice_id=doc_id,
                                      invoice_number=docs[doc_id].invoice_number, reason=reason))
                used_docs.add(doc_id)
            for row_id in row_ids:
                records.append(Record(status="mismatch", ledger_row=row_id,
                                      invoice_number=rows[row_id].raw.get("invoice_number"), reason=reason))
                used_rows.add(row_id)
        elif doc_ids and row_ids:
            pair(doc_ids[0], row_ids[0], "invoice_number")

    doc_contexts: dict[tuple[str, object], list[int]] = defaultdict(list)
    row_contexts: dict[tuple[str, object], list[int]] = defaultdict(list)
    for doc in invoices:
        if doc.id not in used_docs and (key := context(doc.supplier, doc.invoice_date)):
            doc_contexts[key].append(doc.id)
    for row in ledger.rows:
        if row.number not in used_rows and (key := context(row.values.get("supplier"), row.values.get("date"))):
            row_contexts[key].append(row.number)
    for key, doc_ids in doc_contexts.items():
        row_ids = row_contexts.get(key, [])
        if len(doc_ids) != 1 or len(row_ids) != 1:
            continue
        doc_id, row_id = doc_ids[0], row_ids[0]
        if not ref(docs[doc_id].invoice_number) or not ref(rows[row_id].values.get("invoice_number")):
            pair(doc_id, row_id, "supplier_date")

    records.extend(Record(status="missing-in-ledger", invoice_id=doc.id, invoice_number=doc.invoice_number)
                   for doc in invoices if doc.id not in used_docs)
    records.extend(Record(status="missing-in-document", ledger_row=row.number,
                          invoice_number=row.raw.get("invoice_number"))
                   for row in ledger.rows if row.number not in used_rows)
    counts = {"matched": 0, "mismatch": 0, "missing-in-document": 0, "missing-in-ledger": 0}
    for record in records:
        counts[record.status] += 1
    return LedgerReport(sheet_name=ledger.sheet_name, sheet_page=sheet_page, header_row=ledger.header_row,
                        mapping=ledger.mapping, counts=counts, records=records)
