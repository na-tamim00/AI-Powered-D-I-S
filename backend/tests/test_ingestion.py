import asyncio
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import openpyxl
import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from PIL import Image
from sqlalchemy import URL, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.ingestion.ocr import TesseractOCR
from app.ingestion.types import IngestionError, OcrResult
from app.ingestion.upload import UploadResult, upload_file
from app.ingestion.visual import OCR
from app.ingestion.worker import drain_queue
from app.main import create_app
from app.models import Document, Job, Page, ProcessingEvent


@pytest.fixture
def app(tmp_path: Path) -> Iterator[FastAPI]:
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "ingestion.sqlite3"))
    settings = Settings(_env_file=None, database_url=url.render_as_string(),
                        upload_dir=tmp_path / "uploads", document_max_pages=3,
                        upload_max_bytes=200_000, upload_batch_max_bytes=300_000,
                        admin_api_key="test-admin-token", extraction_provider="rules", worker_max_attempts=1)
    instance = create_app(settings)
    engine = instance.state.engine
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield instance
    finally:
        engine.dispose()


def pdf_bytes(*methods: str, encrypted: bool = False) -> bytes:
    with pymupdf.open() as pdf:
        for method in methods:
            page = pdf.new_page(width=150, height=150)
            if method == "digital":
                page.insert_text((15, 30), "Invoice 123")
            elif method == "scan":
                with Image.new("RGB", (36, 36), "white") as image:
                    buffer = BytesIO()
                    image.save(buffer, format="PNG")
                page.insert_image(page.rect, stream=buffer.getvalue())
        if encrypted:
            return pdf.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                               owner_pw="owner", user_pw="secret")
        return pdf.tobytes()


def mock_ocr(_: Image.Image) -> OcrResult:
    return OcrResult("Invoice scan", 0.91)


def submit(app: FastAPI, name: str, data: bytes) -> UploadResult:
    return upload_file(name, BytesIO(data), uuid4(), app.state.settings, app.state.sessions)


def parsed(app: FastAPI, document_id: UUID) -> tuple[Document, list[Page]]:
    sessions: sessionmaker[Session] = app.state.sessions
    with sessions.begin() as session:
        document = session.get_one(Document, document_id)
        pages = list(session.scalars(
            select(Page).where(Page.document_id == document_id).order_by(Page.page_number),
        ))
        session.expunge_all()
    return document, pages


def run_worker(app: FastAPI, ocr: OCR = mock_ocr) -> int:
    return drain_queue(app.state.settings, app.state.sessions, ocr)


def test_pdf_digital_scanned_blank_and_partial_failure(app: FastAPI) -> None:
    data = pdf_bytes("digital", "scan", "blank")
    accepted = submit(app, "invoice.pdf", data)
    duplicate = submit(app, "copy.pdf", data)
    assert accepted.status == "queued"
    assert duplicate.status == "duplicate"
    assert duplicate.document_id == accepted.document_id

    def unavailable(_: Image.Image) -> OcrResult:
        raise IngestionError("OCR_LANGUAGE_MISSING")

    assert run_worker(app, unavailable) == 1
    assert run_worker(app) == 0
    document, pages = parsed(app, accepted.document_id)
    assert (document.status, document.pages_done, document.page_count) == ("partial", 3, 3)
    assert document.error_code == "OCR_LANGUAGE_MISSING"
    assert [page.extraction_method for page in pages] == ["digital", "failed", "blank"]
    assert pages[0].extracted_text == "Invoice 123"
    assert pages[1].flags == ["OCR_LANGUAGE_MISSING"]
    assert len(list(app.state.settings.upload_dir.iterdir())) == 1
    with app.state.sessions.begin() as session:
        assert session.scalars(select(Job)).one().status == "succeeded"
        assert [event.event_type for event in session.scalars(
            select(ProcessingEvent).order_by(ProcessingEvent.id),
        )] == ["queued", "started", "page_parsed", "page_failed", "page_parsed", "invoice_extracted", "succeeded"]


def test_scanned_pdf_success(app: FastAPI) -> None:
    result = submit(app, "scanned.pdf", pdf_bytes("scan"))
    assert run_worker(app) == 1
    document, pages = parsed(app, result.document_id)
    assert document.status == "extracted"
    assert (pages[0].extraction_method, pages[0].extracted_text) == ("ocr", "Invoice scan")
    assert pages[0].ocr_confidence == 0.91


