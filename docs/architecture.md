# Architecture

Phase 0 connects a local Next.js landing page and a FastAPI health endpoint at the project level. The landing page is static. The diagram shows planned system interactions.

```mermaid
flowchart TD
    UI["Next.js web app"] --> API["FastAPI API"]
    API --> DB["SQLite records, queue, and FTS5"]
    API --> Files["Local UUID uploads"]
    Worker["Single worker"] --> Files
    Worker --> DB
    Worker --> Parser["Page and sheet parsing with OCR"]
    Parser --> Extract["Gemini or rule-based extractor"]
    Extract --> Validate["Evidence and financial validation"]
    Validate --> Worker
```

The API will persist jobs and the worker will process one file at a time. SQLite connections will enable foreign keys and use WAL mode. Financial amounts will use exact decimal representations with explicit currency. Evidence will be checked against the cited page or worksheet before records are published for review.

For PostgreSQL, configure a PostgreSQL driver and database URL, adapt SQLite-specific migrations and queue claims, and replace FTS5 queries with PostgreSQL full-text search. Transfer records with their existing IDs and verify counts, foreign keys, and financial precision before switching.

## Persistence in Phase 1

Alembic owns schema creation. The API health route checks API availability. Upload handlers and the parsing worker use the same database factory.

The default SQLite file is `data/document_intelligence.sqlite3` relative to the project root. Relative SQLite paths in `DATABASE_URL` also resolve from the root. The connection hook enables foreign keys with a five-second busy timeout and sets WAL for file-backed databases. Use `with sessions.begin() as session:` for reads and writes. This commits on success, rolls back on error, and closes the session. Use short transactions and release them before OCR or AI calls.

SQLite `NUMERIC` affinity can store fractional values as binary floating-point `REAL` and lose precision even when values are bound as decimal strings. Invoice amounts and line-item decimal fields therefore use `TEXT` on disk and finite `Decimal` values through the ORM. Pass Decimal values constructed from source strings, and represent numeric snapshots as strings in JSON or correction records. SQL ordering and aggregates on these columns do not provide exact decimal results. Perform arithmetic and value comparisons in Python with an explicit precision and rounding policy.

Database timestamps are UTC stored without an offset. Audit records retain a logical entity reference, while invoice corrections use a foreign key that blocks deletion of corrected invoices. Page and line-item positions start at one. Source metadata can carry worksheet identifiers, and invoice and line-item metadata can carry per-field evidence.

The schema uses portable SQLAlchemy types and an optional connection URL. A PostgreSQL migration would add a driver, set the database session timezone to UTC, verify the migration against PostgreSQL, and transfer records preserving IDs and decimal strings. A later conversion to native PostgreSQL `NUMERIC` would need a deliberate migration and round-trip tests. PostgreSQL has not been tested in this phase.

## Ingestion in Phase 2

The multipart API bounds request bytes and validates each file independently before committing its document and queue records in one transaction. Upload bytes are stored under a random UUID filename. The worker claims one queued job at a time, commits each page or sheet and its processing event together, and finalizes the document and job status in one transaction. See [ingestion](ingestion.md) for the format checks, configured limits, and Windows setup.

## Extraction in Phase 3

The extraction endpoint reads a bounded segment from parsed pages. The selected provider returns strict JSON. Grounding matches each proposed value against labeled page text, then commits the invoice, item evidence, and issues together. Parsed document status remains available throughout.

## Validation in Phase 4

Saving an extraction runs deterministic checks over persisted values, source evidence, and matching invoice identities. Human corrections append history and an audit event, revalidate the affected invoice and any duplicate peers, and update review status in the same transaction.

## Worker and API in Phase 5

The upload transaction creates a document and job together. The worker claims a job with a short atomic update, renews its lease, then parses and validates outside the claim transaction. The claim token fences out expired workers on every write. A shared bearer token protects the workflow routes and original files. See [worker and API](worker-api.md) for lifecycle and setup.

## Search and reconciliation in Phase 6

SQLite FTS5 indexes filenames, parsed page text and invoice metadata. Migration triggers maintain the search projection. Reconciliation reads two stored invoice records and uses exact same-currency comparisons.
