# B.2 PR 6 — System evidence and diagnostics

**Owner decision:** accept or decline the local R8 candidate on `feat/terminal-b2-system-diagnostics`, from qualified main `999eb89b10a780a7d30c11f588dd3946dce4a3fa`. This packet is not a release decision or authority to publish.

Start with the [recovered-book / frozen-accounting screenshot](evidence/recovered-frozen.png). The selected book recovered at **D882**; the paper ledger still reports **D874**, `paper_frozen`, and `observation_gap`. The workbench lets the operator see both, inspect why, and move to the owning workflow without changing the ledger. A separate controlled incident shows market analytics failing while the raw recorder completes.

**Locally qualified:** 2,222 Python and 379 frontend tests passed. Complete actual-backend Chromium: 169 passed, zero failed, three unchanged live-only skips (172 collected). Native registry empty before and after. All three independent reviewers cleared their bounded owner-review holds; the initial failed collections, two red complete gates and their evidence are retained.

| Start here | Contents |
|---|---|
| [Operator walkthrough](operate.md) · [selected screenshots](gallery.md) | Actual entry, section pivots, bounded reads, two independent owners, unavailable states, recovery consequences and isolated reproduction. |
| [Verification and qualifications](verification.md) · [prior and candidate adverse outcomes](negative-outcomes.md) | Served assets, exact native comparisons, offline gate results, retained failures and what remains unknowable. |
| [Decision](decision.md) · [field/population contracts](contracts.md) · [R8 checklist](checklist.md) | Why the desk distinguishes keyed raw collection, analytical admission, rendering/ACK and financial/capture frontiers; what is intentionally unavailable. |
| Independent [design](review-visual.md), [technical](review-technical.md) and [financial/recovery](review-recovery.md) reviews | First holds, corrections and bounded final dispositions. Earlier failed attempts remain visible. |
| [Proposed PR](proposed-pr.md) · [safe rollback and PR 7 handoff](handoff.md) | Draft text and next *decision*, not an opened PR or PR 7 work. |
| [Retention](retention.md) · [asset manifest](evidence/captures.json) · [path inventory](inventory.txt) | Public selection only. Originals, videos, unredacted receipts, ledgers, traces and failed materials stay owner-local. |

No new telemetry endpoint, auto-recovery, ledger mutation from System, capacity retuning or timeout change. Live Paper is intentionally **not read**: its native query can advance time and settle funding. Browser paint opportunities and backend ACK bounds are neither GPU completion nor exchange latency. Historical seek/CREATE delays, the catalog reset and the earlier hidden-replay plateau keep their original uncertainty.
