import asyncio
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import URL, select

from app.config import Settings
from app.extraction.providers import GeminiClient
from app.main import create_app
from app.models import AuditLog, Document, Invoice, LineItem, Page, ValidationIssue
from app.validation.engine import SourceFacts, review_status, validate_invoice
from app.validation.source import inspect_source

SETTINGS = Settings(_env_file=None, extraction_provider="rules", validation_confidence_threshold=0.7,
                    validation_ocr_threshold=0.65, validation_money_tolerances={})


def fixture_invoice() -> Invoice:
    from datetime import date

    return Invoice(
        invoice_number="INV-42", invoice_date=date(2026, 5, 13), supplier="Example",
        customer="Buyer", subtotal=Decimal("100"), tax=Decimal("5"), total=Decimal("105"),
        currency="USD", field_metadata={"total": {"confidence": 0.9}}, extractor="rules",
    )


def fixture_item() -> LineItem:
    return LineItem(position=1, description="Paper", quantity=Decimal("2"),
                    unit_price=Decimal("50"), amount=Decimal("100"))


def test_clean_invoice_passes_every_rule() -> None:
    results = validate_invoice(fixture_invoice(), [fixture_item()],
                               SourceFacts(ocr_pages={1: 0.95}), SETTINGS)
    assert results == []
    assert review_status(results) == "ready"


@pytest.mark.parametrize(("attribute", "field"), [
    ("invoice_number", "invoice_number"), ("invoice_date", "invoice_date"),
    ("supplier", "supplier_name"), ("total", "total"), ("currency", "currency"),
])
def test_required_fields(attribute: str, field: str) -> None:
    invoice = fixture_invoice()
    setattr(invoice, attribute, None)
    assert ("MISSING_REQUIRED", field) in {
        (item.code, item.field)
        for item in validate_invoice(invoice, [fixture_item()], SourceFacts(), SETTINGS)
    }


def test_optional_info_does_not_block_review_or_invent_tax() -> None:
    invoice = fixture_invoice()
    invoice.customer = invoice.tax = None
    findings = validate_invoice(invoice, [], SourceFacts(), SETTINGS)
    assert {(issue.code, issue.field) for issue in findings} == {
        ("MISSING_OPTIONAL", "customer_name"), ("MISSING_OPTIONAL", "tax"),
        ("MISSING_OPTIONAL", "line_items"),
    }
    assert review_status(findings) == "ready"


def test_subtotal_total_and_line_math_mismatch() -> None:
    invoice = fixture_invoice()
    invoice.total = Decimal("113")
    item = fixture_item()
    item.amount = Decimal("95")
    results = validate_invoice(invoice, [item], SourceFacts(tax_mode="exclusive"), SETTINGS)
    assert [(issue.code, issue.expected, issue.actual) for issue in results] == [
        ("LINE_MATH", "100", "95"), ("SUBTOTAL_MISMATCH", "95", "100"),
        ("TOTAL_MISMATCH", "105", "113"),
    ]
    assert review_status(results) == "needs_review"


@pytest.mark.parametrize(("currency", "delta", "allowed"), [
    ("USD", "0.010", True), ("USD", "0.0100001", False),
    ("JPY", "0.999", True), ("JPY", "1.001", False),
    ("BHD", "0.001", True), ("BHD", "0.0011", False),
])
def test_currency_decimal_boundaries(currency: str, delta: str, allowed: bool) -> None:
    invoice = fixture_invoice()
    invoice.currency = currency
    invoice.total += Decimal(delta)
    findings = validate_invoice(invoice, [fixture_item()], SourceFacts(tax_mode="exclusive"), SETTINGS)
    assert ("TOTAL_MISMATCH" not in {item.code for item in findings}) is allowed


