import re
from collections.abc import Iterable
from decimal import Decimal

from ..extraction.interpret import (
    CURRENCIES, DIGITS, HEADER_LINE, ITEM_LABEL_TO_FIELD, LABEL_TO_FIELD, ITEM_FIELDS,
    NUMBER, money_parts, parse_date,
)
from .engine import SourceFacts, minor_exponent

ADJUSTMENT = re.compile(
    r"(discount|ছাড়|ছাড়|charge|shipping charge|shipping|freight|delivery charge|surcharge|অতিরিক্ত চার্জ)"
    r"(?:\s*[:：|=]\s*|\s+)(.+)", re.I,
)
OTHER_ADJUSTMENT = re.compile(
    r"^(?:rounding|withholding|withheld|deposit|advance|amount paid|balance due|retention|adjustment)\b",
    re.I,
)
INCLUSIVE = re.compile(r"\b(?:tax inclusive|vat inclusive|including tax|including vat|includes tax|includes vat)\b", re.I)
EXCLUSIVE = re.compile(r"\b(?:tax exclusive|vat exclusive|excluding tax|excluding vat|before tax|before vat)\b", re.I)
CURRENCY_MARKER = r"[A-Za-z]{3}|৳|টাকা|€|£|US\$|\$|¥|₹"
AMOUNT_MARKERS = re.compile(
    rf"(?:(?P<prefix>{CURRENCY_MARKER})\s*)?{NUMBER}(?:\s*(?P<suffix>{CURRENCY_MARKER}))?", re.I,
)


def add_currency(facts: SourceFacts, raw: str) -> None:
    token = raw.strip()
    code = CURRENCIES.get(token.casefold(), token.upper())
    if minor_exponent(code) is None:
        facts.invalid_currency = True
    else:
        facts.currency_codes.add(code)


def mark_amount_currencies(facts: SourceFacts, raw: str) -> None:
    if match := AMOUNT_MARKERS.fullmatch(raw.translate(DIGITS).strip()):
        for marker in match.groups():
            if marker:
                add_currency(facts, marker)


def inspect_source(texts: Iterable[str]) -> SourceFacts:
    facts = SourceFacts()
    modes = set()
    adjustments: dict[str, list[Decimal]] = {"discount": [], "charge": []}
    for text in texts:
        columns: list[str | None] = []
        for original in text.splitlines():
            line = original.strip()
            if not line or len(line) > 240:
                columns = []
                continue
            if INCLUSIVE.search(line):
                modes.add("inclusive")
            if EXCLUSIVE.search(line):
                modes.add("exclusive")
            if OTHER_ADJUSTMENT.match(line):
                facts.unsupported_adjustment = True
            parts = [value.strip() for value in re.split(r"[|\t]", line)]
            names = [ITEM_LABEL_TO_FIELD.get(part.casefold()) for part in parts]
            if set(ITEM_FIELDS).issubset(names):
                columns = names
                continue
            if match := ADJUSTMENT.fullmatch(line):
                label, raw = match.groups()
                group = "discount" if label.casefold() in {"discount", "ছাড়", "ছাড়"} else "charge"
                value, _ = money_parts(raw)
                mark_amount_currencies(facts, raw)
                if value is None:
                    facts.unsupported_adjustment = True
                else:
                    adjustments[group].append(Decimal(value))
                columns = []
            elif match := HEADER_LINE.fullmatch(line):
                field_name = LABEL_TO_FIELD[match["label"].casefold()]
                raw = match["raw"]
                if field_name == "currency":
                    add_currency(facts, raw)
                elif field_name in {"subtotal", "tax", "total"}:
                    mark_amount_currencies(facts, raw)
                elif field_name == "invoice_date":
                    value, ambiguous = parse_date(raw.translate(DIGITS).strip())
                    facts.ambiguous_date |= ambiguous
                    facts.invalid_date |= value is None and not ambiguous
                columns = []
            elif columns and len(columns) == len(parts):
                for name, value in zip(columns, parts, strict=True):
                    if name in {"unit_price", "amount"}:
                        mark_amount_currencies(facts, value)

    facts.tax_mode = ("conflicting" if len(modes) > 1 else "inclusive" if "inclusive" in modes
                      else "exclusive" if "exclusive" in modes else "unspecified")
    for name, values in adjustments.items():
        if len(values) == 1:
            setattr(facts, name, values[0])
        elif len(values) > 1:
            facts.unsupported_adjustment = True
    return facts
