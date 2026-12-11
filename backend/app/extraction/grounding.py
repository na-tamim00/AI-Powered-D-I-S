from dataclasses import dataclass

from .interpret import Candidate, same_value, source_candidates
from .schema import (
    HEADER_FIELDS, ITEM_FIELDS, MAX_ITEMS, ExtractedField, ExtractedLineItem,
    ExtractionIssue, InvoiceExtraction, SourcePage,
)


@dataclass
class EvidenceIndex:
    headers: dict[str, list[Candidate]]
    rows: list[dict[str, Candidate]]

    @classmethod
    def build(cls, pages: tuple[SourcePage, ...]) -> "EvidenceIndex":
        headers: dict[str, list[Candidate]] = {}
        rows: list[dict[str, Candidate]] = []
        for page in pages:
            fields, page_items = source_candidates(page)
            for name, candidates in fields.items():
                headers.setdefault(name, []).extend(candidates)
            rows.extend(page_items)
        return cls(headers, rows)


def field_from(candidate: Candidate, confidence: float) -> ExtractedField:
    return ExtractedField(value=candidate.value, confidence=confidence,
                          page_number=candidate.page, evidence=candidate.evidence)


def rule_extract(index: EvidenceIndex) -> InvoiceExtraction:
    fields = {}
    for name in HEADER_FIELDS:
        choices = index.headers.get(name, [])
        distinct = {c.value for c in choices}
        if len(distinct) == 1:
            fields[name] = field_from(choices[0], 0.85 if choices[0].value is not None else 0)
        else:
            fields[name] = ExtractedField.missing()
    return InvoiceExtraction(**fields, line_items=[
        ExtractedLineItem(**{
            name: field_from(row[name], 0.85) if name in row else ExtractedField.missing()
            for name in ITEM_FIELDS
        })
        for row in index.rows[:MAX_ITEMS]
    ])


def ground(
    draft: InvoiceExtraction, index: EvidenceIndex,
) -> tuple[InvoiceExtraction, list[ExtractionIssue]]:
    issues: list[ExtractionIssue] = []

    def verify(name: str, key: str, field: ExtractedField, choices: list[Candidate]) -> ExtractedField:
        if field.value is None:
            return ExtractedField.missing()
        for candidate in choices:
            if (
                candidate.value is not None
                and field.page_number == candidate.page
                and field.evidence == candidate.evidence
                and same_value(name, field.value, candidate.value)
            ):
                return field_from(candidate, field.confidence)
        issues.append(ExtractionIssue(code="UNGROUNDED_VALUE", field=key))
        return ExtractedField.missing()

    fields = {
        name: verify(name, name, getattr(draft, name), index.headers.get(name, []))
        for name in HEADER_FIELDS
    }
    ambiguous = next((c for c in index.headers.get("invoice_date", []) if c.ambiguous), None)
    if ambiguous is not None:
        issues.append(ExtractionIssue(code="AMBIGUOUS_DATE", field="invoice_date"))
        fields["invoice_date"] = field_from(ambiguous, 0)

    # A candidate item must describe a single source row. Claims cannot splice rows.
    source_rows: dict[tuple[int, str], list[tuple[int, dict[str, Candidate]]]] = {}
    for position, row in enumerate(index.rows):
        description = row["description"]
        source_rows.setdefault((description.page, description.evidence), []).append((position, row))
    used: set[int] = set()
    items = []
    for position, item in enumerate(draft.line_items, 1):
        anchor = next((getattr(item, name) for name in ITEM_FIELDS
                       if getattr(item, name).value is not None), None)
        eligible = source_rows.get((anchor.page_number, anchor.evidence), []) if anchor else []
        row_position, row = next(((i, row) for i, row in eligible if i not in used), (-1, {}))
        issue_start = len(issues)
        item_fields = {
            name: verify(name, name, getattr(item, name),
                         [row[name]] if name in row else [])
            for name in ITEM_FIELDS
        }
        if any(field.value is not None for field in item_fields.values()):
            used.add(row_position)
            items.append(ExtractedLineItem(**item_fields))
            scope = f"line_items.{len(items)}"
        else:
            scope = f"rejected_line_items.{position}"
        for issue in issues[issue_start:]:
            issue.field = f"{scope}.{issue.field}"
    return InvoiceExtraction(**fields, line_items=items), issues
