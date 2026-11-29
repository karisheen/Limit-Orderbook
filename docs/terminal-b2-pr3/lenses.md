# PR3 lens mapping and preference contract

This documents the local implementation contract, not a runtime acceptance or
performance receipt. It was assembled from current owners and their source-level
handoffs; the integration owner verifies the final as-built application. PR3
changes presentation/inspection only: no API/schema/dependency, new durable
preference, backend scope, financial algorithm, session, poller or renderer.

## Existing owners, reachable views

| Entry | Existing owner and initial presentation | Evidence boundary |
|---|---|---|
| **Price** tab; accessible name **Price action** | `PriceChart`, existing Lightweight Charts renderer | Explicit Ticker history is primary/exchange-time; Observed flow is admitted session trades in the ready selected cohort on receive UTC. Auto follows actual source mode, not destination. |
| **Resting** | Existing primary `ChartPane` / `MarketCharts`, transient Heatmap focus | Sampled selected-primary historical resting depth, not current depth repeated backward or executed volume. |
| **Executed** | Same primary native pane, transient Profile focus | Native admitted executed buy/sell/unknown profile in the queried time/price window. Aggregated bins are not individual prints. |
| **Footprint** | Existing display `FootprintChart` and studies | Numeric plotting projections, display-rounded price rows, global candle interval and retained display cohort. Indicators and executed heatmap remain available. |
| **Native footprint** toolbar/directory route | Existing secondary native flow pane, transient Footprint focus | Native floor-binned buy/sell/unknown aggregates and native short-window buckets, not the display-session footprint. |
| **Liquidity & flow** | Existing paired native panes | Retains native modes, independent grouping, bucket, time/price navigation and freeze. |
| **Native book & tape** | Existing `DepthLadder` / native `Tape` owners placed in dedicated slots | Selected-primary grouped native L2 and retained prints. These owners also occupy analytical grid side slots; never duplicate owners. |

Use **Function directory** for the named routes or the chart workspace tabs.
Display Footprint's **Native footprint** button opens the native route.
**Display Footprint · executed heatmap** returns from Executed/native footprint.
The primary **Chart mode** retains Heatmap, Candles, Footprint, Profile, CVD and
OFI; the secondary retains Footprint/Candles. Focus is presentation, not a new
source selection. All fifteen global candle intervals and the separate native
1/5/10-second **Time bucket** controls retain their distinct meanings.

## Choice precedence without a new preference schema

- `WorkspacePreferences.nativeView` is optional. An unchosen value is omitted,
  not serialized as a fresh Footprint selection. With no explicit choice,
  **Market → Price action**, **Microstructure → Resting**.
- Existing explicit `footprint`, `price`, `orderflow` and `book` restore their old
  underlying views. Legacy explicit `desktopView: orderflow` remains meaningful;
  legacy default `desktopView: price` alone is not a chosen analytical view.
- New-user recommendations fill only absence. Task navigation retains source,
  session, replay cursor, grid and drafts; it does not apply a preset or overwrite
  an explicit analytical choice.
- Fresh Price/Resting recommendations do not force open the full Workflow
  inspector drawer. Microstructure starts collapsed when `nativeView` is absent
  and `bottomOpen` is false; a saved open drawer is respected. Explicitly opening
  it selects Core analytics. Restored/previously chosen views retain prior drawer
  behavior; an explicit drawer choice wins across navigation without a new
  durable write. This is independent of Exact measurement.
- Selecting Resting, Executed or Native footprint records the established
  underlying `orderflow` view; its focused lens/mode is transient. Reload restores
  that underlying view, not a new persisted lens enum. Explicit layout/preset
  application clears conflicting transient focus and wins in its existing scope.
- Five existing grid presets keep their declared underlying view. Named layouts
  pin a concrete old view, including their historical fallback when an old saved
  layout omitted it. Saving from a recommended entry pins that entry's underlying
  view; a saved layout is not an instruction to recalculate the destination default.
- Layout load does not restore old market evidence, source/instrument/cohort,
  replay cursor or Price action source. Current time/follow/freeze state retains
  its established ownership. Four legacy slots, six themes, eight panel identities
  and named-layout limits remain readable; no storage-key/version reset is needed.
- Precision, focused presentation, observed-price overlay, inspector width and
  explicit side-evidence override are transient, not additional durable settings.

## Side evidence and layout operators

There is one visible **Side evidence** combobox in the analytical header:
**Display book & tape** / **Native primary only** (`display` / `native`). The
native option's accessible name is **Native book & tape · selected primary only**.
It stays reachable when the chart cell is removed. Fresh recommended analytical
entry and focused Resting/Executed/native footprint recommend native sides only
when the actual `displayStatus` cohort is exactly `[selected primary]`, matching
the confirmed instrument and frame selection. Multi-instrument or unresolved
cohorts automatically retain Display across every lens. Explicit native selection
remains available and overrides that recommendation without changing cohort.
Explicit/restored legacy views retain the display-side default. An explicit side
choice overrides recommendations and remains reversible.
Requested native sides—recommended or explicit—stay native in available Book/Tape
slots after chart removal. Control and placement use the same effective policy:
native requested, `rightOpen`, at least one Book/Tape cell, and no dedicated
full-book chart ownership. With `rightOpen=false`, the combobox shows Display and
Native is disabled/unavailable with the saved-setting explanation. Dedicated
book/tape ownership or no side cells disables the selector with an explanatory
title. These layout constraints do not silently erase the requested side choice
or create durable state; native data still needs independent source eligibility.

