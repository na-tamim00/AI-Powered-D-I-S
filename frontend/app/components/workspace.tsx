"use client";

import { useCallback, useMemo, useState, type FormEvent } from "react";
import { createApi, label, message, type Api, type DocumentRecord, type Page, type Stats, type UploadEntry } from "../lib/api";
import { usePoll } from "../lib/poll";
import { LedgerView } from "./ledger";
import { DocumentView } from "./document";
import { Upload } from "./upload";

type Selection = { id: string; jobId: number | null };

function SignIn({ onLogin }: { onLogin: (token: string) => void }) {
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !token.trim()) return;
    setBusy(true); setError("");
    try {
      await createApi(token.trim()).stats();
      onLogin(token.trim());
    } catch (failure) {
      setError(message(failure));
    } finally { setBusy(false); }
  }

  return <main className="sign-in">
    <section className="panel login">
      <Brand />
      <h1>Sign in</h1>
      <p>Enter the admin token from your local API configuration.</p>
      <form onSubmit={submit}>
        <label htmlFor="admin-key">Admin token</label>
        <input id="admin-key" type="password" value={token} onChange={event => setToken(event.target.value)}
          autoComplete="current-password" required />
        {error && <p role="alert" className="error">{error}</p>}
        <button className="primary" disabled={busy || !token.trim()}>{busy ? "Signing in…" : "Sign in"}</button>
      </form>
    </section>
  </main>;
}

function Brand() {
  return <div className="brand"><span className="brand-mark" aria-hidden="true">D</span><span>Document Intelligence</span></div>;
}

