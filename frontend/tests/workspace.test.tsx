import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import assert from "node:assert/strict";
import { afterEach, describe, it, mock } from "node:test";
import { Upload } from "../app/components/upload";
import { LedgerView } from "../app/components/ledger";
import { Review } from "../app/components/review";
import { Workspace } from "../app/components/workspace";
import { fieldLabels, type Api, type Batch, type Evidence, type HeaderField, type Invoice, type LedgerReport } from "../app/lib/api";

afterEach(() => {
  cleanup();
  mock.restoreAll();
});

const batch: Batch = {
  batch_id: "test-batch",
  files: [
    { filename: "valid.pdf", status: "queued", document_id: "doc", job_id: 1, error_code: null, error_message: null },
    { filename: "wrong.pdf", status: "rejected", document_id: null, job_id: null,
      error_code: "TYPE_MISMATCH", error_message: "The contents do not match the extension." },
  ],
};

function invoice(total = "113.00"): Invoice {
  const missing: Evidence = { value: null, page_number: null, confidence: 0, evidence: null };
  const fields = Object.fromEntries(Object.keys(fieldLabels).map(field => [field, missing])) as Record<HeaderField, Evidence>;
  fields.total = { value: total, page_number: 1, confidence: .86, evidence: "Total: BDT 113.00" };
  return {
    invoice_id: 1, document_id: "doc", extractor: "rules", review_status: "needs_review",
    manual_fields: [], extraction: { ...fields, line_items: [] },
    issues: [{ code: "TOTAL_MISMATCH", severity: "error", field: "total", expected: "105.00", actual: total,
      message: "The stated total does not reconcile." }],
  };
}

describe("upload", () => {
  it("accepts a multi-file selection and shows the API outcome for each file", async () => {
    const send = mock.fn(async () => batch);
    const onOpen = mock.fn();
    render(<Upload send={send} onOpen={onOpen} onResult={mock.fn()} />);
    const files = [new File(["valid"], "valid.pdf"), new File(["wrong"], "wrong.pdf")];
    fireEvent.change(screen.getByLabelText("Select documents"), { target: { files } });
    fireEvent.click(screen.getByRole("button", { name: "Upload (2)" }));
    assert.ok(await screen.findByText("Queued"));
    assert.ok(screen.getByText("Rejected"));
    assert.ok(screen.getByText("The contents do not match the extension."));
    assert.deepEqual(send.mock.calls.at(-1)?.arguments, [files]);
    fireEvent.click(screen.getByRole("button", { name: "Open document" }));
    assert.deepEqual(onOpen.mock.calls.at(-1)?.arguments, [batch.files[0]]);
  });

  it("shows an error and retains the files for retry", async () => {
    render(<Upload send={mock.fn(async () => { throw new Error("Upload unavailable"); })}
      onOpen={mock.fn()} onResult={mock.fn()} />);
    fireEvent.change(screen.getByLabelText("Select documents"), { target: { files: [new File(["data"], "one.csv")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload (1)" }));
    assert.equal((await screen.findByRole("alert") as unknown as Record<string, unknown>).textContent, "Upload unavailable");
    assert.equal((screen.getByRole("button", { name: "Upload (1)" }) as unknown as Record<string, unknown>).disabled, false);
  });
});

describe("review", () => {
  it("preserves a draft on failure and refreshes when a retry succeeds", async () => {
    const changed = invoice("105.00");
    changed.issues = [];
    const correct = mock.fn(async (..._args: Parameters<import("../app/lib/api").Api["correct"]>) => changed);
    correct.mock.mockImplementationOnce(async () => { throw new Error("Retry this correction"); });;
    const update = mock.fn();
    const dirty = mock.fn();
    render(<Review invoice={invoice()} correct={correct} review={mock.fn()} onDirty={dirty} onUpdate={update} />);
    assert.ok(screen.getByText("Total: BDT 113.00"));
    fireEvent.change(screen.getByLabelText("Reviewer name"), { target: { value: "Reviewer" } });
    fireEvent.click(screen.getByRole("button", { name: "Edit total" }));
    assert.deepEqual(dirty.mock.calls.at(-1)?.arguments, [true]);
    fireEvent.change(screen.getByLabelText("Correct Total"), { target: { value: "105.00" } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    assert.equal((await screen.findByRole("alert") as unknown as Record<string, unknown>).textContent, "Retry this correction");
    assert.equal((screen.getByLabelText("Correct Total") as unknown as Record<string, unknown>).value, "105.00");
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));
    assert.equal((await screen.findByRole("status") as unknown as Record<string, unknown>).textContent, "Correction saved and validation refreshed.");
    assert.deepEqual(correct.mock.calls.at(-1)?.arguments, [1, "total", "105.00", "Reviewer"]);
    assert.deepEqual(update.mock.calls.at(-1)?.arguments, [changed]);
    assert.deepEqual(dirty.mock.calls.at(-1)?.arguments, [false]);
  });
});

it("signs in with a bearer token and displays the empty workspace", async () => {
  const requests = mock.method(globalThis, "fetch", (url: string) => Promise.resolve(new Response(JSON.stringify(
    url.endsWith("/stats") ? { documents_by_status: {}, jobs_by_status: {}, invoices_by_review_status: {} }
      : { items: [], total: 0, page: 1, page_size: 20 },
  ))));
  render(<Workspace />);
  fireEvent.change(screen.getByLabelText("Admin token"), { target: { value: "local-synthetic-token" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  assert.ok(await screen.findByText("No documents yet. Upload a file to start."));
  await waitFor(() => assert.ok(requests.mock.callCount()));
  const [, init] = requests.mock.calls[0].arguments as unknown as [string, RequestInit];
  assert.equal(new Headers(init.headers).get("Authorization"), "Bearer local-synthetic-token");
  assert.equal(window.localStorage.length, 0);
});

it("submits a mapped ledger and shows field differences", async () => {
  const result: LedgerReport = {
    sheet_name: "May ledger", sheet_page: 1, header_row: 1,
    mapping: { total: 2 }, counts: { matched: 0, mismatch: 1, "missing-in-document": 0, "missing-in-ledger": 0 },
    records: [{
      status: "mismatch", invoice_id: 12, invoice_number: "INV-12", ledger_row: 2, reason: null,
      match_method: "invoice_number",
      differences: [{ field: "total", status: "mismatch", document_value: "105.00",
        ledger_value: "115.00", difference: "-10.00", tolerance: "0.01" }],
    }],
  };
  const ledger = mock.fn(async (..._args: Parameters<Api["ledger"]>) => result);
  render(<LedgerView api={{ ledger, ledgerCsv: mock.fn() } as unknown as Api} />);
  fireEvent.change(screen.getByLabelText("Ledger document ID"), { target: { value: "ledger-doc" } });
  fireEvent.change(screen.getByLabelText("PDF invoice IDs"), { target: { value: "12" } });
  fireEvent.change(screen.getByLabelText("Total"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Run reconciliation" }));
  assert.ok(await screen.findByText("Difference -10.00 · Tolerance 0.01"));
  assert.deepEqual(ledger.mock.calls[0].arguments, [{
    ledger_document_id: "ledger-doc", invoice_ids: [12], sheet_page: 1, mapping: { total: 2 },
  }]);
  assert.ok(screen.getByRole("button", { name: "Export CSV" }));
});
