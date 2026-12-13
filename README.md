# Crypto Limit Order Book

A local crypto order-flow terminal for public market data, exact analytics,
recording/replay and simulated trading. Each browser document owns an independent
Python-backed session; exchange feeds may be shared. React renders the charts and
controls, while the native backend owns financial calculations and evidence.
No exchange order is sent.

**Display-only desk: [safe authored localhost launch and owner guide](docs/live-display/README.md)**.
Exact market selection, independent quote monitoring and native price/book/tape;
the offline preview is **synthetic**, not provider evidence. The UI exposes
read-only analytics and context, with no **Paper** workflow. The API also permits
stateless costs/proposal-risk calculations, not financial execution. Recording,
raw export, paper orders, journal and research execution remain unavailable,
including in demo or registered replay. [Terms/admission](docs/live-display/admission.md)
admit no provider; [research](docs/live-display/research.md) and the
[authored qualification record](docs/live-display/qualification.md) do not grant
permission.

**Ordinary terminal: [Read the auction — owner guide](docs/trader-first-terminal/README.md)** ·
**[Offline interactive step-through](docs/trader-first-terminal/walkthrough.html)**.
Four questions connect exact market selection, price/studies, native book/tape and
explicit comparison. The guide includes controlled PR10 and generated PR9.1 replay
launches; every authored scene remains plainly synthetic.
The [PR10 offline operator entry](docs/live-market-reliability-pr10/README.md)
retains the reliability procedure and limits. Neither guide includes PR10.1 or
claims live-market qualification. The [full operating manual](docs/QUICKSTART.md)
covers recording/replay and paper safety.
The [stabilization review](docs/STABILITY_REVIEW.md) records measured problems,
repairs, local verification and operating limits; it is not live-execution certification.

[![Latest features: OI/funding charts and perpetual paper workflows](docs/media/orderbook-demo.gif)](docs/media/orderbook-demo.mp4)

[Watch the 2-minute 15-second walkthrough (MP4)](docs/media/orderbook-demo.mp4).
Six captioned chapters show recorded public **Hyperliquid BTC perpetual** data
with synchronized price/OI/funding, shared intervals, footprint modes, liquidity
and linked native book inspection. A clearly labeled **synthetic sandbox** then
demonstrates spot/perpetual scope, indicative aggregates, explicit paper models,
funding payments, reduce-only closing, archived audits and exact replay.

The 23-second animated preview links to the full video. Paper collateral, fees,
risk and the accelerated **60-second funding schedule** are explicit simulation
assumptions—not account funds or observed exchange funding. This bounded replay
walkthrough is not a guarantee of provider availability, sustained capacity,
latency or trading readiness.

## Terminal features

The following describes the ordinary terminal; the separate
[display-only profile](docs/live-display/README.md) keeps Market, Microstructure,
Replay and System with analytics/context, without recording, Paper or financial
execution. Its API permits stateless costs/proposal-risk calculations.

Use the **Task navigation** rail for **Market**, **Microstructure**,
**Capture & Replay**, **Simulation**, **Research** and **System**. The visible
**Function directory** finds destinations, chart views and existing controls;
it does not execute recording, replay, paper or recovery actions. Source,
Watchlist, transport and explicit replay controls remain in the shared session
band above the status footer.

Market keeps your chart grid; **Workflow inspector** opens its chart-adjacent
workflow tabs. Microstructure uses that same grid with **Core analytics** initially
open in the inspector gutter. Simulation opens full-page **Paper**, with costs/risk
and Journal tabs; Research opens full-page read-only reports, with analytics,
Alerts and Context tabs. Navigation does not create a session or apply a layout.
See the [B.2 navigation and control migration packet](docs/terminal-b2-pr2/README.md).

