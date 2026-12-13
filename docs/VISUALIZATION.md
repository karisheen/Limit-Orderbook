# Visualization evidence and proposal risk

Chart redesign is implemented. The
[verification record](CHART_REDESIGN_PLAN.md#recorded-implementation-observations)
separates actual implementation observations from the synthetic design preview.

The workstation exposes `POST /api/v1/visualization`, `/api/v1/ladder`, and
`/api/v1/proposal-risk`. Each request carries the existing independent
`session_id` and exact string `generation`. The normal local-origin, host,
request-size, action, worker ownership, cancellation, and generation fences
apply. These are analytical queries, not exchange order APIs.

The terminal has two distinct Price action products: **Ticker history** for the
exact primary instrument on exchange UTC, and **Observed flow** for admitted
session trades in the selected native display cohort on projected receive UTC.
LIVE Auto selects Ticker history; demo/replay Auto selects Observed flow.
Price action, footprint and trade studies share one global candle interval,
not necessarily a source, clock or viewport. Their contract is described under
[historical price candles](#historical-price-candles). The paired **Liquidity &
flow** charts retain selected-primary, short-window `VisualHistory` sampling
and piecewise clock-label projection; these overlays are not exchange-time
ticker history and must not inherit its cursor by relabeling timestamps.

PR3's four analytical entries are **Price** (accessible name **Price action**),
**Resting**, **Executed** and **Footprint**, with **Liquidity & flow** / **Native book & tape** retained.
Resting, Executed and the explicit **Native footprint** route focus existing
native panes transiently; no backend scope, query owner or renderer is added.
The Footprint tab still owns numeric display-session studies. Native visual
floor bins and display rounded rows/global candle intervals are different
populations; neither may be substituted for the other. See
[lens/preference mapping](terminal-b2-pr3/lenses.md).

An omitted optional `nativeView` means no analytical choice: Market recommends
Price action, Microstructure Resting. Explicit legacy views/presets and named
layouts preserve their underlying view and win over recommendations. The one
**Side evidence** display/native selector is reversible; its native option is
**Native primary only** (accessible **Native book & tape · selected primary only**).
Automatic native recommendation requires a confirmed actual cohort containing
only the selected primary; multi-instrument/unresolved cohorts retain Display.
Explicit native selection overrides that recommendation without changing cohort.
Native sides always refer to the primary. Source eligibility, not the selected
lens or a healthy ticker response, governs available evidence.

## Historical liquidity

`VisualHistory` is the replay observer and the live completed-message observer.
It owns the ordering around the existing `AnalyticsEngine`: close sampling
boundaries using the **previous completed delivery**, apply the new completed
message to analytics, then retain that message's admitted public prints. A
boundary closes only when the source receive-monotonic highwater moves strictly
past it. Thus all completed observations at the same boundary are included and
no later message can enter an earlier liquidity sample or metric.

Coordinates use source receive-monotonic highwater, not exchange time, browser
receipt, replay pacing, or wall-clock alignment. Native references still retain
original receive and exchange timestamps. Late cross-stream trades are placed
at their actual admission highwater; their original references remain visible.
This prevents later deliveries from changing closed candles by backdating them.
Clock changes discard the incompatible time-axis cache with explicit retention
reasons rather than inventing cross-clock alignment. Source/gap transitions have
separate segment identities; multi-segment candle/footprint buckets are omitted
and report `interval_segment_discontinuity`.

### Receive-clock display projection

Every visual response carries a complete `time_axis`, including no-book and
unchanged-column incremental responses. It is a native piecewise projection of
the existing receive-monotonic admission coordinates, not exchange time and not
a browser-estimated offset. Within an admitted segment:

```text
projected_wall_ns(t) = reference.receive_wall_ns
                      + (t - reference.receive_mono_ns)
```

The original paired receive reference is retained exactly. `segment.start_ns`
is its inclusive admission boundary, **not** the receive-mono anchor used in the
equation. An initially late pair can therefore establish a projection at a later
admission highwater without backfilling earlier coordinates. Clock reads at the
receive boundary are sequential observations, not a claim of atomic measurement
or synchronized exchange time.

The first completed delivery establishes the initial segment even without a
validated book. A strictly advancing delivery whose original receive mono equals
the admission frontier establishes a new segment when its wall-minus-mono offset
differs from the active offset by at least **1,000,000 ns**. Smaller changes leave
the anchor unchanged; this threshold is an explicit display policy, not financial
tolerance or an accuracy guarantee. Positive and negative steps affect only
labels from the new boundary onward. Late and equal-highwater conflicting pairs
never relabel existing coordinates; the latest retained conflict is exposed in
`last_unapplied_pair` with `nonadvancing_receive_pair`.

Projection coverage has inclusive endpoints, unlike the half-open financial
window. There are no projected labels before the first admitted pair or beyond
the captured frontier. A historical query returns the original predecessor
segment at its coverage start and transitions through its end; future references
and unapplied-pair diagnostics are excluded. Missing projection reports
`receive_clock_unavailable`, never a fabricated date. Clock reasons are separate
from financial eligibility and do not alter quantities, bucket ownership,
sampling, candles, footprints or `complete_window`.

The observer retains at most 1,801 immutable segments and one unapplied pair,
covering at most the latest 1,800 seconds independently of book availability.
Time eviction preserves the original predecessor needed at the retention floor.
Segment-count and shared 32 MiB byte-budget eviction retire old coverage rather
than merging unequal offsets or extrapolating a future anchor backwards.
`receive_clock_history_truncated` and
`requested_receive_clock_history_unavailable` disclose lost/requested coverage.

Runtime supplies its established recording/demo/live `source_identity`.
Standalone observers derive identity from the raw evidence session, leaving it
empty before evidence when no identity is configured. `scope_id` identifies a
contiguous source-session/clock epoch, with deterministic epoch numbering so an
A → B → A transition cannot reuse the first A mapping. Source-clock cutovers
discard the prior projection and report `source_clock_changed`. The query
snapshot owns a copied bounded segment container and immutable records; accepting
a query commits presentation state only and rejects reset, source or epoch
cutovers, never replacing owner clock evidence.

Observer checkpoints are version **3** and include projection policy, exact
anchors, epoch, coverage, truncation and the unapplied pair. Restore rejects
incompatible policy/source/version; reset clears evidence but preserves configured
source identity. Replay continues to reset/recompute the actual prefix on seek,
so later wall steps cannot leak into a rewind and pacing cannot select anchors.

The M8 frontend formats this native projection as UTC or local clock labels,
using time ticks appropriate to the visible duration, date boundaries and
explicit clock-step markers. Detailed local labels disambiguate timezone
offsets. BigInt coordinate arithmetic precedes bounded display conversion;
formatting never changes the admission coordinates used by financial buckets.
Missing projection coverage remains **Clock time unavailable**. Axis dates are
receive-clock labels, not exchange execution times or freshness measurements.
A clock-step tick retains its actual projected time with an appended `*`
(`HH:mm:ss*`, or `HH:mm*` for wider windows), rather than replacing the only
available time label with prose or a long numeric offset. The footer tooltip
and **Inspector → Receive-clock mapping & steps** explain the marker; the
Inspector retains the complete native `time_axis` and exact offsets, serialized
lazily only while open. Native retention can remove older projection coverage;
this never authorizes invented labels before the available boundary. Neither
projection nor marker coordinates change with this presentation.


The economic price grid remains zero-origin. Exact Decimal display steps use
source-compatible quanta; known fixed ticks supply multiples, while
variable/unknown ticks report `display_quantum_not_native_tick`. A display
quantum is not an executable price rule. Without an explicit step, the first
eligible two-sided book fits nearby
native depth (up to one quarter of the requested rows per side) and admitted
in-window trade prices. The fit uses exact 1/5-decade tick multiples and leaves
edge room; coarse fitted steps remain selectable in the chart. The DOM selects
its compatible native/display quantum independently.
Unavailable bootstrap does not freeze a fallback step or zero price anchor.
Each pane retains its resolved native lower bound and quantum until its
source/session/generation/instrument identity, requested aggregation, row count,
or explicit recenter changes. Switching between 32-row footprint/profile and
128-row other modes requests new centered geometry with the pane's current
price offset, including for a panned view. An explicitly selected step remains
authoritative; it prevents automatic quantum selection, not the origin reset.
Switching modes within the same row-count group does not itself reset the origin.
Replay rewind/reset clears the evidence-derived anchor and reused step,
reconstructing from the available prefix; future scale cannot survive at an
earlier cursor. Clients retain explicit aggregation by sending it on each query.
Panning changes the viewport, not economic bins.

An optional `VisualizationRequest.price_min` fixes a caller's viewport origin
without changing that economic grid. It is an exact finite nonnegative decimal
string of 1–128 characters, subject to the shared native decimal bounds (at most
38 coefficient digits, absolute stored exponent at most 38, and magnitude at
most `1e30`). It requires an explicit supported `price_step` and must be aligned
to that step. Numeric JSON values, misaligned origins and the combination with
`recenter: true` are rejected. Native Decimal arithmetic computes
the visible lower bound as
`max(0, price_min + price_offset_rows * price_step)`. A derived lower bound
outside the same input domain is rejected before publishing geometry, so every
returned origin can be submitted again exactly. Omitting `price_min` preserves
the existing fitted-anchor/recenter behavior.

Each frontend chart retains and resends its own explicit origin and step after
fitting, so a sibling's recenter cannot move an already established independent
viewport. This retention is in-memory, not a promise of origin persistence after
browser reload. Subsequent offsets are relative to the offset captured with the
saved origin, so the initial pan is not added repeatedly. An explicit-origin
query does not mutate the shared legacy anchor or step. This is query geometry,
not a backend pane registry or an alteration
of native history. All panes in the session still share one selected instrument,
source and generation, not separate feeds. Selection, replay reset/rewind and
source-clock fences remain authoritative; an old viewport cannot carry future
evidence across them.

The readable footprint displays an explicit subset of the native 32-row grid,
targeting 20-pixel rows without changing its price quantum or aggregating cells.
Its initial center uses only paintable occupied rows; subsequent updates retain
that center. Resize exposes more or fewer rows, price navigation reaches hidden
rows, and **Full native-grid overview** explicitly restores the entire grid.
SELL quantities are left of BUY quantities, with separate neutral unknown-side
evidence and eligible native candle context. Narrow edge buckets use an explicit
compact representation rather than clipping or squeezing exact digits; the
Inspector retains exact values. New secondary panes use one-second buckets and
a six-second follow window, with overlays off; saved explicit settings survive.

The base sampling quantum is one second; explicit five- and ten-second requests
select retained exact boundary evidence. No incoming range or percentile
changes a historical price grid or liquidity hash. Color transfer belongs to
explicit frontend presentation controls, not server normalization.

The **Fixed contrast** slider selects a full-intensity base quantity on a
logarithmic control spanning `1e-12` through `1e12`. Quantity is normalized against
that fixed cap; heatmap opacity is the square of the clamped ratio, subduing weak
liquidity. Incoming data never rescales old cells. This makes both small BTC
quantities and large SOL quantities adjustable
without clipping everything at the former 10-unit control ceiling. For example,
an explicitly selected 1,000-SOL scale reveals differences among 100–1,000-SOL
levels. The legend and accessible slider value state the actual quantity/unit.
The selected quantity survives preference reload; adjust it when changing base
assets. This is presentation only, not a change to native prices or quantities.

The immutable native `Book` at a sample is shared, not copied for each delivery.
Explicit price reprojection reads those retained exact native levels. It never
reconstructs finer history from aggregated pixels. Coverage is per side and
per entire cell: observed absence in covered depth is exact `"0"`; uncovered,
ineligible, unknown-valuation, or unavailable evidence is `null`. Partial depth
can coexist with eligible covered cells and reports its limitation. Best quotes
remain exact native prices. CVD and event OFI retain the shared analytics metric
provenance, formula, window, and eligibility; snapshot sources are not relabeled
as event OFI.

The heatmap fills the complete time bucket when only one side has positive
quantity and the other is known zero. Splitting every bucket into bid/ask halves
would falsely suggest a temporal gap. Mixed-side bins remain split; unknown
side coverage remains visibly unknown rather than being filled from its neighbor.

When the plot has fewer physical display pixels than native price rows, each
source row contributes its fixed-contrast intensity to the pixel containing its
center. A bounded two-column raster retains the maximum intensity per side in
each pixel, rather than dropping rows through nearest-neighbor downsampling or
summing quantities. The raster is aligned to device pixels and clipped to the
actual plot; image smoothing does not spread evidence across unknown spans.
Any unknown contributor remains hatched, even alongside an observed maximum.
One-sided fill still requires every opposite-side contributor to be observed
zero. The chart discloses compressed price rows; its Inspector continues to
select exact native cells. Display resolution never changes the native financial
grid, price quantum, immutable quantities, eligibility or gap masks.

Executed-trade overlays, candles, profiles, and footprints consume the existing
analytics admission/deduplication/valuation path. Admission alone is not proof
of usable flow: aggregation also requires the shared selected-instrument
trade-channel eligibility gate. Multiple matching trade streams are ambiguous,
not additive; their prints cannot enter visual totals or overlays.
Unknown aggressor side remains separate. Subscription history from a unique
source can appear as a labeled overlay even before live flow is established,
but never enters observed-flow candle/profile/footprint totals.

Elapsed half-open flow intervals retain the shared quality reasons before
analytics advances to the next source highwater. Equal-highwater deliveries
settle together; freshness is checked through the elapsed interval, including
periods with no trade message. A configured channel or transport heartbeat
does not establish validated trade evidence. Missing, stale, unhealthy, reset,
or ambiguous evidence makes the affected window incomplete and any observed
candle in that bucket ineligible. Flow reasons are independent of resting-book
eligibility: valid native liquidity remains visible. Later recovery cannot
erase historical flow failures or alter a closed candle.
A fresh but silent channel alone does not prove an empty window. Empty-flow
completeness additionally requires retained validation at its final included
nanosecond (`end_ns - 1`), the half-open counterpart of analytics' endpoint
validation rule; otherwise it reports `quiet_trade_interval_unproven`.

Missing prints are not synthesized or forward-filled. A candle is an observed
public-trade OHLC/volume bucket, not a promise of complete venue execution
history. Profiles and footprints may contain the admitted eligible portion of
an incomplete window; consumers must retain the response's reasons and
`complete_window` disclosure. Warming, unavailable history, truncation, gaps,
and partial trailing windows remain explicit.

### Same-grid observed price overlay

**Observed price overlay** is a transient Heatmap/Resting control, separate from
Trades/Quotes and from Price action's ticker history. It consumes only eligible
`column.candle.close` values already in the same selected-primary `VisualGrid`:
no second request, interpolation, connected path, carry-forward or back-projection.
Source identity, generation, clock scope, admitted time bounds, native units and
visible price bounds qualify the returned evidence. Missing/ineligible closes
remain absent. **Observed price overlay status** says Off, Compatible or
Unavailable with a reason. Independent disconnected points do not establish
complete execution history and never qualify freshness for missing resting depth.

Native footprint keeps SELL / BUY / unknown separate. Selection uses perimeter
and gutter marks rather than covering figures; print/quote marks are suppressed
in footprint cells, with eligible OHLC context restricted to its noncompact
gutter. Compact/cropped representations remain explicit and exact strings stay
available in inspection. Fixed resting contrast is not recalibrated by overlays,
incoming maxima or a view change.

### Independent chart navigation and inspection

Each chart owns its mode, native query, price origin/quantum, time bucket,
timezone and freeze state. Cursor linking publishes exact source-time/price
coordinates without synchronizing viewports. Optional **Link chart time ranges**
instead synchronizes deliberate time navigation between the charts; it never
links DOM/tape ranges, changes price aggregation or resumes a frozen sibling.
Source/session/generation and clock-scope fences invalidate obsolete evidence.

This linked cursor/range mechanism belongs to the paired **Liquidity & flow**
charts and native DOM/tape. **Price action** has its own OHLC/positioning
inspection cursor, not that linked DOM cursor; sharing the global candle
interval does not synchronize its viewport with the short-window charts.

Hidden native liquidity/flow/book/tape panes remain mounted to retain independent
frozen snapshots, while visibility suspends unnecessary query/paint work.
Returning to a pane does not thaw it or authorize foreign/future evidence:
source/session/generation and clock-scope fences remain authoritative.

**Follow latest** advances at the qualified source frontier while retaining the
painted duration. **Fit time** pins available native sample bounds for liquidity/
OFI and the **returned native aggregates** for flow. There is no separate
all-retained trade extent in the API; receive-clock label coverage is not
financial-history coverage. **Recenter price** resets only that pane's fitted
price geometry and held footprint crop, not time navigation or freeze.
When live price moves outside a held viewport, eligible flow can become
off-screen even though the feed continues. Focus that chart and press **R**, or
use **More → Recenter price**, to request a native refit. It leaves the sibling
origin and the chart's other settings unchanged; no automatic price following
or incoming-data intensity rescale is implied.

The readable footprint's crop, hit testing, linked cursor and freshness use the
same painted rows. Exact sell/buy quantities remain available in the Inspector
when a narrow cell uses a labeled compact mark. DOM rows expose exact grouped
resting quantities and native spread; tape inspection pins one exact print with
receive/exchange references and side provenance, rather than replacing it during
streaming. Neither view implies individual order identity or invented executions.
See [integrated native charts](TERMINAL.md#integrated-native-charts) for keyboard
navigation, responsive layout, independent freezes and focus restoration.

**Exact measurement** opens the existing Chart Inspector's **Exact data /
quality** section directly. The inline sidebar resizes with the pointer/keyboard
**Exact measurement width** separator; it is not an overlay or another chart.
Keyboard **Exact visible price row** / **Exact sampled time** controls select
within the drawn population. Tables and reference JSON are lazy while closed.
The compact readout retains drawn view/mode/crop/origin, exact side quantities
and historical sample references. Current session admission is separately
labelled; inspection does not seek, thaw, repair an incident or invoke a mutation.

The analytical **Precision** controls offer Native exact / 2 / 4 / 8 decimals for
price and quantity readouts. They are component-local formatting, not native
quantization or persistent schema. Rounding is visibly approximate; tiny nonzero
values do not become exact zero. Native strings remain in exact titles and
disclosures. Axis projection, price grouping, requests, comparisons and financial
calculations do not consume formatted text. Display-study values remain numeric
projections even under Native exact formatting; native monetary authority stays
in the existing backend, not in browser studies or an actuarial interpretation.


## Ownership, bounds, and incremental delivery

Each selected-instrument history has a 32 MiB accounted budget, at most 1,800
base samples, 1,800 flow-quality intervals, and 4,096 trades. Accounting charges shared native books once
(`32,768 + 512 * native levels`), sample/metric evidence conservatively from its
encoded size, cached exact metric JSON bytes plus per-entry overhead, trade and
flow-quality evidence conservatively from encoded size, and a 256 KiB reserve
for bounded query identity and discontinuity state. Oldest evidence is evicted;
retained start and truncation are exposed. A native book too large for a sampled
history budget produces an unavailable sample, never a clipped native book.
These are maximum capacities, not a promised retained duration: deep native books
can exhaust the conservative byte budget well before the requested time range.
The real Binance benchmark visibly shows that truncation rather than filling
evicted history with zero or current depth.
Omitted start bounds use the observed/retained history floor, aligned to the
requested bucket and capped at a 180-second lookback. The default chart therefore
expands as observations arrive rather than reserving most pixels for uncollected
or evicted history. Actual returned bounds, initial partial buckets and retention
truncation remain explicit. User-requested start bounds are not shortened;
unavailable portions stay unknown/hatched.
The native reducer, recorder, raw schemas, and live collection remain unchanged.
The current owner already holds the current full native book; this module does
not create a second current-depth reconstruction.

Queries accept at most 1,800 seconds, 32–256 rows and 1–600 columns. They cap
rendered cells at 65,536 and native visible-level work at 500,000 per request.
The work allowance is divided into fixed per-column quotas from explicit query
controls; incoming columns cannot change an old column's availability. Exact
projection work is shared when multiple samples reference the same native book.
Columns have a 4 MiB exact encoded output budget and trade overlays a 1 MiB
encoded budget; profile rows are bounded by visible price rows and footprints by
retained admitted prints. All limits report explicit reasons. Range/quantum
requests outside supported bounds are rejected, not silently rebinned. Visible
time intervals are half-open `[start_ns, end_ns)`, and end is clamped to the
observed cursor. A print exactly at the frontier remains in the current tape and
enters historical overlays when highwater advances. Initial partial buckets are
explicit; closed aligned historical windows can report complete coverage.
Read queries never advance playback or open
another reader.

The footprint's optional resting-liquidity layer requests at most the latest
1,800 seconds (30 minutes), regardless of how many hours its trade candles span.
It uses one-second buckets through 599 seconds and five-second buckets for longer
requests, staying within 600 columns including the boundary column. A longer
footprint or incomplete native coverage is disclosed as bounded/limited history;
tiles are clipped to available receive-clock coverage and unknown spans stay blank.

The session owner captures one shallow query snapshot of immutable evidence and
bounded history containers. A single runtime-wide visual worker projects that
completed prefix without holding the session lock or occupying the ingestion
worker. It neither opens a reader nor calls the financial engine. Live delivery
may advance or evict history while the snapshot remains valid; responses retain
the captured native clock rather than claiming the latest arrival.

Lifecycle actions admit at most one snapshot per session. Each pins one bounded
history prefix and its selected current book until completion, in addition to
the advancing owner's history and bounded response work; this is not a whole-
process RSS guarantee. Cancellation joins the visual job before releasing the
lifecycle action. Publication commits only presentation preferences and the
incremental fingerprint, and rejects source-clock changes; it cannot overwrite
new evidence or survive selection/removal. Session admission bounds outstanding
snapshots, and runtime close joins and shuts down the visual executor.

Frontend visualization query and chart ACK cancellation are scoped to the caller
rather than the endpoint.
Two charts may query `/visualization` with distinct geometry without replacing
or aborting one another's request. Each caller cancels its own obsolete work
and fences responses by session, generation and selection; the native ownership
and snapshot bounds above still apply. Hidden panes suspend their queries,
including siblings hidden by a maximized pane, and hidden browser documents
suspend polling. Restoring a pane resumes its own query lifecycle. Neither
layout visibility nor presentation freezing stops shared source collection.

One bounded prior-query fingerprint map supports opaque `after_column` tokens.
Matching geometry, generation and retained continuity can return changed/new
columns with `replace=false`; incompatible caches, evictions, source/quantum
changes or obsolete tokens return a replacement. Trade/profile/footprint
responses describe the requested visible window, with explicit incompleteness
when history or output limits prevent that claim.

Exact HTTP column scalars are canonically encoded once for both their byte-budget
charge and incremental hash. The owner does not recursively copy and serialize
the same provenance tree a second time. Hash identity and output bounds remain
unchanged; this is not a larger queue, shallower native book or omitted evidence.
Closed metric provenance is encoded once per retained sample, within that same
32 MiB budget. Queries decode fresh containers, so consumer mutation cannot
alter native history or later responses. Eviction/reset removes the derived
bytes; checkpoint restoration rebuilds them without changing native metric
values. The receive-clock addition uses observer checkpoint version 3.

Replay seek/reset uses the existing replay reset/recompute path. Selection
rebuilds actual observations through the same owned reader to the existing
cursor; it does not fabricate history from the selected current book. Live
selection starts at its subscription boundary and cannot claim pre-subscription
history. All analytical state, admission caches, dedup state, samples, trades,
elapsed flow-quality intervals, and receive-clock projection are checkpointed or
reset/reconstructed; presentation quantum/recenter preferences do not insert
future market evidence. Playback speed changes pacing only.

## Ladder and proposal risk

Normal chart views use one reference-style book/tape sidebar. **Native book &
tape** replaces that surface with exact native ladder and print inspection,
not a duplicate sidecar. Both native panes are available on desktop; narrow
layouts select one at a time. A missing primary book stays missing in single-book
mode, even if aggregate peer depth is available. Catalog membership and observed
books do not prove retained ordered prints; readiness reports them separately.

The grouped ladder reads the current native book independently of frozen browser
presentation. Requests retain `price_step` and `rows` (1–100 per side). Bids
group downward and asks upward, so grouping cannot fabricate a crossed spread.
Each row returns `side`, `price`, `base_quantity`, `cumulative_base`,
`quote_notional` and `cumulative_quote`. Both valuations use each **original
native level price** through the shared contract valuation before aggregation;
bucket price multiplied by grouped base is not the notional.

Response `unit` and `quote_unit` identify the native assets. `tick_size` remains
null when unknown; `step_options` supplies compatible display choices.
`coverage` carries subscribed depth, retained bid/ask levels and `full_depth`;
`source_mode`, `asof`, eligibility and reasons preserve scope/provenance.
The nullable `summary` contains ungrouped `best_bid`, `best_ask`, `midpoint`,
`spread`, `spread_ticks` and `spread_bps`. Midpoint is `(ask + bid) / 2`;
bps is `spread / midpoint * 10000`, using the native Decimal context, not browser
arithmetic. Tick count is null when the native tick is unknown. Ineligible or
missing two-sided evidence has no summary. Grouping cannot widen this native
spread or turn unknown values into zero.

The browser independently selects DOM grouping and base/quote presentation.
Both sides share a held, explicitly rescalable bar cap; bar coordinates alone
are converted to display numbers. Quantity changes compare the same observed
side/price only, with no inference from newly visible or missing rows.
Hover/focus links exact DOM prices to the containing chart bucket using bounded
integer decimal comparisons; prices outside the viewport remain outside it.
Unknown contract units, stale books, unsupported quanta, native work limits and
partial depth remain explicit.

Proposal risk is a manual hypothetical fixed-position entry/stop calculation.
Buy stops must be below entry; sell stops above. Shared price validators,
contract valuation, native lot rules, size/notional minima and maxima, and
assumed fee conventions remain authoritative. Risk-budget sizing rounds down
to the supported native lot and respects both legs' constraints. Unknown fees
cannot produce a trustworthy net estimate or suggested risk-budget size.
Inverse contract loss is valued in quote at the hypothetical stop, not reported
as an unrelated base or settlement cash amount. Unsupported valuation and
precision rules are unavailable, never guessed.

The result explicitly warns that entry/stop are hypothetical, stop liquidity is
unknown, and gaps/slippage can exceed the estimate. Fees are user assumptions
with provenance/date and quote-denomination on both legs. This is neither an
execution engine nor a guaranteed maximum-loss bound.

## Chart-specific paint acknowledgement

Visualization responses include opaque `view_id` and server monotonic
`published_mono_ns`. At most 64 pending publications are retained per session,
expire after 60 seconds, and are cleared on seek, replacement/selection and
close. `POST /api/v1/visualization/ack` accepts the exact session/generation/view
and a finite 0–60,000 ms browser receive-to-paint duration. Unknown, repeated,
expired, cross-session and obsolete IDs cannot invent timing.

The response reports server publication-to-ACK elapsed milliseconds as a
conservative round-trip upper bound alongside the browser measurement. It does
not claim synchronized one-way latency, actual GPU completion, or that a normal
WebSocket frame ACK proves a separately fetched chart painted.

Displayed-chart freshness follows the canvas presentation, not merely the latest
query response. Clearing a missing view, recovering from a rendering exception,
resizing the backing store, or disposing the renderer invalidates its displayed
identity and evidence ages. Cancelling scheduled work without clearing retained
pixels does not invalidate the retained presentation. Only a successful draw
followed by two visible animation-frame opportunities can restore the displayed
identity and emit a paint acknowledgement; failed draws never acknowledge a view.
The received response, successful drawn measurement snapshot and two-frame
presented/ACK identity are distinct. Opening an inspector or changing a label
cannot promote any of them. Sidebar resize changes canvas geometry and must earn
a new successful presentation rather than retaining a stale pixel-linked identity.
The display-session footprint separately snapshots visible row/candle values and
geometry after its own successful draw; it does **not** claim this native
visualization ACK contract.

`ChartFreshness` takes that identity-fenced **presented** view and keeps three
measurements distinct:

- **Source lag** compares the primary rendered mode's latest eligible native
  `asof.receive_mono_ns` with the greatest observed same-clock highwater,
  including the displayed view's `now_ns` and current source/evaluation
  observations. A matching current clock observation is required; the view alone
  is insufficient. Heatmap uses eligible overlapping depth columns; footprint,
  profile and candles use non-history, known-size trades contributing to the
  displayed cells, rows or eligible candles. Footprint qualification uses the
  actual painted row crop and mode, not the next requested viewport or mode.
  CVD/OFI use eligible displayed metric references. Native time/price bounds,
  clock identity and renderer caps qualify every candidate. Fresh overlays and
  offscreen executions never substitute for missing or stale primary evidence.
- **Evidence resident** is browser-monotonic elapsed time since that native
  evidence identity was first continuously displayed in the component. A fresh
  response or Frame carrying unchanged evidence does not reset it.
- **Response resident** is browser-monotonic elapsed time since the actually
  displayed query response body completed transfer, before JSON parsing.
  It is neither evidence age nor receive-to-paint timing. Receiving a newer
  unpainted response does not replace the displayed identity or timestamp.

Source lag can increase while a chart is frozen when current observations
advance the same source clock. If replay is paused or a silent source's observed
frontier does not advance, source lag may stay unchanged while browser residency
grows. Freeze stops repeat polling of retained evidence, not collection or
replay; changing chart settings or explicitly panning/zooming can deliberately
request a replacement while frozen. A cleared canvas has no presented evidence
identity or residency. Following explicit time ranges uses the qualified current
source-clock frontier, including evaluation-window endpoints, rather than
stopping at the last selected-instrument trade or book update.

Missing/mismatched clocks, invalid or future evidence timestamps, unavailable
displayed evidence, disconnection or source unavailability produce unavailable
source lag with a reason, never a fabricated zero. Valid retained evidence can
still accumulate browser residency while disconnected. Invalid browser receipt
timestamps independently make response residency unavailable. Replay lag is
measured within the recording's clock: no recording wall date is subtracted from
today's wall clock, and no browser/server/source clock domains are mixed.
Neither source lag nor residency claims exchange latency, network latency,
one-way delivery time, GPU completion or market-data completeness. The separate
chart ACK remains only the conservative publication-to-ACK round trip and
browser receive-to-paint measurement described above.

## Historical price candles

The `/api/v1/candles` protocol default remains `source=session_trades` in every
mode. The terminal's Auto preference explicitly requests `venue_ohlcv` in LIVE
and `session_trades` in demo/replay. Observed candles require no venue REST call:
they consume bounded session-owned `AdmittedTradeHistory`, not the selected-only
`VisualHistory` above. Native exact Decimal/string OHLC/base-volume values remain
authoritative for both products; numbers are only bounded plotting coordinates.

The Lightweight Charts 5.3.0 adapter parses decimal strings into integer units,
then uses bounded origin-relative linear coordinates (positive representable
prices for log). The decimal quantum incorporates known tick precision. Every
price/volume/compatible positioning series supplies a custom formatter,
`minMove = 10^-q` and explicit `base = 10^q`; the base is not computed as a
floating-point reciprocal of `minMove`. Here `q` is the plotting-unit exponent
for linear coordinates and decimal places for log. This preserves the decimal
lattice expected by the renderer, not a new native executable tick rule.
Nonfinite/out-of-range coordinates or collisions between distinct exact values
fail with an unsupported-precision state; the original strings remain available
in the exact table/readout. Axis interpolation is display-only. Detached
viewports retain their fractional left anchor and pixel bar spacing through
deferred axis-width changes; the changing-precision browser regression passes.

On first presentation and **Latest**, a short history uses more of the actual
time scale (up to 26 px per slot, including real whitespace markers). Leading
space and the configured right margin remain distinct from observations. This
is not Fit, a longer lookback, or any claim of completeness. Opening the
inspector on desktop gives a top-aligned Price tile priority over the lower
rows, which scroll within the existing grid. Saved cells and drag increments
do not change. On narrow tiles the two arrows on each strip scroll only that
strip; native strings and evidence remain available at their original precision.

For Observed flow, `instrument_ids` selects at most 16 unique, active pinned
native instruments of the same canonical base and market type and must include
the primary. Empty/omitted means primary only. The UI supplies its actual native
display cohort, not latest catalog guesses. Responses return primary-first
canonical IDs, primary/aggregate scope, venue label, quote identities and missing
members. Cross-quote cohorts are explicitly indicative without conversion and
cannot supply financial execution prices. Missing members remain disclosed.
Ticker history instead requests only the primary before identity checks and
request gating. It does not require changing the observed-flow cohort, and
an aggregate footprint never makes its ticker bars aggregate.
Ticker eligibility is also independent of collector/observed-source readiness:
a connected selected session may request venue history while its observed
status is unavailable/error. Loading/seeking and source/session/generation
identity checks still gate publication. This is not independent market ownership
and does not certify that books, prints or financial workflows are healthy.

Price Action, the main footprint and interval-based studies share one persisted
interval: **1m, 3m, 5m, 15m, 30m, 1h, 2h, 4h, 6h, 8h, 12h, 1d, 3d, 1w,
1M**. Observed fixed intervals floor against the Unix UTC epoch (weeks start
Thursday, 1970-01-01); `1M` is first-of-month to next-first-of-month UTC, not
30 days. Native delivery order determines observed open/close within each
bucket. Venue intervals use their supported native alignment instead.
Missing buckets stay gaps, and an active candle updates in place rather than
one bar per print.

### Shared session-trade clock and retention

For each source clock the first admitted receive pair establishes an exact
origin. Both the native market trade's `display_time_ns` and candle bucketing use:

```text
display_time_ns = origin.receive_wall_ns
                  + trade.receive_mono_ns - origin.receive_mono_ns
```

Later wall corrections are disclosed, not used to rewrite published trade
timestamps. This is distinct from `VisualHistory`'s piecewise label segments.
The native `display_frontier_ns` projects the same origin at the admitted
receive-monotonic frontier; it is neither request time nor browser wall time.
The browser floors exact integer nanoseconds before converting to safe display
milliseconds and reports unusable plotting ranges. Native receive/exchange
references remain inspectable. Unrelated clocks and future-prefix trades are
excluded; source-clock changes clear incomparable evidence.

Session trade retention is at most **10,000 rows / 8 MiB**, with up to 256 clock
origins. Live raw-history trimming can retire more; these are caps, not a duration
guarantee. Market pages publish inclusive global and per-stream delivery/event
retirement floors. Consumers prune through those floors even without a cursor
gap and preserve unaffected streams; the browser's 100,000-row cap cannot extend
native history. Candle responses disclose retained rows/bytes, truncation,
delivery highwater, source/session/generation, actual contributing coverage and
missing members. API output is at most 500 bars (the UI requests 300).

Subscription-history prints and unknown base quantities are excluded with
reasons. Retained-print readiness is separate from a catalog candidate, book
presence or the latest visible tape rows. Every session candle series is
partial observed history, even after a bucket closes. The projected source
frontier can close an existing bucket without another print; it never creates
empty candles or proves continuous market coverage. Retention/boundaries remove
obsolete trades; interval changes recompute retained inputs. Source, generation,
cohort, mode and interval fence obsolete responses; replay seek/reset rebuilds
only the admitted prefix, never future history.

### Open interest and funding beside price

Price Action can opt into compatible **open interest** and **funding** panes
under price and volume. The workspace default is positioning off; unavailable
or clock-incompatible data does not reserve empty panes. Funding sign describes
who pays, not price direction. Values and units remain source-declared.

Data comes from `/api/v1/positioning`: perpetual context observed by this
session, bucketed with the same function and source frontier as session-trade
candles. Buckets that do not touch are not joined; reported context
discontinuities conservatively suppress connecting lines throughout that
response. No line asserts continuity across missing evidence. The readout
follows the OHLC inspection timestamp, not an unrelated latest context bucket,
and shows exact open interest, within-bucket change, funding fraction/interval,
approximate simple annualization, and the supplying instrument. Positioning
must match the candle source identity. Each bucket retains the last observed
funding rate together with that observation's interval; it is not a sum of
funding payments. An unknown interval stays null and has no annualization.

Positioning is opt-in. The selected instrument is preferred; any related
perpetual context is explicitly labeled as related. Positioning is unavailable
with **Ticker history**: observed context uses projected receive time and is
never drawn against exchange-time bars without a verified compatible mapping.
Only venues with a native context channel supply data, currently Hyperliquid. A different venue
or spot selection can show an already-owned Hyperliquid perpetual of the same
canonical underlying, explicitly labeled `related_underlying`, or **not
observed**. Querying positioning does not subscribe or backfill a missing
channel, and aggregate price candles do not make its single supplying series
aggregate open interest. History starts when the session (or recording) starts
observing; there is no venue backfill.

Retention is at most 10,080 observed one-minute buckets per context stream,
with at most 16 perpetual context streams and 500 returned buckets per series
(the UI requests 300). These are bounds, not a promised week of continuous
history. Funding-only minutes leave OI unknown; missing minutes are never
forward-filled. Coarser intervals aggregate only observed minute inputs.
Open-interest units remain adapter-declared, not independently verified, and
unit or incomparable source-clock changes discard incompatible history.
Discontinuities retain prior observed bars with reasons rather than repairing
gaps; replay rewind rebuilds only the admitted prefix. **Chart help & provenance**
exposes the supplying series, retention and reasons.

### Explicit primary-only venue OHLCV

**Ticker history** selects `source=venue_ohlcv` for the exact primary, where its
native family/interval is supported. It uses exchange UTC, not projected receive
UTC. The observed cohort remains independent: the terminal normalizes this
request to primary-only rather than asking the user to drop the cohort.
LIVE Auto chooses this product; it is never a fallback for missing session
trades and is never merged into the observed series.
Explicit Ticker history can make public HTTP requests even from a demo/replay
session without `serve --network`; that flag enables live discovery/collection,
not this separately selected history query. The UI must warn that **current
external venue history is not replay evidence** and cannot certify what was
known at the replay cursor. Demo/replay Auto stays on observed causal history.

| Native venue/family | Supported candle intervals | Endpoint, paging and limits |
| --- | --- | --- |
| Binance Global / spot-v3 | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 4h, 6h, 8h, 12h; 1d, 3d, 1w, 1M | `data-api.binance.vision/api/v3/klines`; time paging using inclusive `endTime` derived from the exclusive boundary; ≤500 bars/page here |
| Binance Global / usdm-v1 | Same 15 minute–month intervals | `fapi.binance.com/fapi/v1/klines`; time paging, ≤500 bars/page; native USD-M perpetual, never the spot endpoint |
| Binance.US / spot-v3 | Same 15 minute–month intervals | `api.binance.us/api/v3/klines`; time paging, ≤500 bars/page; distinct venue, opt-in unchanged |
| Coinbase / advanced-trade spot | 1m, 5m, 15m, 30m; 1h, 2h, 4h, 6h; 1d | Public `/api/v3/brokerage/market/products/{id}/candles`; bounded seconds-based start/end ranges, ≤350 bars/page; no Exchange-API substitution |
| Kraken / spot-v2 | 1m, 5m, 15m, 30m; 1h, 4h; 1d, 1w | `/0/public/OHLC`, exact native pair; `recent_only` / `limited`, ≤500 returned bars, upstream retains ≤720 recent entries including the uncommitted bucket; older requests do not issue HTTP |
| Bybit / v5-spot or v5-linear | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 4h, 6h, 12h; 1d, 1w, 1M | `/v5/market/kline?category=spot` or `linear`; time paging with `end`, ≤500 bars/page; validates category/symbol, no inverse substitution |
| KuCoin / classic-spot | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 4h, 6h, 8h, 12h; 1d, 1w, 1M | `/api/v1/market/candles`; bounded seconds-based start/end ranges; native maximum 1500 rows, output ≤500; volume, not turnover |
| Hyperliquid / info spot or perpetual | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 4h, 8h, 12h; 1d, 3d, 1w, 1M | Public `candleSnapshot`; exact native coin, including spot `@index` and HIP-3 dex prefix; ≤500 bars/page, time paging while nonempty; provider retains the latest 5000 **candles**, not 5000 wall-clock intervals; `hyperliquid_recent_5000` discloses retention without an inferred timestamp floor; empty native pages report `limited`, not `exhausted` |
| OKX / v5-spot or linear v5-swap | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 4h, 6h, 12h; 1d, 3d, 1w, 1M | `/api/v5/market/candles` newest, `/history-candles` older; ≤300 bars/page, exclusive native `after`; explicit UTC variants from 6h upward; swaps require noninverse base-denominated contracts and quote settlement; base volume uses `volCcy` for swaps, `vol` for spot |
| Bitget / v2-spot or v2-usdt-futures | 1m, 3m, 5m, 15m, 30m; 1h, 4h, 6h, 12h; 1d, 3d, 1w, 1M | `/api/v2/{spot,mix}/market/candles` newest (≤500 here), `/history-candles` older (≤200); `endTime` time paging, `productType=USDT-FUTURES` for noninverse USDT-quoted/settled perpetuals; explicit UTC variants from 6h upward; volume index 5 is base |
| Deribit / jsonrpc-v2 | 1m, 3m, 5m, 15m, 30m; 1h, 2h, 6h, 12h; 1d | `/api/v2/public/get_tradingview_chart_data`; bounded start/end ranges, ≤500 bars/page here; only inverse USD-quoted, base-settled `BTC-PERPETUAL` and `ETH-PERPETUAL`; `volume` is already base, not quote `cost`; excludes block trades/RFQ |

These are implemented selectors and bounds, not a claim of live access or
complete provider history. OKX describes recent-years history without a
workstation-guaranteed duration. Bitget history uses `endTime`/`limit`, not an
explicit start/end range: its mix endpoint's 90-day **query-range** restriction
is not represented as a 90-day total retention guarantee. Session-trade candles
remain independent of these endpoint capabilities.

Venue `1M` is also a UTC calendar month, including leap-year February. Unlike
session fixed buckets, venue weeks/multi-day bars preserve the returned native
UTC midnight start; no universal Monday/Unix-epoch rebucketing is assumed.
Positive prices, nonnegative base volume, OHLC envelopes, sorted nonoverlapping
starts and interval ends are validated. Binance and Hyperliquid inclusive
millisecond ends become exclusive ends. Other ends derive from the documented
interval. Kraken's 21600-minute interval is fifteen days, not `1M`.

The initial request targets 300 recent bars, subject to provider page caps.
Approaching the loaded left edge requests older history using positive exact
`before_ns`, an exclusive **start** boundary; only venue history supports it.
Responses carry a session-independent exact `series_key` and `history`
metadata: requested/next boundary, `state`, `pagination`, page `max_bars`,
`update_mode:"poll"` and `poll_interval_ms:5000`. Source identity and generation
still fence publication. `more` permits older loading; `limited` describes a
retention/pagination limit, not proven exhaustion; `recent_only` cannot promise
arbitrary older data. Short/empty results alone do not prove `exhausted`.
`unavailable` and `unsupported` retain reasons and actual supported intervals.

Newest pages are polled every **five seconds**, not streamed from a native
candle subscription. Exact start-keyed merging sorts/deduplicates overlaps,
updates forming bars and corrections, and prevents stale older responses
from overwriting newer observations. Reconnect recovery seeks overlap before
declaring retained data current; unfilled coverage remains explicit.
Same-series request failures retain readable bars with stale/error state;
identity changes discard incompatible bars. Prepending and polling preserve
the user's detached viewport rather than jumping to Latest.

Each mounted query retains at most **10,000 bars**, independently of the
session-trade row/byte cap. At capacity it pauses growth with an explicit limit
state; it must not evict visible history merely to admit new points. Server
page/cache bounds are documented in [API](API.md#explicit-venue-ohlcv).
Accessibility and historical depth vary. Official native family endpoints and
access restrictions remain authoritative: no credentials, testnet, proxy,
different venue or spot/perpetual substitution repairs a denied request.

Venue fetch/check times are not exchange freshness. A short synthetic demo or
recorded prefix cannot claim hours of session coverage because its chosen bucket
is hourly, and a historical venue page is not evidence of observed session
continuity. Neither source certifies full venue execution history.

### Current finite browser evidence

The [actual implementation record](CHART_REDESIGN_PLAN.md#recorded-implementation-observations)
documents Binance spot **300→600→900** backfill, the same exact inspected
normal-precision candle across prepend, revisions within the forming bucket,
and actual hour rollover to **901** bars. All 18 six-theme/three-width states
showed no horizontal overflow or empty positioning panes; continuous touch pan
detached follow, with pinch dispatched and the chart still visible. The bounded
300-bar frame/heap/canvas sample is not a latency, throughput or leak guarantee.

Actual screenshots: [1440 dark](evidence/chart-redesign/live-price-1440-dark.png),
[1440 light](evidence/chart-redesign/live-price-1440-light.png),
[1280 dark](evidence/chart-redesign/live-price-1280-dark.png),
[390 dark](evidence/chart-redesign/live-price-390-dark.png).
**Caption:** current live ticker history can coexist with the visible
`analytical_queue_overflow` collector incident. Independent REST history is not
observed-flow recovery. The [synthetic mockup](media/chart-redesign-mockup.html)
is a separate layout study. Gate receipts live in the redesign record;
other providers are not live-qualified by Binance.


Checked official endpoint/schema sources:

- [Binance Spot klines](https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints)
- [Binance USD-M klines](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Kline-Candlestick-Data)
- [Binance.US candlesticks](https://docs.binance.us/#get-candlestick-data)
- [Coinbase Advanced Trade public candles](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product-candles)
- [Kraken OHLC](https://docs.kraken.com/api/docs/rest-api/get-ohlc-data/)
- [Bybit v5 klines](https://bybit-exchange.github.io/docs/v5/market/kline)
- [KuCoin Classic klines](https://www.kucoin.com/docs-new/rest/spot-trading/market-data/get-klines)
  and [official interval/volume schema](https://www.kucoin.com.tr/docs/rest/spot-trading/market-data/get-klines)
- [Hyperliquid candle snapshot and native coin identities](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint#candle-snapshot)
- [OKX historical candlesticks](https://www.okx.com/docs-v5/en/#rest-api-market-data-get-candlesticks-history)
- [Bitget spot historical candles](https://www.bitget.com/legacy-docs/classic/spot/market/Get-History-Candle-Data)
  and [latest candles](https://www.bitget.com/legacy-docs/classic/spot/market/Get-Candle-Data)
- [Bitget perpetual historical candles](https://www.bitget.com/legacy-docs/classic/contract/market/Get-History-Candle-Data)
  and [latest candles](https://www.bitget.com/legacy-docs/classic/contract/market/Get-Candle-Data)
- [Deribit chart data and volume exclusions](https://docs.deribit.com/api-reference/market-data/public-get_tradingview_chart_data)