def test_override_tolerance_and_exact_fraction() -> None:
    invoice = fixture_invoice()
    invoice.subtotal = Decimal("0.30")
    invoice.tax = Decimal("0.10")
    invoice.total = Decimal("0.40")
    item = LineItem(position=1, amount=Decimal("0.30"), quantity=Decimal("3"),
                    unit_price=Decimal("0.10"), description="Test")
    settings = SETTINGS.model_copy(update={"validation_money_tolerances": {"USD": "0"}})
    assert not validate_invoice(invoice, [item], SourceFacts(tax_mode="exclusive"), settings)
    invoice.total = Decimal("0.40000000000000000000001")
    assert validate_invoice(invoice, [item], SourceFacts(tax_mode="exclusive"), settings)[0].code == (
        "TOTAL_MISMATCH"
    )


def test_explicit_adjustments_and_tax_conventions() -> None:
    invoice = fixture_invoice()
    invoice.total = Decimal("98")
    text = "Discount: USD 10\nShipping charge: USD 3\nAmounts excluding tax"
    assert not validate_invoice(invoice, [fixture_item()], inspect_source([text]), SETTINGS)
    invoice.total = Decimal("93")
    assert not validate_invoice(invoice, [fixture_item()],
                                inspect_source([text.replace("excluding", "including")]), SETTINGS)
    assert validate_invoice(invoice, [fixture_item()], inspect_source([text]), SETTINGS)[0].code == (
        "TOTAL_MISMATCH"
    )
    assert not validate_invoice(invoice, [fixture_item()],
                                inspect_source([text + "\nRounding: 0.50"]), SETTINGS)


def test_negative_credit_note_is_valid() -> None:
    invoice = fixture_invoice()
    invoice.subtotal, invoice.tax, invoice.total = map(Decimal, ("-100", "-5", "-98"))
    item = fixture_item()
    item.quantity, item.amount = Decimal("-2"), Decimal("-100")
    source = inspect_source(["Credit note\nDiscount: 10\nShipping charge: 3\nExcluding tax"])
    assert not validate_invoice(invoice, [item], source, SETTINGS)


@pytest.mark.parametrize("text", [
    "Subtotal: EUR 100\nTotal: USD 999", "Currency: ZZZ",
    "Item | Qty | Rate | Amount\nPaper | 1 | EUR 7 | EUR 7",
], ids=["conflicting-headers", "unknown", "conflicting-line-currency"])
def test_bad_currency_suppresses_incomparable_money_math(text: str) -> None:
    invoice = fixture_invoice()
    invoice.total = Decimal("999")
    item = fixture_item()
    item.amount = Decimal("7")
    findings = validate_invoice(invoice, [item], inspect_source([text]), SETTINGS)
    assert [issue.code for issue in findings] == ["BAD_CURRENCY"]


def test_low_confidence_grounding_and_ocr_quality() -> None:
    invoice = fixture_invoice()
    invoice.field_metadata = {"total": {"confidence": 0.69}}
    facts = SourceFacts(grounding_failures=("supplier_name",), ocr_pages={1: 0.65, 2: None, 3: 0.64})
    results = validate_invoice(invoice, [fixture_item()], facts, SETTINGS)
    assert {(issue.code, issue.field) for issue in results} == {
        ("LOW_CONFIDENCE", "total"), ("UNGROUNDED_VALUE", "supplier_name"),
        ("OCR_QUALITY", "pages.2"), ("OCR_QUALITY", "pages.3"),
    }


@pytest.mark.parametrize("text", ["Invoice Date: 03/04/2026", "Invoice Date: 2026-02-31"])
def test_bad_dates_are_detected_independently_of_missing_date(text: str) -> None:
    invoice = fixture_invoice()
    invoice.invoice_date = None
    results = validate_invoice(invoice, [fixture_item()], inspect_source([text]), SETTINGS)
    assert {issue.code for issue in results} == {"BAD_DATE", "MISSING_REQUIRED"}


def test_incomplete_segment_skips_header_reconciliation() -> None:
    invoice = fixture_invoice()
    invoice.total = Decimal("800")
    item = fixture_item()
    item.amount = Decimal("25")
    results = validate_invoice(invoice, [item], SourceFacts(incomplete_segment=True), SETTINGS)
    assert [issue.code for issue in results] == ["LINE_MATH"]


