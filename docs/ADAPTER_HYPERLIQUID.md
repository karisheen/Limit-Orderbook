# Hyperliquid public adapter

`src.workstation.adapters.hyperliquid.HyperliquidAdapter()` uses only public
`https://api.hyperliquid.xyz/info` and `wss://api.hyperliquid.xyz/ws`. No wallet,
signing, private endpoints, or execution credentials are required or accepted.
Discovery uses the shared bounded-retry `fetch_public` transport; decoding and
metadata normalization preserve original decimal text. Offline fixtures are
synthetic, not recordings or evidence of live adapter verification.

## Identity and discovery

Named catalog and display discovery use `metadata_only=True` and read only
`spotMeta` and `meta`; they do not acquire analytical contexts as a metadata
fallback. Ordinary discovery retains its historical fallback described below.
All listed default perpetuals, including BTC, ETH, SOL, HYPE and PURR when listed,
and all metadata spot pairs are represented.
Delisted perpetuals retain delisted status. Data/execution access remain unknown
until independently established; successful metadata retrieval alone is not a
healthy book or permission to trade.

Spot tokens are resolved by the `tokens` indices into `spotMeta.tokens`.
`AssetIdentity.asset_id` includes the HyperCore `tokenId`, `native_token_id`
retains the integer token index, and any metadata EVM contract address is retained
without equating HyperCore and EVM assets. The official SDK declares optional
string `evmContract`: this is a code contract, not an observed provider payload.
The adapter accepts a string address of exactly `0x` plus 40 hexadecimal digits,
and retains support for the `address` member of the existing object form.
An address does not establish cross-chain equivalence. The spot instrument
native asset ID is `10000 + universe.index`, not the token index.
Native subscription symbols are
`PURR/USDC` for pair zero and `@{index}` for other pairs. UBTC remains UBTC with its
own token identity; the frontend alias BTC does not make it Bitcoin. Likewise,
HYPE spot and HYPE perpetual remain different instruments. No equivalence or
wrapped-to-underlying conversion is inferred.

Default perpetual native IDs are universe positions. **Quote denomination is not
collateral identity.** The official default crypto-perpetual contract specification
denominates BTC, ETH, SOL and other ordinary default contracts in **USDT**; HYPE
and PURR are the documented **USDC** exceptions. Quote identities are the canonical
denomination (`USDT` or `USDC`), not invented HyperCore token mappings.
Settlement independently resolves the exact native token from `collateralToken`,
including its token ID, index, network and contract address. In named catalog and
display discovery, missing `collateralToken` fails closed without a
`metaAndAssetCtxs` request. The official perpetual metadata documentation's
example does not guarantee this field. Ordinary discovery
(`metadata_only=False`) retains its historical `metaAndAssetCtxs` fallback when
`meta` lacks `collateralToken`; that path is not permission to broaden named or
display acquisition. Unresolved collateral fails closed, never guessed.

The default contract multiplier is one underlying base unit, explicitly recorded
with `contract_value_currency=base.asset_id` and `quantity_unit="base"`.
`contract_specification_source` records the official contract specification.
For USDT-denominated default perps, `settlement_conversion="quanto_no_fx"` means
USDT P&L is settled numerically in USDC **without applying a USDT/USDC exchange
rate**. This is a contract payoff convention, not an FX rate, stablecoin
equivalence, executable conversion, or permission to merge quote cohorts.
HYPE/PURR use `settlement_conversion="none"`; their canonical USDC quote remains
distinct from the independently discovered native settlement token identity.

The default DEX namespace is recorded as `default`. Optional
`HyperliquidAdapter(dex="xyz")` resolves the DEX index through `perpDexs`, requires
namespaced native symbols, and uses `100000 + dex_index * 10000 + universe_index`.
HIP-3 explicitly leaves oracle definition and contract specification to the
deployer: the default denomination and quanto rules **do not apply by inference**.
The current metadata endpoints do not establish a builder contract's quote
denomination. Its instrument therefore retains native settlement and namespace,
but uses a per-contract `hyperliquid:unknown-quote:{native_symbol}` identity with
ticker `UNKNOWN`, unknown settlement conversion and contract-value currency,
and unsupported data/execution access. Every channel rejects use with an explicit
unsupported-builder-denomination error, rather than publishing mislabeled prices.
Its contract specification source identifies HIP-3, not a verified deployer
contract. Builder reference assets remain namespace-scoped, not silently equivalent
to a default perpetual with a similar ticker. Global spot discovery and channels
remain available even on a builder-configured adapter.

