# PR 2 · Task navigation, layout and function directory

**Owner review, local production work only.** This milestone changes where an operator finds and reads existing market/workflow evidence. It does not grant the directory authority to execute an operation. No push, PR, merge, deployment, release or later milestone is authorized.

**Local qualification passed:** 2,221 Python tests, 287 frontend tests, and 122 of 125 Chromium scenarios passed; the other three are existing live-only skips. No failures. At 1920×1080 the actual candle field starts at **144 px**, versus **384.58 px** on merged PR 1. Independent product and technical review accepted the repaired local scope. This is not an Ubuntu, live, accessibility-certification or release verdict.

[Launch and operator walkthrough](operate.md) · [matched measurements](geometry.md) · [qualification and negative results](verification.md) · [public evidence selection](evidence/captures.json)

## What to look for

Start on Market. The header opens the function directory; the left rail names tasks, while the instrument strip separates **native primary Bid/Ask** from **Display Last**. Source, transport, independent observations and coverage remain available outside the chart. A narrow viewport uses a labeled horizontal rail and an expanded task sheet. The plotted field—not the top of its containing tile—is what the geometry comparison measures.

| Destination | Production capability | Representative native render |
|---|---|---|
| Market | Editable grid, four existing analytical views, display book/tape, studies and exact native inspection. | [1920×1080](evidence/after-1080p.jpg) |
| Microstructure | Same grid and saved analytical view with existing native Core analytics in the contextual inspector. | [Core measurements](evidence/microstructure.jpg) |
| Capture & Replay | Fixed recording scope, authoritative ownership/eligibility and shared explicit transport. Synthetic playback cannot start a live capture. | [Native capture restrictions](evidence/capture-replay.jpg) |
| Simulation | Existing Paper, Costs & proposed risk and Journal, including the existing explicit operation/confirmation boundaries. No sample order executed to make this picture. | [Paper first read; identifier fields masked](evidence/simulation.png) |
| Research | Existing read-only offline attempt history, native analytics, alerts and context. An empty history is not zero performance. | [Research first read](evidence/research.jpg) |
| System | Selected-market integrity separate from provider-wide availability and native timing/queue information. Inspecting is not reconnecting. | [Scoped diagnostics; session field masked](evidence/system.png) |

**Interactions:** [Expanded rail](evidence/navigation.jpg) · [searched directory](evidence/function-directory.jpg) · [390px entry](evidence/narrow-entry.jpg) · [narrow expanded navigation](evidence/narrow-navigation.jpg) · [narrow inspector](evidence/narrow-inspector.jpg). The complete matrices, unredacted walkthrough and failed attempts are **LOCAL-ONLY**, not part of the public Git packet.

## Review record

- [Scope, owner boundaries, precedence and PR 3 handoff](decision.md)
- [Control-by-control migration and acceptance map](controls.md)
- [Command registry and keyboard contract](directory.md)
- Independent [product](review-visual.md) and [technical](review-technical.md) challenge, with initial adverse findings retained
- [Evidence privacy and retention](retention.md), [exact changed paths](inventory.txt), [milestone checklist](checklist.md), [proposed PR text](proposed-pr.md)

## Rollback

Revert frontend implementation commit `9834278dd17e7a7654419128104c71c32e6b43f7` on a repair branch, or revert the eventual merge commit against its first parent if the owner later publishes/merges it. Rebuild the previous frontend and serve it at a safe operator boundary. The audit/evidence commits do not need to be reverted to restore the UI. There is no backend, schema, dependency or stored-data migration to undo.

Do **not** clear either browser preference key, restore/erase a ledger or recording, reset a cursor, repeat an ambiguous operation, or reload an active capture owner to roll back presentation. Both versions read the same existing saved layout and display contracts. A UI revert is not financial rollback.
