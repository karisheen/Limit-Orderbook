# Workstation architecture and decisions

Status: **living architecture with finite local stabilization acceptance, not execution certification or an unconditional performance guarantee.** See [STABILITY_REVIEW](STABILITY_REVIEW.md) for measured defects, fixes, gates and remaining limits, and [QUICKSTART](QUICKSTART.md) for operation. The baseline audit and milestone-era ADR rationale below remain historical. The M4 cutover replaced the duplicate legacy engine with a thin native-API client. Implemented interfaces are in [CONTRACTS](CONTRACTS.md) and [API](API.md); historical receipts are not implied fresh passes.

See the [prioritized architecture roadmap](ARCHITECTURE_ROADMAP.md) for CI, exactness and performance decisions.

## Current runtime ownership and transport

- `cli serve` runs FastAPI/Uvicorn on loopback, port **8000**, with exactly one
  backend worker. `TerminalRuntime` owns one shared public-feed registry;
  browsers and managed recorders lease its subscriptions rather than opening
  competing collectors. Each `ClientSession` has a dedicated executor for
  replay readers and mutable analytics/context/alerts/paper observers.
  `join_owned` joins work under AnyIO cancel-scope and asyncio shielding before
  resources/in-flight evidence release, including repeated cancellation. The
  waiter still receives cancellation and worker errors remain observable.
  One persistent analytical drain dispatches up to 128 already-admitted deliveries
  per busy turn in order, without waiting to fill a batch. Bootstrap remains
  limited to 32 per turn. Queue capacity is unchanged; larger busy turns amortize
  dispatch overhead while preserving individual transactions.
  Stop requests join the detached batch, including lock waits and failure
  freezing; only an idle queue wait is directly cancelled.
- Native ingress runs small trade transactions and strictly bounded small book
  transactions inline, with per-frame fairness. Small books require ≤4096 raw
  bytes, an exact truncating base reducer with effective depth ≤50, no buffered
  protocol work, and current sides ≤50. Deep, unbounded, subclassed or larger
  inputs retain worker isolation. These select execution placement, not accepted
  input size, subscribed depth or analytical completeness.
- WebSocket default TLS contexts initialize off-loop with coalesced, bounded,
  environment-sensitive reuse, including secure proxies. System/environment
  trust, certificate/hostname checks and routing remain intact. HTTP retains its
  separate verified `trust_env=False` policy. Trust loading must not stall
  already-running feeds when a connection starts or reconnects.
- Metadata discovery keeps transport awaits on the owning loop, while exact
  decoding, instrument construction and aggregate snapshot assembly run off-loop.
  Cancellation joins parser ownership; discarded late family results do not
  become published metadata.
- The required analytical queue admits at most **256 deliveries / 128 MiB**,
  including detached in-flight work. `_LiveBookBudget` counts shared immutable
  books, side tuples and levels once across their retained references, including
  tracker allocation. Failed admission rolls back its reservation; true overflow
  makes the session unavailable rather than silently clipping native depth or
  dropping/coalescing required events. The recorder's separate queue is
  **4096 items / 128 MiB**; neither byte budget is a whole-process RSS cap.
- The runtime's single-thread catalog/read worker encodes scoped catalogs,
  reads historical paper summaries and projects frozen live market queries.
  A separate visual worker supports presentation work; these workers are not
  additional feed or financial-state owners. The catalog encoded-response LRU
  is bounded to **8 scopes / 64 MiB**. `GET /api/v1/sources` returns the Catalog-shaped
  source directory with no instruments. Selected metadata uses
  `/api/v1/instruments?source_id=...&include_sources=false`; its ETag excludes
  unrelated source status. Default `include_sources=true` remains the full API
  representation. Cache identity includes scope/projection; URL-local browser
  validators never cross representations. Directory and metadata freshness/errors
  remain independent, while unchanged metadata objects retain their identities.
- `market_presentation.live_market_snapshot` captures a `LiveMarketView` of
  the completed prefix on the analytical owner. It shares immutable books and
  events, but copies admission, clock-origin and retention maps read-only.
  Paging, valuation and DTO construction then run on the read worker outside
  the analytical lock. Session actions bound retained query input and final
  generation checks fence results. **Replay readers remain thread-affine** on
  their session owner; they are not passed to this live-only projection path.
- `GET /api/v1/sessions/{session_id}` and `POST /api/v1/market-data` encode
  completed JSON-safe DTOs into `JSONResponse` on that worker, avoiding a second
  framework traversal on the event loop. This is hot-route isolation, not a
  claim that every endpoint or all Python CPU work is off-loop.
- React has one native session per document, coalesced WebSocket frames and
  bounded HTTP queries. Native `/candles` and `/positioning` supply the Price
  chart; the separate `/market-data` cursor bridge supports display-only trade
  studies. Floating-point plotting coordinates never become financial inputs.
  Funding/OI history uses admitted Hyperliquid context, not venue-history
  backfill, and related-underlying context keeps its own identity. Streamlit
  exposes a narrower HTTP observation subset, not a second engine.
- The browser resolves a source from the directory before loading selected
  metadata, avoiding an all-source metadata bootstrap transfer. Native cursor
  drains depend on semantic evidence identity, not equivalent catalog objects;
  genuine metadata/source/session/generation changes still fence them. Telemetry
  updates do not require rebuilding metadata/cohort indexes.
