# Reservoir historical study

Open **http://127.0.0.1:8026/?study=reservoir** after building the current frontend and starting the loopback-only `--authored` server as in [the local display guide](README.md#exact-offline-launch). For an already-current `frontend/dist`, from the repository root:

```sh
env -i PATH="/usr/bin:/bin" HOME="$HOME" UV_PROJECT_ENVIRONMENT="$PWD/.venv" \
  "$PWD/.venv/bin/python" -B -m src.workstation.cli display --authored --port 8026
```

This is a **local, historical** study, not the authored synthetic feed, a native exchange replay, or a live provider connection. It does not acquire market data at runtime, represent an account or offer execution. The Data source control in the app links to this source context. The selected default is BTC; the six native Hyperliquid perpetuals are BTC, ETH, SOL, HYPE, AAVE and PENDLE, in that order. These are USDC-settled contracts; the quoted denomination is USDT except HYPE (USDC). Do not equate them with Coinbase/Kraken spot products.

## Scope and clock

The expressly selected source day is **2026-11-17 UTC**. The playhead spans **04:06:00–04:10:30 UTC inclusive**, initially paused at **04:09:31 UTC** at 4× speed. The 1-minute publisher OHLCV candles run from **00:40:00 through 04:09:00 UTC** (end 04:10:00 exclusive), and a bar appears only once it has closed by the playhead. Missing bars remain missing. Book states are actual **top-20-per-side, once-per-minute** replacements shown with their source block time; between replacements the last sampled state is held, not interpolated or marked fresh. Prints are only the `crossed=true` fill rows in the selected interval, filtered to these markets and shown at their source timestamps (including ties); they are **not** a complete order-event or account tape. Derived spread, depth, flow and liquidity views describe only this bounded subset. Exact source decimals are retained; no funding, index or mark series, wallet/position data, order or trade IDs, quote/event continuity, or intervening L2 changes are included. Do not infer live freshness, causality within tied timestamps, an exchange receipt, or a complete trading history from this study.

## Data credit and terms

