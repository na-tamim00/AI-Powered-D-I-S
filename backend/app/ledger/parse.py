import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from ..extraction.interpret import CURRENCIES, DIGITS, NUMBER, parse_date
from ..validation.engine import minor_exponent
from .schema import AMOUNTS, FIELDS, LedgerField, LedgerRequest

ALIASES: dict[LedgerField, set[str]] = {
    "invoice_number": {"invoice", "invoice number", "invoice no", "inv no", "invoice id", "reference",
                       "invoice ref", "invoice num", "চালান নম্বর"},
    "supplier": {"supplier", "supplier name", "vendor", "vendor name", "seller", "বিক্রেতা", "সরবরাহকারী"},
    "date": {"date", "invoice date", "document date", "billing date", "তারিখ", "চালান তারিখ"},
    "subtotal": {"subtotal", "sub total", "net", "net amount", "amount before tax", "উপমোট"},
    "tax": {"tax", "tax amount", "vat", "vat amount", "gst", "ভ্যাট", "কর"},
    "total": {"total", "total amount", "grand total", "invoice total", "gross amount", "invoice amount", "মোট"},
    "currency": {"currency", "currency code", "ccy", "মুদ্রা"},
}


class MappingError(Exception):
    def __init__(self, code: str, fields: list[str] | None = None):
        self.code = code
        self.fields = fields or []


@dataclass(frozen=True)
class LedgerRow:
    number: int
    raw: dict[str, str]
    values: dict[str, str | date | Decimal]
    invalid: frozenset[str]


@dataclass(frozen=True)
class Ledger:
    sheet_name: str
    header_row: int
    mapping: dict[LedgerField, int]
    rows: list[LedgerRow]


def heading(value: object) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join(re.sub(r"[#._/\-]+", " ", normalized.replace("#", " no ")).split())


def timestamp(value: str) -> date | None:
    raw = value.translate(DIGITS)
    iso, _ = parse_date(raw)
    if iso:
        return date.fromisoformat(iso)
    try:
        cell = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return cell.date() if "T" in raw and cell.time() == datetime.min.time() else None


def parse_value(field: str, raw: str) -> str | date | Decimal | None:
    if field == "date":
        return timestamp(raw)
    if field in AMOUNTS:
        number = raw.translate(DIGITS)
        return Decimal(number.replace(",", "")) if len(number) <= 240 and re.fullmatch(NUMBER, number) else None
    if field == "currency":
        code = CURRENCIES.get(raw.casefold(), raw.upper())
        return code if minor_exponent(code) is not None else None
    return raw


def parse_ledger(metadata: dict[str, Any], request: LedgerRequest) -> Ledger:
    rows = metadata["rows"]
    header = request.header_row if request.header_row is not None else metadata["header_row"]
    if header is None and request.mapping:
        header = 0
    if header is None:
        raise MappingError("HEADER_ROW_REQUIRED")
    if header and not any(row["row_number"] == header for row in rows):
        raise MappingError("HEADER_ROW_NOT_FOUND")
    headings = next((row["cells"] for row in rows if row["row_number"] == header), [])
    width = max((len(row["cells"]) for row in rows), default=0)
    mapping = dict(request.mapping)
    ambiguous = []
    for field in FIELDS:
        if field in mapping:
            continue
        choices = [position for position, name in enumerate(headings, 1) if heading(name) in ALIASES[field]]
        if len(choices) == 1:
            mapping[field] = choices[0]
        elif choices:
            ambiguous.append(field)
    if ambiguous:
        raise MappingError("AMBIGUOUS_MAPPING", ambiguous)
    if not {"total", "currency"} <= mapping.keys() or not (
        "invoice_number" in mapping or {"supplier", "date"} <= mapping.keys()
    ):
        raise MappingError("MISSING_LEDGER_COLUMNS")
    if len(set(mapping.values())) != len(mapping) or any(not 1 <= index <= width for index in mapping.values()):
        raise MappingError("INVALID_COLUMN_MAPPING")

    result = []
    for row in rows:
        position = row["row_number"]
        if position <= header:
            continue
        cells = row["cells"]
        raw = {}
        for field, column in mapping.items():
            value = cells[column - 1] if column <= len(cells) else None
            if value is not None and str(value).strip():
                raw[field] = str(value).strip()
        if not raw:
            continue
        values = {name: parsed for name, value in raw.items() if (parsed := parse_value(name, value)) is not None}
        result.append(LedgerRow(position, raw, values, frozenset(raw.keys() - values.keys())))
    return Ledger(metadata["sheet_name"], header, mapping, result)
