"use client";

import { useCallback, useEffect, useState } from "react";
import { label, message, terminal, type Api, type DocumentRecord, type Invoice, type Job } from "../lib/api";
import { usePoll } from "../lib/poll";
import { Review } from "./review";

function Preview({ api, document }: { api: Api; document: DocumentRecord }) {
  const [source, setSource] = useState("");
  const [error, setError] = useState("");
  const [requested, setRequested] = useState(false);
  const image = ["image/jpeg", "image/png"].includes(document.mime_type);
  const pdf = document.mime_type === "application/pdf";
  useEffect(() => {
    if (!requested) return;
    const controller = new AbortController();
    let url: string | undefined;
    api.file(document.id, controller.signal).then(blob => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setSource(url);
    }).catch(failure => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [api, document.id, requested]);

  return <aside className="panel preview">
    <h2>Original file</h2>
    <p>{document.filename}</p>
    {!requested && <button onClick={() => setRequested(true)}>{image || pdf ? "Load preview" : "Prepare download"}</button>}
    {requested && !source && !error && <p role="status">Opening original…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {source && <>
      {image && /* eslint-disable-next-line @next/next/no-img-element */
        <img src={source} alt={`Preview of ${document.filename}`} />}
      {pdf && <object data={source} type="application/pdf" aria-label={`PDF preview of ${document.filename}`}><p>PDF preview unavailable in this browser.</p></object>}
      <a className="download" href={source} download={document.filename}>Download original</a>
    </>}
  </aside>;
}

export function DocumentView({ api, id, jobId, onBack, onDirty }: {
  api: Api; id: string; jobId: number | null; onBack: () => void; onDirty: (dirty: boolean) => void;
}) {
  const [document, setDocument] = useState<DocumentRecord | null>(null);
  const [job, setJob] = useState<Job | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);
  const [current, setCurrent] = useState<number | null>(null);
  const [dirty, setDirty] = useState(false);
  const load = useCallback(async (signal: AbortSignal) => {
    try {
      const record = await api.document(id, signal);
      if (signal.aborted) return;
      setDocument(record);
      const activeJobId = record.job_id ?? jobId;
      const task = activeJobId === null ? null : await api.job(activeJobId, signal);
      if (signal.aborted) return;
      setJob(task);
      if (terminal(record.status) || record.status === "parsed") {
        const result = await api.invoices(id, signal);
        if (signal.aborted) return;
        setInvoices(result);
        setCurrent(value => value ?? result[0]?.invoice_id ?? null);
        const resolvedDocument = terminal(record.status) || record.status === "parsed";
        const resolvedJob = task ? ["succeeded", "failed"].includes(task.status)
          : record.status !== "partial" || result.length > 0;
        setDone(resolvedDocument && resolvedJob);
      }
      setError("");
    } catch (failure) {
      if (!signal.aborted) setError(message(failure));
    }
  }, [api, id, jobId]);
  usePoll(load, !done, 2500);

  const invoice = invoices.find(item => item.invoice_id === current);
  function track(value: boolean) {
    setDirty(value);
    onDirty(value);
  }
  return <main className="container detail">
    <button className="text-button" onClick={onBack}>← Back to documents</button>
    {error && <p role="alert" className="error">{error}</p>}
    {!document && !error && <p role="status">Loading document…</p>}
    {document && <>
      <header className="detail-header">
        <h1>{document.filename}</h1>
        <p>Document ID <code>{document.id}</code></p>
        <div aria-live="polite"><span className="badge">{label(document.status)}</span>
          <span>{document.pages_done} of {document.page_count ?? "unknown"} pages attempted</span>
          {job && <span>Job {label(job.status).toLowerCase()} · attempt {job.attempts} of {job.max_attempts}</span>}</div>
        {document.error_code && <p role="alert" className="error">
          {label(document.error_code)}{document.error_message && ` · ${document.error_message}`}</p>}
        {job?.last_error && <p>Last job error: {label(job.last_error)}</p>}
      </header>
      <div className="detail-grid">
        <Preview api={api} document={document} />
        <div className="review-column">
          {invoices.length > 1 && <label>Invoice segment
            <select value={current ?? ""} onChange={event => {
              const next = Number(event.target.value);
              if (dirty && !window.confirm("Discard your unsaved correction?")) return;
              track(false); setCurrent(next);
            }}>{invoices.map(item => <option key={item.invoice_id} value={item.invoice_id}>Invoice {item.invoice_id}</option>)}</select>
          </label>}
          {invoice ? <Review key={invoice.invoice_id} invoice={invoice} correct={api.correct} review={api.review}
            onDirty={track} onUpdate={updated => setInvoices(items => items.map(item => item.invoice_id === updated.invoice_id ? updated : item))} />
            : <section className="panel" aria-live="polite"><h2>Invoice review</h2>
              <p>{done ? "No invoice result is available." : "The invoice will appear when the worker finishes extraction."}</p></section>}
        </div>
      </div>
    </>}
  </main>;
}
