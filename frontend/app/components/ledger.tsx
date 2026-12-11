"use client";

import { useState, type FormEvent } from "react";
import { label, ledgerFields, message, type Api, type LedgerField, type LedgerReport, type LedgerRequest } from "../lib/api";

export function LedgerView({ api }: { api: Api }) {
  const [ledger, setLedger] = useState("");
  const [invoices, setInvoices] = useState("");
  const [sheet, setSheet] = useState("1");
  const [header, setHeader] = useState("");
  const [mapping, setMapping] = useState<Partial<Record<LedgerField, number>>>({});
  const [page, setPage] = useState(1);
  const [report, setReport] = useState<LedgerReport | null>(null);
  const [lastRun, setLastRun] = useState<LedgerRequest | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);

  async function run(event: FormEvent) {
    event.preventDefault();
    const numbers = invoices.trim().split(/[\s,]+/).map(Number);
    if (numbers.some(id => !Number.isSafeInteger(id) || id < 1) || new Set(numbers).size !== numbers.length) {
      setError("Enter distinct positive invoice IDs separated by commas."); return;
    }
    const request: LedgerRequest = {
      ledger_document_id: ledger.trim(), invoice_ids: numbers, sheet_page: Number(sheet), mapping,
      ...(header !== "" ? { header_row: Number(header) } : {}),
    };
    setBusy(true); setError(""); setReport(null); setLastRun(null); setPage(1);
    try {
      setReport(await api.ledger(request));
      setLastRun(request);
    } catch (failure) { setError(message(failure)); }
    finally { setBusy(false); }
  }

  async function download() {
    if (!lastRun || exporting) return;
    setExporting(true); setError("");
    try {
      const source = URL.createObjectURL(await api.ledgerCsv(lastRun));
      const link = document.createElement("a");
      link.href = source;
      link.download = "reconciliation.csv";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(source), 1000);
    } catch (failure) { setError(message(failure)); }
    finally { setExporting(false); }
  }

  return <main className="container detail">
    <header><h1>Ledger reconciliation</h1>
      <p>Compare saved PDF invoices with a parsed spreadsheet. Copy the IDs from their document detail screens.</p></header>
    <form className="panel review" onSubmit={run}>
      <div className="ledger-fields">
        <label>Ledger document ID<input required value={ledger} onChange={event => setLedger(event.target.value)} /></label>
        <label>PDF invoice IDs<input required value={invoices} onChange={event => setInvoices(event.target.value)} placeholder="1, 2, 3" /></label>
        <label>Sheet page<input required type="number" min="1" value={sheet} onChange={event => setSheet(event.target.value)} /></label>
        <label>Header row<input type="number" min="0" value={header} onChange={event => setHeader(event.target.value)} placeholder="Automatic" /></label>
      </div>
      <details><summary>Override column mapping</summary>
        <p>Enter the column number starting at 1. Blank fields use automatic mapping.</p>
        <div className="ledger-fields">
          {(Object.keys(ledgerFields) as LedgerField[]).map(field => <label key={field}>{ledgerFields[field]}
            <input type="number" min="1" value={mapping[field] ?? ""} onChange={event => {
              const value = event.target.value === "" ? undefined : Number(event.target.value);
              setMapping(previous => ({ ...previous, [field]: value }));
            }} />
          </label>)}
        </div>
      </details>
      <div className="actions"><button className="primary" disabled={busy}>{busy ? "Reconciling…" : "Run reconciliation"}</button></div>
      {error && <p className="error" role="alert">{error}</p>}
    </form>
    {report && <section className="panel review">
      <header className="section-header">
        <div><h2>{report.sheet_name}</h2><p>Sheet page {report.sheet_page} · Header row {report.header_row || "none"}</p></div>
        <button onClick={download} disabled={exporting}>{exporting ? "Exporting…" : "Export CSV"}</button>
      </header>
      <div className="actions" aria-live="polite">{Object.entries(report.counts).map(([status, count]) =>
        <span className="badge" key={status}>{label(status)} {count}</span>)}</div>
      <p>Mapped columns {Object.entries(report.mapping).map(([field, index]) =>
        `${ledgerFields[field as LedgerField]} ${index}`).join(" · ")}</p>
      <div className="table-wrap" tabIndex={0} role="region" aria-label="Reconciliation results">
        <table><thead><tr><th scope="col">Status</th><th scope="col">Invoice / ledger row</th><th scope="col">Differences</th></tr></thead>
          <tbody>{report.records.slice((page - 1) * 50, page * 50).map((record, index) => <tr key={index}>
            <td><span className={record.status === "matched" ? "badge" : "badge danger"}>{label(record.status)}</span></td>
            <td>{record.invoice_number ?? "—"}<br />Invoice {record.invoice_id ?? "—"} · Row {record.ledger_row ?? "—"}
              {record.match_method && <p>{label(record.match_method)}</p>}</td>
            <td>{record.reason && <p>{label(record.reason)}</p>}
              {record.differences.length ? <ul className="ledger-differences">{record.differences.map(field => <li key={field.field}>
                <strong>{ledgerFields[field.field]} · {label(field.status)}</strong>
                <p>PDF {field.document_value ?? "—"} · Ledger {field.ledger_value ?? "—"}</p>
                {field.tolerance !== null && <p>Difference {field.difference} · Tolerance {field.tolerance}</p>}
              </li>)}</ul> : !record.reason && "—"}</td>
          </tr>)}</tbody></table>
      </div>
      {report.records.length > 50 && <nav className="pagination" aria-label="Reconciliation pages">
        <button disabled={page === 1} onClick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page} of {Math.ceil(report.records.length / 50)}</span>
        <button disabled={page * 50 >= report.records.length} onClick={() => setPage(page + 1)}>Next</button>
      </nav>}
    </section>}
  </main>;
}
