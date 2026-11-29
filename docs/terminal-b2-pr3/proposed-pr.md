# Proposed GitHub pull request — not opened

**Title:** Add measurement-first analytical lenses to the existing terminal

**Proposed base:** `main` · **Actual topic ref:** `feat/terminal-b2-market-microstructure`

This is local review text, not a PR creation, merge claim or publication request. The production comparison baseline is `718afbc4`. Early independent reviews withheld acceptance and retained browser qualification included failures; those historical outcomes remain recorded. The authoritative current disposition is in [verification](verification.md) and the latest [visual](review-visual.md) / [technical](review-technical.md) review addenda, including observed repairs and any remaining limitations.

## Scope

Make Price, Resting, Executed and Footprint direct analytical entries within the existing Market/Microstructure workspace. They share the document-owned native session, source selection, replay admission, layout and inspection systems because they are different questions about the same evidence—not separate desktops or data pipelines. Retain PriceChart/Lightweight Charts, the native chart panes, display studies, DepthLadder and native Tape; move native side owners rather than duplicate them.

| Entry | What it actually shows |
|---|---|
| **Price** / **Price action** | Existing candles: Observed flow uses admitted selected-cohort session trades on receive UTC; explicit Ticker history is primary exchange-time public history, non-prefix in replay. Auto follows actual source mode. |
| **Resting** | Existing primary native pane focused on Heatmap: sampled selected-primary historical resting depth, never current depth projected backward. |
| **Executed** | Same native pane focused on Profile: admitted buy/sell/unknown executed aggregates in its queried time/price window, not resting liquidity or individual prints. |
| **Footprint** | Existing numeric display-session footprint and indicators, with rounded price rows and the global candle interval. **Native footprint** remains a separate reachable exact-string, floor-binned aggregate route with native short-window buckets. |

**Side evidence** distinguishes Display book & tape from Native primary only. Native sides use eligible selected-primary grouped L2 and retained prints, not the display cohort or consolidated depth. Automatic native recommendation requires a confirmed actual cohort containing only that primary; multi-instrument/unresolved cohorts retain Display. Explicit native selection does not change the cohort or manufacture eligibility. Saved hidden sides, missing cells and dedicated-book ownership constrain placement truthfully. Current touch, independently frozen sides and a selected historical chart observation are not one simultaneous sample.

## Bounded changes: R1–R6

- **R1:** compose adaptive native book/tape beside the field, with existing layout controls and pointer/keyboard resize; preserve narrow access and independent freeze/filter/provenance controls.
- **R2:** expose collapsible, resizable Exact measurement, keyboard row/time inspection and original values; do not construct expensive closed detail tables. This is not the Workflow inspector.
- **R3:** transient price/quantity display precision with originals accessible and approximation labelled. Rounded text never drives requests, bins, comparisons or arithmetic.
- **R4:** show compact spread from eligible native `GroupedLadder.summary`, including ticks/quote unit; missing is unavailable, not zero or subtraction of formatted touch prices.
- **R5:** protect footprint figures from selection/crosshair and quote/print marks while retaining those overlay capabilities. Keep unknown separate and observed zero neutral; actual dense paints remain the acceptance evidence.
- **R6:** optional disconnected observed-price points from eligible closes in the same returned resting grid. Require compatible identity, generation, units, clock, prefix and bounds; no ticker-history substitution, interpolation or missing-span fill.

These describe implementation scope, **not six accepted requirements**. Native received, drawn and two-visible-frame presented/ACK identities remain distinct. Display Footprint's successful-draw measurement is a numeric projection, not native exactness or native ACK. Native rolling CVD, display running CVD, book OBI and event OFI retain separate populations and meanings.

## Compatibility and defaults

With no restored/explicit analytical choice, Market recommends Price and Microstructure Resting. Existing explicit views, presets and named layouts win in their established scope; task navigation does not apply a preset, seek, change source or discard drafts. Resting/Executed/native-footprint focus is transient over the established `orderflow` view. Fresh recommendations do not force open the Workflow inspector; saved/explicit drawer choices remain authoritative.

Keep workspace v2/UI-preferences v3, four legacy slots, six theme identities including Graphite/Paper, five presets, eight panel identities, named layouts, fifteen candle intervals and separate native 1/5/10-second buckets. No API/schema/dependency, durable preference, backend arithmetic, financial authority, new session or parallel renderer is introduced.

**Local qualification:** `./tools/check.sh --fast` and `./tools/check.sh --durations=20` passed (**2,222 Python / 315 frontend tests**, static checks and production build). Actual offline Chromium: **142 collected, 139 passed, zero failed, three existing live-only skips**. One worker, zero retries. The bounded visual and technical/quantitative reviews accepted the repaired local scope; PR 3 has not run on Ubuntu. Implementation commit: `80f2b3cee0ffd12bdca40e4277b47e4b49600579`.

## Evidence and decision boundary

[Packet index](README.md) · [verification and retained failures](verification.md) · [independent visual review](review-visual.md) · [independent technical review](review-technical.md) · [quantitative report](quantitative.md) · [lens contract](lenses.md) · [operation/rollback](operate.md).

The sparse native baseline and denser deterministic **synthetic raw-event population** exercise the production decoder, recorder and application. They are not real market data. The earlier fabricated design study supplies visual intent only: its authored DTOs, clocks and arithmetic are not candidate evidence or a matched numerical comparator. Corrected native DTO reconciliation does not certify rendered pixels, every prefix, all sources or live readiness. Partial history, gaps, bounded retention, unavailable channels and distinct USD/USDT/USDC units remain explicit.

The owner must decide on the exact candidate and completed verification/review dispositions before any publication or merge. No push, remote PR, deployment, release, network/live acceptance or PR4 implementation is authorized. [PR4 handoff](handoff.md) records a decision boundary only.
