import asyncio
from datetime import date
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL

from app.config import Settings
from app.main import create_app
from app.models import Document, Invoice, Page


def test_authenticated_keyword_search_and_reconciliation(tmp_path: Path) -> None:
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "discovery.sqlite3"))
    app = create_app(Settings(_env_file=None, database_url=url.render_as_string(),
                              admin_api_key="test-only", validation_money_tolerances={}))
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with app.state.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0002")
        with app.state.sessions.begin() as session:
            ids = []
            for index, currency in enumerate(("BDT", "BDT", "USD"), 1):
                doc = Document(sha256=str(index) * 64, original_filename=f"Batch-{index}.pdf",
                               stored_path=f"/private/{index}.pdf", mime_type="application/pdf",
                               extension=".pdf", size_bytes=12, status="extracted")
                session.add(doc)
                session.flush()
                session.add(Page(document_id=doc.id, page_number=1,
                                 extraction_method="digital", extracted_text="Paper shipment", char_count=14))
                invoice = Invoice(document_id=doc.id, invoice_number="INV-1", supplier="Example Supplies",
                                  invoice_date=date(2026, 5, 13), currency=currency,
                                  total=Decimal("100.00") + (Decimal("0.01") if index == 2 else Decimal(0)),
                                  extractor="rules")
                session.add(invoice)
                session.flush()
                ids.append(invoice.id)
        with app.state.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
            command.check(config)
        first, second, third = ids

        async def verify() -> None:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
                assert (await client.get("/api/v1/search", params={"q": "paper"})).status_code == 401
                client.headers["Authorization"] = "Bearer test-only"
                page = (await client.get("/api/v1/search", params={"q": "paper", "page_size": 2})).json()
                assert page["total"] == 3 and len(page["items"]) == 2
                assert "stored_path" not in page["items"][0]
                assert (await client.get("/api/v1/search", params={"q": "Batch-1"})).json()["total"] == 1
                assert (await client.get("/api/v1/search", params={"q": 'paper "* OR'})).json()["total"] == 0
                matches = await client.post("/api/v1/reconciliation", json={
                    "left_invoice_id": first, "right_invoice_id": second,
                })
                assert matches.json()["status"] == "match"
                mismatch = (await client.post("/api/v1/reconciliation", json={
                    "left_invoice_id": first, "right_invoice_id": third,
                })).json()
                total = next(row for row in mismatch["comparisons"] if row["field"] == "total")
                assert mismatch["status"] == "mismatch"
                assert total["status"] == "incomparable" and total["difference"] is None
                patched = await client.patch(f"/api/v1/invoices/{first}", json={
                    "actor": "Synthetic reviewer", "field": "supplier_name", "value": "Changed Supplier",
                })
                assert patched.status_code == 200, patched.text
                changed = (await client.get("/api/v1/search", params={
                    "q": "changed", "scope": "invoices",
                })).json()
                assert [row["invoice_id"] for row in changed["items"]] == [first]

        asyncio.run(verify())
    finally:
        app.state.engine.dispose()
