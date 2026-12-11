import asyncio
import csv
from collections.abc import Iterator
from datetime import datetime
from io import BytesIO, StringIO
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import URL

from app.config import Settings
from app.ingestion.types import OcrResult
from app.ingestion.worker import drain_queue
from app.main import create_app

TOKEN = "ledger-synthetic-test"


@pytest.fixture
def app(tmp_path: Path) -> Iterator[FastAPI]:
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "ledger.sqlite3"))
    app = create_app(Settings(_env_file=None, database_url=url.render_as_string(),
                              upload_dir=tmp_path / "uploads", admin_api_key=TOKEN,
                              extraction_provider="rules", validation_money_tolerances={}))
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with app.state.engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield app
    finally:
        app.state.engine.dispose()


def invoice_pdf(number: str | None, total: str, currency: str = "BDT") -> bytes:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        reference = f"Invoice No: {number}\n" if number else ""
        page.insert_text((48, 65), reference + "Invoice Date: 2026-05-13\nSupplier: Example Supplies\n"
                         + f"Total: {currency} {total}")
        return pdf.tobytes()


async def prepare(app: FastAPI, client: AsyncClient, ledger: str | bytes,
                  documents: list[tuple[str | None, str]], filename: str = "ledger.csv") -> dict:
    upload = await client.post("/api/v1/documents", files=[
        ("files", (filename, ledger.encode() if isinstance(ledger, str) else ledger)),
        *(("files", (f"invoice-{index}.pdf", invoice_pdf(number, total)))
          for index, (number, total) in enumerate(documents)),
    ])
    assert upload.status_code == 200, upload.text
    files = upload.json()["files"]
    assert all(item["status"] == "queued" for item in files)
    assert drain_queue(app.state.settings, app.state.sessions, lambda _: OcrResult("", None)) == len(files)
    ids = []
    for item in files[1:]:
        response = await client.get(f"/api/v1/documents/{item['document_id']}/invoices")
        ids.append(response.json()[0]["invoice_id"])
    return {"ledger_document_id": files[0]["document_id"], "invoice_ids": ids}


def test_generated_ledger_discrepancies_and_csv(app: FastAPI) -> None:
    ledger = """CCY,Gross Amount,Vendor Name,Inv No,Document Date
BDT,100,Example Supplies,a,2026-05-13
BDT,123,Example Supplies,B,2026-05-13
USD,100,Example Supplies,D,2026-05-13
BDT,100,Example Supplies,DUP,2026-05-13
BDT,102,Example Supplies,DUP,2026-05-13
BDT,50,Example Supplies,=2+3,2026-05-13
"""
    async def verify():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            body = await prepare(app, client, ledger, [(name, "100") for name in ["A", "B", "C", "D", "DUP"]])
            response = await client.post("/api/v1/reconciliation/ledger", json=body)
            assert response.status_code == 200, response.text
            result = response.json()
            a, b, c, d, dup = body["invoice_ids"]
            oracle = {
                ("mismatch", b, 3), ("mismatch", d, 4), ("mismatch", dup, None),
                ("mismatch", None, 5), ("mismatch", None, 6),
                ("missing-in-document", None, 7), ("missing-in-ledger", c, None),
            }
            records = result["records"]
            actual = {(record["status"], record["invoice_id"], record["ledger_row"])
                      for record in records if record["status"] != "matched"}
            tp, fp, fn = len(actual & oracle), len(actual - oracle), len(oracle - actual)
            print(f"Synthetic discrepancy fixture: TP={tp}, FP={fp}, FN={fn}, precision={tp/(tp+fp):.3f}, recall={tp/(tp+fn):.3f}")
            assert actual == oracle
            assert result["counts"] == {"matched": 1, "mismatch": 5, "missing-in-document": 1, "missing-in-ledger": 1}
            assert any(record["invoice_id"] == a and record["status"] == "matched" for record in records)
            assert result["mapping"] == {"invoice_number": 4, "supplier": 3, "date": 5, "total": 2, "currency": 1}
            difference = next(record for record in records if record["invoice_id"] == b)["differences"][0]
            assert (difference["field"], difference["difference"], difference["tolerance"]) == ("total", "-23", "0.01")
            cross_currency = next(record for record in records if record["invoice_id"] == d)["differences"]
            assert any(item["field"] == "total" and item["status"] == "incomparable"
                       and item["difference"] is None for item in cross_currency)

            exported = await client.post("/api/v1/reconciliation/ledger?csv=true", json=body)
            assert exported.headers["content-disposition"] == 'attachment; filename="reconciliation.csv"'
            rows = list(csv.DictReader(StringIO(exported.content.decode("utf-8-sig"))))
            assert any(row["invoice_number"] == "'=2+3" for row in rows)
            assert any(row["tolerance"] == "0.01" and row["difference"] == "-23" for row in rows)
    asyncio.run(verify())


def test_ambiguous_mapping_and_cautious_fallback(app: FastAPI) -> None:
    async def verify():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            ledger = ("Invoice No,Reference,Vendor,Date,Total,Currency\n"
                      "CLEAR,IGNORE,Example Supplies,2026-05-13,100,BDT\n")
            request = await prepare(app, client, ledger, [(None, "100")])
            ambiguous = await client.post("/api/v1/reconciliation/ledger", json=request)
            assert ambiguous.status_code == 422
            assert ambiguous.json()["detail"] == {"code": "AMBIGUOUS_MAPPING", "fields": ["invoice_number"]}
            result = await client.post("/api/v1/reconciliation/ledger", json={
                **request, "mapping": {"invoice_number": 1},
            })
            assert result.status_code == 200, result.text
            record, = result.json()["records"]
            assert record["match_method"] == "supplier_date" and record["ledger_row"] == 2
    asyncio.run(verify())


def test_fallback_never_pairs_distinct_references(app: FastAPI) -> None:
    async def verify():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            ledger = "Invoice No,Vendor,Date,Total,Currency\nOTHER,Example Supplies,2026-05-13,100,BDT\n"
            request = await prepare(app, client, ledger, [("DOC", "100")])
            result = await client.post("/api/v1/reconciliation/ledger", json=request)
            assert {row["status"] for row in result.json()["records"]} == {
                "missing-in-document", "missing-in-ledger",
            }
    asyncio.run(verify())


def test_named_excel_sheet_and_excel_date(app: FastAPI) -> None:
    workbook = openpyxl.Workbook()
    workbook.active.title = "Cover"
    workbook.active.append(["Ledger cover"])
    sheet = workbook.create_sheet("May ledger")
    sheet.append(["Invoice No", "Vendor", "Invoice Date", "Total", "Currency"])
    sheet.append(["XLSX-1", "Example Supplies", datetime(2026, 5, 13), 100, "BDT"])
    buffer = BytesIO()
    workbook.save(buffer)
    workbook.close()

    async def verify():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            body = await prepare(app, client, buffer.getvalue(), [("XLSX-1", "100")], "ledger.xlsx")
            result = await client.post("/api/v1/reconciliation/ledger", json={**body, "sheet_page": 2})
            assert result.status_code == 200, result.text
            assert result.json()["sheet_name"] == "May ledger"
            record, = result.json()["records"]
            assert record["status"] == "matched" and record["ledger_row"] == 2
    asyncio.run(verify())