Instrument IDs preserve venue/API/market/native symbol. The metadata payload hash
is SHA256 of the exact discovery payloads separated by NUL bytes. Metadata version
is `payload_hash:fetch_wall_ns:hyperliquid-denomination-v2`, preserving immutable
catalog versions and identifying the corrected normalization rules even for the
same discovery bytes. Timestamps record fetch completion. Existing catalogs with
the old incorrect quote identity must be rebuilt; stable-identity validation does
not silently reinterpret historical instruments or events.
Lot size and the smallest positive base size come from `szDecimals`. Price rules are variable:
maximum five significant figures and at most `6 - szDecimals` decimal places for
perpetuals or `8 - szDecimals` for spot. Integer prices are always allowed, even
above five significant figures. Trailing zeroes do not alter validity. The
adapter's `validate_price` callback performs this check without rounding or
relying on the caller's Decimal context; core reducer restore also uses it.

The documented spot minimum is **10 units of the actual quote token**, recorded
as `min_notional=10` and `min_notional_currency=quote.asset_id`, including non-USDC
spot quote tokens. It is an order constraint, not a minimum public book level or
trade size. Perpetual rejection documentation gives a `$10` minimum, and the
contract specification gives leverage-dependent maximum market values with
limit-order maxima ten times larger. Those dollar-symbol statements do not
unambiguously establish an asset identity for the constraint (USDT denomination
versus native USDC collateral), so perpetual notional minima/maxima remain
unknown rather than inventing USD, an FX conversion, or one universal maximum.
No unsupported maximum-size or account-dependent constraint is synthesized.

## Channels and bounded book evidence

Use `SubscriptionKey.for_instrument(instrument, channel=...)` with these channels:

| Channel | WebSocket | Info fallback | Normalized payload |
| --- | --- | --- | --- |
| `book` | `l2Book` | `l2Book` | `BookUpdate(kind="snapshot")` |
| `trades` | `trades` | None | `Trade` |
| `reference` | `allMids` (deprecated) | `allMids` | `ReferencePrice(kind="mid")` |
| `context` | `activeAssetCtx` (spot response: `activeSpotAssetCtx`) | `metaAndAssetCtxs` / `spotMetaAndAssetCtxs` | `AssetContext` |

The default book is **slow20**, a bounded replacement of up to twenty levels per
side, pushed on a block when at least **0.5 seconds since the last push** has
elapsed—not a guarantee of one push every 0.5 seconds. Depth may be omitted or
set to 20. Omitted depth resolves to the effective reconstruction bound of 20
without rewriting the physical subscription key. Normalized book payloads and
reducer depth validation use that same bound; mismatched payload depths still
fail closed. Events, published books and checkpoints retain the original key.
The reducer's coverage always records the actual bound, retained levels, worst
prices, `fast=false`, and expected slow cadence of 500,000,000 ns.
Cadence is descriptive, not a latency or availability guarantee. Each snapshot
replaces prior sides; absent levels are not carried forward. Empty, crossed,
locked, duplicate-price, off-lot, invalid-price and oversized books fail closed.
The feed promises neither a sequence nor checksum; no delta or exact-event-flow
capability is advertised. Central `event_ofi` eligibility therefore rejects it.
Snapshot-difference analytics must remain separately labeled estimates.
The newer incremental `l2` channel is distinct from `l2Book` and is unsupported;
it is not silently selected or interpreted as replacement snapshots.

Fast5 is implemented and covered by authored inputs, but its `fast` option is
not listed in the current official WebSocket subscription documentation. It is
not a documented current-feed capability or live-verified promise.
Explicit fast selection is `depth=5, aggregation=(("fast", "true"),)`. Depth may
also be omitted with `fast=true`, in which case reconstruction resolves it to
five while retaining the omitted-depth physical key. Fast book coverage is five
levels, with unknown cadence rather than an invented SLA. A five-level depth
without explicit fast selection is rejected. Info has no documented fast option,
so fast5 has **no REST fallback**, rather than silently
substituting slow20. Aggregation optionally accepts `nSigFigs` 2–5 and `mantissa`
1, 2 or 5 only with `nSigFigs=5`; both are preserved in the subscription and
coverage. Different source/depth/aggregation selections remain different keys.