- Selection/replay/paper-resume response waits have a **15-second browser
  deadline**. Settlement releases busy/deferred presentation and reports ambiguity;
  server execution may already have committed. No automatic mutation retry or
  session replacement follows that deadline.

### Continuity and failure ownership

Analytical overflow remains terminal for market analytics. Before discarding an
admitted backlog or replacing a lost baseline, the runtime signals paper loss on
its owner; the last complete accounting prefix and durable gap provenance remain.
Quiet reselection without lost required evidence is not automatically a gap.
Paper's owner-only `observation_gap(reason, affected_keys=None, at=None)` treats
global loss separately from affected native book dependencies of pending orders
and open perpetual positions. Scoped unrelated trade-only gaps do not freeze all
accounts. Current recovered depth cannot establish missing liquidation/fill paths.
Only explicit new configuration starts new accounting; market recovery never
silently thaws the old run.

Terminal frame eligibility is checked after worker completion as well as before
dispatch, preventing an in-flight view from reviving actionable terminal evidence.
Replay records failed observer operations and prevents publication/continuation
from a partial prefix until explicit seek/reset reconstructs all consumers. This
is failure fencing, not rollback. Capture stop/finalization retains service
ownership until work joins; capture scopes and registry leases remain independent
of one analytical client's failure.

