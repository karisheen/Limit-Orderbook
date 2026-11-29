# PR3 local operator route

This is an offline production-application procedure, not a verification receipt.
It describes the implemented control contract inspected in source and supplied by
its implementation owners. The integration owner independently checks the final
as-built application and records outcomes; no command, gate or browser journey
was run for this document. Historical captures and the population generator's
receipt do not certify these interactions.

## Start the real application with isolated state

Use the checkout's pinned Python 3.13.5 / uv 0.8.4 and Node 22.22.0 / npm 10.9.4.
The commands below use its `.tools/node` and `.venv-b2` conventions; if the pinned
Node toolchain is already supplied outside this worktree, retain that PATH
instead. Locked Python/npm artifacts must already be in local caches. Missing
caches are an unmet prerequisite, not permission to install from the network.
From the repository root:

```sh
export PATH="$PWD/.tools/node/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv-b2"
uv sync --locked --offline --python 3.13.5 --group dev
npm --prefix frontend ci --offline --no-audit --no-fund
npm --prefix frontend run build
STATE_DIRECTORY="$(mktemp -d "${TMPDIR:-/tmp}/lob-pr3-state.XXXXXX")"
"$UV_PROJECT_ENVIRONMENT/bin/python" -m src.workstation.cli serve \
  --state-dir "$STATE_DIRECTORY"
```

Open `http://127.0.0.1:8000/`. Python serves the production `frontend/dist` and
native API; a static preview alone cannot supply the terminal. The explicit
state directory isolates this run from existing paper/journal/research and
recording shelves. Keep its location locally; do not publish paths or state.
Do not add `--network`, credentials or authenticated access for this route.
The default source is the paused synthetic offline demo, not a live venue.
Do not explicitly select **Venue history** (labelled **Ticker history** in Price
action), even in replay with `--network` omitted: venue OHLCV requests can make
public HTTP calls independently of live-feed collection. Keep **Observed flow**
(session trades), or offline Auto resolving to it, for this reproduction.

The separate optional raw test population is generated through the production
native decoder/recorder, not authored chart DTOs. Use a new destination outside
the checkout; never overwrite a prior receipt or use a personal capture:

```sh
POPULATION_DIRECTORY="$(mktemp -d "${TMPDIR:-/tmp}/lob-pr3-population.XXXXXX")"
"$UV_PROJECT_ENVIRONMENT/bin/python" tools/pr3_native_population.py "$POPULATION_DIRECTORY"
```

For a separate launch, stop the previous disposable server at a safe boundary,
then register that generated capture using the same explicit state isolation:

```sh
"$UV_PROJECT_ENVIRONMENT/bin/python" -m src.workstation.cli serve \
  --state-dir "$STATE_DIRECTORY" \
  --capture "$POPULATION_DIRECTORY/pr3-native-population-v1"
```

Select the actual catalog recording in **Source / workspace**. The runtime
allocates its opaque source ID; do not hardcode a UUID, manifest-derived identity
or filesystem path into browser requests. Generation is test-only, synthetic and
offline. It does not turn invented wire inputs into historical exchange activity.
See [population provenance and exact cuts](populations.md) before interpreting it.

## Choose a declared population, then operate public controls

- Sparse baseline: production `718afbc4`, `synthetic-demo-v3-180s`, Coinbase
  BTC-USD spot at **D3485/6970**, observed/session trades, **1m**. Its two flat
  native OHLC buckets are deliberately sparse; do not fill missing history.
- Generated comparison target: `pr3-native-population-v1`, paused **D1672/1744**,
  Coinbase BTC-USD spot, observed/session trades, **1m**. The remaining 72
  deliveries are not admitted at that cut. **D1744** is a different full prefix,
  not interchangeable evidence. Use native replay controls and read back the
  actual admitted delivery/event; a requested seek is not proof it completed.
- Separately select Hyperliquid BTC perpetual for its supported OI/funding and
  snapshot depth. Coinbase is USD quote/BTC quantity; Hyperliquid is USDT quote,
  USDC settlement/BTC quantity. Never silently combine or convert them.
- For gaps/recovery use the cuts in the population record. A recovered channel
  does not retroactively restore missing observations or historical eligibility.

Keep source identity, generation, primary/cohort, quote/base units, replay prefix,
clock scope, interval, viewport and DPR with any comparison. Browser wall time,
similar chart shapes or matching labels cannot establish a matched native cut.
The current source's eligibility governs what is available, even when a layout
or lens recommends a particular surface. Missing/partial/truncated/unavailable
and synthetic warnings must stay visible.

## Analytical route and exact sides

The four analytical tabs are **Price** (accessible name **Price action**),
**Resting**, **Executed** and **Footprint**. **Liquidity & flow** and **Native
book & tape** remain reachable. With no chosen analytical view, Market recommends
Price action and Microstructure Resting. A restored or explicit view, preset or
named layout wins; do not clear existing browser preferences to make a run look
like fresh entry. Use an independently isolated browser profile if fresh-entry
verification is required. [Lens mapping](lenses.md) explains persisted versus
transient choices.
Fresh Price/Resting recommendations leave the full workflow drawer closed unless
a saved open preference or explicit choice says otherwise. Use **Workflow
inspector** to open it; Microstructure selects
**Core analytics** on explicit opening. Restored/previously chosen views retain
their prior drawer behavior, and explicit drawer choice wins. Native **Exact
measurement** remains a separate chart inspection sidebar.

