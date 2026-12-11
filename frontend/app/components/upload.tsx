"use client";

import { useId, useState, type FormEvent } from "react";
import { label, message, type Batch, type UploadEntry } from "../lib/api";

export function Upload({ send, onResult, onOpen }: {
  send: (files: File[]) => Promise<Batch>;
  onResult: (batch: Batch) => void;
  onOpen: (file: UploadEntry) => void;
}) {
  const id = useId();
  const [files, setFiles] = useState<File[]>([]);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!files.length || busy) return;
    const form = event.currentTarget;
    setBusy(true);
    setError("");
    try {
      const result = await send(files);
      setBatch(result);
      setFiles([]);
      form.reset();
      onResult(result);
    } catch (failure) {
      setError(message(failure));
    } finally {
      setBusy(false);
    }
  }
  return <section className="panel upload" aria-labelledby={id}>
    <div><h2 id={id}>Upload documents</h2><p>PDF, JPG, PNG, TIFF, XLSX, XLS, and CSV</p></div>
    <form onSubmit={submit} className="upload-form">
      <label className="sr-only" htmlFor={id + "-files"}>Select documents</label>
      <input id={id + "-files"} type="file" multiple accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv"
        disabled={busy} onChange={event => setFiles(Array.from(event.target.files ?? []))} />
      <button className="primary" disabled={busy || !files.length}>{busy ? "Uploading…" : `Upload${files.length ? ` (${files.length})` : ""}`}</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {batch && <ul className="upload-results" aria-label="Upload results" aria-live="polite">
      {batch.files.map((file, index) => <li key={`${index}-${file.filename}`}>
        <span><strong>{file.filename}</strong><span className={file.status === "rejected" ? "error" : "badge"}>{label(file.status)}</span>
          {file.error_message && <small>{file.error_message}</small>}</span>
        {file.document_id && <button className="text-button" onClick={() => onOpen(file)}>Open document</button>}
      </li>)}
    </ul>}
  </section>;
}
