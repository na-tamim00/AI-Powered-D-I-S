from typing import Literal
from uuid import UUID

from pydantic import Field

from ..extraction.schema import StrictModel

LedgerField = Literal["invoice_number", "supplier", "date", "subtotal", "tax", "total", "currency"]
FIELDS: tuple[LedgerField, ...] = ("invoice_number", "supplier", "date", "subtotal", "tax", "total", "currency")
AMOUNTS = {"subtotal", "tax", "total"}
Status = Literal["matched", "mismatch", "missing-in-document", "missing-in-ledger"]


class LedgerRequest(StrictModel):
    ledger_document_id: UUID = Field(strict=False)
    invoice_ids: list[int] = Field(min_length=1, max_length=500)
    sheet_page: int = Field(default=1, ge=1)
    header_row: int | None = Field(default=None, ge=0)
    mapping: dict[LedgerField, int] = Field(default_factory=dict)


class Difference(StrictModel):
    field: str
    status: Literal["mismatch", "missing", "invalid", "incomparable"]
    document_value: str | None = None
    ledger_value: str | None = None
    difference: str | None = None
    tolerance: str | None = None


class Record(StrictModel):
    status: Status
    invoice_id: int | None = None
    invoice_number: str | None = None
    ledger_row: int | None = None
    match_method: Literal["invoice_number", "supplier_date"] | None = None
    reason: str | None = None
    differences: list[Difference] = Field(default_factory=list)


class LedgerReport(StrictModel):
    sheet_name: str
    sheet_page: int
    header_row: int
    mapping: dict[LedgerField, int]
    counts: dict[Status, int]
    records: list[Record]
