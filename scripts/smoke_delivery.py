"""Verify the running API, worker and frontend with a synthetic mixed upload."""

import argparse
import re
import sys
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.config import Settings


def require(response: httpx.Response):
    if response.is_error:
        try:
            payload = response.json()
        except ValueError:
            payload = None
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("code")
        safe_detail = detail if isinstance(detail, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", detail) else None
        raise RuntimeError(
            f"{response.request.method} {response.request.url.path}: HTTP {response.status_code}"
            + (f" ({safe_detail})" if safe_detail else "")
        )
    return response.json()


def smoke(api_url: str, frontend_url: str) -> None:
    configured = Settings().admin_api_key
    if not configured:
        raise SystemExit("Configure ADMIN_API_KEY before running the smoke check.")
    token = configured.get_secret_value()
    reference = "DEMO-" + uuid4().hex[:12]
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((48, 65), f"Invoice No: {reference}\nInvoice Date: 2026-05-13\n"
                         "Supplier: Example Supplies\nSubtotal: BDT 100.00\n"
                         "Tax: BDT 5.00\nTotal: BDT 113.00")
        original = pdf.tobytes()
    ledger = f"Invoice No,Vendor,Date,Total,Currency\n{reference},Example Supplies,2026-05-13,110.00,BDT\n"

    with httpx.Client(base_url=api_url.rstrip("/"), timeout=10, trust_env=False) as client:
        assert require(client.get("health")) == {"status": "healthy"}
        assert client.get("stats").status_code == 401
        client.headers["Authorization"] = "Bearer " + token
        files = require(client.post("documents", files=[
            ("files", ("invoice.pdf", original, "application/pdf")),
            ("files", ("ledger.csv", ledger.encode(), "text/csv")),
            ("files", ("fake.pdf", b"not a PDF", "application/pdf")),
        ]))["files"]
        assert [entry["status"] for entry in files] == ["queued", "queued", "rejected"]
        deadline = monotonic() + 45
        while True:
            jobs = [require(client.get(f"jobs/{entry['job_id']}")) for entry in files[:2]]
            states = [job["status"] for job in jobs]
            if states == ["succeeded", "succeeded"]:
                break
            if "failed" in states or monotonic() > deadline:
                summary = ", ".join(
                    f"job {job['id']}: {job['status']} (attempts {job['attempts']}/{job['max_attempts']}, "
                    f"last error {job['last_error'] or 'none'})" for job in jobs
                )
                raise RuntimeError(f"Expected both jobs to succeed. Observed {summary}.")
            sleep(.25)
        pdf_id, ledger_id = (entry["document_id"] for entry in files[:2])
        invoice, = require(client.get(f"documents/{pdf_id}/invoices"))
        assert any(issue["code"] == "TOTAL_MISMATCH" for issue in invoice["issues"])
        invoice_id = invoice["invoice_id"]
        correction = require(client.patch(f"invoices/{invoice_id}", json={
            "field": "total", "value": "105.00", "actor": "Synthetic reviewer",
        }))
        assert correction["review_status"] == "ready"
        assert correction["extraction"]["total"]["value"] == "105.00"
        body = {"ledger_document_id": ledger_id, "invoice_ids": [invoice_id]}
        ledger_report = require(client.post("reconciliation/ledger", json=body))
        record, = ledger_report["records"]
        assert record["status"] == "mismatch" and record["differences"][0]["difference"] == "-5.00"
        export = client.post("reconciliation/ledger?csv=true", json=body)
        assert export.is_success and "attachment" in export.headers["content-disposition"]
        assert require(client.get("search", params={"q": reference}))["total"] >= 1
    with httpx.Client(timeout=10, trust_env=False) as browser:
        html = browser.get(frontend_url)
        assert html.is_success and "Sign in" in html.text
    print("Passed: API health, authentication, mixed upload, worker, correction, reconciliation, CSV, search, and frontend HTTP.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8001/api/v1")
    parser.add_argument("--frontend-url", default="http://localhost:3000")
    options = parser.parse_args()
    smoke(options.api_url, options.frontend_url)