Native primary side scope is not the cohort shown by Price observed flow or
numeric display studies. Selection does not manufacture eligible data. Native
missing depth stays unavailable; display primary-only mode must not substitute a
consolidated book. No side choice changes the financial target or collection.

Use **Edit layout** to add/remove Book/Tape cells or adjust their saved geometry;
existing hidden-side settings are respected. Where compatible, the **Chart and
side panels** separator resizes the grid via pointer or keyboard. Dedicated
native book/tape uses **DOM and tape split**; **Max / Restore** retains its pane
ownership. Narrow layouts retain stacked/pane access, not document-wide overflow
as a way to hide controls. Source/identity invalidation remains authoritative when
moving a retained native owner between placements.

In native DOM, **Group**, **Rows**, **Size**, **Cumulative**, **Follow midpoint**,
**Recenter DOM**, **Rescale depth**, **Freeze DOM** and **Scope & provenance** keep
their existing functions. Compact spread comes from eligible native
`GroupedLadder.summary`, not subtraction of formatted touch prices; unavailable
is not zero. Clicking/Enter/Space on a DOM price pins it; the **Cursor** link
carries that exact price to native charts, and Escape releases it. In native
**Time & sales**, **More → Rows / Side** filters presentation; select a time cell
for the pinned **Trade inspector**. **Freeze tape / Resume tape** is independent
of DOM, chart and replay pause. Current touch and a pinned historical print are
not one simultaneous observation.

## Exact inspection is not the Workflow inspector

Native chart toolbar **Exact measurement** opens **Chart Inspector → Exact data /
quality** directly; **More → Inspector** remains available. The inline detail
sidebar has a pointer/keyboard **Exact measurement width** separator and **Close**.
Use **Exact visible price row** / **Exact sampled time** for keyboard inspection.
The compact readout and exact table identify the drawn view/mode, row crop, price
origin, original strings and historical sample reference; **Current session
admission** is separately labelled. Opening/resizing/closing inspection neither
seeks nor thaws nor invokes operational actions. Closed expensive tables and
reference JSON are not constructed.

Received response, successful drawn snapshot and two-visible-frame presented/ACK
identity remain distinct. Inspection binds drawn geometry; freshness/ACK retain
the presentation fence. Resize, clear, failed draw and identity changes cannot
leave a valid-looking old pixel reference. **Paint & cursor diagnostics** reports
CPU draw, receive→paint and conservative publication→ACK, not GPU or one-way
exchange latency. Display Footprint's own successful-draw snapshot is explicitly
a numeric projection and has no native visualization ACK claim.

The header **Precision** disclosure offers **Price display precision** and
**Quantity display precision**: Native exact / 2 / 4 / 8 decimals. Approximation
is labelled; tiny nonzero values cannot masquerade as exact zero. Native originals
remain in titles/exact disclosures and never pass through rounded text for
queries, bins, comparisons or arithmetic. Price action distinguishes **Latest**,
**Historical selection** and **Selected latest**, with **Exact candle data** and
**Chart help & provenance** disclosures. Its positioning highwater is independently
queried; funding uses the inspected native interval and OI its actual unit.

## Overlay, units and continuity boundaries

**Resting / Heatmap → Observed price overlay** consumes eligible candle closes
already returned in that same primary native grid. Status is Off / Compatible /
Unavailable with a reason. Points are disconnected and non-interpolated; no ticker
history query, timestamp relabelling, missing-span fill or current-price projection
backward is allowed. Clock/source/generation/prefix, native units, time and visible
price bounds qualify the evidence. An overlay cannot refresh missing primary
resting evidence. **Fixed contrast** remains explicit and fixed as data arrives.

Unknown execution remains its own volume lane, never classified as a sell or
computed from floating residuals. Display unknown level trade counts use integer
`tradeCount - buyTrades - sellTrades`. Known zero is distinct from unknown/missing
coverage. Native footprint selection marks stay away from figures and compact
cells disclose omitted text; exact strings remain accessible. Partial history,
retention, subscription-history exclusion, stale/unavailable channels and frozen
snapshot provenance remain visible.

Coinbase BTC-USD spot has USD quote/cash and BTC quantity; its derivative
settlement metadata is **null**, not an invented USD settlement contract.
Hyperliquid BTC perpetual has USDT quote, USDC settlement and BTC quantity/OI.
No implicit FX or cohort-to-primary conversion is introduced. Display running CVD
is not native rolling CVD; book OBI is not event OFI. Browser projections of this
synthetic population do not change native eligibility or financial authority.

See [operator launch, populations and rollback](operate.md). PR4 event-investigation
and docket remain **DEFERRED**; these are handoff boundaries, not unimplemented
PR3 controls or authorization to start a new event model.
