# Tapephase Terminal

**Market Microstructure & Quantitative Research**

Chart redesign is implemented. See the
[verification record and limits](CHART_REDESIGN_PLAN.md#recorded-implementation-observations)
for gate receipts and actual captures.

Start with the [PR10 offline operator entry](live-market-reliability-pr10/README.md)
for the short inspection path, or [QUICKSTART](QUICKSTART.md) for the full manual.
Current stabilization evidence and pending final gates are separate in
[STABILITY_REVIEW](STABILITY_REVIEW.md); historical chart captures do not certify
the current change set.

## One session, one source

The `/` page is a single crypto terminal. Its six task destinations, footprint,
studies, native charts and workflow panels share one Python-backed session. Python owns
exchange connections, exact values, quality, replay and local accounting. The
browser consumes native events and projects display-only studies; it does not
open independent exchange feeds. Each browser document owns its own selection
and replay cursor, while native feed subscriptions can be shared safely.

There are no fiat currency products, browser API keys or alternate workspace
application. Crypto quote identities still matter: USD, USDT and USDC are not
interchangeable, and missing conversion evidence never becomes a 1:1 rate in
exact financial workflows.

## Launch

For the offline historical study, [install the macOS launcher](QUICKSTART.md#tapephase-and-lob-on-macos)
and run `tapephase replay` or `lob replay`. The ordinary operator demo below
is a separate workspace.

Use the [ordinary offline demo commands](live-market-reliability-pr10/README.md#ordinary-offline-demo):
existing locked Python 3.13.5, uv 0.8.4, Node 22.22.0/npm 10.9.4, a cleared
environment and fresh private state. Missing cached dependencies are a
prerequisite to resolve separately, not permission to install over the network.
Python serves `frontend/dist` at `http://127.0.0.1:8000/`; no production Node
server is needed. The sparse synthetic offline demo starts paused; **Play**
advances fixture deliveries, not exchange orders, and starts no recording.
The separate controlled preview is authored synthetic software exercise only,
never production deployment or market-performance evidence.

For optional test-only raw-capture generation and `serve --capture` registration,
see the [PR3 operator route](terminal-b2-pr3/operate.md). HTTP clients select the
catalog source ID actually returned, never a filesystem path or an assumed ID.
PR3 requires no live feed, account, credentials or network permission. Live data
being unavailable must not silently select demo. PR10 live qualification remains
[blocked](live-market-reliability-pr10/live-admission.md); ordinary `serve --network`
is not an authorized launch.
Demo and replay refuse venue OHLCV before any provider request. Use Observed
flow/session trades or offline Auto.

`serve --state-dir data/workstation-state` selects durable local storage (also
the CLI default). Keep that directory across restarts for managed recordings,
paper, journal and research. CLI research must use the same directory to appear
in the terminal. Reload creates a new session, not automatic adoption of an old
paper run.

For development, keep the Python API running on port 8000 and run
`npm --prefix frontend run dev`. Open `http://127.0.0.1:5173/`; Vite proxies
`/api`, including WebSocket upgrades, and `/health` to loopback port 8000. Port
5173 is strict. Neither Vite alone nor `vite preview` supplies the native API.
See [development](DEVELOPMENT.md), [API](API.md), [demo/CLI](DEMO.md) and
[replay](REPLAY.md).

## Display-only desk

The [operator guide](live-display/README.md) describes a separate,
volatile profile of this same terminal, not a second application:

```sh
python -m src.workstation.cli display --authored
```

It serves built production assets at `http://127.0.0.1:8026/` by default.
**Display only** remains visible independently of **Synthetic / authored**,
live or recorded source provenance. Authored startup selects exactly
`kraken:spot-v2:spot:BTC/USD`, with 12 starter quote watches across Kraken,
Coinbase Advanced, Binance.US and Hyperliquid. Its 51 active verified catalog
entries and suspended ADA are **authored fixtures**, not verified provider
listings. The two additional active examples are HYPE perpetual and `@107`
HYPE/USDC spot. No public provider is contacted or admitted.

Authorized display startup already obtains broad named native metadata; the
earlier default **Monitored** view exposed only starter watches, not the full
catalog. Discovering rows in the UI is a local browse, not new network discovery.

The **Monitored markets** ribbon and **Markets** dialog expose separate actions:

- **Browse markets** and `/` outside text entry open **Discover all**;
  the ribbon's **Open market monitor** opens **Monitored**. **Favorites** is
  passive; primary and explicit comparisons are independent memberships.
- Search exact IDs, asset/native symbols (including `@107` and `kPEPE`) or
  venue/product words. **Filter venue / Filter quote / Filter market /
  Filter settlement / Filter availability** narrow the local catalog, with exact
  quote and settlement asset IDs. Clear filters to return to the wider view.
  At most **48 rows** appear per page; unavailable/blocked reasons stay visible.
- Same-base-ticker groups help navigate across venues, not merge assets or prices.
  Decimal price/quantity sorts stay within exact native economic legs; missing
  values sort last and row order is held until explicitly re-sorted.
- **Monitor / Stop monitoring** explicitly replace quote watches, at most 48
  per document, 64 distinct across up to four owners. They do not change the
  primary, book/tape or analytical scope.
- **Open / Select** chooses the exact native primary. **Add comparison** and
  **Add context** independently request their named analytical scopes; merely
  opening a chart, changing interval or monitoring quotes does not do so.
- Stars do not subscribe or automatically persist. **Save list** explicitly saves
  only a version, exact favorite IDs and ordered watched IDs in optional local
  storage. **Restore list** explicitly restores validated quote watches, never
  primary or analytical scope; unavailable IDs prevent the whole restore rather
  than being silently omitted or substituted. **Forget list** removes the saved
  list, not current watches. Remembered favorites may appear passively, but watches
  never auto-restore on startup, source changes or tab activity. No observations,
  prices, timestamps or source metadata are stored; ordinary settings are untouched.
- Select one venue filter, then **Refresh listings → Refresh and reconnect**.
  Confirmation releases this live owner; any other live owner or pending
  reservation blocks the named metadata update. Confirmed success reconnects the
  same exact primary with starter watches and no restored optional analytical
  scope. An ineligible primary stays unavailable, never substituted. Refusal,
  timeout or failure is shown without automatic retry/reconnect. Existing
  authorization, traffic accounting and the absolute deadline are unchanged.
- Tab and Enter/Space reach and activate controls; Up/Down and Home/End navigate
  directory row actions, Left/Right and Home/End navigate the ribbon. Down from
  search enters results; Enter opens only an unambiguous exact or deliberately
  focused identity. Escape dismisses and restores focus. Browsing, favorites,
  view/filter changes and searches never trigger provider acquisition.

Hyperliquid `hyperliquid:info:spot:@107` and
`hyperliquid:info:perpetual:HYPE` are separate authored examples, not one fungible
HYPE market. HYPE/PURR perpetuals are documented USDC-denomination exceptions;
native collateral identity remains separate. `kPEPE` is not converted to PEPE
by matching a ticker. Coinbase's documented **USDT-USDC / EURC-USDC** exceptions
require verified distinct non-alias native metadata; other `-USDC` aliases remain
refused. See [identity details and source](live-display/README.md#select-monitor-and-inspect).

Compare native legs, not a synthesized USD/USDT/USDC price. Mid, touch sizes,
ticker Last, mark, oracle, index, funding and open interest retain their own
meaning and units; missing values stay unavailable. Quotes, context, book and
tape age independently. A current quote or healthy socket is not a synchronized
book/tape guarantee. Stale/disconnected/blocked values disappear rather than
remaining apparently live; reconnect starts a new owner and does not repair
missing history. Timing labels describe browser paint opportunities or
publication-to-ACK bounds, never calibrated exchange-to-screen latency.
Coinbase/Kraken heartbeats attest transport, not fresh checked depth or genuine
trades. `owner_busy; last_completed_presentation` marks a diagnostic held snapshot,
not fresh market evidence or proof of lost history. Terminal recovery and quote
recovery are distinct; native book and trade readiness must each qualify again.

The price-first desk retains all six themes, keyboard controls and narrow
Book/Tape access. Display preferences are tab-local and ephemeral, without
overwriting ordinary saved preferences. **Source / workspace** switches to the
offline demo or operator-registered immutable replay and back; the display-only
restriction survives the switch. **Replay** retains transport controls but
cannot record. Paper, journal, research/export and recording actions are not
available; server enforcement is independent of hidden UI controls.

Inspect transport budget/reasons and native readiness separately in **System**.
The shared lifetime defaults to one hour for personal display and 15 minutes
for authored feeds (`--duration-seconds`, 1–28800). Traffic limits apply over
the trailing 900 seconds, including 960 shared subscription messages charged
before send (heartbeat subscriptions and reconnects included, not active logical
subscriptions). Cumulative counters are not remaining allowances.
Expiry, exhaustion or denial is not resolved by
refreshing the tab. Stop the service with Ctrl-C; source switching and document
close release that document's leases. See
[wire fields and recovery rules](API.md#display-only-profile).

This profile does not authorize ordinary `serve --network`, capture, execution,
provider-data publication or AI use of market observations. The
[research](live-display/research.md) transfers design principles only; the
[earlier admission decision](live-display/admission.md) used a zero-provider-request
budget for authored qualification, not a current personal-display budget.
Personal public display has separate rights prerequisites from authenticated
account/trading services, not blanket approval from public access.
The [eligible four-hour example and observation limits](live-display/README.md#human-public-use-only-with-independent-permission)
cover only simultaneous Coinbase Advanced/Kraken BTC/ETH/SOL spot USD quotes and
intermittently eligible Coinbase BTC-USD primary book/tape—not guaranteed coverage
or Kraken native analytical proof. This does not authorize new unattended access
or a new live qualification. The ordinary controls below remain unchanged.

## Task navigation and shared controls

Use the **Task navigation** rail or the visible **Function directory** in the
command header:

| Destination | Working surface |
| --- | --- |
| **Market** | Existing chart/grid workspace, recommending **Price action** only when no analytical view was chosen. No workflow dock chrome by default; **Workflow inspector** opens chart-adjacent workflows. |
| **Microstructure** | Same grid/session, recommending **Resting** only when no analytical view was chosen. Fresh recommendations do not force open the workflow drawer; explicitly opening it selects **Core analytics**. Restored/previously chosen views retain prior drawer behavior, and explicit drawer choice wins independently of Market. **Cross-market CVD** and **Liquidation zones** directly open the corresponding read-only intelligence lane here. |
| **Capture & Replay** | Search managed recordings and registered replay sources, inspect frozen scope, deliberately load an eligible source, navigate exact deliveries, or read a bounded event window. |
| **Simulation** | Full-page **Paper** by default, with **Costs & proposed risk** and **Journal** tabs. |
| **Research** | Full-page read-only **Research** reports by default, with **Market intelligence**, **Core analytics**, **Alerts** and **Context** tabs. Alert edits remain explicit; this is not browser research execution. |
| **System** | One native evidence workbench: **Overview** incident triage and explicit workflow reads, **Channels** scoped book/trade and shared ingestion evidence, **Timing** latest owner observations and passive last-painted receipts. |

### A first investigation

Press **⌘/Ctrl K → Desk guide** for a walkthrough that stays out of the chart.
The directory shows current source, symbol, state and replay cut. In the paused
synthetic demo, choose **1m**, open **Delivery transport**, and explicitly seek
to delivery **5000**. Return to Market and search for **Trade delta**. The
directory focuses the study; you decide whether to enable it. On exchange-clock
history it focuses **Session trades** instead, without switching clocks.
Focus the price plot and use Left/Right to inspect adjacent observed bars.
Separate buy/sell/unknown; a missing delta is not zero. Try **Compare markets**
and inspect native denominations before interpreting basis.

Search **costs**, **paper**, **journal**, **core analytics**, **alerts**,
**market intelligence** or **offline reports** to open the named panel, not
just its parent task. **Basis** opens Market's comparison. No search submits
a form. In the task rail, arrows or Home/End move focus; Enter activates.
In the directory, Home/End jump through results only with an empty query.
The rail's expanded state is local to this browser. Market remembers its
inspector tab with the drawer, including in named layouts. Reopening restores
presentation, never a prior observation, accounting authorization or cursor.

The directory opens destinations, existing chart views and control surfaces.
Its preset and saved-layout results only expose their controls; apply or load
a layout explicitly there. Searching does not select a native instrument,
start/stop a capture, move replay, submit paper orders or reconnect.
Task navigation retains the document's session, selection, cursor and working
drafts; it does not apply a preset. Existing saved chart/layout preferences win.
An absent optional `nativeView` remains absent: destination recommendations are
not saved choices. Explicit legacy views, presets and named layouts keep their
established underlying view. Explicit choices win; Resting/Executed/native
footprint focus is transient presentation over existing native chart owners,
not a new backend scope. See [lens mapping and precedence](terminal-b2-pr3/lenses.md).

The instrument/context strip remains below the header. The shared **session
band** above the status footer keeps **Source / workspace**, **Watchlist**, transport
status, reconnect and source/instrument details reachable across tasks. On Capture &
Replay, the same replay controls move into the task. Open the incident disclosure for its
exact reason and explicit recovery actions; **Diagnostics** opens System.
These access paths do not replace the real operational controls.
See the [B.2 navigation and control migration packet](terminal-b2-pr2/README.md).

## Market intelligence

Open **Research → Market intelligence**, or use **Cross-market CVD** /
**Liquidation zones** beside **Workflow inspector** in Microstructure. Direct
actions stay in Microstructure; the existing Research reports remain the default
Research tab. One read-only workbench exposes these separate evidence lanes:

| Lane | Interpretation |
| --- | --- |
| Datasets & coverage | Selected publication, source products and coverage limitations. |
| Cross-market CVD | Qualified signed flow and segments; aggregate, execution, kline and observed bases are not interchangeable. |
| Cohort positioning | Dated sampled population, exposure and support; not a census of traders. |
| Forced liquidations | Reported forced orders/fills with source-specific price and side semantics; not a complete liquidation tape. |
| Reported thresholds | Aggregate account-reported threshold evidence, separate from actual executions. |
| Liquidation zones | Conditional model scenarios and assumptions; not queued orders or calibrated probabilities. |

The operator must configure `LOB_INTELLIGENCE_ROOT` to an existing local catalog
before serving it. Unset configuration is explicitly unavailable. Opening the
surface performs no download, collection, catalog initialization, replay action
or Paper operation. See the
[market-intelligence operator guide](market-intelligence-pr8/README.md) for
local setup, admission/rights boundaries and evidence status.

Choose **Time basis** and **Resolution**, then **Apply view**. **Time &
publication** accepts exact valid-window cuts, a knowledge cutoff and an optional
bundle digest. **Exact publication & clocks** discloses the resolved identity and
times: valid time describes the evidence; knowledge time describes local
availability, not what the native replay session knew. Pages retain that
publication until an explicit selection or **Refresh current publication**.
Plot selection links to the exact row; inspect its units, source, method,
coverage, reason and omissions before interpreting a value. Missing, suppressed
or unsupported evidence is not zero. Controlled engineering bundles do not
establish market coverage or trading usefulness.


## Market and display controls

The compact instrument/context strip exposes **Instrument**, **Venue**, **Market**
(**Perp / Spot**) and the global **Candle interval**. **Theme** and **Chart layers**
are in the command header's display controls. Instrument search groups native
choices by quote/market and matches case/separator-normalized
symbols and venue keywords; normalization never changes the selected native
identity. Choices come from the active source catalog, including unverified
streaming-only candidates. Friendly venue labels retain native IDs.
**All perps / All spot** filters already admitted display evidence; it does not
subscribe to a cohort. Observed Price action, footprint and studies use the
display scope; ticker Price action and financial actions keep the exact primary.
All share one persisted interval selector.

A fresh live session chooses only verified eligible Kraken BTC/USD spot
(`kraken:spot-v2:spot:BTC/USD`) when present, otherwise **Selection unavailable**.
An explicitly saved unavailable exact market is refused, not replaced. The
default live scope is that primary's two canonical book/trades keys. In
**Watchlist**, **Pinned markets** and **Discover all** separate saved identities
from subscriptions. **Pin / Unpin** is independent of layouts. Selecting the
market row changes primary; **Add comparison / Remove comparison** and supported
**Add context / Remove context** change only those named scopes, preserving
primary generation/history. Browsing, **Inspect market**, pinning, display
filters and chart presentation never subscribe. Read each book/trade lane:
not checked, waiting, stale and incomplete do not mean current.

The desktop KPI strip uses one compact horizontal line with internal scrolling
rather than consuming additional chart rows. Compact source/clock/coverage
provenance stays visible; disclosures retain full native details and reasons.
Narrow layouts can wrap/stack. Session KPIs are observed-flow statistics, not
statistics silently recomputed from independent historical ticker candles.

**Indicative aggregate · N venues · quotes retained** means a display aggregate,
not normalized execution prices. USD/USDT/USDC prices may be combined without
conversion. Do not use that display as an executable arbitrage quote or paper
fill input. Quote, settlement, contract units and source quality belong to each
native instrument.

Native public adapters cover Binance global spot/USDT USDⓈ-M perpetuals and Bybit
spot/USDT linear crypto perpetuals, OKX spot/linear perpetual swaps, Bitget
spot/USDT perpetuals, Coinbase spot,
Hyperliquid perpetuals and Deribit BTC/ETH inverse perpetuals, plus Binance.US,
Kraken and KuCoin spot. Availability is catalog-, region- and provider-dependent.
Depth continuity, aggressor-side provenance and historical-candle support differ
by feed; adapter presence is not all-symbol or all-channel certification.
Discovery excludes Bybit linear TradFi products (stock, ETF, commodity and
forex classifications) and Bitget RWA/non-perpetual futures classifications.
Native crypto quantity, quote and settlement metadata remain intact.

For explicitly requested candidates, Binance and Bybit can subscribe without
verified REST metadata. **Streaming-only metadata** means tick, lot and order
limits are unknown, not that delivered data is synthetic. Charts and recording
may work while exact financial workflows remain disabled.
Outside the pair-specific Kraken startup reference, metadata lookup is explicit:
**Watchlist → Discover all → Venue to discover → Discover this venue**.
It checks only the named official venue catalog, not book/trade readiness;
browsing never fans out requests. Respect refusals; do not route around them.
Catalog candidates, native books, retained non-history prints and verified
financial metadata remain independent evidence. A healthy book cannot qualify
the tape, and source readiness cannot certify every feed.
**Source & instrument details** retains metadata warnings. If newer verified
metadata becomes available, close other sessions and stop recordings holding that
instrument, then reconnect/reselect; existing shared streams keep their old version.
Bybit uses the [official equivalent mainnet REST host](https://bybit-exchange.github.io/docs/v5/guide)
`api.bytick.com`, which remains subject to regional restrictions.

In Market/Microstructure, the command header's **Layout preset** selector offers
**Order flow**, **Price focus**, **Liquidity**, **Volatility** and **Execution**,
alongside **Saved layouts** and **Edit layout**. **Edit layout** moves the toolbar
into the workspace and exposes panel add/remove, move and resize controls;
**Finish editing** leaves edit mode and returns the toolbar to the header.
Drag the handles, or focus **Move / Resize** and use arrow keys for one-cell
changes; Escape cancels dragging. Minimum sizes, grid bounds and collisions
prevent overlapping panels. Desktop rows fit a fixed **12-logical-row** page to
remaining workspace height, with **12 columns**, 6px gaps and a **24px minimum
row height**. Banners/toolbars resize row pixels without rewriting saved cells;
custom extents and short windows can scroll. **Price focus** fills the 12-row page.
At widths ≤965px, panels stack in reading order and pointer dragging is disabled.
Choose **Move / Resize**, then direction buttons or arrow keys to edit the saved
desktop geometry; visible guidance explains the stacked view. These browser-local
controls and six themes do not create another session.
Where the desktop grid has a compatible chart/side-panel boundary, the **Chart
and side panels** seam resizes both sides: drag it, or focus it and use Left/Right.
Escape cancels a drag. The seam edits the same saved grid geometry; it is not a
second layout or a change of market scope. It is absent in stacked layouts and
Native book & tape inspection.

### Display footprint and studies

Use **Bid × Ask / Delta / Volume**, **Profile**, **Executed heatmap** and
**Indicators** to configure the footprint. Indicators include session
VWAP/deviation bands, POC/value area, high/low, imbalance ratios and stacked
levels. Drag to pan, wheel to scroll, Ctrl/⌘+wheel to change row height and
Alt+wheel to change candle width; **Live** or double-click restores following.
**Executed heatmap** shows traded-volume profile intensity, not resting depth.
This **Footprint** tab is the existing numeric display-session aggregation, not
the exact native floor-binned footprint. **Native footprint** in its toolbar
opens the native route; **Display Footprint · executed heatmap** returns from
Executed/native footprint without changing the selected financial primary.

Optional **Indicators → Resting liquidity** draws retained native historical
depth behind footprint cells. **Opacity** and **Stable quantity ceiling** are
persisted controls (defaults: off, 30% opacity, ceiling 10 in the legend's
quantity unit). The ceiling stays fixed until you edit it; new data does not
recolor old observations through automatic normalization. The legend identifies
the selected-primary venue, unit and sampling. In an aggregate footprint this
is **primary-only**, not consolidated depth. Only compatible native receive-clock
evidence is projected; unknown spans remain blank, not today's book repeated
backward. Requests cover at most the latest 30 minutes, with one- or five-second
sampling and no more than 600 columns. Longer footprints and incomplete native
coverage show **bounded/limited history**; older or unavailable spans stay blank.
Hidden footprints stop resting-history queries.

Optional **Indicators → Large prints** uses **Minimum base size** (default 1;
layer off by default). Bubbles carry venue text for individual retained native
trades, not aggregate footprint cells. Hover a badge or open **Inspect retained
large prints** for exact native venue/instrument, price, quantity and timestamp
references. At most 200 candidates are retained for this layer; overlapping
badges may be suppressed visually without becoming combined trades. These
layers do not establish complete historical depth or trade coverage.

Book grouping, primary/consolidated depth, tape size filters and study
resolution/window controls are local to their panels. Primary-book mode reports
a missing primary; it never silently substitutes a consolidated book.
CVD (including its display variants), volume z-score, depth/imbalance and
realized volatility use delivered native observations.
Insufficient windows remain warming; unknown aggressors contribute separately
accumulated unknown base volume and total volume, but zero directional delta,
never silently sells. Level unknown trade count is the integer total less known
buy/sell counts. Profile, flow-bar and volume-Z projections retain that partition.
The status strip exposes coverage reasons, unknown-side and history-trade counts.
Subscription-history prints retain provenance on tape but are excluded from
ordered studies; they do not establish continuous observed live flow.

Display footprint measurement reads the completed display draw's row/candle
snapshot and geometry, not a newer store update. Its numbers are plotting
projections, not full native aggregate strings or native paint ACKs. Display CVD
is running retained-session flow; native CVD is a rolling receive-window metric.
Book OBI is not native event OFI. None of these displays changes native financial
eligibility, accounting or order authority.

Session/generation/source/instrument boundaries clear obsolete presentation
history. Price Action, footprint and interval-based studies share the global
choices **1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 3d, 1w, 1M**.
Observed fixed buckets floor against the Unix UTC epoch, including
Thursday-aligned weeks; `1M` runs from one UTC month start to the next.
Ticker history preserves native provider alignment and supports only its
advertised intervals. Interval, tick/indicator and venue changes recompute
retained trade inputs without restarting the native session.
Trade-study rebuilds retain independent depth/imbalance history; changing the
depth cohort resets that history separately. Busy workflow mutations pause
polling without clearing same-owner caches or the delivery cursor. Bounded
coverage is not full exchange history; missing prints are never invented.

The display bridge reads `/api/v1/market-data`, draining bounded pages
sequentially when `has_more` is set. Live and advancing replay poll about
150 ms after completion. Only an accepted final page whose cursor and highwater
match a paused/ended replay delivery can wait two seconds for its next read.
A changed delivery, generation, playback or owner interrupts that wait. This
does not suspend collection, fabricate freshness or acknowledge chart pixels.
The idle socket still publishes full frames about once a second. Selection,
replay and Paper resume wake it; the five-second stream watchdog is unchanged.
Its exclusive delivery/event cursor advances over nontrade events too. Trades
and additive continuity boundaries are consumed in canonical cursor order.
A trade-stream gap/reset or per-trade source-identity change removes that
stream's obsolete trades and restarts its studies, not unrelated stream evidence
or valid depth. Ordinary heartbeats and book-only controls do not reset trade
continuity. Authoritative global and per-stream retention floors prune obsolete
prints even when a caught-up page reports no cursor gap; unrelated retained
streams survive. The browser retains at most 100,000 exact cohort trades and
discloses truncation, but cannot extend the server's available history. Native
admitted history is capped at 10,000 trades / 8 MiB; live raw delivery retention
is separately bounded to 4096 batches / 8 MiB and can retire trades earlier.
The source's projected `display_frontier_ns`, not browser wall time, closes an
existing bucket after its boundary even without another print. This creates no
empty buckets and does not prove complete trade coverage.

Books expose up to 100 levels per side, with native quality/eligibility and
omission counts. Base quantities and quote notionals come from native contract
valuation, not a browser assumption that every contract is one base unit;
unavailable conversions remain null. Replay pages stop at the actual delivery
cursor and use source time, not today's wall clock. See the
[market-data contract](API.md#native-market-data-delivery).

**Coverage** distinguishes a primary trade's clock observation from latency.
The observed wall delta is the collector receive timestamp minus the venue's
event timestamp, using the latest retained non-history print for that primary.
Its sign and original nanosecond timestamps are inspectable. A negative
difference can reflect skew; zero or a positive value does not establish clock
synchronization either. Missing evidence is unavailable, not zero. In a replay
this describes capture time, never playback delay. Synthetic timestamps do not
measure a provider. Book and tape freshness use separate same-clock evidence.

## Source, workspace and recordings

Open **Source / workspace** in the session band for **Data source**; layout
controls are in the Market/Microstructure command header (workspace toolbar while
editing). Source choices distinguish live, recorded replay and synthetic demo, with readiness and
reasons. URL `?source=<catalog ID>` takes precedence over an explicitly saved
choice, then the server preference. A requested unavailable source stays
unavailable rather than being substituted. Source changes fence foreign
instrument, clock and workflow evidence; connection status alone is not data
quality.

**Watchlist** retains search and filters across **Pinned markets / Discover all**.
Absent pinned exact identities remain visible without a substitute. Selecting
an instrument closes the popover and returns focus to its summary. Floating
source/workspace, Watchlist, DOM settings and tape settings close on outside
interaction or **Escape**. Capture & Replay remains inline; opening Watchlist
does not close its controls. **System → Diagnostics** opens the raw evidence
workbench without creating a session or reconnecting: retain source/receive UTC,
native key, mode/generation, gap range, retry/response details and full reason
codes separately from the short trader-facing message.

**Saved layouts** contains **Saved layout**, **Layout name**, **Save layout**,
**Load layout**, **Rename layout** and **Delete layout**. Save up to **12** unique
names of **1–40 characters**; saving a duplicate name is rejected, not an
implicit overwrite. Layouts contain geometry and display settings, not backend
sessions, capture files, paper ledgers or cross-device state.
Outside pointer interaction, focus leaving the menu, and **Escape** dismiss
Saved layouts without clearing the pending name or selected layout. Escape
returns focus to its summary; successful load also closes the menu and restores
summary focus.

Migration imports the four legacy workspace slots as named layouts and retains
existing market-source/timeframe preferences. Loading retains the current
source, instrument, cohort, replay cursor and Price action source choice; it
does not restore old market data. Current temporal/freeze state also remains
current rather than being recovered from a saved layout. Shell theme/layer
preferences and native workspace preferences remain browser-origin-local.

### Managed recording

1. Select a ready live source and the native instrument to capture.
2. Open **Capture & Replay** and choose the inline **Capture scope**: **Selected instrument**
   (`instrument`, default) records all primary-instrument owned channels,
   including book/trades and any reference/context channels. **Session cohort**
   (`cohort`) records all native session-owned keys, including context/reference
   streams, not just visible chart venues. Choose **Record selected instrument**
   or **Record session cohort**. Recording is live-only. Scope and keys are fixed
   at start; later selection changes do not retarget recording. Default capture
   does not require unrelated cohort channels.
3. Choose **Stop recording** to finalize and validate the capture. Closing its
   owning session (including disconnect) also finalizes it; server shutdown
   finalizes all active captures. The server owns paths under
   `--state-dir/recordings`; the browser never chooses filesystem paths.
4. Use **Search recordings**, **Filter** and **Sort** in the recording library.
   **Inspect** reveals row metadata without changing the owner. **Load recording**
   explicitly replaces the document's native session with the selected ready source;
   its separate action area identifies this consequence before activation. Inspection
   and delivery preview are not loads. **Play** and **Seek** operate the already
   loaded source. Loading stays disabled until eligibility and capture ownership
   are confirmed; stop an owned capture deliberately before loading another source.
   An externally registered `serve --capture` source need not have a managed row,
   frozen-scope summary or owner. A synthetic recording is still synthetic.

Only the active owning session can stop its capture; another tab cannot adopt
it. Bounds are one active capture per session, two per server, 64 retained
managed entries and 128 MiB per capture. Capacity rejects new captures instead
of silently deleting older entries; no browser deletion API is provided.
Each row exposes **Captured instruments and channels**. Scope, instrument IDs
and channel summaries persist across restart; they declare capture membership,
not proof that every channel delivered evidence.

Incomplete/error states remain visible and are not advertised as complete
replay history. An active recorder can already report incomplete/error, so
inspect its ownership as well as status. On restart, the server recovers and
verifies managed entries, rediscovers complete replay sources and preserves
interruption/verification reasons. Keep the state directory for persistence.
A successful recording validates only its frozen scope, not full exchange depth
or all symbols. Missing channel evidence or an incomplete capture is not made
complete by choosing either scope, stopping successfully or restarting.
Interrupted mutations may already have committed: refresh before repeating
them. See [managed recording API](API.md#managed-recordings) and operator
[recording/storage contracts](RECORDING.md).

### Replay

The shared **Play**, **Pause**, **Step**, **Reset**, **Speed** and **Delivery → Seek**
operate the native replay engine. On Capture & Replay, **Delivery transport** shows
the same controls with a visual delivery preview. Dragging or using the arrow keys
stages a target; only **Seek** submits it. The native admission readout is not a
prediction from the slider. Seek uses an exact delivery index, not browser
wall time. Seeking disables obsolete action surfaces; reset/rewind/source or
generation changes invalidate old evidence. Two tabs do not share a mutable
cursor. Replay controls are unavailable in live mode.

Pausing replay stops its source clock. Freezing a chart, DOM or tape only holds
that presentation; it does not pause replay, collection or recording. Old
recorded timestamps are judged against the replay cursor, not today's wall
clock. Demo remains explicitly synthetic even while playing.

An observer failure during replay step, seek or instrument selection fences the
partial operation: it is not publishable healthy state and cannot continue with
Play/Step. Use an explicit **Reset** or **Delivery → Seek** to rebuild a complete
prefix. This is fail-closed recovery, not rollback or automatic retry.

### Investigate admitted events

Open **Event docket** in Capture & Replay, or find it in **Function directory**
on Market/Microstructure. Choose an inclusive window of up to 16 admitted deliveries
on the current primary, then **Read event window**. History reads are explicit,
not a recording-wide index. Each singleton request supplies its row's exact
delivery; native ingest ordinal, event index, receive wall/monotonic clocks and
optional exchange time retain their separate meanings. Filter the returned sample,
select a row and expand **Exact event envelope**. A truncated delivery has no safe
event-offset continuation; no suffix is silently treated as empty.

Opening an analytical lens does not select a historical chart pixel or rewind the
current book. **Stage delivery for seek** copies a proved delivery into the shared
transport; **Seek** is a separate reconstruction. A recorded continuity gap can
coexist with a complete capture; subsequent source changes and snapshots do not
backfill missing observations. See the [PR 4 history contract](terminal-b2-pr4/history.md).

## Integrated native charts

The four analytical tabs are **Price** (accessible name **Price action**),
**Resting**, **Executed** and **Footprint**; **Liquidity & flow** and **Native book & tape** remain secondary
views. Price action uses its existing candle renderer; Resting focuses native
historical depth, Executed focuses the native executed profile, and Footprint
retains the display-session renderer and indicators. **Native footprint** in
that toolbar (also in Function directory) focuses the existing native flow pane.
Modes remain available; none of these routes starts a session or changes scope.

For a short price-aligned inspection, use **Price → Inspect 2D resting + prints**.
It opens the existing Resting field with native prints/BBO enabled, not a new
subscription. **Inspector → Exact data / quality** exposes the selected native
price row/time and retained execution references. **Print-size scale ceiling**
is separate from resting-color calibration. Depth samples appear only at their
observed times; gaps remain blank, not stretched walls. Disappearing liquidity
does not identify a cancellation, fill or spoof; clustered dots are not one trade.
From Price, **Inspect retained print** opens **Retained actual print · independent
receive clock**. Compare its receive/exchange clocks with current book state:
inspection is not replay seek, and ticker exchange time is not observed-flow time.
**15m focus / Retained hour / Retained day** use loaded price context only;
longer buttons require enough retained span. Price history, order flow and native
depth horizons remain independently disclosed.

With no explicit/restored view, Market recommends Price action and Microstructure
Resting. An explicit legacy view/preset/layout wins instead; changing destination
does not load a preset. See [precedence](terminal-b2-pr3/lenses.md).

The single visible **Side evidence** combobox selects **Display book & tape** or
**Native primary only** (accessible name **Native book & tape · selected primary
only**). Fresh recommended entry and focused Resting/Executed/native footprint
recommend native sides only when the confirmed actual display cohort is exactly
the selected primary. Multi-instrument or unresolved cohorts automatically retain
Display in every lens; explicit native selection remains available. Restored
legacy views retain their display-side default. The explicit side choice
is reversible. Requested native sides, whether recommended or explicit, stay
native in available Book/Tape slots after chart removal. The selector reflects
actual placement: a saved hidden-side setting shows Display and disables Native
with an explanation; the dedicated book/tape view or no side cells disables the
side selector with an ownership/layout explanation. No cells are silently added.
Native sides are selected-primary evidence, never the display cohort. Actual
source eligibility governs data availability independently of this placement.
The native ladder/tape owners move between grid side cells and the dedicated
Native book & tape view; duplicates are suppressed. Missing cells/hidden saved
sides are disclosed, not silently restored. Desktop side geometry can be resized
with pointer or keyboard; narrow views retain stacked access.

Hidden native panes remain mounted, preserving independent frozen evidence while
suspending unnecessary queries/paint. Switching tabs does not thaw them.
Source/generation/clock/prefix fences still discard obsolete evidence.
Bring a chart into view to resume eligible rendering and paint acknowledgments.

### Measurement and display precision

In a native chart, select a plotted location or use **Exact measurement** to open
the existing **Chart Inspector** and **Exact data / quality** directly.
**Exact visible price row** and **Exact sampled time** support keyboard selection.
The inline sidebar's **Exact measurement width** separator supports pointer and
keyboard resize; **Close** returns the field's room without changing source,
replay admission, freeze or price grouping. Expensive exact tables mount only
while their disclosure is open.

The compact readout and inspector identify the successfully drawn view, mode,
row crop/origin and historical sample reference. **Current session admission** is
separate: selecting an older observation does not seek replay or replace current
touch. A received response is not a draw; a draw is not the two-visible-frame
presentation ACK. **Paint & cursor diagnostics** separates CPU draw,
receive→paint and conservative publish→ACK timing; none proves GPU completion or
exchange-to-screen latency. Failure/clear/resize invalidates displayed identity.

The analytical header's **Precision** disclosure has **Price display precision**
and **Quantity display precision**: **Native exact**, **2 decimals**,
**4 decimals**, **8 decimals**. These transient formatting choices do not change
axes, grouping, requests, native values or durable preferences. Rounded values
carry `≈`; tiny nonzero values remain nonzero rather than becoming an exact zero.
Exact titles/disclosures remain available, including **Exact candle data** in
Price action. **Latest**, **Historical selection** and **Selected latest**
distinguish Price readouts; arrows inspect, Escape clears selection and Latest
restores current/follow. Native exact formatting does not make a display-study
number an exact native financial value.

### Price action

Price/volume use TradingView Lightweight Charts **5.3.0**, while exact values,
provenance and accessible inspection remain native. This is a renderer, not a
data subscription or the full TradingView drawing/indicator product.

Price source preference **Auto** chooses **Ticker history** (`venue_ohlcv`) in
live and **Observed flow** (`session_trades`) in demo/replay. Explicit source
choices persist. Ticker history is one exact selected primary instrument;
observed flow uses the actual primary-first selected cohort and labels aggregate
scope. Aggregate quotes remain indicative without conversion and never become
fills. The top bar is the only timeframe control; unsupported venue intervals
remain explicit instead of silently switching interval/source.

Ticker requests do not depend on the observed cohort becoming ready or the
collector supplying healthy books/trades. A connected session with its selected
native instrument can keep historical ticker polling during a collector error;
loading/seeking and source/session/generation fences still apply. Collector
health and ticker availability are separate, not interchangeable status signals.

Observed trades carry exact `display_time_ns`: a source-owned receive-wall anchor plus
the matching receive-monotonic delta. Integer nanoseconds are floored before
bounded display conversion; exchange timestamps and browser time do not select
buckets. Native delivery order determines open/close within a bucket. Replay
cannot expose future prints, and source/generation/cohort/interval changes
discard obsolete responses.

Retained already-delivered prints form bounded, explicitly partial coverage.
Unknown base sizes and subscription-history prints are excluded with reasons.
A short demo cannot supply days of hourly history; no missing/zero-volume filler
bars are invented. A time-closed bar is not a completeness certificate.
**Ticker history** is a separate exchange-time source, never stitched into
observed candles or substituted for a cohort aggregate. Selection requests a
recent target of 300 bars, subject to provider limits. Panning toward the left
edge fetches older pages without fitting the whole accumulated history.
Native interval alignment, provider limitations and partial/closed flags remain
visible. Kraken is recent-only (720 native bars); Hyperliquid is limited to its
recent 5,000-candle window. A short or empty response alone is not proof that all
older history is exhausted.

Public ticker history requires a live source and its exact pinned instrument.
Demo and replay refuse it before provider I/O: **current external history is
not replay evidence**. Observed candles remain bound to the delivered prefix.

Drag to pan, wheel/pinch to navigate, and drag the price scale to adjust it.
**Auto** fits the price scale; **Log** selects logarithmic price display (invalid
nonpositive/unrepresentable data stays explicit). **Fit** fits only loaded
history; **Latest** returns to the recent window/following. Panning back detaches
follow so a refresh does not snap forward. **Right margin** is future whitespace
in bars, default **5**, not seconds or unobserved future data.
Hover or focus the chart and use **←/→** for exact OHLC/volume inspection;
keyboard navigation remains available alongside the non-canvas readout.

Plotting uses exact decimal arithmetic before bounded numeric conversion.
Lightweight Charts receives an explicit decimal-power `base` alongside `minMove`
for price, volume and compatible positioning, avoiding a rounded reciprocal of
a tiny quantum. Linear plotting can offset large prices; log requires positive,
representable values. Distinct exact values that collide on a numeric coordinate
produce **Unsupported chart precision**, not rounded financial evidence.
Original strings remain in the readout/table. Detached navigation retains its
fractional left anchor and pixel bar spacing through prepends and deferred
axis-width changes; the changing-precision browser regression covers this case.

Visible usable history uses labeled **5-second polling**, not streaming candle
subscriptions. Forming buckets and overlapping corrections update in place.
Failed refreshes retain same-series bars with a stale label; older-page failure
does not discard usable loaded data. Fetched/checked times are not proof of
exchange freshness, and time closure is not a completeness certificate.
The mounted query holds at most **10,000 bars**. At that cap, growth pauses with
an explicit limit notice rather than silently evicting loaded/visible history.
Use the explicit history-reset action to discard retained history and reload the
recent page before continuing growth; ordinary Fit does not clear the cap.
See [native candle contracts](VISUALIZATION.md#historical-price-candles).

**OI & funding** is **off by default**. When selected in Observed flow, compatible
retained positioning appears in independently scaled panes under volume on the
same receive-time axis. Missing or mismatched series do not reserve blank panes.
Observed Hyperliquid context is not exchange-time ticker positioning, so this
option is unavailable in Ticker history.

The exact readout retains open interest and its in-bucket change in the supplied
unit, the observed funding fraction with its own interval, and approximate simple
annualization where supported. A selected perpetual is preferred; any related
Hyperliquid perpetual is explicitly labeled as **not the selected instrument**.
Funding sign describes payment direction, not price direction. These observations
are neither aggregate OI nor the funding model used by Paper. Unobserved intervals
remain missing; no positioning-history backfill is implied.
See [positioning panes](VISUALIZATION.md#open-interest-and-funding-beside-price).

Actual implementation captures (separate from the
[synthetic design mockup](media/chart-redesign-mockup.html)):
[1440 dark](evidence/chart-redesign/live-price-1440-dark.png),
[1440 light](evidence/chart-redesign/live-price-1440-light.png),
[1280 dark](evidence/chart-redesign/live-price-1280-dark.png),
[390 dark](evidence/chart-redesign/live-price-390-dark.png).
**Caption:** live ticker history can remain current while a visible
`analytical_queue_overflow` collector incident leaves observed flow unavailable.
The captures do not show collector recovery.
[Finite browser observations](CHART_REDESIGN_PLAN.md#recorded-implementation-observations)
cover Binance 300→600→900 backfill, retained normal-precision inspection, forming
updates and actual rollover to 901 bars, all 18 theme/size states, continuous
touch pan/pinch interaction and a bounded resource sample. Gate receipts are
maintained in that record rather than inferred from screenshots.


### Liquidity & flow

The native paired charts expose resting liquidity, short-horizon candles,
executed-trade footprint/profile and shared-core CVD/OFI. Each retains its own
mode, interval, price grouping, viewport, freeze and inspection settings.
**More**, settings and **Inspector** expose exact data, navigation, quality and
paint diagnostics. Missing history and row cropping remain disclosed.
On Resting/Heatmap, **Observed price overlay** is an optional, transient layer of
eligible native candle **closes** from the same returned grid. Disconnected
points are not interpolated, joined, forward-filled or replaced by ticker
history. **Observed price overlay status** reports Off, Compatible or an
Unavailable reason. Primary identity, generation, source clock, admitted window,
visible price bounds and native eligibility still apply. A price overlay cannot
make stale/missing resting evidence fresh. **Fixed contrast** remains fixed as
data arrives; unknown coverage is not zero.
Pixel-linked cursor/readout evidence belongs to the successfully painted view,
mode and crop, not newer unpainted data. The closed Inspector does not construct
its expensive tables; reopening retains disclosure preferences. A failed canvas
clears valid-looking evidence and reports an error; sibling panels can still paint.

**Auto group** fits eligible native evidence. **Follow latest** moves with the
source-clock frontier while preserving the painted duration. **Fit time** uses
available native extent; **Recenter price** resets price geometry only. These
are distinct operations, not synonyms for resuming or unfreezing a chart.

**Cursor** links exact source time/price without synchronizing ranges, grouping
or freezes. Moving from a chart into the native ladder transfers the linked
cursor to that exact price. **Link chart time ranges** separately synchronizes
time navigation, not price origins, buckets or overlays. Off-screen exact prices
never select an unrelated nearest row. Ownership/clock changes invalidate obsolete links.
This linking is for Liquidity & flow and the native book/tape, not Price Action's
independent OHLC/positioning cursor. Per-pane settings do not select independent
instruments or create extra market sessions.
Native receive-clock UTC/local labels are not exchange timestamps or
browser-estimated historical times. See [visualization](VISUALIZATION.md).

### Native book & tape

The native ladder shows aggregate L2 resting quantities, not individual orders.
**Group**, **Rows**, **Size** and **Cumulative** affect presentation, not feed
reconstruction depth. **Rescale depth** explicitly resets its held bar cap;
quantity changes do not continuously normalize it. **Follow midpoint** and
**Recenter DOM** control centering; manual scrolling suspends following.
DOM and tape remain bounded to their pane and scroll internally; a deep live
book cannot expand the workspace or prevent manual scrolling.
**Freeze DOM** holds its snapshot without freezing collection or tape.
**Scope & provenance** exposes retained/subscribed depth and native reasons.
Invalid or unavailable evidence is not a zero-sized book.

Hovering or focusing a row is a transient cursor. Activating its price
(click, Enter or Space) pins that exact price: with the DOM **Cursor** link on,
the pin stays on linked native charts after leaving the row or changing views.
The same ladder can sit beside the chart; the dedicated book/tape route does
not create another owner. Activate again or press **Esc** to release; source,
generation or selection changes clear the pin.

**Time & sales** shows receive UTC, exact price, unit-bearing size and side.
**More** contains **Rows** and **Side** filters; these do not change collection.
Select a time cell for the pinned **Trade inspector**, including exact receive/
exchange references, subscription-history and side provenance. **Freeze tape /
Resume tape** is independent of DOM/charts/replay. Native pane **Cursor** and
**Max / Restore** controls preserve independent view settings.

## Workflow inspector and task panels

In Market or Microstructure, **Workflow inspector** opens the chart-adjacent
inspector with seven tabs: **Costs & proposed risk**, **Core analytics**,
**Alerts**, **Context**, **Paper**, **Journal** and **Research**.
**Collapse workflow drawer** closes it without discarding drafts or creating
another session. Fresh Price/Resting recommendations do not force open this
drawer; a saved open-drawer preference is still respected. Explicitly opening it
in Microstructure selects **Core analytics**. A view chosen before the first
Microstructure visit retains its previous drawer behavior. Switching lenses
after arrival does not open the drawer; an explicit drawer choice wins.
This workflow drawer is separate from
native **Exact measurement** and its chart sidebar.

For more room, use **Simulation** for Paper, costs/proposed risk and Journal,
or **Research** for reports, Core analytics, Alerts and Context. These are the
same workflow panels, not separate accounts or data engines. Their **Research
pane** tablist supports Left/Right and Home/End. Inputs are exact decimal
strings; inspect native eligibility/reasons before interpreting a value.

### Costs, risk and exact analytics

**Estimate & compare** sends side, base quantity or native quote budget, fee
assumption/provenance/date, adverse-latency bps and native-quote rebalance cost
to Python. Results are labeled snapshots, not continuously executable quotes.
Changed inputs require recalculation. Unknown fees remain unknown; invalid
books, missing depth or incompatible quotes remain exclusions. The comparison
table exposes same-feasible-base quantity, costs, fees, conversion assumptions,
net/bps and supporting exact inputs. Inventory, prefunding and non-atomic
execution assumptions are not invented.

The hypothetical entry/stop scenario sends exact entry, stop, side and either
base quantity or native-quote risk budget to `/proposal-risk`. Python computes
supported lot-constrained size/loss; unknown fees or insufficient metadata stay
unavailable. Gaps, slippage and unknown stop liquidity can cause greater losses.

The shared scenario/denomination worksheet keeps the cost estimate and hypothetical
stop-risk request independent. Inspect each request's exact native units, dated
assumptions and result scope. Native loss rows explain the proposed-risk result;
the cost comparison retains exact same-cohort cost decomposition rather than
combining unrelated estimates. Changed inputs make the corresponding snapshot
stale until explicitly recalculated. Neither worksheet stages or submits an order,
and a hypothetical stop loss is not a guaranteed loss cap.

**Core analytics** has **Metrics / Profile / Evidence** and a **Depth band**
selector for native 5/10/25/50 bps results. Units, windows, formula/configuration
and source references remain inspectable. Warming/incomplete windows are not
zero. Executed-volume profile is not resting liquidity; depletion/replenishment
heuristics do not establish order identity, hidden size or intent. Display
studies never override these exact quality gates.

### Alerts and supporting evidence

Choose an exact instrument, kind/direction, threshold/rearm levels in the
server-declared unit and cooldown. Event OFI and persistent displayed liquidity
also require a positive rolling window. Depth shock is a low absolute depth
level, not percent change. Net-cost rules require an observed sell instrument,
quantity and explicit fee/stress assumptions; unknown fees never become zero.

Native rule mutations and evaluations expose qualification, latch/cooldown,
retained fires and omitted counts. Request rule/event evidence explicitly; it
remains a labeled snapshot until requested again. Depth disappearance is not a
trade, and displayed liquidity does not prove spoofing or predictive edge.
Rewind/reset rebuilds only prefix-valid rules/latches/fires, not future evidence.

### Hyperliquid context and quote conversion

**Context** shows native mids, mark/oracle, funding rate/interval and open
interest where available, with missing-field reasons. These are reference-only,
not replacement executable depth. Funding is a fraction per declared interval;
open-interest units are adapter-declared.

Related spot/perpetual basis preserves underlying, quote and settlement
identity. USD, USDT and USDC remain distinct. Explicit side-aware FX/conversion
rates and fee evidence may be required; absent, stale or skewed conversion
evidence leaves basis unknown. These are crypto quote-conversion assumptions,
not fiat currency product feeds. Assumptions are source-scoped, not saved market
facts. “Funding cost” in conversion evidence means the cost to acquire a
reference amount, not perpetual funding P&L. Basis excludes trading fees,
funding P&L, inventory and account access; it is not executable arbitrage.

### Paper workflow: spot and isolated perpetuals

Open **Simulation**, whose initial tab is **Paper**, or choose **Paper** in the
chart-adjacent **Workflow inspector**. Merely opening either surface does not
create a run or submit an order.

The worksheet keeps **Market envelope** and **Native accounting prefix** separate.
Read the run/source identity and exact clock/delivery beside the values: a later
market delivery does not settle paper orders, funding or exposure. Source quality,
active accounting, a read-only archive and a Research report are different kinds
of evidence, not one readiness score.

1. Select an exact native instrument with verified session-pinned financial
   metadata. The backend capability/reasons determine supported economics and
   native order constraints; a chart or newer discovery descriptor does not
   authorize paper orders.
2. Expand **Explicit new run / fork — starting funds, sourced fees and latency**.
   Enter exact venue/asset balances with provenance, dated instrument fee
   schedules and fee asset IDs. Feed, decision and order latency nanoseconds
   require explicit values, including zero. Perpetual funds must be in the
   native settlement collateral asset, not a display quote or spot inventory.
3. For perpetuals, supply per-instrument leverage (1–1000), maintenance-margin
   rate below `1 / leverage`, and liquidation-penalty rate below 1, each model
   with provenance/as-of wall nanoseconds. Rates are fractions, not fee bps.
   Choose an explicit funding model: none, a signed periodic rate with
   interval/first boundary, or up to 10,000 strictly chronological dated events.
   Signed funding-rate magnitude must be below 1; boundaries cannot predate the
   model. No-funding is a disclosed assumption; missing funding is not zero.
   These are user models, not exchange risk tiers or automatic Context funding.
4. Check the explicit new-run/fork intent and activate **Create new paper run**
   or **Create explicit fork**. A fork records its parent but starts from entered
   funds, not copied accounting or restored archive projections. The checkbox is
   not itself a configuration. The runtime API still requires a delivered source
   clock; wait for source delivery before configuring Paper.
5. Prepare **Market IOC** or **Marketable limit IOC** in exact native quantity:
   spot base units or the perpetual's declared base/contract units. Buy opens
   long or closes short; sell opens short or closes long. An opposite order
   closes first before an eligible opening remainder. **Reduce only — never
   increase or flip exposure** forbids additional risk. **Prepare full reduce-only
   close** fills the opposite side and exact position quantity into the form;
   it does not close the position. Choose **Review simulated order**, inspect the
   exact product, units, side, size, limit and assumptions, then separately
   activate **Submit simulated order**. Editing intent or changing ownership
   requires a fresh review. Insufficient depth/collateral or native constraints
   can leave residual exposure, cap or reject fills.
6. In paused replay, advance source time to pending arrival; browser time does
   not advance fills or funding. Inspect orders, balances, perpetual positions,
   fees, funding, liquidation records, clocks and consumed levels. To cancel a
   pending order, choose **Cancel pending order** in its blotter row. Check
   **I confirm cancellation of this pending order**, then **Confirm cancellation**;
   **Keep pending order** leaves it pending. This is a local simulated command,
   not a venue cancellation.

Enter does not submit Paper financial mutations, resume or Journal writes.
Use deliberate pointer activation or keyboard Space on the explicit button.
Order review and submission are two distinct activations; no chart shortcut,
row inspection or prepared close bypasses them. After an interrupted operation,
**Refresh native state** and inspect the native result before repeating it:
an error or timeout is not proof that a mutation did not commit.

Feed delay gates usable books; decision plus order delay fixes arrival. Funds
are contested at arrival. Native depth, order constraints, quality and dated
fees govern fills. IOC remainders cancel; nonmarketable limits do not rest.
Consumed depth requires observed replenishment, not an unchanged snapshot,
revision or instrument switch. No passive fills, borrowing or market impact is
modeled. Spot initial-inventory cost basis stays unknown; gross bid marks are
not liquidation proceeds.

#### Perpetual accounting and protective liquidation

Positions are one-way and isolated per exact venue/instrument. Free settlement
collateral, initial margin, isolated collateral, realized/unrealized P&L,
trading fees, funding, liquidation fees and debt are separate exact values.
Linear contracts use native base exposure (including any contract multiplier);
inverse quote-face contracts settle reciprocal-price P&L in the base asset.
Verified native payout rules such as Hyperliquid's documented settlement
denomination are not a USD/USDT/USDC conversion assumption. Unknown contract
economics remain unsupported.

Price and quantity display precision is presentation-only: rounded readouts carry
`≈` and retain original native strings in exact detail. Review inputs, amounts,
fees and nanosecond references must not be inferred from rounded chart values.
Do not combine venue/asset balances into a synthetic account total. Gross realized
and unrealized P&L are not net proceeds: inspect fees, funding, penalties and
remaining collateral/debt separately in the stated native settlement asset.

Funding applies once at deterministic source-time boundaries against isolated
collateral. Positive payment amounts debit it; negative amounts credit it, and
unresolved amounts stay unknown. Longs mark to an eligible executable bid and
shorts to an ask: these are conservative **book proxies**, not exchange marks.
Missing/stale marks remain unavailable. Maintenance breaches trigger protective
IOC closure through remaining observed depth, sharing consumed-depth reservations
with orders. Trading fees and liquidation penalties remain separate. Partial or
missing depth cannot invent full closure, clear residual exposure or erase debt;
breach/shortfall remains visible and new risk is blocked.

Observed **OI & funding** or **Context** rates are not this modeled funding
ledger. A funding fraction belongs to its declared interval, not fee basis
points; a modeled payment has its own exact source-time boundary, settlement
amount and provenance. Missing observed rates or unresolved payments do not mean
zero funding.

#### Inspect bounded execution receipts

Select an order to inspect its native request, status/reasons and related fills.
Keep submission and arrival clocks, requested/filled/remainder quantities,
native notional, fee asset and book provenance distinct. A pending request is not
a fill; an IOC remainder is not a resting limit order. Each returned order/fill,
funding and liquidation window is bounded to at most 100 records and reports
native totals/omissions. Each fill exposes at most 20 consumed levels plus
omissions. A visible subset is not a complete trade history, and an omitted
record is not a zero-sized outcome. Native accounting remains authoritative.

#### Freeze, archive, replay and resume

A bounded funding catch-up/record limit or loss of required causal observations
can freeze paper at its last complete accounting prefix while charts continue.
Global analytical loss freezes activated runs. A scoped book/source gap or
departure freezes pending orders/open perpetual exposure that requires that
evidence; unrelated trade-only gaps and spot inventory marks alone are not
equivalent path-dependent obligations. The durable `observation_gap` reason
retains affected native keys and clock/provenance rather than inventing missed
fills, funding or liquidations.

Inspect the frozen reason and last accounting delivery; later market progress
is not later accounting. Frozen paper rejects further observer/time/order mutation.
Recovered books, reselection and reconnect do not thaw or repair the old run.
Explicit reset/seek reconstructs a replay prefix; explicit configuration starts
a **new run** at the current source with entered funds/current books, not copied
exposure or fabricated continuity. Keep the old read-only audit.

**Open read-only archived audit** is separate from active accounting. Retaining
`--state-dir` preserves run assumptions, commands and accounting across process
restart. Before a writer migrates `paper.sqlite3` to version 3, preserve the
complete `--state-dir`; older software must use a distinct state directory.
This is Paper accounting persistence, not market recording: recording formats
are unchanged, and a recording cannot replace missing Paper creation data.

**Resume this run at cursor** requires exact accepted creation data, including
the original active streams and accepted books (even an empty set), to reconstruct
a matching demo/replay prefix before a new-generation cutover. Older runs without
that data remain queryable where archives exist, but cannot resume. Missing or
invalid data returns HTTP 422 `paper_run_baseline_unavailable` or
`paper_run_baseline_invalid`, without disturbing current ownership or accounting.
Explicit configuration instead starts independent accounting from entered funds;
it does not restore archived projections. Live archives cannot resume under a
new owner. Frozen/incomplete candidates cannot replace the active ledger. Historical
prefixes can be resumed, but future recorded commands fence new mutations until
an explicit fork. Rewind before creation leaves intent only, not an active run.
Funding/liquidation lists expose bounded windows with totals/omissions; archived
accounting retains full historical records. The run list is bounded to 100
without pagination/omitted counts; known older IDs remain addressable by API.

Opening or closing an archive never adopts its funds, submits an order or makes
its receipts active Journal link choices. The historical accounting prefix and
current market envelope remain separately labeled; a report or archive can be
older or differently scoped without being rewritten to match the visible chart.

### Journal and read-only research

In **Simulation → Journal**, create/edit manual rationale, optional entry/stop and context.
New links require an active run and visible selected-instrument order. Edits
retain original source/session/delivery/clock and links. Notes survive rewind;
later authorship is not evidence known at an earlier cursor. Read-only archives
do not populate active link choices.

Use **Refresh persisted notes** to read manual history. **Explicitly include notes
from all sources** and **Optional exact run filter** choose the history scope;
**Apply run filter** applies the entered ID. The list is bounded to 100 notes,
without native pagination or omitted counts. Future-to-cursor and other-source
notes remain labeled as manual history. **Edit text, preserve origin** changes
the authored fields, not original provenance or links. Optional intended entry
and stop are notes, not orders or automatic risk calculations.

The **Research** destination initially opens its read-only **Research** tab,
listing persisted attempts and exact configuration, source/hash provenance,
exclusions, support counts, limitations and paged trials. The browser
cannot launch experiments or tune parameters. Use `research run`, `research list`
and `research show` with the server's `--state-dir`; see [DEMO](DEMO.md).

The **Research attempt index** returns the latest 100 attempts; older-attempt
paging is not available. Choose **Inspect attempt** for its immutable report,
configuration and source/hash provenance. Failed/running attempts can have no
report; that is not a zero-return result. **Previous trial page** and **Next trial
page** read native pages of 12 trials, within the API's offset bound of 50,000.
Inspect candidate and baseline rows without hiding exclusions or limitations.
In **Paged native trials**, enter a one-based row in **Go to trial number**, then
activate **Go to trial** to open its containing 12-row page. The allowed range is
1 through the smaller of the native trial total and 50,000; invalid targets are
rejected. Typing alone does not query, filter or rank trials. **Native rows A–B
of total** and **Trial N · native row** identify the returned native population.
For long net-payoff decimals, the trial index shows a four-place bps readout.
If digits are rounded, **≈** marks the estimate. Open **Exact native value** in
that row to read the original string. Missing net payoff is **Unavailable**,
not zero; pinning or inspecting a trial always uses the native report.

Use **Inspect trial N**, then **Pin trial N as trial A** or **Pin trial N as trial B** for
**Compare pinned native trials**. Pins may span pages/attempts within the current
source/session/generation; retain each report, source and configuration identity
and heed incompatibility warnings. The comparison displays native exact
statistics, support, baselines and unavailable fields: it does not calculate a
new delta, rank candidates, fit parameters or launch a research job.
**Inspect comparison** jumps to the aligned A/B measures; **Return to trial list**
goes back to the candidate rows. **Clear comparison** drops the two local pins,
not the selected report, page, stored experiment or market cursor.

All candidate outcomes remain, including failures. Chronological partitions
purge boundary-overlapping outcomes and embargo later partitions; selection
uses train/validation only. Unknown fees exclude net economics. Independent
unfunded markouts are not realized portfolio returns; turnover/drawdown require
a sequential funded model. Synthetic results cannot establish an edge.

#### Analytical handoffs

From Market, Microstructure or Capture & Replay, choose **Handoff** in the
instrument/context strip. The **Analytical handoff** dialog offers **Continue
to Simulation**, **Continue to Research** and **Close analytical handoff**.
Continuing retains the destination's existing tab choice; it does not create a
run, select an instrument, open a report, apply a lens or seek replay.

At the destination, expand **Handoff source context** in **Analytical handoff
context** to inspect the bounded origin, exact source/instrument identity,
session/generation and admitted-delivery/clock reference. This is historical
navigation context, not the current accounting frontier or research provenance.
No event price, order draft or historical docket selection is transferred.
**Dismiss handoff context** removes this transient reference; scope changes,
unavailability or unrelated navigation discard it rather than persisting it.

Use the existing Market/Microstructure navigation to return to analytical work.
It preserves the current source, primary, cursor and chosen lens. A receipt,
manual note or trial is not a chart pixel or historical replay admission. No
handoff copies a price into an order, thaws frozen accounting or writes a note.
Inspect the current analytical provenance separately from the workflow record.

The [PR5 decision](terminal-b2-pr5/decision.md) and
[handoff](terminal-b2-pr5/handoff.md) describe these presentation boundaries,
not executed verification or release approval.

## System evidence workbench

Open **System** from **Task navigation** or search for it in the **Function
directory**. The session band's **Diagnostics** action opens the same inline
workbench. Expand **Diagnostics** if collapsed, then select **Overview**,
**Channels** or **Timing**. These named sections are the same on desktop and
mobile; narrow layouts stack evidence rather than changing its native scope.
Use Tab to reach buttons/disclosures and Enter/Space to activate them. Exact
IDs and raw reasons are available in disclosures; no color-only health verdict
is required.

1. **Overview:** start with **Incident triage**, then compare selected book,
   retained trades, pinned metadata and source provenance independently.
   Provider availability is in **Directory & exact diagnostics**, not a verdict
   on the selected channel. No reported incident is not proof of complete history.
2. Press **Read workflow evidence** to request capture and bounded
   market-retention evidence, plus Paper evidence **only in demo/replay**.
   **Live Paper is unavailable in System:** its native query can advance
   accounting time, settle funding or freeze a run, so System does not issue
   it even when this button is pressed. **Inspect Simulation** navigates to
   the existing workflow, which retains its own native accounting/read behavior.
   Permitted System reads do not poll or mutate a workflow.
   The requests are independent, not an atomic snapshot; one error does not
   turn another population into zero. Compare accounting delivery with the
   read's market frontier, not just the latest replay cursor. The PR5 continuity
   example held accounting at **D874** while market reached **D882**: that
   later book snapshot did not thaw accounting or prove trade-channel recovery.
   Leaving Overview, hiding the document, an ownership/metadata boundary,
   disconnect, seek/loading or mutation-busy state discards these reads.
   Return and press the button deliberately for another observation.
3. **Channels:** inspect selected-primary book/trade evidence separately from
   registry-wide shared ingestion. Use **Venue evidence filter** and **Channel
   evidence** to inspect the full venue/API/instrument/channel/depth/aggregation
   key; filtering does not change subscriptions. Demo/replay has no live raw
   ingestion population. An absent observation is unavailable, not a zero queue.
4. **Timing:** distinguish owner analytical queued-plus-in-flight deliveries
   from raw queued frames in Channels. Highwaters/counters are cumulative;
   durations are latest observations, not averages or throughput. Frame
   receive→two-rAF paint opportunity and publish→ACK bounds are not chart,
   exchange or GPU latency. Passive pane receipts are explicitly **LAST, not
   current**, can outlive a scope change within this document, and disappear
   on reload. System does not query or paint charts to refresh them.

**Inspect Simulation**, **Inspect Capture** and the **Market**, **Capture &
Replay** and **Simulation** handoff buttons only navigate. They do not change
the ledger, move replay, start/stop recording or repair missing evidence.
**Reconnect** in the session band is a separate explicit lifecycle operation:
it creates an independent owner, not recovered accounting. Inspect ambiguous
mutations on the existing owner before considering any deliberate repeat.
Capture owner retirement and writer finalization are separate; inspect the
exact capture's terminal state rather than assuming an empty registry settled it.

For native field populations, stage ordering, clocks, bounds and retention,
see [System evidence contracts](terminal-b2-pr6/contracts.md). The
[PR6 decision](terminal-b2-pr6/decision.md) records R8 rationale and limits;
[retained adverse observations](terminal-b2-pr6/negative-outcomes.md) distinguish
earlier unresolved failures from possible bounded observations on a future
occurrence. These directions are not a new verification or release claim.

## Quality, lifecycle and safety

System's scoped evidence views are described above. **Reconnect terminal**
remains an explicit operation. Entering System does not reconnect, thaw
accounting or repair missing history.

Transport connection, source readiness and market evidence quality are distinct.
Exact source/instrument details retain quote, settlement, feed scope and native
reasons. `analytical_queue_overflow` is an evidence failure requiring collector
capacity investigation; browser reconnect does not repair lost observations.
A shallow/truncated book is never promoted to complete exchange depth.

Native freshness distinguishes source-clock progress, browser evidence residency
and response residency. A new response carrying old evidence does not make it
fresh. Replay uses its own comparable source clock; paused replay is not stale
merely because the recording is old. Missing clocks stay unavailable, not zero.
Rendering and ACK durations are separate diagnostic bounds, not GPU completion,
exchange-to-screen latency or proof of new market data.

The browser keeps exact financial inputs/outputs as strings; conversion to
numbers is for display coordinates and bounded UI counts. Native histories and
queries are bounded. Hidden/inactive native views suspend their queries;
collection and recording remain independent of presentation sampling. Frozen
or stale snapshots retain their original ownership and quality.

Session/source replacement, generation changes and seek/reset fence requests
and clear obsolete results. Socket/setup recovery creates a new independent
session rather than restoring a saved mutable backend session. Read polling
and reconnect can retry; **workflow mutations never retry automatically**.
Abort, timeout or disconnect can happen after a mutation committed. Refresh and
inspect persisted native state before repeating orders, configuration, capture
operations, alert edits or journal writes.

Selection/replay/paper-resume response ownership is bounded to **15 seconds**.
Expiry releases the browser's busy/deferred presentation and reports an ambiguous
outcome; it does not cancel completed server effects, repeat the mutation or
replace the session to hide it. Catalog source-directory and selected-metadata
refreshes have separate freshness/error ownership; metadata changes still fence
obsolete evidence.

For provider **403/451**, stale/empty charts, overflow and practical two-core/8 GiB
operation, follow [Quickstart recovery](QUICKSTART.md#8-recover-without-hiding-evidence-loss).
Single-venue **display**, hidden panels and smaller DOM/tape row counts are not
proof of fewer backend subscriptions or less reconstruction depth. Inspect
actual owned streams; recordings and other sessions can keep shared feeds alive.

## Development, licenses and evidence

See [DEVELOPMENT](DEVELOPMENT.md) for locked setup and gate commands,
[API](API.md) for request/response bounds and [CONTRACTS](CONTRACTS.md) for domain
policies. Source and redistributed license notices remain in
`frontend/public/THIRD_PARTY_NOTICES.txt` and `frontend/public/licenses`.

This guide describes controls and restrictions, not executed verification.
Historical test/live observations in the [handoff](OMP_UPGRADE_HANDOFF.md) and
[feed validation](FEED_VALIDATION.md) do not certify this release's full catalog,
all channels, long-running soak or trading readiness. Public availability must
be checked separately from offline fixtures. The terminal has no exchange
submission, credentials, wallet/signing or private execution access. Costs,
alerts, reference basis and paper fills are analysis/simulation, not guaranteed
fills, profitable signals or trading advice.