The reducer uses core checkpoint/restore, source-change invalidation, explicit
connection-epoch reset and segment boundaries. Its reset hook restores coverage
configuration. Supervision owns connection recovery and emits gaps/resets; the
stateless decoder does not infer continuity from exchange wall time. REST books
must be wrapped as `rest_snapshot` and retain the variable-price validator.
Raw receive provenance is attached by shared `wrap_decoded`. `time` is the
exchange snapshot time, not a sequence, receive timestamp or scheduling clock.
Acknowledgements, pong and rejection controls cannot establish book health.
Book subscription acknowledgements compare effective options: omitted
`nSigFigs`/`mantissa` are equivalent to their nullable server echo, and omitted
`fast` is equivalent to `false`. Coin, channel and any requested nondefault
aggregation must still match; malformed option types and unknown fields fail.
These semantic defaults do not alter the original subscription key or raw frame.

## Trades and reconnect deduplication

Public trade `side="A"` means taker sell, `"B"` means taker buy; other nonempty
side strings remain `unknown`. `side_provenance` records the explicit node-provider
semantic source and original side string. The official WebSocket types establish
wire fields and specify the unique scope `(block_time, coin, tid)`; the Dwellir
node-provider documentation supplies the otherwise ambiguous taker-side mapping.
No private user-fill direction heuristic or buyer/seller-wallet guess is used.
Sizes are base units and must be exact multiples of the instrument's metadata
lot size; no rounding or cross-instrument precision assumption is applied.
Zero transaction hashes do not suppress valid executions.

`dedup_key` is the compact JSON tuple `[time, native_coin, tid]`, not `tid` alone.
Raw frames and normalized duplicates are intentionally retained. A consuming
analytics/tape scope must deduplicate those keys across connection epochs for the
same venue/API/instrument; reconnect is not a new trade identity. Replay rewind
must reset/rebuild that consumer's dedup state deterministically. Trade IDs can
repeat at another time or for another coin. The public trade array carries no
reliable subscription-history marker, so the adapter does not fabricate one or
claim historical completeness. Supervisor gap/segment anchors identify missing
history; deduplication does not fill a disconnect gap.

## Non-executable references and context

WebSocket `allMids` is deprecated in the current official documentation; the
implemented reference path still uses it. The display's optional **Add context**
acquires this reference topic in addition to analytical `activeAssetCtx`; it is
not a lightweight quote watch. `allMids` emits only a labeled reference for the
selected exact native coin. The venue may substitute the last trade when a book
is empty; it is never a bid or ask and does not make a reducer executable or
synchronized. No exchange timestamp is invented for untimed references or context.
Reference prices use the corrected instrument quote currency. Context mark/oracle
prices inherit that same denomination through the envelope's immutable instrument
metadata version; neither values nor funding rates undergo a stablecoin conversion.

Analytical context subscribes to `activeAssetCtx` for either market type; spot
responses use `activeSpotAssetCtx`. Both WebSocket response schemas contain
`coin` and `ctx`, not an exchange `time`; no venue timestamp is fabricated from
receive time. Perpetual `activeAssetCtx` and Info contexts retain mark, oracle,
signed funding rate with the actual **one-hour payment interval**, open interest
in **base units**, and supplied `dayNtlVlm` as the exact decimal string
`day_notional_volume` in display context. This is native 24-hour quote-denominated
notional, not base volume or price-times-volume reconstructed turnover.
USDT-denominated default contracts and USDC-denominated HYPE/PURR retain their
own units; neither settlement collateral nor the no-FX quanto convention
converts this field to USD or another stablecoin.
The raw `funding` value is preserved unchanged: no division/multiplication by
eight and no annualization. The official formula is described on an eight-hour
basis, with hourly payments at one eighth of that computed rate. The Info context
example's `0.0000125` matches the funding documentation's 0.00125% hourly base
interest. The normalized interval describes payment frequency, not an eight-hour
formula or an annualized percentage.
No next-payment timestamp or funding countdown is inferred from that interval;
an absent index remains absent, never an oracle alias.
Info context arrays are matched to their response's metadata universe by native
symbol, with equal-length and unique-match validation, not a cached positional
assumption. Context prices are exact reference values, not executable limit
prices, and are not subjected to book tick constraints. Spot context is distinct:
mark only in the current normalized model, without fabricated oracle, funding or
open interest; perpetual-only fields on a spot context are rejected. Capabilities
reflect this distinction. Neither context nor references mutate the book.

