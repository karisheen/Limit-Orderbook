# <img src="frontend/public/assets/tapephase.svg" width="30" height="30" alt=""> Tapephase Terminal

**Market Microstructure & Quantitative Research**

*Read the flow. Replay the market. Test the hypothesis.*

Tapephase is a self-hosted, multi-exchange crypto research terminal. Compare
native spot and perpetual markets, inspect liquidity and order flow, or work
offline with historical studies and deterministic recording replay.

<a href="docs/media/tapephase-midnight.png"><img src="docs/media/tapephase-midnight.png" width="1920" alt="Tapephase Terminal in Midnight showing the HYPE perpetual historical study from Hydromancer Reservoir, 17 November 2026 UTC: candles, sampled L2 and crossed fills"></a>

*HYPE perpetual · actual Midnight UI · Hydromancer Reservoir, 2026-11-17 UTC.
Historical 1m candles, once-per-minute top-20-per-side L2 and `crossed=true` fills;
not live delivery, full depth or a complete tape.*

Data: [Hydromancer Reservoir](https://reservoir.hydromancer.xyz), published by
[Hydromancer B.V.](https://hydromancer.xyz), under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Changes: filtered markets/time intervals, omitted account/order/trade identifiers,
projected an offline subset, and rendered charts and derived summaries in this UI.
[Source revision, exact scope and attribution](docs/live-display/reservoir.md).
Independent presentation; no Hydromancer or Hyperliquid endorsement.

[Start locally](#run-the-terminal) · [Operator manual](docs/QUICKSTART.md) · [Display guide](docs/live-display/README.md) · [System contracts](docs/CONTRACTS.md)

## Terminal features

- **Browse native markets.** Press `/` outside text entry for **Discover all**:
  search the admitted local catalog by exact identity, symbol, venue or product,
  with quote/settlement/availability filters. This broad market modal is separate
  from the compact **Monitored** quote list; browsing does not acquire data.
- **Compare venues.** Monitor exact spot/perpetual listings, including Coinbase
  Advanced and Kraken USD spots and Hyperliquid native products where permitted.
  **Open** selects a primary; **Monitor**, analytical comparisons and context are
  separate actions. Quote watches do not acquire every market's book or tape.
- **Read order flow.** Follow price and volume alongside the ladder and tape.
  Inspect footprint, volume profile, VWAP, cumulative delta and book imbalance.
- **Study history.** Open the bundled Reservoir study without a provider connection,
  or replay a separately authorized recording with its original delivery evidence.
  The sampled historical study does not invent a delivery sequence.
- **Test a hypothesis.** Did the spread widen before a burst of buying, or after?
  Develop a discretionary view, then use separately authorized data to test it
  systematically under explicit cost and latency assumptions.

<details>
<summary>Historical workflow: switch BTC → HYPE and play at 4×</summary>

![Tapephase in Midnight switching from BTC to HYPE perpetual and playing through the 04:10 UTC sampled book, using Hydromancer Reservoir data from 17 November 2026](docs/media/tapephase-market-switch.gif)

*Actual UI · BTC → HYPE · 4× historical playback across the 04:10 UTC book sample,
2026-11-17 · [Hydromancer Reservoir](https://reservoir.hydromancer.xyz).
Once-per-minute top-20-per-side L2 and crossed fills, not continuous depth or live
delivery; the source, CC BY 4.0 attribution and changes above apply to both assets.*

</details>

The offline study offers exactly **BTC, ETH, SOL, HYPE, AAVE and PENDLE**
Hyperliquid default perpetuals (`hyperliquid:info:perpetual:<symbol>`).
All are USDC-settled; HYPE is USDC-quoted, the other five USDT-quoted.
The playhead covers **2026-11-17 04:06:00–04:10:30 UTC**, initially paused at
04:09:31. Books retain their source sample time between replacements; fills retain
source timestamps, including ties. No intervening L2, receipt clock, complete
order history, account data, mark or funding series is fabricated.
[Open it locally](#run-the-terminal); it is neither a live feed nor native exchange
recording replay.

**Lists and refresh are explicit.** Favorites are passive exact IDs. Optional
**Save list / Restore list / Forget list** store only a version and favorite/monitor
IDs in browser-local storage, not observations; saved watches never auto-subscribe.
Restore validates the whole list against current eligible metadata without
substituting missing products. **Refresh listings → Refresh and reconnect** refreshes
one selected venue only, after releasing this document's live owner and requiring
other live owners to close. Success retains the exact eligible primary but resets
to starter watches, not old comparisons/context; failure does not auto-reconnect.
Neither action renews acquisition rights or the deadline.
[Selection, saved lists and refresh](docs/live-display/README.md#select-monitor-and-inspect).

**Precision is part of the evidence.** Native decimal strings and backend Decimal
calculations are authoritative, not shortened labels or chart pixels. Quantities retain
native base/contract units and pinned contract specifications; sorting/comparison
requires matching economic legs, not just a shared ticker. USD, USDT and USDC,
spot/perpetual products and wrapped assets remain distinct. Indicative comparisons
supply neither FX conversion, consolidated liquidity nor executable spreads.

**Fresh quotes are not fresh depth.** Bid/ask and ticker last have their own
freshness and provenance. Ticker last is not an individually inspected execution.
Native depth and individual trades, where supplied, belong to explicitly selected
analytical subscriptions; their readiness is independent of quotes and candles.
Missing, stale or unknown evidence stays unavailable—not zero or a silent substitute.

### Public crypto coverage

**Observed in private display, not a live availability guarantee.** One bounded
session showed **13 simultaneously current quotes over six sockets**: BTC, ETH
and SOL USD spot on Coinbase Advanced, Kraken and Gemini, plus BTC, ETH, SOL and
HYPE default perpetuals on Hyperliquid. All four perpetuals had derivative
context. HYPE was the selected market; individual trades were current while
its native book was stale. No Coinbase US perpetual passed discovery in that
session. These are operational counters, not permission to publish the feeds.

An earlier [three-venue session](docs/live-display/README.md#observed-scope-and-limits)
showed nine current quotes over five sockets and Hyperliquid BTC book and tape.
Book age sometimes exceeded five seconds before recovering on the same
connection. Neither session establishes uninterrupted depth, complete execution
history, analytical readiness on every venue, latency guarantees or legal clearance.

**Qualified on synthetic feeds:** four display families—Coinbase Advanced spot,
Kraken spot-v2, Binance.US spot-v3 and Hyperliquid native spot/default perpetuals.
The authored catalog has 51 active instruments and 12 starter watches, not the
entire native universe. Synthetic listings do not establish current listings or
live access.

**Hyperliquid native products and context.** Spot symbols such as `@107` HYPE/USDC
remain distinct from HYPE perpetual; wrapped spot assets do not become their
underlyings. Ordinary default perpetuals are USDT-denominated with independently
resolved settlement collateral; **HYPE/PURR are USDC-denominated exceptions**.
No stablecoin FX equivalence follows. Where supplied, **mark**, **oracle**, **OI in
base units**, **funding with a one-hour payment interval**, and **24h native
quote-denominated notional** (`dayNtlVlm`) are separate context, not ticker last,
executable prices or base volume. An absent index is not replaced by oracle;
no funding countdown is invented. Context, BBO, book and individual prints age
independently. [Native contracts and limits](docs/ADAPTER_HYPERLIQUID.md).

**Additional opt-ins and limits:**

- **Gemini US spot** (`ws-v1`): explicit venue authorization and bounded candidate
  verification; broader candidates require one-symbol verification. Quote BBO,
  selected one-second top-20 replacement depth and individual trades are separate
  lanes—not full depth, event-complete flow or derivatives. No invented ticker
  last or funding/OI context. Ordinary discovery and authored defaults are unchanged.
  [Personal-use conditions and launch](docs/live-display/README.md#gemini-us-spot-personal-display).
- **Coinbase CDE price-only watches** (`--coinbase-us-perps` plus Coinbase
  authorization): only verified **BIP / ETP / SLP / XPP** non-expiring roots, not
  every CDE future or INTX. Exact native IDs are retained. Genuine ticker bid/ask,
  mid/spread and supplied last only: unresolved wire quantity units mean no sizes,
  volume, tape, analytical book, context, candles or primary selection. Match-triggered
  ticker delivery does not establish continuously complete BBO.
- **PerpFinder** (`--perpfinder`) is a separate manual aggregated funding-reference
  supplier for a selected verified Hyperliquid default perpetual, not another native
  venue or automatic refresh. Its 30-second request cooldown is not freshness.
  Supplied rate/interval, source age, update time and quality remain separate from
  native context; it cannot qualify a book, tape or funding payment.

[Conditional CDE and PerpFinder launch, rights and limits](docs/live-display/README.md#integrated-opt-in-launch-hype-primary-cde-prices-and-funding-reference).
Enabling an option does not establish feed availability, trading eligibility or publication rights.

<details>
<summary>Ten core adapters and their native product limits (display-only opt-ins above)</summary>

| Adapter | Implemented native families and important limits |
| --- | --- |
| Binance global | Spot `spot-v3`; USDT USDⓈ-M perpetuals `usdm-v1`. Perpetual tape uses aggregate trades; bounded perpetual books are not spot diff reconstruction. |
| Binance.US | Spot `spot-v3`; bounded partial books. Separate venue, not a fallback identity for Binance global. |
| Bybit | `v5-spot` and USDT linear crypto perpetuals `v5-linear`; not inverse, dated or TradFi perpetual products. |
| OKX | `v5-spot` and supported linear crypto perpetual swaps `v5-swap`; five-level replacement books. |
| Bitget | `v2-spot` and USDT crypto perpetuals `v2-usdt-futures`; five-level replacement books. |
| Coinbase | Core Advanced Trade spot `advanced-trade`; not the Coinbase Exchange API or analytical derivatives. Separate conditional `advanced-cde` quote-only watches are described above. |
| Kraken | Spot WebSocket v2 `spot-v2`; subscribed-depth books, not futures. |
| KuCoin | Classic spot `classic-spot`; bounded REST books/trades, no implemented WebSocket or continuous tape. |
| Hyperliquid | `info` native spot and default perpetuals; slow20 bounded replacement books, not continuous full depth or exact event flow. Builder-perpetual channels unsupported where denomination is unresolved. Wrapped spot assets retain native identity. |
| Deribit | `jsonrpc-v2` BTC/ETH inverse perpetuals only; USD quote, native BTC/ETH settlement. No options or dated futures. |

[Asian adapters](docs/ADAPTERS_ASIAN.md) · [USD adapters](docs/ADAPTERS_USD.md) · [Hyperliquid](docs/ADAPTER_HYPERLIQUID.md)

</details>

**[Personal live display](docs/live-display/README.md#human-public-use-only-with-independent-permission)**
is opt-in, local and read-only. Check the [current venue decisions](docs/live-display/venues.md)
and [provider terms and regional access](docs/live-display/admission.md)
for each venue; historical findings are not permanent approval. Public endpoints do
not grant data-use rights. Keep live data and derived
charts private. This mode does not authorize recording, redistribution or research capture.
Sessions default to one hour and can run up to eight hours within rolling traffic limits.

## Run the terminal

**On macOS, [install `tapephase` and `lob`](docs/QUICKSTART.md#tapephase-and-lob-on-macos)**
after the locked setup below. Use either command from any directory. No activation,
repository navigation, browser URL or background login job is needed.

**Already using `lob`?** It remains fully supported. Both names control the same
services and use the same configuration, watchlists and limits. Keep your existing
checkout and browser profile. Try `tapephase replay` for the offline study.

| Command | What opens or changes |
| --- | --- |
| `tapephase` | Your configured workspace and browser. An authorized live display defaults to Hyperliquid BTC perpetual. |
| `tapephase status` | Readiness, time left, socket count and independent quote, book and trade health. |
| `tapephase watch perps` | Explicitly replace the one connected live tab's quote watches with a configured list. |
| `tapephase replay` | The offline Reservoir study pictured above, without contacting providers. |
| `tapephase restart` | Gracefully restart a running display, not its acquisition allowance. |
| `tapephase stop` | Close the managed displays and release subscriptions. |
| `tapephase --help` | Commands, browser options and configuration path. |

No live authority ships with the repository. Configure only venues you are
permitted to view privately. Tapephase reuses a running service; it never renews an
expired session. After expiry, review access before explicitly using `tapephase new`.
Provider refusals and rolling limits remain in force.

### Fresh checkout

From a fresh checkout's root, with **uv 0.8.4** and **Node 22.22.0 / npm 10.9.4**
installed, run this POSIX shell block on macOS, Linux or WSL. It installs locked
dependencies and builds the frontend. Installation needs network access; the authored
terminal does not connect to providers. No exchange account, keys, wallet or database is needed.

```sh
uv python install 3.13.5 &&
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --locked --python 3.13.5 --group dev &&
npm --prefix frontend ci &&
npm --prefix frontend run build &&
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display --authored --port 8026
```

Open **http://127.0.0.1:8026/?study=reservoir** in one fresh tab for the bundled
**historical study** shown above. This route on the existing `--authored` server
does not open a provider feed or acquire data at runtime. Select a historical market
and press **Play** to advance the initially paused study.

**http://127.0.0.1:8026/** without the study query opens the **authored synthetic**
terminal instead. Both are offline, with non-loopback networking denied.
Python serves the frontend; Ctrl-C stops it.
See [historical source and method](docs/live-display/reservoir.md),
[development setup](docs/DEVELOPMENT.md) and [display controls](docs/live-display/README.md).

**Display-only** is volatile and read-only: quotes, book/tape, studies, registered replay
and stateless hypothetical costs/proposal-risk calculations via API. Recording, raw export,
Paper, journal and research execution stay unavailable, including in demo/replay.

**Ordinary operator** mode adds managed recording/replay, paper accounting, journal
and offline research. After the same installation/build, launch its synthetic demo:

```sh
umask 077
STATE="$(mktemp -d "${TMPDIR:-/tmp}/lob-demo.XXXXXX")" &&
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$STATE"
```

Open **http://127.0.0.1:8000/** and press **Play**; the synthetic demo starts paused.
Use a durable private state directory instead of temporary storage for work you want to keep.
Neither command authorizes public
acquisition: use the linked personal-display procedure only if independently permitted,
not ordinary `serve --network` or a probe.

## Charts, recording and replay

Price/volume uses **TradingView Lightweight Charts 5.3.0** alongside native footprint/liquidity
rendering. Venue OHLCV uses exchange time; session candles use admitted trades and projected
receive time. Histories are not stitched together; demo/replay cannot fetch today's candles
to repair gaps. Sampled resting liquidity is not continuous depth; disappearing size does
not identify fills, cancellations or intent. Unknown trade attribution stays unknown.

Ordinary recording is explicit and scoped; switching the displayed market does not
change capture scope. Verified recordings support **deterministic causal replay** with
original identity, metadata, clocks and gaps. Reconnect cannot restore missing history.
Offline replay and local research catalogs need no provider acquisition; an absent
catalog is unavailable, never sample market evidence.
See [charts](docs/VISUALIZATION.md), [recording](docs/RECORDING.md),
[replay](docs/REPLAY.md) and [market intelligence](docs/market-intelligence-pr8/README.md).

## Exact local workflows and limits

Ordinary spot IOC and isolated perpetual paper accounting require verified pinned metadata
and explicit inventory/collateral, fee, latency and risk assumptions. Passive queue fills
and market impact are not modeled; gaps freeze affected accounting. Offline chronological,
purged/embargoed research retains outcomes and stress assumptions—not a portfolio backtest
or autonomous strategy runner. No private exchange execution, signing or withdrawals.
See [costs](docs/COSTS.md), [paper controls](docs/TERMINAL.md#paper-workflow-spot-and-isolated-perpetuals)
and [research boundaries](docs/STRATEGY_RESEARCH.md). Research software, not trading advice.

## Repository and evidence

React/TypeScript in `frontend/` presents the desk; Python in `src/workstation/` owns exact
analytics, adapters, recording/replay and simulations. Each browser document owns its
session and replay cursor; feeds may be shared, selections are not. `src/market_intelligence/`
reads local catalogs with no default acquisition. The [legacy Streamlit client](docs/LEGACY.md)
uses the same native API.

[API](docs/API.md) · [Analytics](docs/ANALYTICS.md) · [Terminal controls](docs/TERMINAL.md) · [Auction desk guide](docs/trader-first-terminal/README.md) · [Chart desk guide](docs/analytical-workstation-pr91/README.md) ·
[Stability review](docs/STABILITY_REVIEW.md) · [Readiness and limits](docs/READINESS.md)

### Credits and licenses

The order-flow frontend adapts **zadescoxp and contributors' [order-flow-screener](https://github.com/zadescoxp/order-flow-screener)**
[v2.1.0](https://github.com/zadescoxp/order-flow-screener/tree/2b451b5e3d9c3220b06fa6497b13996b3841b583)
under [Apache-2.0](frontend/public/licenses/order-flow-screener-Apache-2.0.txt).
[TradingView](https://www.tradingview.com/) supplies [Lightweight Charts](https://github.com/tradingview/lightweight-charts/tree/v5.3.0),
not market data: retain its [license](frontend/public/licenses/lightweight-charts-Apache-2.0.txt),
[NOTICE](frontend/public/licenses/lightweight-charts-NOTICE.txt) and visible attribution.
[Design references](docs/live-display/research.md) distinguish reviewed Depth v0.5.1,
order-flow-screener v2.8.0, Flowsurface and NautilusTrader from adapted code, with source
licenses and conceptual boundaries. No external screenshots or recordings are reused.
[Notices](frontend/public/THIRD_PARTY_NOTICES.txt) and [licenses](frontend/public/licenses/) cover components, not the whole repository. Independent project; no upstream endorsement.
