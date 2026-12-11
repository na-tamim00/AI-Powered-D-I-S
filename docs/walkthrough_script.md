# Seven-minute assessment demo

| Time | Show | Say |
| --- | --- | --- |
| 0:00–0:45 | Sign in and open the document dashboard | “This local application processes financial documents, ties extracted values to source evidence, and lets reviewers reconcile PDF invoices with a spreadsheet.” |
| 0:45–1:35 | Upload a valid PDF, a CSV ledger, and a fake PDF together | “The upload result is per file. The valid originals are queued. The fake PDF is rejected by content checks. Identical uploads return their existing records.” |
| 1:35–2:20 | Open a queued document and watch status update | “A separate worker claims SQLite jobs, processes pages individually and stores progress. The UI polls actual state and shows processing errors.” |
| 2:20–3:25 | Show the original PDF, total evidence, confidence, and a mismatch | “This run uses offline rules. Gemini is optional. The amount reflects the document, so the validation step can flag a total that fails to reconcile. The quoted line and page support review.” |
| 3:25–4:20 | Correct the total, inspect refreshed issues and approve | “I’m recording a review correction. The app keeps the prior value and evidence in history and recalculates validation. The audit label identifies this demo reviewer.” |
| 4:20–5:35 | Search for the supplier. Open reconciliation, select the ledger and invoice IDs, then export | “The report uses normalized references and only compares money in matching currencies. Each discrepancy identifies its sheet row. The CSV can be shared for follow-up.” |
| 5:35–6:30 | Open the evaluation report and trace a result to the JSON | “The held-out synthetic set has 36 invoices. Normalized field accuracy was 79.85%. The weaker statement layout shows why a saved extraction is only the start of review.” |
| 6:30–7:00 | Show test and setup commands | “Windows setup runs the API, worker and frontend separately. The regular tests use no Gemini key. The documentation includes the security boundaries and the exact evaluation commands.” |

Before recording, prepare a synthetic PDF with subtotal `100.00`, tax `5.00` and stated total `113.00`. Use a ledger row for the same reference with total `110.00` so the correction to `105.00` still leaves a discrepancy to demonstrate. Run in rule-based mode and show only synthetic records and a masked sign-in field.
