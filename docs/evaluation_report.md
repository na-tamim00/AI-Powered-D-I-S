# Synthetic evaluation report

## Reproduce the evaluation

From the project root in PowerShell, after installing the backend requirements and Tesseract with the English pack:

```powershell
.\.venv\Scripts\python.exe scripts\evaluate.py --split dev --output .evaluation-runs\dev-local
.\.venv\Scripts\python.exe scripts\evaluate.py --split test --output .evaluation-runs\test-local
Get-Content .evaluation-runs\test-local\metrics.json
```

Use a new output directory for every run. On Linux/macOS, substitute `.venv/bin/python`. The harness looks for Consolas on Windows, DejaVu Sans Mono on Linux, and Menlo on macOS. Use `--font <path>` to choose a local monospaced TrueType font. To reproduce OCR as closely as possible, use the reference font and Tesseract version recorded in the metrics. Use the `TESSERACT_CMD` and `TESSERACT_DATA_DIR` project settings for your installation. The evaluator uses English and segmentation mode 3.

The output includes PDFs, independent labels, predictions, metrics, and an isolated SQLite database. Keep local outputs in the ignored `.evaluation-runs/` directory. Reference JSON is included for the [development split](evaluation-results/dev/metrics.json) and the [held-out split](evaluation-results/test/metrics.json), alongside their labels and predictions. Each metrics file includes SHA-256 hashes of the two inputs to scoring.

## Method and reference environment

- **48 synthetic invoices** across separate development and held-out IDs and seeds. There are 12 development invoices across 14 pages (8 digital, 4 rasterized) and 36 held-out invoices across 43 pages (24 digital, 12 rasterized). Each split uses four layout families and BDT, USD, EUR, and JPY. The test split has four examples of each of nine scenarios. These cover clean invoices, absent fields, ambiguous dates and stated arithmetic discrepancies.
- Labels come from the invoice specification before rendering. Arithmetic-error labels describe the amounts printed in the document. The scorer does not use application extraction, normalization, or validation functions to generate its oracle. Both splits share template families. Held-out examples were scored with the existing extraction rules, without tuning them on either split in this phase.
- The harness calls the production upload service and the real worker, including PyMuPDF, live local OCR on raster pages, storage, extraction, grounding, and validation. It then reads saved results. HTTP and browser overhead are outside the measured interval.
- The run used a Linux x86-64 workspace reporting kernel 6.18.64, AMD EPYC 9V45, and 9 logical CPUs. Python 3.12.16, Tesseract 5.5.0, `eng`, and DejaVu Sans Mono were used. Extraction ran in **rule-based mode** and made zero Gemini calls. Full dependency versions and the font hash are in the reference JSON. The result does not represent Windows performance.

## Measured results

| Metric | Development | Held-out test |
|---|---:|---:|
| Field exact accuracy on present labels | 82.02% (73/89) | 79.85% (214/268) |
| Field normalized accuracy on present labels | 82.02% (73/89) | 79.85% (214/268) |
| Amount accuracy within currency tolerance | 82.86% (29/35) | 82.69% (86/104) |
| Correct-null rate | 100% (7/7) | 100% (20/20) |
| Unsupported prediction rate | 0% (0/73) | 0% (0/214) |
| Line-item precision / recall | 100% / 75% | 100% / 75% |
| Validation precision / recall | 38.46% / 83.33% | 38.64% / 85.00% |
| Documents extracted / failed / partial | 12 / 0 / 0 | 36 / 0 / 0 |
| Pipeline processing time | 1.460 s | 3.700 s |
| Median processing time per document | 0.022 s | 0.021 s |
| Pages attempted per second | 9.59 | 11.62 |
| Peak RSS of Python process | 144.75 MiB | 164.33 MiB |

Exact and normalized accuracy exclude truth-null fields and count missed values as incorrect. Normalization case-folds Unicode, normalizes whitespace, and transliterates Bengali digits. Amount accuracy uses exact Decimal arithmetic and one minor unit of the labeled currency. Unsupported means a non-null prediction that disagrees with its label, including a prediction where the label is null. The evaluated line-item unit is a complete tuple of description, quantity, unit price, and amount. Validation compares `(rule code, field)` pairs for the scenario-labeled rules in the generator. OCR confidence, duplicate flags, and diagnostics without source truth are outside those validation denominators. Peak RSS includes Python fixture generation and excludes Tesseract child-process memory.

## Observed limitations

All nine held-out statement-style invoices had missed fields, and the nine missed line-item tuples came from that layout. Its alternate labels and space-aligned table exceeded the offline extractor's supported patterns. This drove false missing-field and missing-line-item notices. The held-out validation result was 34 true positives, 54 false positives, and 6 false negatives. In particular, subtotal checks detected 4 of the 8 labeled occurrences. Processing success means a result was saved, even if review is needed.

The corpus does not evaluate real scans, handwriting, Bengali OCR accuracy, live Gemini, or distribution changes between companies. It contains simple rasterized pages and a small set of layouts. Measurements describe a short sequential run on this environment and do not establish production throughput or readiness. Phase 7's separate synthetic ledger oracle yielded seven true positives, zero false positives and zero false negatives under its own discrepancy definition.

## Delivery verification

A fresh local Git clone of the delivery candidate passed dependency installation, Alembic upgrade and schema check, 84 backend tests with the live Gemini test skipped, five frontend tests, and the production build. The clean clone reran both evaluation splits. Separate API, worker, and frontend processes passed the synthetic smoke check. The tracked source allowlist excluded secrets, local databases, uploaded originals, caches, and generated PDFs. Windows wheels were resolved for the four revised Python package pins. Windows runtime verification of this delivery remains pending.

## Windows run supplied for review

The original Windows [development](evaluation-results/windows-dev/metrics.json) and [held-out](evaluation-results/windows-test/metrics.json) evaluation JSON is included with its synthetic labels and predictions. The held-out run reported 53.73% normalized field accuracy, 55.77% amount accuracy, and 24 of 36 documents extracted. All 12 rasterized invoices failed with `OCR_UNAVAILABLE`. The recorded Tesseract version is null. These are the historical Windows results before the executable discovery update and must be kept separate from the Linux reference results.

For a new Windows run, verify English is available using `& 'C:\Program Files\Tesseract-OCR\tesseract.exe' --list-langs` or your configured executable. The adapter now checks the standard Windows install when neither an explicit executable nor a PATH entry is available. Use a fresh output directory so the rerun can be compared with the original.