Native Python remains authoritative for exact Decimal economics, quality,
replay, analytics and the simulated ledger. Verified pinned metadata and native
units gate financial support; missing fees, precision, coverage or valuation
remain unknown rather than zero. Source capability is separate from access on
this environment's last observed network; provider denial is not bypassed.
There is no Rust HFT engine, funding-arbitrage strategy, automated market making
or exchange order execution. The [performance record](CORE_PERFORMANCE.md#current-workload-isolation-and-retained-measurements)
scopes the measured isolation changes to their finite workloads.

### Hybrid chart ownership

TradingView Lightweight Charts **5.3.0**, pinned in the frontend manifest and
lockfile, renders standard price candles, volume and compatible optional
positioning panes. React owns lifecycle, controls, provenance and exact accessible
inspection; a typed series adapter converts bounded plotting coordinates only.
The library supplies rendering, not market data or the full TradingView indicator
product. Apache-2.0 license/NOTICE and TradingView attribution are retained with
the distributed frontend. Specialized liquidity, footprint and flow rendering
remain native and share the terminal's six-theme tokens.

The default source preference is `auto`: live resolves to exact-primary
`venue_ohlcv`, demo/replay to selected-cohort `session_trades`. Explicit choices
persist. Ticker requests normalize to the primary before gating/identity; cohort
changes never relabel single-venue history as aggregate. Exchange-time ticker
buckets and projected receive-time observed flow are different products.
Explicit external ticker queries in replay are current public history, not
causal replay evidence; automatic replay never fetches it.

Venue history carries a stable `series_key` covering instrument metadata, family,
interval, native alignment and clock basis, independent of session identity.
Session/generation fences still govern publication. Exclusive `before_ns` candle
start boundaries support older pages; capability/status metadata distinguishes
`more`, `exhausted`, `limited`, `unavailable` and `unsupported`, including
`time` versus `recent_only` pagination. Short/empty pages alone do not prove
exhaustion. Updates are deliberate **5-second polling**, not streaming.
The frontend merges sorted exact buckets and overlapping corrections, coalesces
older-page requests and fences selection changes and reconnect recovery.
Its **10,000-bar mounted-query cap** pauses growth without evicting visible
history; resumption is an explicit history reset, not an automatic rolling loss.

One global interval controls price and interval-based observed studies; native
provider alignment and supported intervals remain explicit. Price preferences
persist source, linear/log scale, autoscale, right offset and optional positioning.
Observed Hyperliquid OI/funding is opt-in, keeps declared units and selected or
explicitly related-instrument identity, and is not plotted on exchange time.
Missing/incompatible positioning does not allocate empty panes. Price inspection
does not forge a clock mapping to liquidity/book cursors.

Named editable grid layouts extend versioned workspace preferences rather than
introducing another market-state store. Layouts contain geometry and display
settings, never source/instrument/cohort/session ownership. Migration preserves
existing source/timeframe choices and workspace slots; applying a layout retains
the current source choice and temporal/freeze state without selecting another market. Edit mode
provides bounded drag/resize and keyboard geometry controls with collision rejection;
narrow screens stack panels and hidden charts suspend work. The normal native
book/tape surface is not duplicated.

Optional footprint resting liquidity reads eligible retained native visual-grid
evidence for the exact selected primary, projects only a proven source clock
and leaves unknown spans blank. Its user-selected quantity ceiling is stable;
it never reconstructs history from the current book. Individual large-print
venue badges retain exact native trade references, separate from aggregate
footprint volume. Scope/clock mismatches clear overlays, and bounded rendering
and hidden-pane query gating constrain presentation work.

Successfully painted native view/mode/crop owns cursor pixels and pixel-linked
readouts; incoming unpainted data cannot replace that evidence. Inspector bodies
mount lazily with disclosure settings retained separately. Shared canvas callbacks
isolate failures and expose the failed panel instead of blocking siblings or
silently displaying valid-looking stale pixels. Theme, DPR and visibility changes
invalidate presentation event-by-event; backing size and transform update together.
Offscreen/hidden presentation suspends without dropping analytical events, and
re-entry paints current retained evidence. Exact Price readouts use stable
scrollable geometry rather than resizing the plot as cursor values change.

The display bridge retains unchanged derived identities and batches necessary
study reconstruction/publication. Cached baseline statistics invalidate on real
history changes. Retention-floor/stream-gap pruning, late trades, quality changes
and source-frontier candle closure remain evidence changes, even on empty pages.
These reduce redundant browser work, not native financial computation or collection.

See [operator controls](TERMINAL.md#integrated-native-charts) and the
[implementation/verification record](CHART_REDESIGN_PLAN.md). Browser navigation,
provider behavior and performance remain verification gates, not claims supplied
by the renderer dependency.


## Actual baseline audit

The audited starting point is `e7dceaf9492e4b5413ea3a972b66db7474b0232f`. The integration owner reports 35 baseline offline tests passing in Python 3.9 with a LibreSSL warning. That is baseline evidence, not a feed-integrity or trading-readiness certification. M0 provisioning and access/spike results are recorded separately by the integration owner; no timing result below is asserted without evidence.

Audited baseline data flow (retired by the M4 cutover):

```text
crypto_lob.py (cached Streamlit service)
  -> OrderBookService (one mutable asset/venue subscription)
  -> daemon FeedWorker per venue -> requests / websocket-client
  -> direct adapter -> float LiveBook / make_snapshot
  -> lock-protected snapshots, status and bounded memory history
  -> Streamlit HTML ladder + Plotly charts/comparison
```

| Existing source | Observation and consequence |
| --- | --- |
| `crypto_lob.py` | Argumentless `st.cache_resource` service and global mutable subscription let independent browsers replace one another's requested asset/venues. Rendering is already separated from worker polling, a useful concept to retain. |
| `src/domain/models.py` | Float price/size, one ambiguous timestamp, partial identity; permissive row filtering. Duplicate prices, nonfinite values and crossed books lack validation. Current tests endorse some permissive behavior that must change deliberately. |
| `src/domain/symbols.py` | Static BTC/ETH/SOL/XRP/DOGE/ADA/LTC/LINK/AVAX/DOT mappings, including an unknown-venue USD fallback; no metadata/product status. |
| `src/domain/orderbook_service.py` | Daemon threads, generation guards, bounded history and stale status; stop signals without joins. Fallback becomes permanent polling; valid synchronized data is not the recovery criterion. Race-proof shutdown/ownership is absent. |
| `src/data/clients.py` | HTTP retry/jitter exists, but no Retry-After budget. Any WS frame counts as success before parsing; ack/heartbeat-only sessions can reset failure counters. |
| `src/data/adapters/base.py` | Generic absolute-size float-map reducer, default 200 levels, silent malformed-row skips and no initialization/sequence/checksum contract. Display-depth slider itself only slices presentation and does not currently redefine reconstruction. |
| `src/data/adapters/kraken.py` | WS v2 subscribes depth 25 but uses default 200-level reducer; checksum and exact payload symbol ignored. Scope-exiting levels can persist; update-before-snapshot is not explicitly prevented. |
| `src/data/adapters/bybit.py` | v5 spot snapshot/delta, `u` copied but not validated; no explicit service-reset or exact-topic validation. Do not fix by inventing contiguous IDs. |
| `src/data/adapters/binance.py` | Binance.US REST and partial depth20@1000ms snapshots only. No global Binance adapter. |
| `src/data/adapters/coinbase.py` | Coinbase Exchange REST level 2 only; inaccurate blanket auth assumption disables WS. It is not an Advanced Trade parser. |
| `src/data/adapters/kucoin.py` | Public REST level2_100 only, 2s polling, no WS bootstrap; preserve honestly labeled capability rather than pretend event continuity. |
| `src/ui/components.py` | Comparison includes all stored books regardless of quality and mixes USD/USDT into synthetic NBBO. Heatmap recomputes percentile bins across visible history, merges side quantities and lacks gaps/trades/stable color bounds. |
| Tests/dependencies | Three offline test modules cover basic normalization, fixtures and retry/status behavior, not the missing integrity contracts. Optional smoke script probes BTC REST only. Requirements were lower bounds, not a reproducible lock. |

No executed-trade pipeline, durable recording, replay, cost engine, paper ledger, journal, API/React frontend or signal-evaluation harness exists in the audited baseline. Baseline README's “No-crash guarantee” is not evidence and must be replaced with specific tested behavior.

## ADR-001 — One asyncio ingestion owner, exact shared core

**Decision:** modular Python backend, FastAPI, one asyncio process/worker initially; React/TypeScript/Vite presentation. Use frozen dataclasses, exact Decimal values and explicit wire helpers, not an event framework or distributed message bus. M1 implements only instruments/events/quality/book plus adapters and supervision/registry; recording, analytics and product consumers arrive with their milestones. Modules in CONTRACTS are ownership boundaries, not a requirement for empty packages or speculative abstractions.

```text
metadata catalog -> public transport -> raw envelope / ordinal
                                  -> pure venue decode
                                  -> venue book reducer / trade normalization
                                  -> quality + eligibility
                 bounded recorder <- events -> shared analytics / cost engine
                                             -> alerts / simulated ledger
                                             -> coalesced API presentation -> React / legacy view
raw or normalized capture -> replay clock ----^ same reducers and analytics
```

Physical subscriptions are keyed by venue, API family, instrument, channel, reconstruction depth and source aggregation/cadence. Registry leases are per client, reference-counted, fenced by generation/connection epoch and cancelled/awaited at last release. Recorder and research consumers own leases independently of browsers. One transport may multiplex several keys, but there is only one logical reconstruction owner per key. Multiple API workers are prohibited until a separate singleton collector provides explicit IPC ownership.

Bounded required-event queues never silently discard book deltas or analytical trades. Overflow invalidates state, emits a gap and recovers; recording overflow marks incomplete capture. Validated UI snapshots may be coalesced. Disk/query work and slow clients cannot block reconstruction. Readiness reports synchronized capabilities separately from process liveness. No Kafka, Kubernetes or mandatory Redis.

**Alternatives:** keep threaded shared mutable service (rejected: browser ownership/races and weak replay boundary); browser-owned collection (rejected: recording/analytics would depend on rendering); distributed collectors (unnecessary local complexity).

**Migration:** M4 ports Streamlit to the same versioned loopback API, exact core, server analytics, historical grids and cost results used by React. The duplicate legacy collectors/reducers/analytics and their obsolete dependencies are removed; useful corruption/recovery coverage is migrated to native tests. Streamlit remains an explicitly supported observation client with document-local API ownership, not a second ingestion engine. Existing float contracts are not promoted into the domain. No matching engine, credentials, wallet/signing, exchange execution or deployment is introduced. Actual browser verification and milestone status belong in the handoff.

## ADR-002 — Direct adapters selected; library reuse evaluated against exact contracts

**Decision:** retain and correct direct public adapters for the initial integration, rather than install multiple competing ingestion stacks. This is a correctness/contract decision, not a claim direct adapters are faster. The concrete M0 spike methodology is [SPIKE_METHOD.md](SPIKE_METHOD.md); integration-owned evidence distinguishes fixture/static-source checks from actual library execution and live access. A stdlib checksum/precision fixture and static inspection are not an end-to-end Cryptofeed or CCXT runtime evaluation. Reconsider one library only after it satisfies the same raw/precision/validation/replay fixtures at a pinned revision.

Primary sources were consulted during M0. Source pins used by the connector spike are Cryptofeed `61438078e330bc5277f30a4ef241de34b28fab76` and CCXT `a1bd1dd550c67db735107447b698a34a34c2efa6`; neither is adopted as a runtime dependency. The live documentation may evolve; record the exact revision and license again before adoption.

| Requirement | Direct venue adapters | Cryptofeed | CCXT Pro |
| --- | --- | --- | --- |
| Actual initial coverage | Existing US/Kraken/Bybit plus Exchange REST/KuCoin REST; add global Binance, public Advanced Trade and Hyperliquid explicitly. | README lists Coinbase, Kraken, Binance, Binance US, Bybit, KuCoin and Hyperliquid; channel/API-family correctness still requires inspecting each implementation. | Pro exchange inventory includes initial venues; runtime `has` capabilities and selected class/API family must be checked, not inferred from venue branding. |
| Book/trade API | Own exact raw decode, venue reducer and typed Trade envelope. | `FeedHandler.add_feed`, async `L2_BOOK`/`TRADES` callbacks; `OrderBook.book`, `delta`, `sequence_number`, `checksum`; normalized taker side and Decimal fields. | Python `watch_order_book`, `watch_trades`, `load_markets`, `un_watch_*`/close lifecycle; returns unified cached structures, not a guarantee of every original book event. |
| Validation | Every protocol rule and missing guarantee is explicit/testable; maintenance is our responsibility. | Book metadata and venue validation support are useful, but checksum presence alone does not prove enabled/complete validation. Need adapter-specific fixtures and scope checks. The brief's old `docs/book_validation.md` URL returned 404 during review. | Sequence/checksum checks are exchange implementation details; unified watch interface does not expose the complete quality/epoch contract. Must retain validation evidence rather than infer success from a returned book. |
| Precision/time | Capture bytes first; Decimal decoding, lexical checksum precision, nanosecond integer clocks and local ordinals. | README documents Decimal prices/sizes, but exchange/receipt timestamps are float seconds; callback boundary alone cannot recover original nanosecond/lexical/receive-order evidence. | Unified number conversion and raw handler hook require inspection before claiming original numeric precision. Formatting helpers are not proof of lossless JSON input. |
| Raw/record/replay | Capture original inbound bytes and HTTP bootstrap payloads; normalized events and reset boundaries under one schema. | Current README offers compressed pcap recording with metadata and replay. Useful functionality, but our manifest, epoch, gap, deterministic merge and checkpoint contracts still require integration. | Manual supports overriding `handle_message`; the documented hook receives a message object, so do not equate it with original transport bytes. `newUpdates=True` still uses an internal sliding cache; it is not a durable lossless recorder. |
| Burden/maintenance | Small dependency surface, highest venue protocol maintenance cost; retain useful fixtures/retry concepts. | Specialized feed library, Cython types/build considerations; current README requires Python 3.13+. Do not assume compatibility with the baseline Python 3.9 environment or quote upstream benchmarks as local results. | Broad exchange/REST/private-trading surface and transpiled implementations; useful reuse but more surface than a read-only collector needs. Explicitly disable/omit all private/execution APIs. |
| License | Independently implemented adapters do not import third-party connector code; venue data terms still apply to recordings. | **Current pinned-era LICENSE: AGPL-3.0-or-later plus section 7(b) attribution requirement.** Historical assumptions about permissive releases are unsafe. Adoption/distribution/network-use obligations need deliberate compatibility review; no code copied here. | **MIT**; Pro is now a free part of CCXT, not a separately assumed paid license. Retain copyright/license notices if adopted. |

Sources: [Cryptofeed README](https://github.com/bmoscon/cryptofeed/blob/61438078e330bc5277f30a4ef241de34b28fab76/README.md), [Cryptofeed LICENSE](https://github.com/bmoscon/cryptofeed/blob/61438078e330bc5277f30a4ef241de34b28fab76/LICENSE), [CCXT Pro manual](https://github.com/ccxt/ccxt/wiki/ccxt.pro.manual), [CCXT LICENSE](https://github.com/ccxt/ccxt/blob/a1bd1dd550c67db735107447b698a34a34c2efa6/LICENSE.txt). The manual specifically documents sliding caches, `newUpdates`, background subscriptions continuing until unwatch, and `handle_message` overrides. No library broad feature matrix substitutes for the following venue rules.

The connector spike's pinned Kraken source inspection adds concrete reasons not to adopt a unified callback blindly: Cryptofeed parses with `parse_float=Decimal`, passes `raw=msg` (a parsed object, not transport bytes), and has checksum handling plus a separate pcap recorder; CCXT's pinned Kraken `watchOrderBook.checksum` default is `False`, and `custom_handle_deltas` uses `safe_number` before resolving the maintained book. See immutable [Cryptofeed Kraken source](https://github.com/bmoscon/cryptofeed/blob/61438078e330bc5277f30a4ef241de34b28fab76/cryptofeed/exchanges/kraken.py) and [CCXT Kraken source](https://github.com/ccxt/ccxt/blob/a1bd1dd550c67db735107447b698a34a34c2efa6/python/ccxt/pro/kraken.py). These are source observations, not claims that either library was installed, exercised or benchmarked here.

### Initial adapter capability decisions

| Venue/API | Required interpretation and validation | Evidence source |
| --- | --- | --- |
| Coinbase Advanced Trade spot | Public `wss://advanced-trade-ws.coinbase.com`, no JWT required. Subscribe `level2`, receive `l2_data`; absolute `new_quantity`, zero deletes; sequence scope is per connection. Heartbeats keep quiet subscriptions open, not proof of valid book. Add `market_trades` with verified side semantics. Do not combine Exchange and Advanced schemas. Public USD/USDC aliases described by docs require exact identity treatment, not invented independent liquidity. | [Endpoints](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-endpoints), [level2](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/level2) |
| Kraken WS v2 | Whole-message updates, subscribed-depth truncation, top-10 CRC32 every update by default; exact decimal decode; initialization and resync gates. | [Checksum guide](https://docs.kraken.com/exchange/guides/websockets/book-checksum-v2) |
| Binance global spot | Prefer data-only REST `https://data-api.binance.vision` and WS `wss://data-stream.binance.vision:443`. Probe metadata, depth bootstrap, trades and streaming separately. Snapshot+diff bridge, 100ms where supported, deletions/duplicates/gaps, lifetime/rate limits. | [Data-only hosts](https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only), [stream/local-book rules](https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams) |
| Binance.US spot | Separate ID/configuration; existing partial top-N remains snapshot-only unless its diff protocol is independently verified. Visible fallback, new history/analytics segment, original venue preserved in recording. No testnet substitution or restriction bypass. | [US official API docs](https://github.com/binance-us/binance-official-api-docs) |
| Bybit v5 spot | New snapshots reset; service restart `u=1` replaces state. Absolute quantity updates and zero deletion. `seq` indicates generation ordering across book levels, not a promise that every update ID is consecutive. Level-1 repeated snapshots may retain `u`. RPI liquidity is excluded by feed. | [Orderbook docs](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook) |
| Hyperliquid public | `l2Book` bounded snapshot replacement, `trades`, `allMids` reference watchlist and `activeAssetCtx` context. Current docs: default slow depth20, optional fast depth5; actual selected cadence/aggregation must be exposed. Snapshot description is at least 0.5s since last push, not every underlying event. No book checksum/sequence guarantee supplied. Trade key `(time, coin, tid)` plus venue/namespace; verify taker-side semantics independently. | [Subscriptions/types](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions), [Info identity](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint), [health](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/timeouts-and-heartbeats), [limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits) |
| KuCoin existing REST | Retain public snapshot capability and supported asset discovery; label polling/degraded and do not claim exact event flow. Any added WS mode needs separate protocol validation. | Existing adapter is baseline evidence only; verify current KuCoin docs before changing its protocol. |

Global Binance is preferred only when dependencies for the requested mode are usable. Data-readable and user execution-eligible remain separate flags. Hyperliquid perpetuals, spot native token IDs/wrappers and DEX namespaces are distinct instruments; mids/marks/oracles are never executable best quotes. Snapshot-derived flow is explicitly named, never exact event-level OFI.

M0 live-access evidence locations are `docs/evidence/m0-access.json` and `docs/evidence/m0-hyperliquid-access.json` when generated by the integration owner. HTTP 200 or observing WS frames establishes endpoint access only: it does not establish synchronized reconstruction, checksums, complete trades, performance, a 30-minute soak, or future venue access. Pending tests remain pending, even with successful offline fixtures.

## ADR-003 — Exact data, explicit quality and comparable cohorts

**Decision:** immutable Decimal domain records; original bytes captured before parsing; separate exchange/receive wall/receive monotonic/process/publish times; stream identity, connection epoch and deterministic local ingest ordinal. CONTRACTS is the sole schema plan. Reject malformed/nonfinite/crossed inputs and unknown instruments, rather than silently repair them. Whole-message protocol semantics define duplicates and reset behavior.

Eligibility is centralized for ladder state, comparisons, alerts, replay and simulated fills. Transport alive, valid book, last change, healthy observation, coverage and source mode are independent facts. Receive minus exchange time is timestamp age, not verified one-way latency. Replay uses recorded receive order, not exchange-clock sorting.

Use “best observed comparable bid/ask,” not NBBO. Native USD/USDT/USDC and spot/perpetual cohorts remain separate; a converted view requires fresh side-appropriate conversion books and conversion fees. Quantity-aware comparisons walk both legs at a common feasible size and common numeraire, include known fee provenance/date and separate latency/rebalancing risk. Unknown inventory makes a view informational. No post-signal instant transfer or atomic-leg assumption.

## ADR-004 — Native Canvas2D heatmap, measured before expanding dependencies

**Decision:** use an independently implemented native Canvas2D tiled heatmap primitive with React HTML controls/tables, not thousands of SVG nodes or a candlestick chart masquerading as liquidity history. Native browser Canvas has no chart-package dependency/version to pin; record browser build and renderer revision in every benchmark. The concrete Canvas-versus-SVG M0 spike and inputs live with SPIKE_METHOD. This choice is conditional on measured dense-grid behavior; no FPS or latency is asserted here.

At M0, TradingView Lightweight Charts was reviewed but not adopted. The current hybrid design adopts **5.3.0** for standard price/volume and compatible optional positioning panes, retaining its Apache-2.0 license, NOTICE and attribution. It does not replace the native historical liquidity implementation described here. See [the pinned release](https://github.com/tradingview/lightweight-charts/tree/v5.3.0) and [series/pane primitives](https://tradingview.github.io/lightweight-charts/docs/plugins/intro). WebGL remains an alternative only if measured Canvas limits warrant its resource/context-loss complexity; no upstream benchmark establishes this terminal's performance.

Spike/acceptance plan: declare hardware/OS/browser/device pixel ratio, seeded dataset hash, grid shape, depth/venues/assets, burst rate and renderer commit; compare cold draw, incremental column update, pan/zoom/recenter, trade overlays and linked cursor. Record p50/p95/p99 frame/update latency, publish-to-render, long tasks, CPU/memory, cache allocations and input responsiveness at normal and 2x recorded peak. Run real Chromium at 1440x900 and 1280x800; inspect streaming/reconnect/empty/partial/replay screenshots, not a single static happy state. Preserve viewport while data arrives. M0 small draw timings do not certify the full terminal or GPU resource behavior. Keep the <=250ms p95 publish-to-render target explicit until measured.

### Stable grid specification

- Grid identity is `(instrument_id, source_session, clock_id, metadata_version, grid_version, time_bucket_ns, price_origin, price_step, quantity_unit, sampling_policy)` with a separate immutable source/gap segment identity on each column and overlay. Price origin is zero; exact Decimal display quantum is immutable within a grid. Variable/unknown tick rules label display quanta rather than invent a native tick. Never derive historical price bins from current min/max or percentiles.
- Price cell is `floor(price / price_step)`; time cell is `floor(source_receive_monotonic_highwater_ns / time_bucket_ns)`. Preserve recorded delivery/ordinal order for deterministic intra-cell selection. Wall/exchange timestamps remain provenance, not cross-clock chart alignment. A different source clock starts a separate time-axis cache with explicit unavailable prior history; gaps/source transitions split segments. Late cross-stream prints use their admission highwater coordinate and retain original native timestamps.
- Initial sampling policy: last eligible completed observable book at each fixed one-second boundary, closed only when source highwater advances strictly past that boundary. Close prior boundaries before processing the advancing message into analytics; later events cannot enter earlier cells or metrics. Explicit five-/ten-second views select retained exact boundary evidence. Sample-and-hold applies only while continuity and shared freshness eligibility remain proven. Store per-side summed **base quantity** within each price cell at that sample, not a sum of event sizes over time. Optional quote-notional views must be explicit and exact; perpetual quantities require declared conversion rules. Initial/trailing partial history stays explicit. A later time-weighted policy gets a different grid version.
- Missing/unhealthy time intervals have a validity mask and reason, distinct from observed zero size. Coverage outside subscribed depth is unknown, never zero. Gap/source/venue changes segment tiles and overlays; no connection-spanning interpolation.
- Color transfer function/legend and saturation bound are explicit persisted view settings. Streaming history cannot silently change the color of an old cell. User contrast changes are deliberate; user aggregation changes reproject from retained underlying history into a new grid ID. If full-resolution history is unavailable, display that limitation rather than fabricate finer bins.
- Maintain fixed-size time/price tiles, ring-buffer live columns and bounded LRU historical tiles; request only visible ranges plus small margins. Incrementally upload/draw changed regions. Hard cap tile count/bytes, canvas resolution/device ratio and overlay points; release resources when panes close. Coalescing presentation does not drop recorded raw/trade events. Pausing viewport does not pause recording.
- Render best bid/ask paths and executed trade bubbles as distinct layers with units, time/side/size tooltips; resting liquidity is not traded volume. Preserve missing spans and unknown aggressor side. Never overlay demo fixtures into live mode.

## ADR-005 — Files for event history, SQLite for small state

**Decision:** partitioned compressed Parquet normalized events, exact-wire gzip JSON/JSONL checkpoint storage, rotated compressed raw logs, DuckDB local queries and SQLite catalog/settings/journal/ledger metadata. Preserve exact decimal strings or validated fixed decimal scales in Parquet; never silently coerce mixed scales to float. Partition by session/date/venue/instrument/channel without tiny per-message files. Raw log records include exact bytes (lossless encoding), hashes, receive metadata and ordinal; compression choice/version is in manifest. No per-event synchronous SQL insert on the collector loop.

Current writes use storage version 3; intact historical version 2 recordings remain readable, and wire version 1 is unchanged. Compact v3 storage shares unchanged physical checkpoint state within one session, not across sessions; recovery still requires complete logical checkpoint groups at their original delivery boundaries. References cannot cross a same-stream batch or duplicate logical/physical checkpoint identities, and retain the current row's auxiliary state. See [exact reference constraints](RECORDING.md#exact-one-hop-checkpoint-references). This adds no storage dependency and never reorders events.

**Rollback decision:** keep older software on isolated roots. Intact fresh `.active-v3` sessions are protected from normal traversal/retention by qualified v2 revision `c635e64ca0654d689b2f3e10947735610ed7121e`, which looks for `.active`; historical v3 `.active` sessions remain susceptible. This does not police arbitrary older binaries, durable `deleting` intents, shared catalog/budget effects or processes with filesystem access, and is not a downgrade. Stop owners and preserve the whole root including dotfiles; use distinct empty `--root` and `serve --state-dir` destinations, with OS identity/access restrictions when isolation must be enforceable. The [preservation and rollback runbook](RECORDING.md#archive-compatibility-and-operator-rollback) is authoritative.

Fresh capture publication holds one stable `.active-v3` inode exclusively: its preallocated `P` remains pending through data/manifest sealing and root catalog commit. Publication writes `C` through the shared mapping under the same arbitration lock as deadline abandonment. Only exact single-byte `C` admits readers; neither a complete-looking manifest nor catalog status substitutes for it. Timeout/crash before publication leaves an unreadable pending capture for startup quarantine, not salvage; historical `.active` archives remain readable. The status write is not explicitly synced, so power loss can conservatively lose publication. Never edit the marker. See [finalization, verification and recovery](RECORDING.md#finalization-verification-and-recovery) for ownership, corruption handling and retention details.

Manifests carry schema/config/adapter/code revision, metadata versions, initial/recovery snapshots, reset/gap boundaries, merge order, counts/hash/coverage and fixture provenance/license. Queries read finalized ranges off-loop. Retention and low-disk thresholds are configurable; alert before exhaustion and stop/segment capture explicitly on failure. Slow disk cannot indefinitely block ingestion.

Projection-only replay can restore a compatible complete checkpoint group and reconstruct its virtual clock, then execute the same normalization/book rules. Verified warm disk clock summaries reduce clock reconstruction work, not observer recovery: persisted projection checkpoints do not contain analytical/paper/history state, so [seek with observers](REPLAY.md#derived-observers-and-no-future-leakage) resets every observer and rebuilds the full requested prefix from the beginning. Seek clears all future information; speed affects pacing only. Raw replay verifies decoder behavior, normalized replay verifies downstream parity. No current REST request reconstructs missing past depth. Ship small legally redistributable recordings where allowed and explicitly synthetic edge fixtures; offline demo must start without network and remain visibly labeled.

Alternatives rejected: SQLite per-message event store (avoidable ingestion contention/poor analytical layout), in-memory-only history (not research/replay evidence), mandatory server databases/message brokers (unnecessary local operations).

### Current durable consumers and paper simulation

The runtime owns analytics, visualization, context, alerts and paper observers
on each client's dedicated worker. All consume admitted atomic source deliveries
or the same replay projection; the frontend never computes a competing ledger,
signal, reference basis or research report. UI requests are bounded and
session/generation-fenced. Reference context has independent channel eligibility:
Hyperliquid mids/mark/oracle/funding/open interest do not repair an invalid book.
Cross-quote reference basis preserves USD/USDT/USDC and underlying identities,
requires explicit fresh side-aware FX, and is not executable arbitrage.

Alerts retain bounded rule intent and prefix-projected evaluations, latches,
cooldowns and fires, with heavy supporting evidence fetched explicitly. They
are local analytical rules, not external notification delivery or predictions.
Seek/reset clears future observer state; historical archives/manual notes/reports
are labeled separately rather than admitted as earlier causal evidence.

`serve --state-dir` defaults to `data/workstation-state`. `paper.sqlite3` holds
run configuration/metadata, ordered commands and separate accounting archives;
`journal.sqlite3` holds manual notes with immutable source/session/delivery/
instrument and optional run/order provenance. Owner-thread-local connections
keep persistence outside ingestion ownership. Embedded `TerminalRuntime` without
an explicit directory uses temporary state; operator CLI state is durable.

Paper models funded spot and supported **isolated one-way perpetual**
market/marketable-limit IOC against qualified native depth. Perpetual economics
are admitted from pinned verified metadata: ordinary quote-settled linear,
base-settled inverse, and the explicitly proven default-Hyperliquid
`quanto_no_fx` payout. This is not generic quanto or builder-DEX support.
Unsupported settlement/conversion and unknown contract economics fail closed.

Feed delay controls available books; decision plus order delay fixes arrival.
Orders compete at arrival for balances and conservative per-price consumed
liquidity; partial remainder cancels and unchanged snapshots do not replenish
depth. Perpetual runs require explicit dated leverage/maintenance/liquidation-fee
assumptions and a funding model (`none`, periodic or explicit events).
Collateral, funding payments, protective partial liquidation, residual debt and
native-settlement P&L are accounted by Python. Book-side mark proxies are
labeled, not exchange mark/risk-engine replicas; unknown fees/basis/valuation
stay unknown. Chart funding context is not an automatically adopted paper model.
No cross-margin, hedge-mode book, borrowing, cross-venue collateral transfer,
passive queue fills, market impact or live order submission is modeled.

Historical listings use a separate catalog-worker-owned `PaperStore(read_only=True)`
SQLite connection: no creation, migration or pragma writes, and close occurs
on its owner thread. `list_run_summaries` validates the entire durable run,
including configuration and pinned instruments, before caching small immutable
summaries plus payload SHA-256 identity (**1000 entries / 8 MiB**).
Changed bytes revalidate even if the revision is unchanged; current revisions
come from the database. Resume/configuration loads remain uncached and strict.
Historical decoding does not hold the analytical lock; lifecycle and final
generation fences still apply. Cached summaries are not resume authority.

Archives preserve historical accounting without becoming current replay state.
Explicit same-source demo/replay resume stages a separate prefix reconstruction,
publishes durable state before swapping the active paper observer, pauses replay
and increments generation. Failure leaves the old projection untouched. Source
fences bind recordings to session/manifest, demos to descriptor and live histories
to clock/client ownership. A live archive is auditable, not resumable in a new
session. Journal edits preserve authored provenance even when viewed after rewind.

`research.sqlite3` holds begun attempts, source/config evidence, observations,
labels and all candidate trial outcomes, including failures and nonwinning
results. The offline CLI executes verified capture/synthetic-source experiments;
the terminal only reads bounded pages on the catalog worker, without taking the
replay delivery lock. See [DEMO](DEMO.md) for CLI/configuration.

Research uses causal prefix features and exact receive-clock outcome deadlines,
chronological train/validation/test splits, purged overlapping outcome intervals
and embargoed later partitions. Selection uses train/validation, not test labels.
Unknown fees exclude net results. Independent directional markouts are not funded
portfolio returns: turnover/drawdown remain unavailable and synthetic outcomes
cannot establish edge. Persisted hashes/exclusions/limitations are provenance,
not certification of scientific validity or trading readiness.

The thin-client Alerts/Context/Paper/Journal/Research tabs abort inactive,
hidden, disconnected or superseded work and discard obsolete responses.
Mutations serialize with lifecycle actions; abort may occur after commit, so no
automatic mutation retry is allowed. Refresh and inspect native state before
repeating an ambiguous action. Socket reconnect and read polling are separate
recovery mechanisms, not mutation retries.

## ADR-006 — Native code only for a measured pure hotspot

**Decision:** Python remains the only book/analytics implementation until profiling identifies a budget failure. Narrow possible PyO3 boundary: batch apply exact scaled-integer book updates/checkpoints or pure depth-walk/band-aggregation kernels. Keep network, supervision, ownership, clock, files, APIs and UI outside native code. No Rust/C++/WASM rewrite as a prerequisite and no generic upstream benchmark justification.

Acceptance before native selection: retain original Python benchmark, identify CPU/queue/allocation bottleneck on declared fixture/hardware, demonstrate the smallest replacement meets the measured need and passes identical state/metric hashes, checksum/error/overflow behavior and replay seek/speed parity. Do not pay conversion/copy cost per price level if a batch suffices.

## Operational and delivery boundaries

Target initial budgets are p95 receive-to-valid <=25ms, p99 <=100ms and p95 publish-to-render <=250ms at declared normal load, plus responsive 2x peak replay bursts. Separate queue wait, processing, publish-to-render and timestamp age; disclose throughput, high-water queues, CPU/memory, gap/drop counts and capture completeness. Budget changes require retaining original measurements and rationale. At least BTC/ETH/SOL across available initial venues plus a deliberately slow/disconnected venue are required. A finite replay benchmark and approximately 30-minute soak are implementation gates when feasible; a runnable 24-hour command and truthful run status are required, not an invented pass.

Bind to loopback by default; validate API origins/inputs and bound history/query ranges. Native development is the supplied path; no Docker or database service is required. Use locked dependencies, offline CI, type/lint/test/build gates and opt-in live probes. No external deployment/services/contact, private keys, signing, real orders or withdrawals. Readiness dimensions remain independent: data correctness; UI/operational stability; research validity; future live execution (not implemented).
