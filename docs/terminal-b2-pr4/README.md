# PR 4 · Capture, Replay and Event Investigation

**A historical selection does not move the market.** Capture & Replay now separates what exists in the library, what this document owns, what the native replay has admitted, and which historical envelope is selected. It does not add an index, a recorder or an independent market-data engine.

![Matched production Capture library and explicit delivery transport](evidence/capture-library.png)

**Local qualification:** 2,222 Python and 361 frontend tests passed. Actual-backend Chromium: **151 passed, 0 failed, 3 existing live-only skips** out of 154. Both native registry checks were empty on the running backend. These are macOS results, not a candidate Ubuntu run.

## Review the evidence

- **Try it:** [offline launch, operator workflow and rollback](operate.md). Open Capture, filter a recording, inspect its source and frozen scope, then deliberately load it. The same transport is available in the other five tasks. A source replacement is not a seek and can finalize the old owner's capture.
- **Check a real boundary:** at Coinbase D592 the docket can show the D584 trade-stream Gap while current native touch is recovered. Inspecting opens no source and issues no replay write. Staging fills the delivery field; only explicit **Seek** reconstructs the earlier prefix. [Matched photos and native lens handoff](gallery.md) · [event and continuity validation](quantitative.md).
- **Inspect the authorities:** [capability and ownership map](ownership.md) · [design/architecture decision](decision.md) · [managed and registered catalog](catalog.md) · [shared transport/timeline](transport.md) · [bounded historical queries and event docket](history.md) · [two-document capture and hidden settlement](lifecycle.md).
- **Audit the candidate:** [qualification and exact counts](verification.md) · [original failures and corrections](negative-outcomes.md) · [independent visual disposition](review-visual.md) · [independent technical/quantitative disposition](review-technical.md) · [acceptance ledger](checklist.md).
- **Review before publication:** [exact changed paths](inventory.txt) · [image selection manifest](evidence/captures.json) · [retention and hygiene](retention.md) · [proposed PR title and description](proposed-pr.md) · [PR 5 owner-decision handoff, not authorization](handoff.md).

The original verified PR 3 input is **synthetic**, not exchange history. Native recording status, stored envelopes, replay reconstruction and eligibility remain authoritative. `/history` is primary-only and supplies no per-event delivery or continuation cursor; the browser proves a delivery with a bounded singleton query, not a guessed ordinal. At a cut it reports partial evidence rather than skipping the rest of the transaction. A lens opens the current analytical owner; it does not reconstruct or certify a historical chart selection. The unredacted walkthrough, recordings, full matrices and logs are retained locally, not publication artifacts.

**Owner review only:** no push, GitHub PR, merge, deployment, release, portfolio publication, live trading or subsequent milestone.