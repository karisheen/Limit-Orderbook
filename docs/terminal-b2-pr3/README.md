# PR 3 · Market and microstructure evidence surfaces

**Owner review packet.** Market and Microstructure share the real analytical stage. An unchosen workspace opens **Price** on Market and **Resting** on Microstructure; an existing chart choice, preset or loaded named layout wins. Neither navigation nor the function directory moves the replay cursor, changes the instrument, creates a session, or executes an operation.

**Local qualification passed:** 2,222 Python tests, 315 frontend unit tests, and 139 of 142 actual-backend Chromium scenarios; three existing live-only skips, zero failures. Neither publication nor Ubuntu qualification of PR 3 is implied.

[Run the offline production terminal and walk the controls](operate.md) · [verification and historical failures](verification.md) · [independent product](review-visual.md) / [technical and quantitative](review-technical.md) reviews · [draft GitHub PR](proposed-pr.md)

![Populated native replay: sampled resting depth with independent current primary book and retained prints](evidence/micro-resting.png)

This is **synthetic replay, not market history**. The separate generated recording passes raw source-schema messages through production adapters, storage, replay and query owners. At Coinbase BTC-USD D1672/1744, 16 nonflat one-minute candles coexist with the current native touch `60031 / 60035 USD`, a `4 USD` spread, and separately retained trades. The selected historical sample cannot rewrite that book. On Hyperliquid the BTC perpetual is USDT-denominated and USDC-settled; its observed funding fraction is not spot volume or a paper cash flow.

## Review by question

| Operator question | Production route | Evidence |
|---|---|---|
| Which market and clock am I looking at? | **Price**; observed session trades or explicitly chosen external exchange-time history. In the offline review **do not request Venue history**. Inspect latest versus a selected historical bar. | [Observed candles](evidence/dense-price.png), [supported positioning](evidence/positioning-hyperliquid.png) |
| Where was resting size actually observed? | **Resting**; fixed native intensity, selected-primary L2, honest gaps. Optional points are eligible observed closes from the same grid, not a ticker overlay. | [Overlay off](evidence/resting-overlay-off.png) / [on](evidence/resting-overlay-on.png), [empty prefix](evidence/unavailable-d0-resting.png) |
| Which size was executed? | **Executed**; buy, sell and unknown profile lanes. The quantity axis fits once, then holds until an explicit change. Access rolling CVD/event OFI or the separate display executed heatmap. | [Initial profile, before adjustment](evidence/executed-initial-fit.png), [quantitative reconciliation](quantitative.md) |
| What does this price row mean? | **Footprint** uses the existing global-interval display aggregation. **Native footprint → Exact measurement** uses native floor bins, a pane-local time window and its successfully drawn geometry. | [Bid × Ask](evidence/display-bid-ask.png), [Delta](evidence/display-delta.png), [exact selected row with current versus historical admission](evidence/native-exact-historical-current.png) |
| Does the display change the financial value? | **Precision** is transient. Exact values, original keys and grouping survive rounding. Native sides are labelled primary, independent of cohort and of chart selection. | [Precision](evidence/precision-quantity.png), [independent freezes](evidence/native-independent-freezes.png), [gap cases](gallery.md#d583--d584-gaps-and-d0-unavailable) |

## Evidence and limits

- [Before/after geometry](geometry.md): all 15 sparse pairs match native OHLCV, interval, source, primary, admitted prefix and logical cells. The 1920×1080 candle field remained **1302×366 at y=144**. At 1280×800 it increased from **822×163 to 822×179 at y=172**. At 390px, explicit navigation/scroll access costs vertical space; it is not presented as a desktop geometry gain.
- [Rendering measurements](rendering.md): visible/hidden requests, backing dimensions, DPR, theme transitions, draw/paint/ACK ownership and measurement limits. Neither the media rate nor an ACK interval is exchange latency or a capacity claim.
- [Gallery](gallery.md) and [public image manifest](evidence/captures.json): selected native pixels, labelled crops/masks, full-size links and hashes. Original matrices, failed captures, full logs, traces and the **54.88-second private walkthrough** stay local.
- [Populations](populations.md), [baseline](baseline.md), [independent arithmetic](quantitative.md) and [negative outcomes](negative-outcomes.md). The PR 2 sparse D3485 pin, the new populated recording, and the earlier authored B.2 visual specimen are not interchangeable.

## Implementation and ownership

[Decision and R1–R6 scope](decision.md) · [lens contract](lenses.md) · [all views, studies, layers and clocks](analytics.md) · [book/tape control and placement audit](book-tape.md) · [persisted fields and precedence](preferences.md) · [changed paths](inventory.txt) · [checklist](checklist.md) · [publication hygiene](retention.md).

The production backend, API, schema, dependencies, recording and ledger formats, preference versions, and existing two rendering systems are unchanged. The public tools generate and verify offline test evidence only. No capture-catalog/docket redesign, paper or risk-engine change, research engine, System telemetry expansion, live action, release or portfolio publication. [Rollback and PR 4 owner handoff](handoff.md). Stop at local review; approval of one SHA is not authorization for a different head or the next milestone.