@pytest.mark.parametrize(("extension", "image_format"), [
    ("png", "PNG"), ("jpg", "JPEG"), ("jpeg", "JPEG"), ("tiff", "TIFF"),
])
def test_image_frames(app: FastAPI, extension: str, image_format: str) -> None:
    buffer = BytesIO()
    with Image.new("RGB", (120, 60), "white") as first, Image.new("RGB", (90, 50), "gray") as second:
        options = {"save_all": True, "append_images": [second]} if extension == "tiff" else {}
        first.save(buffer, format=image_format, **options)
    result = submit(app, f"photo.{extension}", buffer.getvalue())
    seen = []

    def ocr(image: Image.Image) -> OcrResult:
        seen.append(image.size)
        return mock_ocr(image)

    assert run_worker(app, ocr) == 1
    document, pages = parsed(app, result.document_id)
    assert document.status == "extracted"
    assert seen == ([(120, 60), (90, 50)] if extension == "tiff" else [(120, 60)])
    assert [page.ocr_confidence for page in pages] == [0.91] * len(seen)


def test_xlsx_multiple_sheets_and_formulas(app: FastAPI) -> None:
    buffer = BytesIO()
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Invoices"
    sheet.append(["Monthly report"])
    sheet.append(["Item", "Total"])
    sheet.append([])
    sheet.append(["Paper", "=SUM(2,3)"])
    workbook.create_sheet("Other").append(["Reference", "Amount"])
    workbook.save(buffer)
    workbook.close()

    result = submit(app, "invoices.xlsx", buffer.getvalue())
    assert run_worker(app) == 1
    document, pages = parsed(app, result.document_id)
    assert document.status == "extracted"
    assert [page.source_metadata["sheet_name"] for page in pages] == ["Invoices", "Other"]
    first = pages[0].source_metadata
    assert first["columns"] == ["Item", "Total"]
    assert first["header_row"] == 2
    assert [row["row_number"] for row in first["rows"]] == [1, 2, 4]
    assert first["rows"][-1]["cells"] == ["Paper", "=SUM(2,3)"]


def test_csv_encoding_and_delimiter(app: FastAPI) -> None:
    result = submit(app, "sales.csv", "Name;Amount\r\nCafé;19,25\r\n".encode("cp1252"))
    assert run_worker(app) == 1
    document, pages = parsed(app, result.document_id)
    assert document.status == "extracted"
    meta = pages[0].source_metadata
    assert (meta["encoding"], meta["delimiter"]) == ("cp1252", ";")
    assert meta["rows"][1] == {"row_number": 2, "cells": ["Café", "19,25"]}


@pytest.mark.parametrize(("filename", "data", "code"), [
    ("empty.pdf", b"", "EMPTY_FILE"),
    ("fake.pdf", b"Not a PDF", "TYPE_MISMATCH"),
    ("corrupt.pdf", b"%PDF-1.7\ncorrupt", "MALFORMED_FILE"),
    ("locked.pdf", pdf_bytes("digital", encrypted=True), "ENCRYPTED_PDF"),
    ("many.pdf", pdf_bytes("blank", "blank", "blank", "blank"), "PAGE_LIMIT"),
    ("large.csv", b"A" * 200_001, "FILE_TOO_LARGE"),
    ("broken.csv", b'A,B\n"bad,3\n', "MALFORMED_FILE"),
    ("bad.exe", b"x", "UNSUPPORTED_EXTENSION"),
], ids=[
    "empty", "wrong-signature", "corrupt-pdf", "encrypted-pdf",
    "too-many-pages", "oversized", "malformed-csv", "unsupported-extension",
])
def test_rejected_uploads(app: FastAPI, filename: str, data: bytes, code: str) -> None:
    result = submit(app, filename, data)
    assert (result.status, result.error_code) == ("rejected", code)
    assert not list(app.state.settings.upload_dir.glob("*"))


def test_batch_isolates_invalid_file_and_ignores_client_metadata(app: FastAPI) -> None:
    async def request() -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": "Bearer test-admin-token"}) as client:
            response = await client.post("/api/v1/documents/upload", files=[
                ("files", ("../../genuine.pdf", pdf_bytes("digital"), "text/plain")),
                ("files", ("fake.pdf", b"invalid", "application/pdf")),
            ])
            assert response.status_code == 200, response.text
            valid, invalid = response.json()["files"]
            assert valid["filename"] == "genuine.pdf"
            assert valid["status"] == "queued"
            assert invalid["error_code"] == "TYPE_MISMATCH"
            assert run_worker(app) == 1
            status = await client.get(f"/api/v1/documents/{valid['document_id']}")
            assert status.json()["status"] == "extracted"
            assert status.json()["mime_type"] == "application/pdf"
            page = await client.get(f"/api/v1/documents/{valid['document_id']}/pages/1")
            assert page.json()["text"] == "Invoice 123"

    asyncio.run(request())


