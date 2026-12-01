# Proposed title

B.2 PR5: exact paper review, native risk/ledger worksheets and read-only research

# Proposed body

## Summary

Make the existing Simulation/Paper and Research workspaces useful for a bounded operator question: **what did this explicitly configured simulation do, in which native units, at which accounting prefix, and why?**

Based on qualified main `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc`. The final production App JavaScript SHA-256 is `a25bf85df7b9a391ca856226d18af0c701cdf2f33797f6dd0b857372c0c7bb9d`; [verification](verification.md) identifies the exact assets for the original, corrected and final-balance observations.

- Keep blank, explicit starting funds, sourced fees, source-clock latencies and dated isolated risk/funding assumptions. Creating/forking a run remains a deliberate native mutation.
- Separate exact order review from simulated submission; retain independent cancellation confirmation and stage-only reduce-only close preparation. Review is not a fill quote; Enter does not submit financial writes.
- Present native venue/asset balances, isolated collateral, margin, gross P&L, fees, modeled funding, protective liquidation, residual exposure/debt, bounded order/fill receipts and consumed depth without browser money arithmetic or cross-asset totals.
- Keep active accounting separate from market progress, read-only archives and manually authored Journal history. A moving chart cannot thaw a frozen ledger.
- Browse persisted Research attempts, including failed scans, immutable reports, native trial pages and explicit A/B pins. Preserve support, exclusions, scenarios, splits, baselines, unavailable values and incompatibility warnings; no experiment execution or financial recomputation in the browser.
- Provide deliberate analytical handoffs carrying transient source context only. Preserve exact primary, source/cursor, drafts, existing destination tabs and independent accounting/report ownership. Retain Costs/comparison, proposed Risk, Core, Alerts, Context and shared workflow-drawer reachability.

## Review evidence

Read the [owner walkthrough and reproduction](operate.md), [compact gallery](gallery.md), [capture index](evidence/captures.json), [decision](decision.md), [handoff](handoff.md), and [verification/dispositions](verification.md).

The retained production public-control journeys include:

- Verified synthetic Binance ETH/USDT spot: blank configuration, exact review, separate market/marketable-limit submissions, native partial IOC with cancelled remainder, delayed pending order and separately confirmed cancellation.
- Hyperliquid BTC isolated simulation: exact settlement denomination, explicit dated funding credit, reviewed reduce-only close, deliberately adverse funding/protective liquidation with retained debt, and frozen accounting while market admission continues.
- Native execution receipts/consumed levels, manually authored linked Journal entry, and five distinct read-only archive audits.
- Separately retained actual two-process stop/restart on the same dedicated durable state, with old-owner disappearance, archive/Journal preservation, eligible exact-prefix resume and atomic refusal of incomplete frozen prefixes. Earlier failed clock comparisons are retained and dispositioned, not silently converted to passes.
- Native CLI-launched known-fee, unknown-fee and stress research plus a real failed source scan. The UI jumps to trial 441 (12-row page offset 432), compares known/unknown net applicability, and compares fee/slippage trial 453 across different assumptions without claiming like-for-like equivalence.

The corrected-workbench collections contain 67 finance and 65 Research frames, with separate source-matched controls and a final collateral-width supplement. The five-chapter walkthrough, original screenshots, native IDs, HTTP/WS receipts and private state are not PR attachments. [Independent financial](review-financial.md) and [product/design](review-visual.md) reviews retain both their initial holds and final bounded approvals.

## Verification and disposition

See [verification](verification.md) for executed gate results, build identities and original failures. Reproduction uses locked offline dependencies and new, private loopback state. The independent reconciliation uses a real process restart; full Chromium runs use a pristine backend separate from populated walkthroughs.

Local implementation `4e19a678d2b78d9b2c7c6a56217deca39a2d344c`: 2,222 Python and 361 frontend tests passed. Final whole Chromium gate: 160 passed, zero failed, three unchanged live-only skips; no owners remained. Earlier failed full attempts, including an unexplained catalog connection reset and a hidden stream sample that did not advance within its observation window, remain in the [negative record](negative-outcomes.md).

**Remote qualification remains pending; owner acceptance remains pending and separate.** Unresolved critical/major findings block acceptance and require the correction/evidence named in the review record; they are not waived by screenshots, local checks or this proposal. This is proposed title/body text only, not a posted PR or authorization to push, merge, publish media, deploy or release.

## Boundaries and rollback

Python remains the financial authority. No new economics/API, dependencies, storage schema, provider, replay policy, live/network access or automatic recovery is authorized. Exact decimal/nanosecond strings and quote/settlement distinctions remain authoritative behind display precision. Synthetic independent unfunded markouts are not paper fills, funded portfolio returns, strategy edge or live execution evidence; this packet makes no OS-wide isolation or performance claim.

At an operator-safe boundary, stop new writes and inspect persisted native state for any ambiguous mutation before stopping the dedicated server. A reviewed rollback restores only PR5-owned presentation/navigation to the qualified baseline while preserving ledgers, commands, consumed-depth evidence, archives, Journal notes, research attempts, captures, preferences and unrelated changes. Do not delete state, restore earlier money history, replay uncertain writes or treat a code revert as cancellation/resume. PR6 System work, publication and release each require separate authorization.
