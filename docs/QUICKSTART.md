# Tapephase Terminal — quickstart and operating manual

Public crypto observation, exact analysis, recording/replay and **simulated**
trading. No exchange orders, credentials or wallet are involved. Engineering
stabilization is not live-execution certification; current verification status
is in [STABILITY_REVIEW](STABILITY_REVIEW.md).
For the shorter PR10 path, use the [offline operator entry](live-market-reliability-pr10/README.md):
exact market/pins, independent readiness and 2D price-aligned inspection.

<a id="lob-on-macos"></a>

## `tapephase` and `lob` on macOS

`tapephase` and `lob` are permanent, interchangeable names for one launcher.
They share settings, named watchlists, control sockets, deadlines and traffic
limits. You can start with `tapephase replay`, check with `lob status` and
close with `lob stop replay`. Neither name starts a separate copy.

Use the [locked setup](../README.md#fresh-checkout) once. Stop any foreground
example with Ctrl-C. With `.venv` and `frontend/dist` in that checkout, install
from its root. The links follow this checkout, including later updates; rebuild
the frontend after changing frontend sources. Do not replace existing commands
or point them at an untrusted checkout.

**Upgrading from Limit-Orderbook:** keep your checkout, `lob` link and private
files. From the same updated checkout, rebuild the frontend and run just the
`tapephase` link command below. To keep saved browser lists and layouts, use
the same browser profile, host and ports. No settings migration is needed.

```sh
mkdir -p "$HOME/.local/bin" "$HOME/.config/lob"
ln -s "$PWD/tools/lob" "$HOME/.local/bin/lob"
ln -s "$PWD/tools/tapephase" "$HOME/.local/bin/tapephase"
command -v tapephase lob
tapephase replay
```

If the commands aren't found, add `export PATH="$HOME/.local/bin:$PATH"`
to `~/.zprofile` once and open a new Ghostty window. `tapephase replay` needs no
configuration or provider permission. It starts the network-fenced display on
**127.0.0.1:8026** and opens `/?study=reservoir`, not the synthetic root or a
recording. There is no live acquisition by this workspace. A separately running
live service is not stopped or renewed; use `tapephase stop live` to disconnect it.

### Personal live configuration

Read [venue conditions](live-display/venues.md) and the
[personal display scope](live-display/README.md#human-public-use-only-with-independent-permission).
Create **`~/.config/lob/config.toml`** as a private, regular, owner-only file
(`chmod 600 ~/.config/lob/config.toml`). The following example is **not**
authorization. Only change `confirm_personal_display` to `true` when you affirm
current personal API, regional, product, display and transient-analysis rights
and any required prior consent **for each named venue**. Remove other venues
and their corresponding watch IDs. Do not put secrets in this file.

```toml
workspace = "live"
browser = "chrome-private"
port = 8028
replay_port = 8026
duration_seconds = 3600
venues = ["hyperliquid", "coinbase", "kraken", "gemini"]
primary = "hyperliquid:info:perpetual:BTC"
confirm_personal_display = false

[watchlists]
perps = [
  "hyperliquid:info:perpetual:BTC", "hyperliquid:info:perpetual:ETH",
  "hyperliquid:info:perpetual:SOL", "hyperliquid:info:perpetual:HYPE",
]
btc = [
  "hyperliquid:info:perpetual:BTC", "coinbase:advanced-trade:spot:BTC-USD",
  "kraken:spot-v2:spot:BTC/USD", "gemini:ws-v1:spot:BTCUSD",
]
```

`workspace` is `live` or `replay`; `tapephase live` and `tapephase replay` select either
explicitly. The launcher accepts the four venues above or a subset. The primary
must be an exact admitted native ID; there is no instrument fallback. Additional
supplier or derivative opt-ins are **not** implicit. Use distinct ports
1024–65535 and 1–28800 seconds. The live clock starts with the first acquisition,
including metadata. `browser` accepts `default` (macOS default), `chrome-private`,
an application name such as `Safari`, or `none`. Prefer a private window for live
data. No shell command, remote host or arbitrary URL is accepted.

### Everyday controls

- **`tapephase`** starts the configured display with its own checkout's Python and
  production frontend. It waits for the application, exact primary and document,
  not a fixed delay. A ready service does not mean a current book. The browser
  owns the actual subscriptions. Repeating the command reuses the service;
  `--open` requests another tab, `--no-open` prints the URL without opening it.
- **`tapephase status`** shows only service and market-health counters. Book and tape
  are independently aged for each live owner. Unavailable or busy evidence
  cannot be treated as current. No owner means no current-market claim.
- **`tapephase watch perps`** replaces the quote list in exactly one connected live
  tab, without changing the primary or analytical comparisons. Up to 16 names,
  each with 1–48 distinct IDs. No list is applied on startup or restart. Invalid
  or missing products are not substituted. Browser **Saved lists** are separate;
  this file also works across private browsing sessions.
- **`tapephase restart`** drains and restarts the running service. With both running,
  choose **`tapephase restart live`** or **`tapephase restart replay`**. A live restart
  preserves the absolute deadline, rolling traffic and pacing; it cannot clear
  a refusal. Close obsolete browser tabs. Use **`tapephase stop live`** before changing
  live scope or ports. **`tapephase stop`** stops both managed services; it never
  signals another app merely because it occupies the same port.
- **`tapephase new`** explicitly requests a separate live session after expiry. It
  cannot replace a healthy session. Review your permissions first. Do not
  restart to avoid a limit. For an exhausted display, stop it and allow
  traffic to age out. After an unclean exit, review access and wait for the
  stated quiet period before a new session. Never retry a refused venue.
- If startup reports another collector or a busy port, stop the original service
  using its own controls. If the browser cannot open, use the printed loopback
  URL or change `browser`. With a missing frontend, run the documented build.
  **`tapephase --help`** works without config. **`tapephase status`** and **`tapephase stop`**
  remain usable even if a configuration edit is invalid.

The launcher never runs at login or supervises provider retries. Private control
sockets and a restricted transport receipt live in `~/.local/state/lob/`. This
retains only local limits, clocks, pacing and refusal state, not market payloads,
prices, ledger entries or credentials. Do not delete state to reset authority.
The [display-only controls](#display-only-controls-and-boundaries) still apply.

### Manual display launch

For the separate **display-only desk**, use the
[exact authored localhost launch](live-display/README.md#exact-offline-launch).
The guide uses this publication checkout's `.venv` and existing
`frontend/node_modules`, with an overridable `NODE_BIN` default of
`"$ROOT/../limit-orderbook-b2-pr1/.tools/node/bin"`; it does not assume local
`.tools` or install/fetch dependencies. Its build disables npm network access and
update/audit/funding notices. If `frontend/dist` is already built for this
checkout, run this from the repository root and open **http://127.0.0.1:8026/**:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display --authored --port 8026
```

**SYNTHETIC / AUTHORED** describes generated market inputs, not live observations;
**Display only** describes capabilities and stays in force for every source.

### Display-only controls and boundaries

- Authored startup is exact **Kraken BTC/USD spot**, with **12 starter quote watches**.
  **Open market monitor** opens **Markets → Monitored**; **Browse markets** and `/`
  outside text entry open **Discover all**. Startup already obtains broad named
  native metadata; the earlier starter-only view hid that local catalog, not a
  missing discovery mechanism. The authored catalog has **51 active listings**,
  including HYPE perpetual and `@107` HYPE/USDC spot; ADA remains suspended.
  These are generated fixtures, not live listing evidence.
- Search exact ID, asset, native symbol or venue/product words. Combine venue,
  quote, product, settlement and availability filters; quote/settlement use exact
  asset IDs. Pages contain at most **48 rows**. Same-base-ticker groups aid browsing,
  not economic equivalence; price sorting stays within exact native economic legs.
  **Favorites** is passive. **Open** selects an exact primary;
  **Monitor / Stop monitoring** changes quote ownership only. Analytical
  **Add comparison** and **Add context** remain separate explicit actions.
  Browsing, filters, favorites and tab state never acquire provider data.
- **Save list**, **Restore list** and **Forget list** are explicit actions.
  Optional local storage contains only a version, favorite IDs and ordered watch
  IDs—no prices, observations, timestamps or source metadata. Remembered stars
  may load passively; subscriptions never auto-restore. Restore validates the whole
  current list and changes only quote watches; unavailable IDs are not substituted
  or silently omitted. Forgetting storage does not stop current watches.
- Choose one **Filter venue**, then **Refresh listings → Refresh and reconnect**.
  Confirmation releases this document's live owner; other live owners or pending
  reservations prevent the update. Confirmed success reconnects the same exact
  primary with starter watches, not the prior analytical/watch scope. An unavailable
  primary is never replaced. Existing authorization, traffic budget and absolute
  deadline continue; failure is visible without automatic retries or reconnects.
- Tab and Enter/Space operate controls; arrows and Home/End navigate rows/ribbon.
  Down from search enters results; Enter opens an unambiguous exact or deliberately
  focused choice. Escape closes with focus restored. Six themes remain available;
  display preferences are tab-local, separate from ordinary saved layouts and the
  explicit saved-ID list.
- Native exact decimal values, quote/settlement units and clocks remain distinct.
  Mid/spread come from valid bid/ask, ticker Last is not an inspected trade,
  and Mark/Oracle/Index are not substitutes. USD, USDT and USDC are not converted.
  Hyperliquid `@107` spot and HYPE perpetual remain distinct; `kPEPE` is not PEPE
  by ticker resemblance. HYPE/PURR perpetuals have documented USDC denomination.
  Coinbase's documented **USDT-USDC / EURC-USDC** exceptions require verified
  distinct non-alias metadata; other `-USDC` aliases remain refused. See the
  [native identity cautions](live-display/README.md#select-monitor-and-inspect).
  Touch/context expire independently after five seconds; stale/blocked values are
  unavailable, not zero. A moving price candle does not establish book/tape health.
  Exchange time, receive time and browser update duration are not a verified
  exchange-to-screen latency measurement. Coinbase/Kraken heartbeats attest
  transport, not fresh depth or genuine trades. An `owner_busy` held snapshot is
  diagnostic; terminal recovery still needs independent native readiness.
- Personal display defaults to **one hour**, authored feeds to **15 minutes**.
  `--duration-seconds` accepts 1–28800; Ctrl-C stops early. Traffic limits apply
  over the trailing 15 minutes. Up to four owners share the service; each has
  at most 48 watches, with 64 distinct watches across owners. The shared cap of
  **960 subscription messages per trailing 900 seconds** includes heartbeat
  subscriptions and reconnects, not active logical subscriptions.
  Other transport caps and exhaustion behavior are in
  the [owner guide](live-display/README.md#bounds-expiry-and-unavailable-markets).
  Reconnect or demo switching does not renew the budget.
- **Data source** switches to paused offline demo, an eligible registered
  recording or the display live source. In authored mode, returning to “live”
  remains synthetic. Register existing permitted immutable recordings with
  repeatable `display --authored --replay "$REPLAY_DIR"` arguments; use the full
  cleared-environment launch in the guide. Replay is read-only and never captures
  this display. Unavailable sources are not silently replaced.
- The UI exposes read-only analytics and context, with no **Paper** workflow.
  The API also permits stateless costs/proposal-risk calculations, not financial
  execution. Recording, raw event export/docket, paper orders, journal and research
  execution are unavailable—even in demo/replay. Do not use provider observations
  as model inputs, screenshots, logs or exports.

**These instructions grant no provider permission.** Public mode requires a
human's independent current rights/eligibility/consents for streaming, metadata
and transient analytics, then explicit `--authorized-venue`, `--primary` and
`--confirm-personal-display`. Personal public display is distinct from authenticated
account/trading permissions; no-key access is not blanket approval.
The [eligible four-hour Coinbase/Kraken example](live-display/README.md#human-public-use-only-with-independent-permission)
also distinguishes limited personal quote observation and intermittent Coinbase
BTC-USD book/tape eligibility from Kraken native analytics and earlier authored QA.
It authorizes no new unattended access; ordinary `serve --network` is not a
substitute. See [terms and earlier admission](live-display/admission.md),
[design research](live-display/research.md) and the
[authored qualification record](live-display/qualification.md); their historical
zero-request scope is not a current personal-display budget or a permission grant.

The numbered sections below retain the **ordinary terminal** operator paths.
Their recording, paper, journal, research and persistence instructions do not
apply to the display-only profile.

## 1. Start, update and keep your data

Follow the [ordinary offline demo instructions](live-market-reliability-pr10/README.md#ordinary-offline-demo)
using existing locked Python **3.13.5**, uv **0.8.4**, Node **22.22.0** and npm
**10.9.4**. It builds the real frontend and serves it with a cleared environment,
fresh private output/state and no live-collection flag. Open
**http://127.0.0.1:8000/**. Keep one backend process/worker; no production Node
server is needed. The initial paused source is explicitly synthetic.

Keep the chosen state directory: it holds managed recordings, paper archives,
journal and research. Back it up with the server stopped; never delete it to
fix a chart. The CLI's ordinary default is `data/workstation-state`, but the
PR10 offline route deliberately uses new private state, not an existing account.

For an update, first stop/finalize your recordings and inspect their status,
retain paper run IDs/audits, then shut down your server normally. Preserve any
local changes; only fast-forward a clean checkout:

Use `git pull --ff-only` only after preserving local work, then repeat the locked
offline build steps. Restore an existing state directory only deliberately.
Do not turn an update into a live launch: [live admission is blocked](live-market-reliability-pr10/live-admission.md),
and ordinary `serve --network` cannot enforce the proposed bounded grant.

If Git refuses, resolve your local work rather than resetting it. Reloading the
page or restarting creates a new session, **not** adoption of an old live paper
account. For development, run `npm --prefix frontend run dev` alongside Python
and use port **5173**; Vite proxies port 8000. See [DEVELOPMENT](DEVELOPMENT.md).

## 2. Choose the source and exact market

One browser document owns one native session. Its task destinations, chart views
and workflow panels share source, selected instrument and replay cursor. Another
tab is another session; backend feed subscriptions may be shared, but accounting/cursors are not.

Use the **Task navigation** rail: **Market**, **Microstructure**, **Capture &
Replay**, **Simulation**, **Research** and **System**. The visible **Function
directory** in the command header finds these destinations, chart views and
existing controls. It opens controls rather than executing recording, replay,
paper or recovery actions. Navigation does not create a session or apply a layout.
See the [B.2 navigation and control migration packet](terminal-b2-pr2/README.md).

The shared session band above the status footer keeps **Source / workspace**,
**Watchlist**, transport/reconnect and **Source & instrument details** available in
every task. On Capture & Replay the shared replay controls move into the task.
Open an incident disclosure for its reason and recovery controls; use **System** for inline **Diagnostics**.

| Task | Action and meaning |
| --- | --- |
| Observe live | Not authorized by this guide. Resolve [live-admission prerequisites](live-market-reliability-pr10/live-admission.md) first; do not start an ordinary network backend. |
| Practice offline | Use the ordinary offline demo. It starts paused; **Play** advances synthetic fixture data. |
| Replay a managed capture | Inspect it in **Capture & Replay**, then choose **Load recording** on a ready eligible row to replace this document’s session. Inspecting does not load; **Play** advances the admitted replay. |
| Register an existing capture | Start with `serve --capture /absolute/path/to/capture --state-dir data/workstation-state`. The recording library also lists registered sources; they are not owned managed captures. |

`/?source=live` or `/?source=<catalog ID>` overrides saved source preference.
An unavailable requested source never silently becomes demo. Demo and replay
refuse **Ticker history** before any provider request. Use **Observed flow**
for candles built from the admitted session prefix.

1. Open **Watchlist → Pinned markets** or **Discover all**. Choose an exact row;
   inspect its native ID, venue, quote/settlement and separate book/trade readiness.
   A fresh live selection is only verified eligible Kraken BTC/USD spot
   (`kraken:spot-v2:spot:BTC/USD`) when present. Saved unavailable exact identities
   are refused; neither quote nor venue is silently replaced.
2. **Pin / Unpin** saves identities separately from layouts and subscriptions.
   **Add comparison / Remove comparison** explicitly controls another market's
   book/trades; **Add context / Remove context** controls capable exact-native
   context. Neither replaces primary nor resets its generation/history. The
   primary defaults to two canonical keys only. Browsing, **Inspect market**,
   filters, **All spot / All perps** and chart presentation never add subscriptions.
3. Other venue metadata requires **Discover all → Venue to discover → Discover
   this venue**, not background fanout. It is provider traffic, not part of the
   offline route. Verified metadata, current book, non-history trade and financial
   eligibility are separate; a selection response is not proof of readiness.

**USD, USDT and USDC are distinct.** Indicative aggregate prices may combine
quotes **without conversion**. They are not executable spreads or paper prices.
Spot, perpetual and wrapped-underlying identities are not interchangeable.
See [market controls](TERMINAL.md#market-and-display-controls) and [COSTS](COSTS.md).

## 3. Arrange the workspace

In **Market** or **Microstructure**, use the command header's **Layout preset**:
**Order flow**, **Price focus**, **Liquidity**, **Volatility** or **Execution**.
**Theme** offers six choices. A fresh profile starts in **Midnight**; a saved
theme, including Graphite or Paper, stays selected. Changing theme changes
the shell and plots, not the session, chart view or layout.
**Edit layout** moves its toolbar into the workspace, adds/removes panels and
exposes Move/Resize; desktop handles drag, or focused controls accept arrow
keys. Escape cancels a drag; **Finish editing** exits. Narrow screens stack
panels: dragging is disabled; choose Move/Resize and use direction buttons or
arrow keys to edit saved desktop geometry.

For an uncluttered price chart, choose **Price focus**. Market has no workflow
dock chrome by default; if the inspector is open, use **Collapse workflow drawer**.
**Workflow inspector** reopens the seven chart-adjacent workflow tabs without
discarding inputs. Microstructure uses the same grid/view, initially with **Core
analytics** open in the inspector gutter; collapsing it does not reset Market's
saved inspector preference. Minimum chart heights can require scrolling in short windows.

Where available on desktop, drag the **Chart and side panels** seam, or focus it
and use Left/Right, to resize both sides of the same saved grid. Escape cancels
the drag. Stacked layouts and Native book & tape inspection do not show this seam.

**Saved layouts** in the command header stores named geometry/display preferences, not source,
instrument, cohort, active paper state or market history. Loading a layout does
not rewind a session. Closing drawers and hiding panels changes presentation,
not required collection. Chart/DOM/tape **Freeze** is independent of replay Pause.

Layouts and theme preferences are browser-local; a state-directory backup does
not include them. Another browser/profile or hostname has separate preferences.

## 4. Read the views correctly

### Price action

- **Auto** chooses **Ticker history** for live, **Observed flow** for demo/replay.
  Ticker = exact-primary exchange-time REST candles; observed = retained selected
  cohort trades on projected receive time. They are never stitched/substituted.
  A healthy ticker can coexist with a failed observed-flow collector.
- The top-bar **Candle interval** is global: 1m through calendar-month **1M**,
  subject to provider support. Observed fixed intervals use UTC epoch buckets;
  ticker preserves provider alignment. Short demo/observed histories cannot
  supply years of candles, and missing buckets are not invented.
- Pan left for older ticker pages; current bars use labeled **5-second polling**.
  An offscreen chart pauses presentation/polling; **View chart** scrolls it into
  view to resume. Collection is separate and continues.
  Drag/pinch/wheel navigates; **Auto**, **Log**, **Fit**, **Latest** and **Right
  margin** control scale/range/following. Fit means *loaded* history. Hover or
  focus and use left/right arrows for exact OHLC/volume; scroll the exact readout
  when needed rather than treating truncated coordinates as financial values.
- At **10,000 mounted bars**, growth pauses explicitly. Use the history-reset
  action to reload the recent page; Fit does not clear the cap. Older-history
  failure retains loaded bars. Kraken/Hyperliquid have bounded provider history;
  empty responses alone do not prove exhaustion.
- **OI & funding** is opt-in for compatible **Observed flow**, not ticker time.
  A display toggle does not acquire context: explicitly **Add context** for a
  capable exact-native product first. Inspect supplier, native units, payment
  interval and missing-data reasons. No related perpetual is silently leased.
  Observed funding is **not** Paper's model; absent history is never backfilled.

Demo and replay refuse external venue history; neither fetches candles beyond the recorded frontier.
Full controls: [Price action](TERMINAL.md#price-action).

### Footprint, liquidity, book and studies

| View/tool | Use it for; do not infer |
| --- | --- |
| **Footprint: Bid × Ask / Delta / Volume** | Executed trade distribution; unknown aggressors add volume but zero directional delta. Profile/Indicators expose VWAP, POC/value area, imbalance and bands. |
| **Executed heatmap** | Traded-volume intensity, **not resting orders**. |
| **Indicators → Resting liquidity** | Optional retained historical primary-book depth. Set opacity and stable quantity ceiling; blank spans mean unknown. Not today's book stretched backward or consolidated depth. |
| **Indicators → Large prints** | Individual retained trades with venue badges and exact references, not merged footprint cells. |
| **Liquidity & flow** | Native resting heatmap, footprint/profile, CVD/OFI. **Inspector**, **More**, Follow latest, Fit time and Recenter price expose exact evidence/navigation; these do not unfreeze a pane. |
| **Native book & tape** | DOM is aggregate L2, not individual orders. Group/Rows/Size/Cumulative only change display. Recenter DOM/Follow midpoint control centering. Click/Enter/Space a price to pin it; Escape releases. |
| **Time & Sales (grid)** | Newest-first quick display in UTC; All / ≥2× / ≥5× / ≥10× compares size with the session average. Values use compact display formatting; use the native tape for exact evidence. |
| **Tape inside Native book & tape** | Receive UTC, exact price/size/side; select a time cell for Trade inspector. Side/size/row filters and Freeze tape do not filter the source recorder. |
| **CVD, OFI, volume z-score, depth/imbalance, volatility** | Bounded observed studies. Warming, gaps and unknown-side reasons matter; depth depletion is not proof of executions or intent. |

The native **Cursor** link connects liquidity/book price/time evidence; **Link
chart time ranges** is separate. Price action's OHLC cursor is independent.
Closed Inspector avoids expensive tables; reopen it for exact data. Offscreen
presentation may pause while collection continues. [TERMINAL](TERMINAL.md) and
[VISUALIZATION](VISUALIZATION.md) document gestures, clocks and coverage bounds.

Shortest PR10 path: **Price → Inspect 2D resting + prints**, then **Inspector →
Exact data / quality** for the native price/time and retained executions.
Resting samples and actual prints have separate scales; blank intervals remain
gaps. Use **Print-size scale ceiling**, not resting color, to size prints.
**Inspect retained print** on Price keeps its receive/exchange clocks independent
of the current book. **15m focus / Retained hour / Retained day** changes loaded
price context only, not the observed flow/depth horizon or replay position.
**System** retains raw clock/key/generation, gap, retry/response and reason detail.

## 5. Costs, risk and alerts

Open **Simulation → Costs & proposed risk**, or use **Workflow inspector** beside
the chart and select that tab. Enter side and exact quantity/native quote budget, sourced dated fees, adverse-latency and rebalance
assumptions; **Estimate & compare** produces a labeled snapshot. Recalculate after
input changes. Unknown fees/depth/conversion are unavailable, not zero. Proposed
entry/stop risk is hypothetical lot-constrained sizing, not a guaranteed stop loss.

**Microstructure** initially exposes **Core analytics** with Metrics/Profile/Evidence
and native depth bands. **Research** also offers Core analytics, **Alerts** and
**Context** tabs beside its default read-only reports. Alerts uses exact instrument,
kind/direction, declared-unit threshold/rearm
and cooldown; OFI/persistent-liquidity rules also need a positive rolling window.
Inspect qualification, latch and fires; fetch evidence again for a newer snapshot.
These are local conditions, not external notification delivery or profitable
signals. **Context** supplies reference-only marks, OI/funding and explicit quote
conversion evidence, never replacement executable depth.

## 6. Record, stop, verify, replay

1. On live, open **Capture & Replay**. Its controls are inline; entering the task
   does not start recording. **Capture scope → Selected instrument** records
   its owned channels; **Session cohort** records the full session-owned scope,
   including reference/context. Press **Record selected instrument** or **Record
   session cohort**. Scope is fixed at start even if display selection changes.
2. Press **Stop recording**; allow finalization/verification. **Refresh recordings**
   and inspect status/reasons and **Captured instruments and channels**. Only
   the owning session can stop it. Disconnect/session closure also finalizes;
   explicitly stopping and inspecting first is clearer.
   Final verification can outlast the 30-second response deadline. Do not press
   Stop again blindly: listing refresh reconciles that same recording's released
   final state and clears a resolved timeout. Incomplete/error reasons remain
   visible; a missing row alone is not proof of success.
3. **Load recording** requires a completed usable capture and ready replay
   source. Incomplete/error is not complete history, even after a successful stop.
4. Use the shared **Play / Pause / Step / Speed / Reset / Delivery → Seek**.
   It appears in **Delivery transport** on Capture & Replay and in the session band
   on the other tasks. The timeline previews; **Seek** commits an exact delivery.
   Paused source time stops fills/funding; freezing a chart
   does not. Failed replay reconstruction requires explicit seek/reset, not
   continuing a partially applied observer state.
5. Open **Event docket**, set the inclusive delivery window and **Read event window**.
   Inspect exact envelopes or open the related analytical lens without moving replay.
   To reconstruct a selected event's complete native delivery, explicitly stage it
   and submit **Seek**. See [historical investigation](TERMINAL.md#investigate-admitted-events).

Managed limits: one active capture/session, two/server, 64 retained entries,
128 MiB/capture. Capacity rejects rather than silently deleting old captures;
there is no browser deletion API. Preserve the state directory. See
[RECORDING](RECORDING.md) for durable completeness/recovery and [REPLAY](REPLAY.md).

## 7. Run paper safely, then journal/research

1. Select an exact supported native instrument with **verified pinned metadata**.
   Open **Simulation** (initially **Paper**), then **Explicit new run / fork — starting funds, sourced fees and latency**.
2. Enter venue/asset balances with provenance, dated instrument fees and fee asset,
   and explicit feed/decision/order latency (including deliberate zero). Spot needs
   prefunded cash/inventory; perpetuals need native settlement collateral.
3. Perpetuals also require explicit leverage, maintenance/liquidation assumptions
   and funding model (none, periodic or dated events). Rates are fractions;
   provenance/as-of times are required. These are user assumptions, not exchange
   tiers or automatically adopted Context funding. Respect native quantity/lot,
   tick, minimum and supported settlement constraints.
4. Confirm **Create new paper run** or **Create explicit fork**. A fork starts from
   entered funds, not copied balances. Submit **Market IOC** or **Marketable limit
   IOC**; unfilled remainders cancel. **Reduce only** forbids increasing/flipping
   exposure; **Prepare full reduce-only close** only prepares the form—submission
   remains explicit and depth can leave residual exposure.
5. Inspect pending orders, consumed depth, fees, balances, position/funding,
   liquidation/debt and accounting clock. Advance replay to pending arrival.
   No passive queue fills, borrowing or market impact are modeled.

**If Paper freezes:** inspect its durable reason and last complete accounting
prefix. Global analytical loss, or a relevant book/source gap affecting pending
orders/open perpetuals, can make later accounting unknowable. Fresh books or
market recovery do not repair missed fills, funding or liquidation paths and do
not thaw the run. Funding catch-up/record bounds can also freeze. Keep the old
audit; use an **explicit new run/fork with entered starting funds** to establish a
new accounting boundary. Do not repeatedly submit orders to test recovery.

**Open read-only archived audit** is not resume. **Resume this run at cursor** is
limited to reconstructible matching demo/replay prefixes; a new live session
cannot adopt a previous live account. See [paper controls](TERMINAL.md#paper-workflow-spot-and-isolated-perpetuals).

**Simulation → Journal** records manual rationale/entry/stop/context and eligible
active run/order links; authorship remains later-authored even when viewed after rewind.
The full-page **Research** destination initially shows persisted experiments;
the browser cannot launch/tune them.
For example, deliberately generate a synthetic experiment in the same state dir:

```sh
uv run --locked --offline --no-sync python -m src.workstation.cli research run --demo --duration 900 --state-dir data/workstation-state
uv run --locked --offline --no-sync python -m src.workstation.cli research list --state-dir data/workstation-state
```

Use [DEMO](DEMO.md#offline-causal-research) for capture/configuration commands and
[STRATEGY_RESEARCH](STRATEGY_RESEARCH.md) for limitations. Independent unfunded
markouts and synthetic results are not portfolio returns or evidence of an edge.

## 8. Recover without hiding evidence loss

Open **System** for inline **Diagnostics** (already expanded on entry), or use
the session band's **Diagnostics** action. Inspect the exact incident and native
reasons before using explicit reconnect/recovery controls. Opening System is not
a reconnect, source change or repair.

| Symptom | Safe response |
| --- | --- |
| 403 / 451 or regional/provider denial | Read the exact provider/channel reason. Use a supported reachable venue or explicit demo/replay; do not bypass restrictions or call denied data zero. REST and WebSocket access can differ. |
| `analytical_queue_overflow` | Treat observed analytics as unavailable. Retain diagnostics: queue/highwater, owned streams, service-batch duration, queue wait, source/instrument and time. Inspect paper freeze and recording status separately. Reconnect restores transport, not missing observations. After resolving capacity and inspecting ownership, deliberate reselection/new session establishes a fresh boundary, never recovers the missing accounting/history. Do not inflate queues, drop events or lower depth to conceal loss. |
| `owner_busy; last_completed_presentation` | The native owner is processing a turn and the UI is holding its last complete snapshot. This is not lost history. Current financial eligibility is not inferred from held pixels; sustained high queue waits still require a capacity check. |
| Connected but stale/empty | Check source, exact instrument/cohort, metadata/quality, replay Pause, pane Freeze and retained-history bounds. Socket connection is not book/trade readiness. Demo may need Play; sparse intervals may legitimately be empty. |
| Ticker stale or older page failed | Inspect the reason; use **Retry candles / Retry older history**. Retained bars stay stale, not fresh merely because displayed. Check provider interval/history support; use the explicit reset at the history cap. |
| Replay operation failed | Use explicit **Reset** or **Delivery → Seek** to rebuild a complete prefix; do not assume rollback or press Play through failure. |
| Mutation times out/disconnects | Selection/replay/paper-resume response ownership is bounded to 15 seconds. The server may already have committed. Inspect current/persisted state before a deliberate repeat; mutations never auto-retry. Other workflows also require this ambiguity discipline. |
| Canvas error | Treat that panel as failed, not valid stale evidence. Other panels may remain usable. Retain the visible error and source details; do not infer market failure solely from a paint failure. |

The footer labels timing by source, not by an assumed feed latency. **Coverage**
shows the primary print's exchange and receive timestamps. Without verified clock
synchronization, their difference does not measure transmission time. Use each
lane's same-clock freshness and gap warnings to judge its data. Observer duration measures a
**batch**, not a single event. Busy live turns service up to 128 already-admitted
deliveries; bootstrap uses up to 32. Neither figure is queue capacity.

## 9. Practical use on two cores / 8 GiB

Start with one backend and one browser tab, one useful visible chart/preset, and
closed expensive inspectors/drawers. Avoid concurrent development builds,
research runs and broad capture/profiling jobs while assessing live behavior.
Use replay for repeatable investigation; monitor Activity Monitor, memory
pressure and native diagnostics rather than guessing from chart FPS.

Hiding panels, selecting a simpler preset or a single-venue **display** may reduce
browser work; it **does not certify fewer backend subscriptions**. Inspect actual
owned streams. Stop unneeded owned recordings deliberately before closing tabs;
recorders and other clients can retain shared feeds. Never trade integrity for
smaller queues/history by dropping required events or silently reducing depth.

Observed host: MacBookPro14,1, 2 physical/4 logical cores, 8 GiB, macOS 13.7.8.
A `memory_pressure` snapshot reported 55% free and backend physical footprint was
about 287 MiB. Neither proves absence of pressure under every workload or that
hardware explains the incident. See [measured evidence and operating limits](STABILITY_REVIEW.md).