### Display quote lane and keepalive

The separate [display quote monitor](live-display/README.md#hyperliquid-scope-and-operator-note)
uses `bbo` and `activeAssetCtx` for both spot and perpetuals, not full analytical depth.
`bbo` requires venue `time` and two nullable sides; each present side has
`n`, `px` and `sz`. A null side stays absent: no last/mark substitute or fake
two-sided midpoint is produced. Untimed context retains receive-clock provenance,
not invented exchange time; context and touch freshness remain independent.
The primary summary and exact inspection retain mark/oracle, one-hour funding,
base-unit OI and `day_notional_volume` when supplied. These context values share
their own receive-monotonic age and expire at the unchanged five-second boundary,
independently of BBO, book and individual prints. Primary selection or a fresh
touch does not refresh old context; unavailable fields are not carried forward.

Optional `--perpfinder` is a separate manual aggregated funding-reference
supplier, not this adapter's context channel or native venue coverage. Its
update time/quality/interval age cannot qualify Hyperliquid freshness. The
[operator boundary](live-display/README.md#integrated-opt-in-launch-hype-primary-cde-prices-and-funding-reference)
keeps its 30-second request cooldown, attribution and shared transport limits
separate from the native hourly funding-payment interval.

The server may close a connection after 60 seconds without sending a message
to the client. To keep quiet subscriptions open, the shared quote connection
sends `{"method":"ping"}` every 30 seconds, charged to the existing message and
payload budgets. A stalled send or a full interval without a valid inbound
message after a ping consumes the ordinary recovery allowance.
`{"channel":"pong"}`, acknowledgements and keepalive traffic are transport
controls only: they add no market observations and refresh no quote or context.
These controls do not expand connection, retry or acquisition authority.

### Observed OI/funding history and financial gates

`PositioningHistory` retains admitted perpetual context observations in bounded
one-minute bars (up to 10,080 observed minutes per stream), aggregated onto the
same receive-clock UTC axis and interval boundaries as session candles. Among
the implemented adapters, Hyperliquid supplies this context channel; there is no
venue OI/funding-history backfill. Missing minutes and fields remain missing,
not zero or carried-forward values. A time-closed bar is not proof of complete
coverage, and replay exposes only the admitted prefix, never future context.
An incomparable source clock or changed OI unit clears incompatible history.

Series retain their actual venue, instrument, quote, funding interval and OI
unit. A same-canonical-base perpetual can be displayed as
`related_underlying`, never relabeled as the selected venue/product; wrapped
spot assets do not become canonical underlying assets through ticker similarity.
OI units are adapter-declared, not independently verified. This history is
venue-reported positioning, not account positions, executable liquidity or a
funding-arbitrage strategy.

`quality.evaluate_context` qualifies context independently of books and trades,
using validated receive-clock evidence and an explicit age policy. A fresh mark
or funding observation cannot establish usable depth; slow20/fast5 cadence is
not a freshness guarantee. Financial consumers additionally require exact
session-pinned verified metadata and supported contract valuation. Default
perpetuals can support the isolated one-way paper IOC model with explicit risk,
funding and collateral assumptions; metadata/context availability does not supply
those assumptions or exchange execution permission. HIP-3's unknown denomination
remains unsupported. See [financial models](COSTS.md) for the model and
exclusions.

## Personal display: rights and observed health boundary

For the Texas owner's independent public API client, the current
[personal-display assessment](live-display/admission.md) replaces a blanket no-US
reading with **[INFERENCE] reasonable personal, noncommercial read-only viewing
and transient analytics, subject to unresolved hosted-service attribution and
contract applicability**. This is not blanket clearance, a trading entitlement
or proof that prior written approval is mandatory. The original Phase IV.6
admission and authored qualification remain historical and frozen.

The official basis is deliberately separated:

- [Historical-data guidance](https://hyperliquid.gitbook.io/hyperliquid-docs/historical-data.md)
  encourages API recording of additional datasets; recording is still outside
  the display profile and other uses require a separate rights assessment.
- [Public API](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api.md)
  and [WebSocket documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket.md)
  describe independent public clients.
- [15 June 2026 Interface Terms](https://app.hyperliquid.xyz/terms) §§1.1/1.6
  exclude US users, including Texas, from the site/Interface, while distinguishing
  it from nonexclusive chain access. This is a citation, not an instruction to
  visit the app.
- [Hyperliquid Labs' 21 May 2025 CFTC comment, id 35635](https://comments.cftc.gov/Handlers/PdfHandler.ashx?id=35635)
  discusses public on-chain verification, not a hosted-data license.
- [Foundation Terms](https://hyperfoundation.org/termsOfService) §§1.1(e)/2.4(g)
  restrict US use and automated monitoring of Foundation services, while §2.1
  excludes the L1. No authoritative evidence reviewed establishes inclusion of
  independent public market endpoints; that does not establish their exemption.

Research, persistence, public media and AI rights are distinct from personal
display. No account, execution, regional workaround or additional acquisition
authority follows from this adapter's existence or public connectivity.

The owner's existing three-venue session showed nine simultaneous current
BTC/ETH/SOL quotes (Hyperliquid default perpetuals, Coinbase Advanced and Kraken
USD spots), Hyperliquid BTC native book/individual prints and all three
Hyperliquid quote contexts. Five sockets were observed, with no reported refusals,
capture or credentials. This is not a new test, complete history or live
qualification. See the [one-hour operator launch](live-display/README.md#exact-three-venue-operator-launch-hyperliquid-btc-one-hour).

The Hyperliquid book intermittently crossed the existing five-second freshness
boundary, then recovered on the same connection. The actual cause is unknown;
slow20's minimum push spacing is not a maximum interval or an explanation of
that incident. Fresh individual trades, BBO or context cannot refresh book age
or establish its readiness. Owner/presentation work is independent of those
source clocks; a held `owner_busy; last_completed_presentation` snapshot is not
evidence of new data or proof of upstream silence. Neither acknowledgements nor
an open socket establish readiness. No threshold is relaxed, and current-state
recovery does not repair unobserved history.

For small (**≤4,096-byte**), exact, depth-capped Hyperliquid books, the display
profile shares one lazily started, dedicated worker for bounded decode/reduce
work: separate from the default executor, never inline on the event loop.
Ordinary feeds, larger snapshots and other reducers keep their existing off-loop
handling. Validation, in-flight work joining, recovery/shutdown fences and the
independent clocks above remain unchanged; this choice does not diagnose the
observed freshness incident.

## Sources and verification boundary

- [Official subscriptions and wire types](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions.md)
- [Official timeouts and heartbeats](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/timeouts-and-heartbeats.md)
- [Official Python SDK token schema at the reviewed revision](https://github.com/hyperliquid-dex/hyperliquid-python-sdk/blob/8d8e554faf30b53be91deb69679aba4ee8cdf626/hyperliquid/utils/types.py#L19-L32)
- [Official Info endpoint, coin names and UBTC remapping](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint)
- [Perpetual metadata and contexts](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/perpetuals)
- [Spot metadata and contexts](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/info-endpoint/spot)
- [Asset ID arithmetic](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/asset-ids)
- [Variable tick and lot rule](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/tick-and-lot-size)
- [Dwellir public trade semantic documentation](https://www.dwellir.com/docs/hyperliquid/trades)
- [Funding payments](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding)
- [Default contract denominations, quanto settlement and order maxima](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/contract-specifications)
- [HIP-3 deployer-defined contracts and collateral](https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/hip-3-builder-deployed-perpetuals)
- [Order rejection minimums, including spot quote-token units](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/error-responses)

`tests/test_workstation_hyperliquid.py` provides offline identity, collateral/DEX,
USDT versus USDC denomination, quanto provenance and metadata/event wire identity,
unsupported builder denomination, sourced size/notional units, precision,
depth/aggregation, snapshot replacement, malformed/wrong-coin, trade-side/dedup-key,
context/reference, checkpoint/reset and exact-flow-gate contracts.
`tests/test_workstation_positioning.py` covers sparse same-axis aggregation,
related-underlying disclosure, clock/unit transitions and replay-prefix history.
These are offline contracts, not live-access evidence. The historical
[2026-11-01 HTTP snapshot](evidence/m0-hyperliquid-access.json) measured endpoint
access only, before adapter integrity validation; its successful recent-trade
HTTP observations do not create an implemented REST trade fallback here.
No external live revalidation was performed for this documentation audit.