def test_request_byte_limit(app: FastAPI) -> None:
    async def request() -> None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver",
                               headers={"Authorization": "Bearer test-admin-token"}) as client:
            response = await client.post("/api/v1/documents/upload", files={
                "files": ("large.csv", b"x" * 300_001),
            })
            assert (response.status_code, response.json()) == (413, {"detail": "BATCH_TOO_LARGE"})

    asyncio.run(request())


def test_tesseract_missing_binary(app: FastAPI, tmp_path: Path) -> None:
    config = app.state.settings.model_copy(update={"tesseract_cmd": str(tmp_path / "missing")})
    with Image.new("L", (40, 40)) as image, pytest.raises(IngestionError) as failure:
        TesseractOCR(config)(image)
    assert failure.value.code == "OCR_UNAVAILABLE"


def test_failed_file_does_not_stop_next_job(app: FastAPI) -> None:
    scanner = submit(app, "scanner.pdf", pdf_bytes("scan"))
    digital = submit(app, "digital.pdf", pdf_bytes("digital"))

    def failed(_: Image.Image) -> OcrResult:
        raise IngestionError("OCR_FAILED")

    assert run_worker(app, failed) == 2
    assert parsed(app, scanner.document_id)[0].status == "failed"
    assert parsed(app, digital.document_id)[0].status == "extracted"


def test_multiline_csv_preserves_physical_line_numbers(app: FastAPI) -> None:
    result = submit(app, "multiline.csv", b'Item|Note\nPaper|"First\nSecond"\nPen|Blue\n')
    assert result.status == "queued"
    assert run_worker(app) == 1
    _, pages = parsed(app, result.document_id)
    rows = pages[0].source_metadata["rows"]
    assert [row["row_number"] for row in rows] == [1, 2, 4]
    assert rows[1]["cells"] == ["Paper", "First\nSecond"]


def test_oversized_sheet_does_not_hide_later_sheet(app: FastAPI) -> None:
    app.state.settings.spreadsheet_max_rows = 2
    buffer = BytesIO()
    workbook = openpyxl.Workbook()
    workbook.active.append(["Header", "Other"])
    workbook.active.append(["First", 1])
    workbook.active.append(["Second", 2])
    workbook.create_sheet("Within limit").append(["A", "B"])
    workbook.save(buffer)
    workbook.close()

    result = submit(app, "partial.xlsx", buffer.getvalue())
    assert result.status == "queued"
    assert run_worker(app) == 1
    document, pages = parsed(app, result.document_id)
    assert document.status == "partial"
    assert pages[0].flags == ["SHEET_LIMIT"]
    assert pages[1].source_metadata["sheet_name"] == "Within limit"


def test_ocr_uses_configured_segmentation_and_language_directory(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import os
    from subprocess import CompletedProcess

    from app.ingestion import ocr

    directory = tmp_path / "language packs"
    monkeypatch.setenv("TESSDATA_PREFIX", "original")
    settings = app.state.settings.model_copy(update={
        "tesseract_data_dir": directory, "tesseract_psm": 6,
        "tesseract_languages": "eng+ben",
    })

    def list_languages(command, **_):
        assert command[-1] == "--list-langs"
        assert os.environ["TESSDATA_PREFIX"] == str(directory)
        return CompletedProcess(command, 0, stdout="eng\nben\n")

    def image_to_data(_, *, config, lang, **kwargs):
        assert config == "--psm 6"
        assert lang == "eng+ben"
        assert os.environ["TESSDATA_PREFIX"] == str(directory)
        return {"text": ["বাংলা"], "conf": [90], "block_num": [1], "par_num": [1], "line_num": [1]}

    monkeypatch.setattr(ocr.subprocess, "run", list_languages)
    monkeypatch.setattr(ocr.pytesseract, "image_to_data", image_to_data)
    with Image.new("L", (40, 40)) as image:
        assert TesseractOCR(settings)(image) == OcrResult("বাংলা", 0.9)
    assert os.environ["TESSDATA_PREFIX"] == "original"


def test_ocr_uses_standard_windows_install_when_path_has_no_tesseract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ingestion.ocr import resolve_tesseract

    monkeypatch.setenv("PATH", str(tmp_path / "empty-path"))
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    executable = tmp_path / "Tesseract-OCR" / "tesseract.exe"
    executable.parent.mkdir()
    executable.touch()
    assert resolve_tesseract("tesseract") == str(executable)
    assert resolve_tesseract("custom-ocr") == "custom-ocr"