The auction desk gives price and compatible studies the main field, with native
book/tape beside it. **Browse markets** opens discovery on demand;
**Compare markets** opens the read-only Context inspector without changing primary
or subscribing. **Add comparison / Add context** remain separate explicit actions.
All six themes, five presets and existing saved layouts keep their ownership
boundaries. The [design decision and source credits](docs/trader-first-terminal/README.md#why-this-composition)
explain why an always-open scanner or pair ledger is not the home screen.

**Research → Market intelligence** adds bounded, read-only dataset/coverage,
cross-market CVD, cohort positioning, reported liquidation and conditional-zone
inspection. **Cross-market CVD** and **Liquidation zones** also open directly in
Microstructure. These views require an explicitly configured local catalog;
they do not download data, alter native feeds/replay or operate Paper. An unset
`LOB_INTELLIGENCE_ROOT` returns unavailable, not sample market evidence.
See the [market-intelligence operator guide](docs/market-intelligence-pr8/README.md)
for setup, evidence distinctions and limits.

Use the [chart desk guide](docs/analytical-workstation-pr91/README.md) for
positioning terrain, price-aligned risk, sampled depth and interval-matched flow.
The [PR9 operator packet](docs/analytical-workstation-pr9/README.md) retains the
original projection and rollback procedures.

- **Footprint, Price action, Liquidity & flow, Native book & tape** workspaces,
  six themes, five presets, named editable grids and keyboard-accessible inspection.
- Bid × Ask / Delta / Volume footprints, VWAP, POC/value area, volume profiles,
  CVD, volume z-score, depth/imbalance and realized-volatility studies.
- Spot/perpetual selection, grouped native-instrument search, exact price pins
  and explicitly indicative cross-venue displays.
- Lightweight Charts **5.3.0** price/volume, one global timeframe selector,
  paginated ticker history and optional clock-compatible observed **OI & funding**.
- Optional historical resting-liquidity footprint layer and individual
  large-print venue badges, distinct from executed-volume heatmaps.
- Native costs/proposed risk, alerts, reference context, **spot IOC and isolated
  perpetual paper accounting**, a manual journal and read-only research reports.
- Managed recording, causal replay, durable paper archives and browser-local
  workspace preferences.

### Public crypto coverage

| Provider | Native markets |
| --- | --- |
| Binance | Spot and USDT USDⓈ-M perpetuals |
| Bybit | Spot and USDT linear crypto perpetuals |
| OKX | Spot and linear perpetual swaps |
| Bitget | Spot and USDT perpetuals |
| Coinbase | Spot |
| Hyperliquid | Spot and perpetuals |
| Deribit | BTC/ETH inverse perpetuals |
| Binance.US, Kraken, KuCoin | Spot |

Adapter support is not a guarantee of symbol, channel or regional availability.
Discovery, observed books/trades and verified financial metadata are separate
readiness signals. Binance and Bybit can start public subscriptions from
**streaming-only candidates** while official metadata is unavailable; this does
not invent tick/lot rules or enable financial operations. Costs and paper require
verified session-pinned metadata and their own quality/economic checks.

A fresh live selection prefers only verified, eligible Kraken BTC/USD spot,
`kraken:spot-v2:spot:BTC/USD`, when present. Its default scope is exactly two
canonical keys: book and trades, not an automatic cross-venue cohort. A saved
unavailable exact identity is refused, never replaced. **Watchlist → Pinned
markets / Discover all** separates browser-local pins from primary selection,
explicit comparisons and capable native context. Browsing, pinning and chart
presentation do not subscribe. Other venue metadata is an explicit named lookup,
not automatic discovery fanout. Channel readiness is independent of metadata.

USD, USDT and USDC remain distinct. Dollar-family display aggregates may combine
quotes **without conversion**, but are indicative—not executable spreads or
paper-order prices. Wrapped assets are not automatically equivalent to their
underlyings. See [provider coverage](docs/FEED_VALIDATION.md),
[metadata/access rules](docs/ADAPTERS_ASIAN.md#metadata-and-identity) and
[native quote/FX costs](docs/COSTS.md).

## Run the terminal

For the bounded, volatile display desk, follow the
[exact provisioned-tooling launch](docs/live-display/README.md#exact-offline-launch).
It uses this checkout's `.venv` and existing `frontend/node_modules`; `NODE_BIN`
defaults to `"$ROOT/../limit-orderbook-b2-pr1/.tools/node/bin"` and can be overridden
with an absolute provisioned path. No local `.tools` is assumed. The offline build
requires no dependency fetch/install and disables npm update/audit/funding notices.
If `frontend/dist` is already built for this checkout, run from the repository root:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display --authored --port 8026
```

Open **http://127.0.0.1:8026/**. The display's **Data source** disclosure switches
sources explicitly. It starts on authored Kraken BTC/USD with 12 independent starter quote watches;
catalog labels do not establish real listing availability. The guide covers exact
search/selection, monitor versus analytical ownership, decimal precision, keyboard
controls, clocks, caps/expiry, demo and read-only `--replay` registration.
Public mode requires human-supplied `--authorized-venue`, exact `--primary` and
`--confirm-personal-display` **only if independently permitted**; those flags grant
no provider approval. Do not use an ordinary network launch as a substitute.

Use the [ordinary offline demo launch](docs/live-market-reliability-pr10/README.md#ordinary-offline-demo)
with existing locked Python 3.13.5, uv 0.8.4 and Node 22.22.0/npm 10.9.4 tools,
a cleared environment and fresh private local state. Python serves the built
frontend at `http://127.0.0.1:8000/`; no production Node server is needed.

**Live qualification is blocked.** Ordinary `serve --network` does not enforce
the bounded grant and is not an authorized next step. See
[live admission](docs/live-market-reliability-pr10/live-admission.md).
Offline demo is initially paused and explicitly synthetic; **Play** advances
fixtures. Existing verified captures can be registered with `serve --capture`
and selected by their catalog ID. Unavailable requested sources never become demo.
In demo and replay, venue OHLCV is refused before provider I/O. Use **Session
trades** for observed-flow price candles built from the admitted session prefix.

For development, keep the Python server running and start
`npm --prefix frontend run dev`; open `http://127.0.0.1:5173/`. Vite proxies the
native API and WebSocket to port 8000. It is not a standalone exchange client.
Each browser document owns an independent session; feed subscriptions may be
shared by the backend, but selections and replay cursors are not shared.

See [terminal controls](docs/TERMINAL.md), [development](docs/DEVELOPMENT.md),
[API](docs/API.md), [analytics](docs/ANALYTICS.md) and [costs](docs/COSTS.md).

## Charts, recording and replay

Price action uses a hybrid renderer: Lightweight Charts **5.3.0** for candles,
volume and compatible optional panes; specialized footprint/liquidity charts
retain their native rendering and exact inspectors. **Auto source** selects
venue history for live sessions and session trades for demo/replay.
Ticker history is one exact primary instrument on exchange time; observed flow
uses the selected native cohort on projected receive time. They are never
stitched together or silently substituted.
Ticker requests are independent of observed-cohort/collector readiness, while
session/source/generation fences remain enforced. A current ticker chart is not
proof that observed books/trades or financial workflows are healthy.

One persisted global interval runs from **1m through calendar-month 1M**, subject
to each provider's supported intervals. Scroll left for older ticker pages;
updates use labeled **5-second polling**, not candle streaming. Auto/Log scale,
Fit loaded history, Latest/follow and a right margin control navigation.
Mounted history is capped at **10,000 bars**; reaching the cap preserves loaded
history and requires an explicit reset to resume growth, not invisible eviction.
Replay cannot fetch today's ticker to fill a historical gap.
Observed OI/funding remains opt-in and receive-clock compatible,
with its actual supplying instrument and units; absent data does
not reserve blank panes.

Optional **Trade delta** uses attributed base volume from session-trade bars only,
never venue OHLCV or candle direction. Buy/sell/unknown remain distinct; unknown
mass withholds delta, and absent attribution is not zero. Compatible studies share
the price time axis, not an invented time join to independent evidence. Partial
retention and gaps remain explicit, including in controlled synthetic replay.

Exact original decimal strings drive inspection. The renderer receives an
explicit decimal-power `base` and `minMove`; bounded plotting conversions reject
colliding/unrepresentable values rather than rounding financial evidence.

The responsive desktop grid fits **12 logical rows** to remaining height with a
**24px minimum row height**; custom extents/short windows can scroll and narrow
screens stack panels. Compact one-line desktop KPIs and visible provenance keep
space for the chart. In Market/Microstructure, the command header exposes
**Layout preset**, **Saved layouts** and **Edit layout**; edit tools move into the
workspace while editing. Presets are **Order flow, Price focus, Liquidity,
Volatility and Execution**. Where available, drag the **Chart and side panels**
seam or focus it and use Left/Right to resize the shared grid.
Saved layouts dismiss on outside interaction/focus or Escape
without clearing drafts; layouts store display geometry/preferences, not active
source, instrument, cohort or session. Hidden native panes preserve frozen
evidence while query/paint work is suspended.

Optional resting overlays use retained native historical depth, never today's
book stretched backward; large-print badges inspect individual retained trades.
The [implementation and verification record](docs/CHART_REDESIGN_PLAN.md)
tracks the final gates, actual browser observations and known limits.

Finite Binance spot observations include **300→600→900** backfill with the same
normal-precision inspected bar, forming updates and actual hour rollover to
**901** bars, all **18** six-theme/three-width states, continuous touch pan/pinch
interaction and a bounded resource sample.
[Measurements and caveats](docs/CHART_REDESIGN_PLAN.md#recorded-implementation-observations)
do not establish all-provider availability, sustained performance or leak freedom.

Actual implementation screenshots:
[1440 dark](docs/evidence/chart-redesign/live-price-1440-dark.png),
[1440 light](docs/evidence/chart-redesign/live-price-1440-light.png),
[1280 dark](docs/evidence/chart-redesign/live-price-1280-dark.png),
[390 dark](docs/evidence/chart-redesign/live-price-390-dark.png).
**Caption:** live ticker history can remain current while the visible collector
`analytical_queue_overflow` incident leaves observed flow unavailable.
The [synthetic design mockup](docs/media/chart-redesign-mockup.html) is a separate
illustrative layout study, not an implementation screenshot or measured result.

**Capture & Replay** exposes recording scope and controls inline; entering it
does not start recording. Capture either the selected instrument's owned channels
or the session cohort. Scope stays fixed when the display selection changes. Finalized,
verified captures can replay without restarting the server; incomplete captures
remain explicit. Play, pause, step, speed, seek and reset control the native
replay prefix. Freezing a chart does not stop collection or recording.
Open **System** for inline **Diagnostics**; reconnect and recovery remain explicit
actions, not effects of opening the destination.

See [chart contracts and coverage](docs/VISUALIZATION.md),
[operator controls](docs/TERMINAL.md), [capture/recovery](docs/RECORDING.md),
[replay](docs/REPLAY.md) and [headless CLI examples](docs/DEMO.md).

## Exact local workflows and limits

The CLI's default `--state-dir data/workstation-state` retains paper, journal,
research and managed captures. Reuse it for the server and research CLI.

| Capability | Implemented scope and limits |
| --- | --- |
| Spot paper | Explicit prefunded inventory/cash, dated fee assumptions, modeled latency, market/marketable-limit IOC and native cost-basis/P&L accounting |
| Perpetual paper | Supported pinned native contracts; one-way isolated positions, long/short and reduce-only orders, modeled leverage/margin/funding, protective liquidation, residual debt and exact settlement accounting |
| Archives and resume | Durable read-only audits; explicit reconstruction of matching demo/replay prefixes, not automatic adoption of old live accounts |
| Research | Offline chronological, purged/embargoed experiments with retained outcomes and cost/latency stress; independent unfunded observations, not a portfolio backtest or trading strategy runner |

Paper risk/funding models are user assumptions, not exchange risk tiers or
automatically charged observed funding. Marks are conservative book-side proxies.
No passive queue-position fills, borrowing or market impact is inferred.
Analytical continuity loss freezes affected paper accounting at its last complete
prefix with durable gap evidence. Fresh books or reconnecting cannot repair the
missing path or thaw that run; an explicit new run establishes a new boundary.
Unknown fees, conversion evidence and missing depth stay unavailable, not zero.
See [paper controls and boundaries](docs/TERMINAL.md#paper-workflow-spot-and-isolated-perpetuals),
[accounting contracts](docs/CONTRACTS.md) and
[strategy research status](docs/STRATEGY_RESEARCH.md).

**Not implemented:** private exchange execution, wallets/signing/withdrawals,
automated market making, a funding-arbitrage strategy or a Rust HFT engine.
Alerts are evidence-backed conditions, not validated forecasts. Research ideas
and simulated accounting do not establish a profitable or executable strategy.

## Repository and evidence

- `frontend/`: unified React/TypeScript terminal, display studies and native chart/workflow integration.
- `src/workstation/`: exact core, public adapters, shared feed registry,
  recording/replay, analytics, visualization, alerts/context, paper/journal,
  research and versioned terminal API.
- `src/market_intelligence/`: independent local publication catalog and bounded
  research projections; no default acquisition or native session ownership.
- `crypto_lob.py`, `src/ui/`: supported thin Streamlit observation client of the
  same API; see [legacy client operation](docs/LEGACY.md).
- `tests/`: offline contracts/regressions and separately opted-in live checks.
- `docs/`: development instructions, contracts, acceptance and historical evidence.

After synchronizing dependencies, use `./tools/check.sh --fast` for the local
pre-push smoke or `./tools/check.sh` for the full offline gate. GitHub requires
the full gate and browser checks before merge; see [development](docs/DEVELOPMENT.md#offline-checks-and-quality-scope).
Any new provider observation requires separate admission; start with
the [PR10 qualification plan](docs/live-market-reliability-pr10/qualification.md),
not a broad live probe.

Executed checks and known limits belong in the
[stabilization review](docs/STABILITY_REVIEW.md),
[delivery/evidence handoff](docs/OMP_UPGRADE_HANDOFF.md),
[operational readiness](docs/READINESS.md), [acceptance backlog](docs/UPGRADE_BACKLOG.md)
and [exact contracts](docs/CONTRACTS.md). Historical results are not certification
of current changes. Fixture success and finite live probes do not establish
all-symbol correctness, a long-running soak, sustainable capacity or trading
readiness. This is an educational/research project, not trading advice.
