from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, CheckConstraint, ForeignKey, Index, String, Text, UniqueConstraint, false
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, ExactDecimal, Timestamps, utc_now


class Invoice(Timestamps, Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(
            "(segment_start_page IS NULL AND segment_end_page IS NULL) OR "
            "(segment_start_page IS NOT NULL AND segment_end_page IS NOT NULL "
            "AND segment_start_page >= 1 AND segment_end_page >= segment_start_page)",
            name="segment_bounds",
        ),
        Index("ix_invoices_supplier_number", "supplier", "invoice_number"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True,
    )
    segment_start_page: Mapped[int | None]
    segment_end_page: Mapped[int | None]
    invoice_number: Mapped[str | None] = mapped_column(String(128), index=True)
    invoice_date: Mapped[date | None] = mapped_column(index=True)
    supplier: Mapped[str | None] = mapped_column(String(255))
    customer: Mapped[str | None] = mapped_column(String(255))
    subtotal: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    tax: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    total: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    currency: Mapped[str | None] = mapped_column(String(3))
    extractor: Mapped[str] = mapped_column(String(64))
    model: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    review_status: Mapped[str] = mapped_column(String(32), server_default="pending", index=True)
    field_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class LineItem(Base):
    __tablename__ = "line_items"
    __table_args__ = (
        UniqueConstraint("invoice_id", "position"),
        CheckConstraint("position >= 1 AND (page IS NULL OR page >= 1)", name="position_and_page"),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    position: Mapped[int]
    description: Mapped[str | None] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    unit_price: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    amount: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    tax_rate: Mapped[Decimal | None] = mapped_column(ExactDecimal)
    page: Mapped[int | None]
    evidence: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float | None]
    field_metadata: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ValidationIssue(Timestamps, Base):
    __tablename__ = "validation_issues"
    __table_args__ = (Index("ix_validation_issues_invoice_resolved", "invoice_id", "resolved"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    rule_code: Mapped[str] = mapped_column(String(64), index=True)
    severity: Mapped[str] = mapped_column(String(16))
    field: Mapped[str | None] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(Text)
    actual: Mapped[str | None] = mapped_column(Text)
    resolved: Mapped[bool] = mapped_column(server_default=false())
    resolved_at: Mapped[datetime | None]


class Correction(Base):
    __tablename__ = "corrections"
    __table_args__ = (Index("ix_corrections_invoice_timestamp", "invoice_id", "timestamp"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id", ondelete="RESTRICT"))
    field: Mapped[str] = mapped_column(String(128))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(128))
    timestamp: Mapped[datetime] = mapped_column(default=utc_now)