Data: **Hydromancer Reservoir**, published by Hydromancer B.V., [reservoir.hydromancer.xyz](https://reservoir.hydromancer.xyz), [hydromancer.xyz](https://hydromancer.xyz), [Reservoir documentation](https://docs.hydromancer.xyz/reservoir). Source: the [official Hugging Face mirror, pinned revision `6b40203b4363771c26d4b1ecfda7dca92263e3d4`](https://huggingface.co/datasets/Hydromancer/hyperliquid-reservoir/tree/6b40203b4363771c26d4b1ecfda7dca92263e3d4). [Hydromancer's specific Reservoir grant](https://hydromancer.xyz/docs/reservoir/license-and-attribution) expressly covers official mirrors and use in products, dashboards, filtering and adaptation under [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/). Changes: filtered native-perp markets and UTC intervals, retained the sampled L2 levels and crossed fill side/price/size, removed all account and trade identifiers, projected the values into an offline JSON subset, and rendered historical charts and derived summaries in this application's own UI. This is an independent presentation, not affiliated with or endorsed by Hydromancer or Hyperliquid. The data and this study are provided **as is**, without warranty; the CC license does not license the rest of this application, provider marks or unrelated feeds.

The pinned mirror files used are `candles_1m/candles_1m_2026-11-17.parquet`, `orderbooks_perps/orderbooks_perps_2026-11-17.parquet`, and `fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet`. The candles file is read whole; only the first row group plus the needed `crossed` column chunk of the other two are fetched. The selected `dex=hyperliquid`, `asset_class=perp` rows are filtered offline; no address, account, order or trade identifier columns are read into the projection. This is a dated repository snapshot, not a feed. The [dataset card](https://huggingface.co/datasets/Hydromancer/hyperliquid-reservoir/blob/6b40203b4363771c26d4b1ecfda7dca92263e3d4/README.md) documents missing no-trade candle minutes and one-minute book snapshots.

[Hydromancer's general Terms §6](https://hydromancer.xyz/terms) restrict redistribution of its services/data **as a standalone data product** without prior written consent, while the specific Reservoir CC BY grant explicitly allows mirroring and redistribution with attribution. This own-UI historical display relies on the specific dashboard grant; do not assume that the textual tension is settled for a public raw-file or derived-dataset release. Seek written clarification from `data@hydromancer.xyz` before such a standalone release. The grant does not clear direct live market publication. In particular, [Coinbase Market Data Terms §3.2](https://www.coinbase.com/legal/market_data) require express written consent for third-party raw **and derived** display (contact `marketdata@coinbase.com` or [data sales](https://data.coinbase.com/contact)); [Kraken Global Terms §8](https://www.kraken.com/legal/global-terms) direct other-purpose permission requests to `marketdata@kraken.com`; independent [Hyperliquid API support](https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/building-on-hyperliquid/i-have-api-related-questions) routes API questions to the official Discord, but public-media rights for an independent live API display were not established. Neither this source license nor public API accessibility approves publication of the earlier mixed-venue live session or a provider-app screenshot.

## Reproduce the bounded offline projection

Acquire **only** the six pinned HTTPS byte ranges below from the official mirror; no AWS account, API key, provider endpoint, broad dataset loader, repository clone, or mass download is needed. These exact ranges total **50,347,149 bytes**, excluding HTTP metadata; the larger book/fill files must **not** be fetched whole. Run from the repository root with a working `.venv` containing the project's offline projection dependencies. The `curl` command requires a successful final HTTP **206**, exact byte length and matching SHA-256 before projection; HTTPS is mandatory even across redirects. Choose a new private temporary directory and do not publish its files.

```sh
set -e
REV=6b40203b4363771c26d4b1ecfda7dca92263e3d4
BASE="https://huggingface.co/datasets/Hydromancer/hyperliquid-reservoir/resolve/$REV"
INPUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/reservoir-study.XXXXXX")"
chmod 700 "$INPUT_DIR"
fetch_range() {
  path=$1 range=$2 name=$3 length=$4 digest=$5
  status=$(curl --proto '=https' --proto-redir '=https' \
    --silent --show-error --fail --max-redirs 3 -L \
    --range "$range" --max-time 120 --max-filesize "$length" \
    --output "$INPUT_DIR/$name" --write-out '%{http_code}' "$BASE/$path")
  test "$status" = 206
  test "$(wc -c < "$INPUT_DIR/$name" | tr -d ' ')" = "$length"
  printf '%s  %s\n' "$digest" "$INPUT_DIR/$name" | shasum -a 256 -c -
}
fetch_range candles_1m/candles_1m_2026-11-17.parquet 0-7606852 candles.parquet 7606853 b7fe651dcc8ed71be6ed092e20468e755963dd303ad62867a7efe9948331b291
fetch_range orderbooks_perps/orderbooks_perps_2026-11-17.parquet 0-33557262 book-prefix 33557263 26c769c9944b0a55d83fd998f58dde7a9a928d61adcdb272b883a7ce49a8bbde
fetch_range orderbooks_perps/orderbooks_perps_2026-11-17.parquet -3878 book-footer 3878 baa8c42de2076057fad42a1a01d0fdaf4cd1e051bfad4aecc5cc48f13a9f0c03
fetch_range fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet 0-9056993 fills-prefix 9056994 fa4897b1d0e065b82acde8bc0f11f72e380158f0c3f4d1f8935e136d85f142bc
fetch_range fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet 50736740-50837772 crossed 101033 69cb40246ccae5c7f5c6314668a982d6904ceade0e1581e00bc3fb6b2d5c12aa
fetch_range fills_perp/hyperliquid/fills_perp_hyperliquid_2026-11-17.parquet -21128 fills-footer 21128 dac4135849af976e980e9298239656e3b3218df4c09eb701a4529825f2f02a70
"$PWD/.venv/bin/python" -m tools.reservoir_study "$INPUT_DIR" > frontend/src/history/reservoir.json
```

The projection reconstructs sparse Parquet views at the original file offsets (book total size **76,646,805** bytes; fills **354,687,179** bytes) and reads only row group 0, filtering before conversion. Its compact deterministic JSON is the sole historical source bundled into the frontend. Remove the private temporary directory when finished; never commit source ranges or feed them to an online service. This procedure does not authorize acquiring or publishing other data.