def test_corrections_revalidate_and_resolve_duplicate_across_batches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_provider(*args, **kwargs):
        raise AssertionError("Validation must stay offline.")

    monkeypatch.setattr(GeminiClient, "extract", no_provider)
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "validation.sqlite3"))
    settings = SETTINGS.model_copy(update={"database_url": SecretStr(url.render_as_string()),
                                           "admin_api_key": SecretStr("test-admin-token")})
    app = create_app(settings)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with app.state.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        docs = []
        with app.state.sessions.begin() as session:
            for index, supplier in enumerate(("Example Supplies", "example   supplies"), 1):
                record = Document(sha256=str(index) * 64, original_filename=f"{index}.pdf",
                                  stored_path=f"{index}.pdf", mime_type="application/pdf", extension=".pdf",
                                  batch_id=uuid4(), size_bytes=42, status="parsed", page_count=1, pages_done=1)
                session.add(record)
                session.flush()
                docs.append(record.id)
                text = (
                    f"Invoice No: INV-42\nInvoice Date: 2026-05-13\nSupplier: {supplier}\n"
                    "Subtotal: USD 100.00\nTax: USD 5.00\nTotal: USD 113.00\n"
                    "Description | Qty | Rate | Amount\nPaper | 2 | 50.00 | 100.00"
                )
                session.add(Page(document_id=record.id, page_number=1, extraction_method="digital",
                                 extracted_text=text, char_count=len(text)))

        async def verify() -> None:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": "Bearer test-admin-token"}) as client:
                first, second = [
                    (await client.post(f"/api/v1/documents/{doc}/extract")).json() for doc in docs
                ]
                assert second["review_status"] == "needs_review"
                assert {issue["code"] for issue in second["issues"]} >= {"DUPLICATE_INVOICE", "TOTAL_MISMATCH"}
                peer = (await client.get(f"/api/v1/documents/{docs[0]}/extraction")).json()
                assert "DUPLICATE_INVOICE" in {issue["code"] for issue in peer["issues"]}
                path = f"/api/v1/invoices/{second['invoice_id']}/corrections"
                invalid = await client.post(path, json={"field": "total", "value": 105.0, "actor": "Reviewer"})
                assert invalid.status_code == 422
                for field, value in (("invoice_number", "INV-43"), ("total", "105.00")):
                    response = await client.post(path, json={"field": field, "value": value, "actor": "Reviewer"})
                    assert response.status_code == 200, response.text
                updated = response.json()
                assert updated["review_status"] == "ready"
                assert updated["extraction"]["total"]["value"] == "105.00"
                assert updated["extraction"]["total"]["evidence"] is None
                assert updated["manual_fields"] == ["invoice_number", "total"]
                assert {issue["code"] for issue in updated["issues"]} == {"MISSING_OPTIONAL"}
                repeated = await client.post(f"/api/v1/invoices/{second['invoice_id']}/validate")
                assert repeated.json() == updated
                peer = (await client.get(f"/api/v1/documents/{docs[0]}/extraction")).json()
                assert "DUPLICATE_INVOICE" not in {issue["code"] for issue in peer["issues"]}
                history = (await client.get(path)).json()
                assert [entry["old_value"] for entry in history] == ["INV-42", "113.00"]
                assert [entry["new_value"] for entry in history] == ["INV-43", "105.00"]
                assert history[1]["actor"] == "Reviewer"
                assert first["invoice_id"] != updated["invoice_id"]

        asyncio.run(verify())
        with app.state.sessions.begin() as session:
            audit = list(session.scalars(select(AuditLog).order_by(AuditLog.id)))
            assert [event.action for event in audit] == ["field_corrected", "field_corrected"]
            resolved = session.scalars(select(ValidationIssue).where(
                ValidationIssue.rule_code == "TOTAL_MISMATCH", ValidationIssue.resolved.is_(True),
            )).one()
            assert resolved.resolved_at is not None
            invoice = session.get_one(Invoice, int(audit[-1].entity_id))
            assert invoice.field_metadata["total"]["original"]["evidence"] == "Total: USD 113.00"
    finally:
        app.state.engine.dispose()
