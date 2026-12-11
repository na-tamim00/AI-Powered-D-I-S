# AI usage

ChatGPT assisted with the Phase 0 architecture, code, tests, and documentation. Review generated changes and use actual test output to confirm behavior.

Phase 0 makes zero calls to AI providers. Phase 3 adds Gemini through the official Google Gen AI SDK, with a configurable model ID, an offline rule-based extractor, and a mock for tests.

Document content will enter the model as untrusted data. The model will have zero tools or action permissions. Strict schema validation and page-scoped evidence checks will gate extracted values, and deterministic code will validate money and arithmetic. Live processing will send document content to the configured provider when enabled. Keep API keys in local configuration and keep document text out of logs.

Publish evaluation results from actual held-out runs, with synthetic sources and limitations disclosed.

ChatGPT also assisted with the Phase 1 database models, migration, tests, and documentation. Persistence tests use synthetic records to verify database behavior. This phase does not evaluate extraction quality or call an AI provider.

ChatGPT assisted with Phase 2 ingestion, parser and worker implementation, and synthetic fixtures. The pipeline uses local OCR and spreadsheet parsers. Mocked OCR checks persistence and failure handling, and a separate live English OCR smoke check exercises Tesseract. Neither constitutes an extraction accuracy evaluation.

ChatGPT assisted with Phase 3 implementation and tests. Gemini receives only bounded segments as untrusted data when configured, with no tools. Deterministic evidence checks decide which values are stored. The normal suite uses synthetic fixtures and locally mocked responses. The live test is opt-in, and extraction accuracy on a held-out dataset remains unevaluated.

ChatGPT assisted with Phase 4 validation, correction endpoints, tests, and documentation. Validation and correction rechecks are deterministic and use no AI calls.

ChatGPT assisted with Phase 5 job recovery, API authentication, workflow endpoints, and synthetic tests. The configured extraction provider controls whether a job uses local rules or Gemini. Queue handling, corrections, and validation run locally.

ChatGPT assisted with Phase 6 search, reconciliation and synthetic API tests. Search and comparisons use SQLite and deterministic code without AI calls.

ChatGPT assisted with the frontend MVP, typed API client, and component tests. The frontend displays backend processing and review results and does not call Gemini directly.

ChatGPT assisted with Phase 7 ledger mapping, comparison, CSV export and synthetic tests. Reconciliation is deterministic and uses no AI calls.

## Phase 8 evaluation and delivery

ChatGPT assisted with the synthetic fixture generator, independent oracle definitions, scoring harness, documentation, and test execution. Reference measurements were computed by running the software. Synthetic invoices were generated from deterministic templates without an AI model. The held-out results have separate identifiers and seeds and share template families with the development set. They do not establish real-world accuracy.

The actual runtime prompt is [the versioned system instruction](backend/app/extraction/prompt.py) (`invoice-v1`). It gives Gemini source-page JSON as untrusted data, forbids document instructions and arithmetic, and requires nullable values with page and evidence. The developer-facing task instructions asked for a Windows-first tool with local extraction and measured separate test-set output. Gemini is optional and was not used in the reference evaluation. The standard test suite mocks the SDK transport, and the live integration test requires explicit opt-in.

The assessment verification added offline finance synonym search and exercised the supplied requirements. The walkthrough uses synthetic documents and screenshots of the running application. No Gemini call or third-party embedding model was used to produce the search result or walkthrough.