Use the one **Side evidence** combobox: **Display book & tape** or **Native primary
only** (accessible **Native book & tape · selected primary only**). Automatic native
recommendation requires a confirmed actual cohort containing only the selected
primary; multi-instrument or unresolved cohorts retain Display in every lens.
Explicit native selection remains available and does not change the cohort.
Native sides show the selected primary, never consolidated depth. Explicit
override is reversible; recommended or explicit native
sides remain native in available Book/Tape cells after chart removal. The selector
shows actual placement: saved hidden sides show Display with Native disabled;
dedicated book/tape ownership or no side cells disables the selector with an
explanation. Use the native book/tape route or explicit layout controls rather
than silently adding cells. Resize the desktop chart/side seam with pointer or
keyboard where the layout supports it. Native DOM/tape owners move between side
slots and the dedicated view; they are not duplicated. Freeze DOM, freeze tape,
chart freeze and replay pause remain independent.

**Footprint** retains the numeric display-session studies and indicators.
**Native footprint** in its toolbar, or Function directory, opens the exact
native aggregate route. **Display Footprint · executed heatmap** returns from
the native/executed route. Executed initially focuses a native executed profile;
it is not historical resting depth or a list of individual trades.

## Measurement, precision and overlays

1. In a native pane, inspect a plotted location, then choose **Exact measurement**.
   It opens the existing **Chart Inspector** / **Exact data / quality**, not the
   Workflow inspector. **Exact visible price row** and **Exact sampled time**
   permit keyboard selection; closed expensive disclosures remain unmounted.
2. Resize **Exact measurement width** with pointer or keyboard; close it to
   restore room. Confirm the readout describes its drawn view/mode/row crop and
   historical sample reference, separately from **Current session admission**.
   Inspecting an older observation does not seek replay or change current touch.
3. Received, drawn and presented are distinct. **Paint & cursor diagnostics**
   identifies CPU draw, receive→paint and conservative publication→ACK duration.
   Only successful drawing followed by two visible animation-frame opportunities
   qualifies native presentation/ACK. Inspector opening, a received response or
   hidden work does not. Resize/failure/clear invalidates obsolete pixel identity.
   This is not GPU completion, one-way latency or exchange-to-screen measurement.
4. In **Precision**, select **Price display precision** / **Quantity display
   precision**: Native exact, 2, 4 or 8 decimals. Formatting is transient; `≈`
   indicates approximation and tiny nonzero quantities remain distinct from zero.
   Full native strings remain in titles/exact disclosures. No axis, price bin,
   request, comparison or native arithmetic uses rounded text. In Price action,
   **Latest**, **Historical selection** and **Selected latest** distinguish the
   readout; **Exact candle data** retains original OHLCV.
5. On Resting/Heatmap, toggle **Observed price overlay**. Read its Off / Compatible
   / Unavailable status and reason. It is disconnected eligible native candle
   close points from the same returned grid, not ticker history or an interpolated
   line. No eligible close means no point. Matching identity, clock, admitted
   window, units and price bounds remain mandatory. The overlay cannot make
   missing resting evidence fresh.

Native footprint keeps sell/buy/unknown separate and selection marks away from
figures. Fixed resting contrast does not rescale with incoming maxima. Zero is
observed zero; unknown coverage is not zero. Display footprint has its own
successful-draw snapshot measurement, numeric rounded rows and global interval;
it does not claim native floor-bin exactness or the native two-frame ACK.
Display running CVD, native rolling CVD, book OBI and event OFI are distinct.

## Rollback and next approval boundary

Rollback is a deliberate revert of PR3 presentation code through existing owners,
not a data reset. Preserve browser preference keys and named layouts, private
state directories, captures, ledgers, journal/research shelves and receipts.
Do not delete or rewrite them, restore an earlier account/cursor, repeat an
ambiguous mutation or issue capture/financial actions as rollback. Settle any
owned operation safely and inspect native state before reload/disconnect: closing
a document-owned session can finalize its recording. Rebuild/relaunch only the
approved code with its explicit state path; code rollback does not roll back
source history or accounting.

If rollback is authorized, revert implementation commit `80f2b3cee0ffd12bdca40e4277b47e4b49600579` on a repair branch and rebuild the frontend with the locked launch commands above. The source-population and review-packet commits need not be reverted to restore the production presentation. If the owner later merges a differently shaped public commit, revert that approved merge against its first parent instead. No database, recording or browser-storage downgrade is required.

PR4 is a handoff only: event-investigation/docket remains **DEFERRED**. No docket
model, capture catalog/transport redesign, operational automation, automatic
retry or new financial authority is introduced here. Capture population R7/PR4,
Paper/Research R7/PR5 and scoped System R8/PR6 retain their separate approval
boundaries. No publication, push, PR creation, deployment or live acceptance is
claimed by this document.
