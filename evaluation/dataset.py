"""Synthetic source documents and independent, pre-render ground truth."""

import os
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from random import Random
from typing import Any

import pymupdf
from PIL import Image, ImageDraw, ImageFont

CURRENCIES = {"BDT": "0.01", "USD": "0.01", "EUR": "0.01", "JPY": "1"}
FIELDS = ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency")
LINE_FIELDS = ("description", "quantity", "unit_price", "amount")
LAYOUTS = {
    "standard": ("Invoice No", "Invoice Date", "Supplier", "Customer", "Subtotal", "Tax", "Total", "Currency"),
    "reordered": ("Invoice ID", "Date", "Vendor", "Bill to", "Sub Total", "VAT", "Grand Total", "Currency"),
    "statement": ("Reference", "Issued on", "From company", "Account", "Net amount", "Tax", "Balance charged", "Currency"),
    "receipt": ("Invoice #", "Invoice Date", "Seller", "Buyer", "Subtotal", "Tax", "Total amount", "Currency"),
}
SCENARIOS = ("clean", "missing_date", "missing_customer", "missing_tax", "total_error",
             "line_error", "subtotal_error", "ambiguous_date", "missing_currency")
EVALUATED_RULES = {"MISSING_REQUIRED", "MISSING_OPTIONAL", "TOTAL_MISMATCH", "SUBTOTAL_MISMATCH", "LINE_MATH", "BAD_DATE"}


def locate_font(explicit: Path | None) -> Path:
    candidates = [explicit] if explicit else [
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/consola.ttf",
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
        Path("/System/Library/Fonts/Menlo.ttc"),
    ]
    for candidate in candidates:
        if candidate and candidate.is_file():
            return candidate
    raise ValueError("Provide a local monospaced TrueType font using --font.")


def invoice_spec(split: str, index: int, layout: str, scenario: str, currency: str,
                 scanned: bool, pages: int, rng: Random) -> dict[str, Any]:
    suffix = f"{split.upper()}-{index:03d}"
    date_value = (date(2026, 1, 15) + timedelta(days=index)).isoformat()
    price = Decimal(rng.randrange(35, 140)).quantize(Decimal(CURRENCIES[currency]))
    quantity = Decimal(2)
    subtotal = price * quantity
    tax = Decimal(7).quantize(Decimal(CURRENCIES[currency]))
    line_amount = subtotal + (Decimal(9) if scenario == "line_error" else Decimal(0))
    stated_subtotal = subtotal + (Decimal(9) if scenario == "subtotal_error" else Decimal(0))
    total = stated_subtotal + tax + (Decimal(13) if scenario == "total_error" else Decimal(0))
    fields = {
        "invoice_number": f"INV-{suffix}", "invoice_date": date_value,
        "supplier_name": f"North Supply {suffix}", "customer_name": f"Blue Buyer {suffix}",
        "subtotal": str(stated_subtotal), "tax": str(tax), "total": str(total), "currency": currency,
    }
    issues = []
    if scenario in {"missing_date", "ambiguous_date"}:
        fields["invoice_date"] = None
        issues.append(("MISSING_REQUIRED", "invoice_date"))
        if scenario == "ambiguous_date":
            issues.append(("BAD_DATE", "invoice_date"))
    if scenario == "missing_currency":
        fields["currency"] = None
        issues.append(("MISSING_REQUIRED", "currency"))
    if scenario == "missing_customer":
        fields["customer_name"] = None
        issues.append(("MISSING_OPTIONAL", "customer_name"))
    if scenario == "missing_tax":
        fields["tax"] = None
        issues.append(("MISSING_OPTIONAL", "tax"))
    if scenario == "total_error":
        issues.append(("TOTAL_MISMATCH", "total"))
    if scenario in {"line_error", "subtotal_error"}:
        issues.append(("SUBTOTAL_MISMATCH", "subtotal"))
    if scenario == "line_error":
        issues.append(("LINE_MATH", "line_items.1.amount"))
    item = dict(zip(LINE_FIELDS, ("Copy paper", str(quantity), str(price), str(line_amount))))
    return {"id": suffix, "split": split, "layout": layout, "scenario": scenario, "currency": currency,
            "scanned": scanned, "pages": pages, "fields": fields, "line_items": [item],
            "expected_issues": sorted(issues)}


def source_pages(spec: dict) -> list[list[str]]:
    names = LAYOUTS[spec["layout"]]
    values = dict(spec["fields"])
    if spec["scenario"] == "ambiguous_date":
        values["invoice_date"] = "03/04/2026"
    pairs = list(zip(names, [values[field] for field in FIELDS]))
    if spec["layout"] == "reordered":
        pairs = [pairs[index] for index in (2, 0, 3, 1, 7, 4, 5, 6)]
    lines = ["INVOICE", ""] + [f"{name}: {value}" for name, value in pairs if value is not None]
    separators = "   " if spec["layout"] == "statement" else " | "
    table = [separators.join(("Description", "Qty", "Unit Price", "Amount")),
             separators.join(spec["line_items"][0][field] for field in LINE_FIELDS)]
    if spec["pages"] == 2:
        return [lines, ["Invoice detail", "", *table]]
    return [lines + ["", *table]]


def render(spec: dict, destination: Path, font_path: Path) -> None:
    with pymupdf.open() as pdf:
        for lines in source_pages(spec):
            page = pdf.new_page(width=612, height=792)
            if not spec["scanned"]:
                page.insert_text((48, 60), "\n".join(lines), fontname="cour", fontsize=11)
                continue
            with Image.new("L", (1224, 1584), "white") as image:
                draw = ImageDraw.Draw(image)
                font = ImageFont.truetype(str(font_path), 25)
                for index, line in enumerate(lines):
                    draw.text((95, 105 + index * 34), line, font=font, fill=0)
                buffer = BytesIO()
                image.save(buffer, format="PNG")
            page.insert_image(page.rect, stream=buffer.getvalue())
        pdf.set_metadata({"title": spec["id"], "producer": "Synthetic invoice fixture v1"})
        pdf.save(destination, no_new_id=True, deflate=True)


def generate(split: str, destination: Path, font: Path) -> list[dict]:
    destination.mkdir(parents=True, exist_ok=True)
    count = 12 if split == "dev" else 36
    rng = Random(4921 if split == "dev" else 1979)
    scenarios = list(SCENARIOS) * (count // len(SCENARIOS)) + list(SCENARIOS[:count % len(SCENARIOS)])
    rng.shuffle(scenarios)
    currencies = list(CURRENCIES) * (count // len(CURRENCIES))
    rng.shuffle(currencies)
    result = []
    for index, scenario in enumerate(scenarios, 1):
        layout = tuple(LAYOUTS)[(index - 1) % len(LAYOUTS)]
        currency = currencies[index - 1]
        spec = invoice_spec(split, index, layout, scenario, currency, index % 3 == 0,
                            2 if index % 5 == 0 else 1, rng)
        render(spec, destination / f"{spec['id']}.pdf", font)
        result.append(spec)
    return result
