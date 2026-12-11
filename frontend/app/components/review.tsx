"use client";

import { useEffect, useId, useState, type FormEvent } from "react";
import { fieldLabels, label, lineLabels, message, type Api, type Evidence, type HeaderField, type Invoice, type LineField } from "../lib/api";

type Draft = { path: string; name: string; value: string; clear: boolean };

function FieldEvidence({ field, manual }: { field: Evidence; manual: boolean }) {
  return <div className="evidence">
    {manual ? <span>Manually corrected</span> :
      field.value !== null && <span>Extraction confidence: {Math.round(field.confidence * 100)}%</span>}
    {field.page_number !== null && <span>Page {field.page_number}</span>}
    {field.evidence && <blockquote>{field.evidence}</blockquote>}
  </div>;
}

export function Review({ invoice, correct, review, onUpdate, onDirty }: {
  invoice: Invoice;
  correct: Api["correct"];
  review: Api["review"];
  onUpdate: (value: Invoice) => void;
  onDirty: (value: boolean) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [actor, setActor] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const edited = new Set(invoice.manual_fields);

  useEffect(() => {
    if (!draft) return;
    const guard = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [draft]);

  function edit(path: string, name: string, value: string | null) {
    setDraft({ path, name, value: value ?? "", clear: false });
    setNotice("");
    setError("");
    onDirty(true);
  }
  function discard() {
    setDraft(null);
    onDirty(false);
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!draft || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      onUpdate(await correct(invoice.invoice_id, draft.path, draft.clear ? null : draft.value.trim(), actor.trim()));
      discard();
      setNotice("Correction saved and validation refreshed.");
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  }
  async function decide(action: "approve" | "request_changes") {
    if (!actor.trim() || draft || busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      onUpdate(await review(invoice.invoice_id, action, actor.trim()));
      setNotice(action === "approve" ? "Invoice approved." : "Invoice marked as needing changes.");
    } catch (failure) {
      setError(message(failure));
    } finally { setBusy(false); }
  }

  return <section className="panel review">
    <header className="section-header">
      <div><h2>{invoice.extraction.invoice_number.value || `Invoice ${invoice.invoice_id}`}</h2>
        <p>Invoice ID {invoice.invoice_id}</p>
        <p>Extracted using {label(invoice.extractor)}. Confidence is an estimate. Check the source before approval.</p></div>
      <span className="badge">{label(invoice.review_status)}</span>
    </header>
    <label className="actor">Reviewer name
      <input value={actor} maxLength={128} onChange={event => setActor(event.target.value)} placeholder="Enter your name" />
    </label>
    {notice && <p className="success" role="status">{notice}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {draft && <form className="editor" onSubmit={save}>
      <label htmlFor={id + "-edit"}>Correct {draft.name}</label>
      <input id={id + "-edit"} value={draft.value} maxLength={240} required={!draft.clear}
        autoFocus disabled={draft.clear || busy}
        onChange={event => setDraft({ ...draft, value: event.target.value })} />
      <label className="check"><input type="checkbox" checked={draft.clear} disabled={busy}
        onChange={event => setDraft({ ...draft, clear: event.target.checked })} /> Clear this value</label>
      {!actor.trim() && <p>Enter a reviewer name to save.</p>}
      <div className="actions">
        <button className="primary" disabled={busy || !actor.trim() || (!draft.clear && !draft.value.trim())}>
          {busy ? "Saving…" : "Save correction"}</button>
        <button type="button" disabled={busy} onClick={discard}>Discard edit</button>
      </div>
    </form>}
    <h3>Invoice fields</h3>
    <div className="field-grid">
      {(Object.keys(fieldLabels) as HeaderField[]).map(name => {
        const field = invoice.extraction[name];
        return <div className="field" key={name}>
          <div><span className="field-label">{fieldLabels[name]}</span><strong>{field.value ?? "Missing"}</strong></div>
          <FieldEvidence field={field} manual={edited.has(name)} />
          <button className="text-button" disabled={!!draft || busy} onClick={() => edit(name, fieldLabels[name], field.value)}>
            Edit {fieldLabels[name].toLowerCase()}</button>
        </div>;
      })}
    </div>
    <h3>Validation issues</h3>
    {invoice.issues.length ? <ul className="issues">
      {invoice.issues.map((issue, index) => <li key={index}>
        <span className={issue.severity === "error" ? "badge danger" : "badge"}>{label(issue.severity)}</span>
        <strong>{label(issue.code)} · {label(issue.field)}</strong>
        <p>{issue.message}</p>
        {(issue.expected !== null || issue.actual !== null) && <p>Expected {issue.expected ?? "—"} · Actual {issue.actual ?? "—"}</p>}
      </li>)}
    </ul> : <p>No open validation issues.</p>}
    <h3>Line items</h3>
    {invoice.extraction.line_items.length ? <div className="table-wrap" tabIndex={0} role="region" aria-label="Invoice line items">
      <table><thead><tr>{Object.values(lineLabels).map(name => <th key={name} scope="col">{name}</th>)}</tr></thead>
        <tbody>{invoice.extraction.line_items.map((item, index) => <tr key={index}>
          {(Object.keys(lineLabels) as LineField[]).map(name => {
            const path = `line_items.${index + 1}.${name}`;
            return <td key={name}><strong>{item[name].value ?? "Missing"}</strong>
              <details><summary>Evidence</summary><FieldEvidence field={item[name]} manual={edited.has(path)} /></details>
              <button className="text-button" disabled={!!draft || busy}
                onClick={() => edit(path, `line ${index + 1} ${lineLabels[name].toLowerCase()}`, item[name].value)}>
                Edit <span className="sr-only">line {index + 1} {lineLabels[name]}</span></button></td>;
          })}
        </tr>)}</tbody></table>
    </div> : <p>No line items were extracted.</p>}
    <div className="actions review-actions">
      <button className="primary" disabled={busy || !!draft || !actor.trim() || invoice.issues.some(i => i.severity === "error")}
        onClick={() => decide("approve")}>Approve review</button>
      <button disabled={busy || !!draft || !actor.trim()} onClick={() => decide("request_changes")}>Request changes</button>
    </div>
  </section>;
}
