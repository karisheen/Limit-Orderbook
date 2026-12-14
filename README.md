# Crypto Limit Order Book

A self-hosted terminal for **crypto market microstructure and quantitative research**.
Watch live prices across exchanges, inspect a single venue’s order book and trades,
and test ideas offline with deterministic replay.

<a href="docs/media/terminal-midnight.png"><img src="docs/media/terminal-midnight.png" width="1920" alt="Authored synthetic Midnight terminal: price and volume, native depth ladder and individual prints, multi-venue BTC, ETH and SOL watches, and flow studies"></a>

*Actual terminal UI in Chromium · Midnight · authored synthetic data only.*

[Start locally](#run-the-terminal) · [Operator manual](docs/QUICKSTART.md) · [Display guide](docs/live-display/README.md) · [System contracts](docs/CONTRACTS.md)

## Terminal features

- **Compare venues.** Watch BTC/USD, ETH/USD and SOL/USD on Coinbase Advanced
  and Kraken together. Select a market to inspect its native spread, depth and
  individual trades without building full books for every quote.
- **Read order flow.** Follow price and volume alongside the ladder and tape.
  Inspect footprint, volume profile, VWAP, cumulative delta and book imbalance.
- **Replay the evidence.** Step through an authorized recording, seek to a delivery
  and inspect which observations were available at that moment.
- **Test a hypothesis.** Did the spread widen before a burst of buying, or after?
  Develop a discretionary view, then use separately authorized data to test it
  systematically under explicit cost and latency assumptions.

<details>
<summary>Workflow: compare native USD quotes and switch markets</summary>

![Synthetic workflow comparing Coinbase Advanced and Kraken native USD quotes, then explicitly switching the selected market](docs/media/market-switch.gif)

*Authored synthetic workflow in the real UI; no provider observations.*
Quote monitoring does not acquire every watched market's depth or individual trades.

</details>

**Precision is part of the evidence.** Native decimal strings and backend Decimal
calculations are authoritative, not shortened labels or chart pixels. USD, USDT and
USDC, spot/perpetual products and wrapped assets remain distinct. Indicative comparisons
supply neither FX conversion nor executable spreads.

**Fresh quotes are not fresh depth.** Bid/ask and ticker last have their own
freshness and provenance. Ticker last is not an individually inspected execution.
Native depth and individual trades, where supplied, belong to explicitly selected
analytical subscriptions; their readiness is independent of quotes and candles.
Missing, stale or unknown evidence stays unavailable—not zero or a silent substitute.

### Public crypto coverage

**Observed in personal live display:** six simultaneous **USD spot quotes** for
BTC, ETH and SOL on Coinbase Advanced and Kraken. The selected Coinbase BTC-USD
book and trade tape were intermittently current. This observation does not establish
Kraken book or tape readiness, continuous availability or performance guarantees.

**Qualified on synthetic feeds:** four display families—Coinbase Advanced spot,
Kraken spot-v2, Binance.US spot-v3 and Hyperliquid native spot/default perpetuals.
The demo’s Hyperliquid BTC/ETH/SOL perpetuals are USDT-quoted and USDC-settled.
A synthetic listing does not establish live access.

<details>
<summary>All ten implemented adapters and their native product limits</summary>

| Adapter | Implemented native families and important limits |
| --- | --- |
| Binance global | Spot `spot-v3`; USDT USDⓈ-M perpetuals `usdm-v1`. Perpetual tape uses aggregate trades; bounded perpetual books are not spot diff reconstruction. |
| Binance.US | Spot `spot-v3`; bounded partial books. Separate venue, not a fallback identity for Binance global. |
| Bybit | `v5-spot` and USDT linear crypto perpetuals `v5-linear`; not inverse, dated or TradFi perpetual products. |
| OKX | `v5-spot` and supported linear crypto perpetual swaps `v5-swap`; five-level replacement books. |
| Bitget | `v2-spot` and USDT crypto perpetuals `v2-usdt-futures`; five-level replacement books. |
| Coinbase | Advanced Trade spot `advanced-trade`; not the Coinbase Exchange API or derivatives. |
| Kraken | Spot WebSocket v2 `spot-v2`; subscribed-depth books, not futures. |
| KuCoin | Classic spot `classic-spot`; bounded REST books/trades, no implemented WebSocket or continuous tape. |
| Hyperliquid | `info` native spot and default perpetuals; builder-perpetual channels unsupported where denomination is unresolved. Wrapped spot assets retain native identity. |
| Deribit | `jsonrpc-v2` BTC/ETH inverse perpetuals only; USD quote, native BTC/ETH settlement. No options or dated futures. |

[Asian adapters](docs/ADAPTERS_ASIAN.md) · [USD adapters](docs/ADAPTERS_USD.md) · [Hyperliquid](docs/ADAPTER_HYPERLIQUID.md)

</details>

**[Personal live display](docs/live-display/README.md#human-public-use-only-with-independent-permission)**
is opt-in, local and read-only. Check [provider terms and regional access](docs/live-display/admission.md)
for each venue. Public endpoints do not grant data-use rights. Keep the data and derived
charts private. This mode does not authorize recording, redistribution or research capture.
Sessions default to one hour and can run up to eight hours within rolling traffic limits.

## Run the terminal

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

Open **http://127.0.0.1:8026/** in one fresh tab: the real UI with **authored synthetic**
inputs and non-loopback networking denied. Python serves the frontend; Ctrl-C stops it.
See [development setup](docs/DEVELOPMENT.md) and [display controls](docs/live-display/README.md).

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
