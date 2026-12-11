# Security review

Scope is the localhost assessment and the controls visible in source and exercised by the test suite.

| Control | Review finding |
| --- | --- |
| Upload validation | Uploads are streamed to disk with per-file and request byte limits, a capped file count, extension and content checks, PDF encryption and page bounds, and limits for image pixels and workbook expansion. Mixed batch tests exercise rejection without discarding accepted files. |
| Path traversal | Storage uses generated UUID names under the configured upload directory. Client filenames are display metadata. The file-serving route checks the expected UUID path and refuses symlinks or missing paths. |
| Authentication and CORS | Bearer middleware denies unauthenticated non-health requests. Browser preflight is handled by configured exact origins. A bearer token grants full access in this single-admin model. CORS alone is not an authentication control. |
| Sensitive data | The backend reads secrets from local settings and redacts raw log messages. Tokens remain in browser memory. Databases, uploads and evaluation runs are ignored by Git. Original business files and extracts remain on disk in the configured local locations. |
| Original file serving | The authenticated route uses attachment disposition, `nosniff`, a sandbox policy and `no-store`. Public responses omit host filesystem paths. |
| Prompt injection | Provider instructions and document data use separate message fields. No tools are provided. Strict schema validation and page/field grounding gate persisted values. A source that contains misleading but grounded statements still requires human review. |
| Spreadsheet export | CSV output escapes dangerous spreadsheet-leading characters on strings. Decimal values remain numeric strings. |
| Dependencies | The release dependency audit initially flagged four Python packages. Pins were updated and exercised under the full test suite. The repeat Python audit reported no known vulnerabilities, and npm reported zero vulnerabilities in this workspace. |

The updated pins are Pillow 13.0.0, python-multipart 0.0.31, pytest 9.0.3 and pydantic-settings 2.14.2. To reproduce the package checks, run `npm.cmd --prefix frontend audit` on Windows and `pip-audit -r backend/requirements.txt` from a separate audit environment. The checks reflect their advisory databases and resolution at the time of the run.

Keep the API bound to localhost for the assessment. The architecture assumes trusted local operators, a single shared admin token, and local OCR/parser processes. It does not provide multi-user isolation, network rate limiting, encrypted-at-rest storage, or a sandbox for native parsers. Gemini mode transmits a bounded source text segment to its configured provider. Use synthetic or authorized data for demonstrations.
