from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_EVIDENCE = 240
MAX_ITEMS = 20


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True)


class ExtractedField(StrictModel):
    value: str | None = Field(max_length=MAX_EVIDENCE)
    confidence: float = Field(ge=0, le=1)
    page_number: int | None = Field(ge=1)
    evidence: str | None = Field(max_length=MAX_EVIDENCE)

    @classmethod
    def missing(cls) -> "ExtractedField":
        return cls(value=None, confidence=0, page_number=None, evidence=None)


class ExtractedLineItem(StrictModel):
    description: ExtractedField
    quantity: ExtractedField
    unit_price: ExtractedField
    amount: ExtractedField


class InvoiceExtraction(StrictModel):
    invoice_number: ExtractedField
    invoice_date: ExtractedField
    supplier_name: ExtractedField
    customer_name: ExtractedField
    subtotal: ExtractedField
    tax: ExtractedField
    total: ExtractedField
    currency: ExtractedField
    line_items: list[ExtractedLineItem] = Field(max_length=MAX_ITEMS)


HEADER_FIELDS = tuple(name for name in InvoiceExtraction.model_fields if name != "line_items")
ITEM_FIELDS = tuple(ExtractedLineItem.model_fields)


@dataclass(frozen=True)
class SourcePage:
    number: int
    text: str


class ExtractionIssue(StrictModel):
    code: Literal["UNGROUNDED_VALUE", "AMBIGUOUS_DATE", "GEMINI_FALLBACK", "SEGMENT_LIMIT"]
    field: str | None = None
