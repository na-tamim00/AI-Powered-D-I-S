import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .schema import ITEM_FIELDS, MAX_EVIDENCE, SourcePage

DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
LABELS = {
    "invoice_number": ("invoice number", "invoice no.", "invoice no", "invoice #", "invoice id",
                       "receipt number", "receipt no.", "receipt no", "receipt #", "রসিদ নম্বর",
                       "চালান নম্বর", "ইনভয়েস নম্বর", "ইনভয়েস নম্বর"),
    "invoice_date": ("invoice date", "receipt date", "রসিদের তারিখ", "date", "চালানের তারিখ", "চালান তারিখ", "তারিখ"),
    "supplier_name": ("supplier name", "supplier", "vendor", "seller", "বিক্রেতা", "সরবরাহকারী"),
    "customer_name": ("customer name", "customer", "bill to", "buyer", "ক্রেতা", "গ্রাহক"),
    "subtotal": ("subtotal", "sub total", "উপমোট", "উপ-মোট"),
    "tax": ("tax", "vat", "কর", "ভ্যাট"),
    "total": ("grand total", "invoice total", "total amount", "total", "সর্বমোট", "মোট"),
    "currency": ("currency", "মুদ্রা"),
}
ITEM_LABELS = {
    "description": ("description", "item", "product", "বিবরণ", "পণ্য"),
    "quantity": ("quantity", "qty", "পরিমাণ", "সংখ্যা"),
    "unit_price": ("unit price", "rate", "একক মূল্য", "দর"),
    "amount": ("amount", "line total", "total", "মোট মূল্য", "মোট"),
}
MONEY_FIELDS = {"subtotal", "tax", "total", "quantity", "unit_price", "amount"}
CURRENCIES = {
    "bdt": "BDT", "৳": "BDT", "টাকা": "BDT", "usd": "USD", "us$": "USD",
    "eur": "EUR", "€": "EUR", "gbp": "GBP", "£": "GBP", "inr": "INR",
    "cad": "CAD", "aud": "AUD", "jpy": "JPY", "cny": "CNY", "aed": "AED",
    "sgd": "SGD", "sar": "SAR",
}
CURRENCY_TOKEN = "|".join(re.escape(token) for token in sorted(CURRENCIES, key=len, reverse=True))
NUMBER = r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}|[0-9]+)(?:\.[0-9]+)?"
MONEY = re.compile(rf"(?:(?P<prefix>{CURRENCY_TOKEN})\s*)?(?P<number>{NUMBER})(?:\s*(?P<suffix>{CURRENCY_TOKEN}))?", re.I)
LABEL_TO_FIELD = {label: field for field, labels in LABELS.items() for label in labels}
LABEL_TOKEN = "|".join(re.escape(label) for label in sorted(LABEL_TO_FIELD, key=len, reverse=True))
HEADER_LINE = re.compile(rf"(?P<label>{LABEL_TOKEN})(?:\s*[:：|=]\s*|\s+)(?P<raw>.+)", re.I)
ITEM_LABEL_TO_FIELD = {label: field for field, labels in ITEM_LABELS.items() for label in labels}


@dataclass(frozen=True)
class Candidate:
    value: str | None
    page: int
    evidence: str
    ambiguous: bool = False


def parse_date(value: str) -> tuple[str | None, bool]:
    match = re.fullmatch(r"([0-9]{1,4})([-/.])([0-9]{1,2})\2([0-9]{1,4})", value)
    if not match:
        return None, False
    first, _, second, last = match.groups()
    if len(first) == 4 and len(last) <= 2:
        possibilities = [(int(first), int(second), int(last))]
    elif len(last) == 4 and len(first) <= 2:
        possibilities = [(int(last), int(first), int(second)), (int(last), int(second), int(first))]
    else:
        return None, False
    dates = set()
    for parts in possibilities:
        try:
            dates.add(date(*parts).isoformat())
        except ValueError:
            continue
    return (next(iter(dates)), False) if len(dates) == 1 else (None, len(dates) > 1)


def money_parts(raw: str) -> tuple[str | None, str | None]:
    match = MONEY.fullmatch(raw.translate(DIGITS).strip())
    if not match:
        return None, None
    prefix, amount, suffix = match.group("prefix", "number", "suffix")
    markers = {CURRENCIES[v.casefold()] for v in (prefix, suffix) if v}
    if len(markers) > 1:
        return None, None
    return amount.replace(",", ""), next(iter(markers), None)


def normalize(field: str, raw: str) -> str | None:
    cleaned = raw.strip()
    if field in MONEY_FIELDS:
        return money_parts(cleaned)[0]
    if field == "currency":
        return CURRENCIES.get(cleaned.casefold())
    if field == "invoice_date":
        return parse_date(cleaned.translate(DIGITS))[0]
    if field == "invoice_number":
        value = cleaned.translate(DIGITS)
        return value if re.fullmatch(r"[\w][\w./-]{0,127}", value) else None
    return cleaned or None


def same_value(field: str, left: str, right: str) -> bool:
    candidate = normalize(field, left)
    if candidate is None:
        return False
    if field in MONEY_FIELDS:
        return Decimal(candidate) == Decimal(right)
    return candidate == right


def source_candidates(page: SourcePage) -> tuple[dict[str, list[Candidate]], list[dict[str, Candidate]]]:
    headers: dict[str, list[Candidate]] = {}
    items: list[dict[str, Candidate]] = []
    columns: list[str | None] = []
    for original in page.text.splitlines():
        line = original.strip()
        if not line or len(line) > MAX_EVIDENCE:
            columns = []
            continue
        parts = [part.strip() for part in re.split(r"[|\t]", line)]
        names = [ITEM_LABEL_TO_FIELD.get(part.casefold()) for part in parts]
        if set(ITEM_FIELDS).issubset(names) and len([n for n in names if n]) == len(ITEM_FIELDS):
            columns = names
            continue
        match = HEADER_LINE.fullmatch(line)
        if match:
            columns = []
            field = LABEL_TO_FIELD[match["label"].casefold()]
            raw = match["raw"].strip()
            value = normalize(field, raw)
            ambiguous = field == "invoice_date" and parse_date(raw.translate(DIGITS))[1]
            if value is not None or ambiguous:
                headers.setdefault(field, []).append(Candidate(value, page.number, line, ambiguous))
            if field in {"subtotal", "tax", "total"}:
                _, currency = money_parts(raw)
                if currency:
                    headers.setdefault("currency", []).append(Candidate(currency, page.number, line))
            continue
        if columns and len(parts) == len(columns):
            row = {}
            for field, part in zip(columns, parts, strict=True):
                if field and (value := normalize(field, part)) is not None:
                    row[field] = Candidate(value, page.number, line)
            if "description" in row and any(field in row for field in MONEY_FIELDS):
                items.append(row)
    return headers, items