function formatDate(raw: string) {
  const timestamp = new Date(/[zZ]$|[+-]\d\d:\d\d$/.test(raw) ? raw : raw + "Z");
  return Number.isNaN(timestamp.getTime()) ? raw : timestamp.toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function Dashboard({ api, onOpen }: { api: Api; onOpen: (value: Selection) => void }) {
  const [stats, setStats] = useState<Stats | null>(null);
  const [statsError, setStatsError] = useState("");
  const [records, setRecords] = useState<Page<DocumentRecord> | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [mode, setMode] = useState("keyword");
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  const [jobs, setJobs] = useState<Record<string, number>>({});

  const loadStats = useCallback(async (signal: AbortSignal) => {
    try {
      const value = await api.stats(signal);
      if (!signal.aborted) { setStats(value); setStatsError(""); }
    } catch (failure) {
      if (!signal.aborted) setStatsError(message(failure));
    }
  }, [api]);
  const load = useCallback(async (signal: AbortSignal) => {
    try {
      const value = search ? await api.search(search, page, signal, mode) : await api.documents(page, status, signal);
      if (!signal.aborted) { setRecords(value); setError(""); }
    } catch (failure) {
      if (!signal.aborted) setError(message(failure));
    }
  }, [api, mode, page, search, status]);
  usePoll(loadStats, true, 4000, refresh);
  usePoll(load, true, 4000, refresh);

  function openFile(file: UploadEntry) {
    if (file.document_id) onOpen({ id: file.document_id, jobId: file.job_id });
  }
  function submitSearch(event: FormEvent) {
    event.preventDefault();
    const next = query.trim();
    if (page === 1 && next === search) return;
    setPage(1); setStatus(""); setSearch(next); setRecords(null); setError("");
  }
  function changePage(next: number) {
    setPage(next); setRecords(null); setError("");
  }

  const counts = stats?.documents_by_status;
  const total = counts ? Object.values(counts).reduce((sum, count) => sum + count, 0) : null;
  const summary = [
    { label: "Documents", value: total },
    { label: "Queued or processing", value: counts ? (counts.queued ?? 0) + (counts.processing ?? 0) + (counts.parsed ?? 0) : null },
    { label: "Extracted", value: counts ? counts.extracted ?? 0 : null },
    { label: "Partial or failed", value: counts ? (counts.partial ?? 0) + (counts.failed ?? 0) : null },
  ];

  return <main className="container dashboard">
    <header className="workspace-heading"><h1>Finance operations</h1><p>Upload and review financial documents.</p></header>
    <section className="stats" aria-label="Document counts">
      {summary.map(card => <div className="panel metric" key={card.label}><span>{card.label}</span><strong>{card.value ?? "—"}</strong></div>)}
    </section>
    {statsError && <p className="error" role="alert">{statsError}</p>}
    {!stats && !statsError && <p role="status">Loading document counts…</p>}
    <Upload send={api.upload} onOpen={openFile} onResult={batch => {
      setJobs(previous => {
        const next = { ...previous };
        for (const file of batch.files) {
          if (file.document_id && file.job_id !== null) next[file.document_id] = file.job_id;
        }
        return next;
      });
      setRefresh(value => value + 1);
    }} />
    <section className="panel documents">
      <header className="section-header">
        <div><h2>Documents</h2>{records && <p>{records.total} {records.total === 1 ? "document" : "documents"}</p>}</div>
        <div className="filters">
          <form onSubmit={submitSearch} className="search">
            <label htmlFor="keyword" className="sr-only">Search documents</label>
            <input id="keyword" type="search" placeholder="Search documents" maxLength={160} value={query}
              onChange={event => setQuery(event.target.value)} />
            <select aria-label="Search mode" value={mode} onChange={event => {
              setMode(event.target.value); changePage(1);
            }}>
              <option value="keyword">Keyword</option>
              <option value="semantic">Finance concepts</option>
            </select>
            <button>Search</button>
          </form>
          {search ? <button onClick={() => { setQuery(""); setSearch(""); changePage(1); }}>Clear search</button>
            : <label className="filter-label">Status
              <select value={status} onChange={event => { setStatus(event.target.value); changePage(1); }}>
                <option value="">All statuses</option>
                {["queued", "processing", "parsed", "extracted", "partial", "failed"].map(value =>
                  <option key={value} value={value}>{label(value)}</option>)}
              </select></label>}
        </div>
      </header>
      {search && <p>{mode === "semantic" ? "Finance concept" : "Keyword"} results for “{search}”</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {!records && !error && <p role="status">Loading documents…</p>}
      {records && !records.items.length && <p role="status" className="empty">{search || status ?
        "No documents match. Try a different search or filter." : "No documents yet. Upload a file to start."}</p>}
      {!!records?.items.length && <div className="table-wrap" tabIndex={0} role="region" aria-label="Uploaded documents">
        <table><thead><tr><th scope="col">Filename</th><th scope="col">Status</th><th scope="col">Uploaded</th></tr></thead>
          <tbody>{records.items.map(record => <tr key={record.id}>
            <td><button className="text-button filename" onClick={() => onOpen({ id: record.id, jobId: jobs[record.id] ?? null })}>{record.filename}</button></td>
            <td><span className={record.status === "failed" ? "badge danger" : "badge"}>{label(record.status)}</span></td>
            <td><time dateTime={record.created_at}>{formatDate(record.created_at)}</time></td>
          </tr>)}</tbody></table>
      </div>}
      {records && (records.total > records.page_size || page > 1) && <nav aria-label="Document pages" className="pagination">
        <button disabled={page === 1} onClick={() => changePage(page - 1)}>Previous</button>
        <span>Page {page}</span>
        <button disabled={page * records.page_size >= records.total} onClick={() => changePage(page + 1)}>Next</button>
      </nav>}
    </section>
  </main>;
}

export function Workspace() {
  const [token, setToken] = useState("");
  const [selected, setSelected] = useState<Selection | null>(null);
  const [dirty, setDirty] = useState(false);
  const [ledger, setLedger] = useState(false);
  const api = useMemo(() => createApi(token), [token]);

  function canLeave() {
    return !dirty || window.confirm("Discard your unsaved correction?");
  }

  if (!token) return <SignIn onLogin={setToken} />;
  return <>
    <header className="topbar"><div className="container nav">
      <Brand />
      <nav aria-label="Workspace" className="actions">
        <button onClick={() => { if (canLeave()) { setDirty(false); setSelected(null); setLedger(value => !value); } }}>
          {ledger ? "Documents" : "Reconcile ledger"}</button>
        <button onClick={() => { if (canLeave()) { setDirty(false); setSelected(null); setLedger(false); setToken(""); } }}>Sign out</button>
      </nav>
    </div></header>
    {ledger ? <LedgerView api={api} /> : selected ? <DocumentView key={selected.id} api={api} id={selected.id} jobId={selected.jobId}
      onDirty={setDirty} onBack={() => { if (canLeave()) { setDirty(false); setSelected(null); } }} />
      : <Dashboard api={api} onOpen={setSelected} />}
  </>;
}
