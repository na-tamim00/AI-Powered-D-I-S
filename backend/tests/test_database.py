from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import URL, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import create_database_engine, create_session_factory
from app.models import (
    AuditLog,
    Correction,
    Document,
    Invoice,
    Job,
    LineItem,
    Page,
    ProcessingEvent,
    ValidationIssue,
)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    url = URL.create("sqlite+pysqlite", database=str(tmp_path / "test.sqlite3"))
    settings = Settings(_env_file=None, database_url=url.render_as_string())
    engine = create_database_engine(settings)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    try:
        with engine.connect() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def sessions(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


def document() -> Document:
    return Document(
        sha256="a" * 64,
        original_filename="invoice.pdf",
        stored_path="uploads/test.pdf",
        mime_type="application/pdf",
        extension=".pdf",
        size_bytes=32,
    )


def test_sqlite_pragmas(engine: Engine) -> None:
    with engine.connect() as first, engine.connect() as second:
        for connection in (first, second):
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
            assert connection.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000


def test_crud_and_exact_decimals(sessions: sessionmaker[Session]) -> None:
    exact_total = Decimal("1234567890123456.123456789012300")
    with sessions.begin() as session:
        record = document()
        session.add(record)
        session.flush()
        doc_id = record.id
        invoice = Invoice(
            document_id=doc_id,
            segment_start_page=1,
            segment_end_page=1,
            extractor="rules",
            total=exact_total,
            currency="BDT",
        )
        job = Job(type="process_document", document_id=doc_id)
        session.add_all([
            Page(document_id=doc_id, page_number=1, extraction_method="digital",
                 extracted_text="text", char_count=4),
            invoice,
            job,
        ])
        session.flush()
        invoice_id = invoice.id
        session.add_all([
            LineItem(invoice_id=invoice_id, position=1, unit_price=Decimal("0.0001000")),
            ValidationIssue(invoice_id=invoice_id, rule_code="TOTAL_MISMATCH",
                            severity="warning", message="Review the total."),
            Correction(invoice_id=invoice_id, field="total", old_value=None,
                       new_value=str(exact_total), actor="reviewer"),
            ProcessingEvent(document_id=doc_id, job_id=job.id, event_type="queued"),
            AuditLog(entity_type="invoice", entity_id=str(invoice_id),
                     action="corrected", actor="reviewer"),
        ])

    with sessions.begin() as session:
        saved_invoice = session.get_one(Invoice, invoice_id)
        assert saved_invoice.total is not None
        assert saved_invoice.total.as_tuple() == exact_total.as_tuple()
        assert saved_invoice.subtotal is None
        assert saved_invoice.currency == "BDT"
        assert session.execute(text("SELECT typeof(total) FROM invoices")).scalar_one() == "text"
        item = session.scalars(select(LineItem)).one()
        assert item.unit_price == Decimal("0.0001000")
        assert session.scalars(select(ValidationIssue)).one().resolved is False
        assert session.scalars(select(Correction)).one().new_value == str(exact_total)
        assert session.scalars(select(AuditLog)).one().actor == "reviewer"
        job = session.scalars(select(Job)).one()
        assert job.status == "queued"
        session.delete(job)
        session.get_one(Document, doc_id).status = "processed"

    with sessions.begin() as session:
        assert session.get_one(Document, doc_id).status == "processed"
        assert session.scalars(select(Job)).first() is None
        assert session.scalars(select(ProcessingEvent)).one().job_id is None
        assert session.scalars(select(Page)).one().extracted_text == "text"


def test_foreign_keys(sessions: sessionmaker[Session]) -> None:
    with pytest.raises(IntegrityError, match="FOREIGN KEY"):
        with sessions.begin() as session:
            session.add(LineItem(invoice_id=999, position=1))


def test_unique_document_hash(sessions: sessionmaker[Session]) -> None:
    with sessions.begin() as session:
        session.add(document())

    with pytest.raises(IntegrityError, match="UNIQUE"):
        with sessions.begin() as session:
            session.add(document())

    with sessions.begin() as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 1


def test_transaction_rollback_after_flush(sessions: sessionmaker[Session]) -> None:
    with pytest.raises(RuntimeError, match="abort document"):
        with sessions.begin() as session:
            session.add(document())
            session.flush()
            raise RuntimeError("abort document")

    with sessions.begin() as session:
        assert session.scalar(select(func.count()).select_from(Document)) == 0


@pytest.mark.parametrize("invalid_value", [0.1, Decimal("NaN")])
def test_financial_storage_rejects_invalid_values(
    sessions: sessionmaker[Session], invalid_value: Decimal | float,
) -> None:
    with pytest.raises(StatementError, match="finite Decimal"):
        with sessions.begin() as session:
            record = document()
            session.add(record)
            session.flush()
            session.add(
                Invoice(
                    document_id=record.id,
                    extractor="rules",
                    total=invalid_value,  # type: ignore[arg-type]
                )
            )
