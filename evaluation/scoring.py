"""Score predictions without consulting extraction or validation code."""

import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation

from .dataset import CURRENCIES, EVALUATED_RULES, FIELDS, LINE_FIELDS

AMOUNTS = {"subtotal", "tax", "total"}
DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).translate(DIGITS).casefold().split())


def amount_match(actual: str, target: str, currency: str) -> bool:
    try:
        value = Decimal(actual)
        return value.is_finite() and abs(value - Decimal(target)) <= Decimal(CURRENCIES[currency])
    except InvalidOperation:
        return False


def item_key(item: dict) -> tuple | None:
    if any(item.get(field) is None for field in LINE_FIELDS):
        return None
    try:
        return (normalized(item["description"]), *(Decimal(item[name]) for name in LINE_FIELDS[1:]))
    except InvalidOperation:
        return None


def ratio(n: int, d: int) -> float | None:
    return round(n / d, 6) if d else None


def pr(tp: int, fp: int, fn: int) -> dict:
    return {"tp": tp, "fp": fp, "fn": fn, "precision": ratio(tp, tp + fp), "recall": ratio(tp, tp + fn)}


def score(labels: list[dict], predictions: dict[str, dict]) -> dict:
    fields = {name: Counter() for name in FIELDS}
    line_tp = line_fp = line_fn = issue_tp = issue_fp = issue_fn = 0
    totals = Counter()
    by_rule = {name: Counter() for name in sorted(EVALUATED_RULES)}
    failures = []
    for spec in labels:
        prediction = predictions[spec["id"]]
        totals[prediction["status"]] += 1
        incorrect = []
        for name in FIELDS:
            values = fields[name]
            expected, actual = spec["fields"][name], prediction["fields"].get(name)
            if expected is None:
                values["expected_null"] += 1
                values["correct_null"] += actual is None
                supported = actual is None
            else:
                values["expected_value"] += 1
                values["exact_correct"] += actual == expected
                supported = actual is not None and normalized(actual) == normalized(expected)
                values["normalized_correct"] += supported
                if name in AMOUNTS:
                    supported = actual is not None and amount_match(actual, expected, spec["currency"])
                    values["amount_correct"] += supported
            if actual is not None:
                values["predicted_value"] += 1
                values["unsupported_value"] += not supported
            if not supported:
                incorrect.append(name)

        expected_lines = Counter(item_key(item) for item in spec["line_items"])
        actual_lines = Counter(item_key(item) for item in prediction["line_items"])
        complete_matches = (expected_lines & actual_lines).total()
        line_tp += complete_matches
        line_fp += actual_lines.total() - complete_matches
        line_fn += expected_lines.total() - complete_matches

        expected_issues = {tuple(issue) for issue in spec["expected_issues"]}
        actual_issues = {tuple(issue) for issue in prediction["issues"] if issue[0] in EVALUATED_RULES}
        tp, fp, fn = expected_issues & actual_issues, actual_issues - expected_issues, expected_issues - actual_issues
        issue_tp += len(tp)
        issue_fp += len(fp)
        issue_fn += len(fn)
        for kind, group in (("tp", tp), ("fp", fp), ("fn", fn)):
            for code, _ in group:
                by_rule[code][kind] += 1
        if incorrect or fp or fn or prediction["status"] != "extracted":
            failures.append({"id": spec["id"], "layout": spec["layout"], "scanned": spec["scanned"],
                             "incorrect_fields": incorrect, "validation_fp": sorted(fp),
                             "validation_fn": sorted(fn), "status": prediction["status"]})

    aggregate = sum(fields.values(), Counter())
    amounts = sum((fields[name] for name in AMOUNTS), Counter())
    return {
        "field_exact_accuracy": ratio(aggregate["exact_correct"], aggregate["expected_value"]),
        "field_normalized_accuracy": ratio(aggregate["normalized_correct"], aggregate["expected_value"]),
        "amount_tolerance_accuracy": ratio(amounts["amount_correct"], amounts["expected_value"]),
        "correct_null_rate": ratio(aggregate["correct_null"], aggregate["expected_null"]),
        "unsupported_prediction_rate": ratio(aggregate["unsupported_value"], aggregate["predicted_value"]),
        "field_counts": {name: dict(values) for name, values in fields.items()},
        "aggregate_field_counts": dict(aggregate),
        "line_items": pr(line_tp, line_fp, line_fn),
        "validation": {**pr(issue_tp, issue_fp, issue_fn), "by_rule": {
            code: pr(counts["tp"], counts["fp"], counts["fn"]) for code, counts in by_rule.items()}},
        "document_counts": dict(totals),
        "document_success_rate": ratio(totals["extracted"], len(labels)),
        "document_failure_rate": ratio(totals["failed"] + totals["rejected"], len(labels)),
        "document_partial_rate": ratio(totals["partial"], len(labels)),
        "failure_cases": failures,
    }
