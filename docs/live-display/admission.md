# Personal display admission: current scope and historical record

## Phase IV.8: bounded personal-display judgment

The owner is in **Texas, United States**, using an independent public API client
for personal, noncommercial, read-only viewing and transient analytics. The
Phase IV.6 admission below is **historical**, including its no-provider decision,
then-unknown state, proposed two-request scope and references to a “current”
zero-request budget. Those statements are not a new blanket prohibition on all
US public-market viewing. Its evidence and qualification remain frozen.
This documentation-only update authorizes no assistant market requests or new
qualification; an operator attestation is not provider approval.

For Hyperliquid, the supplied official-source assessment is:

- [Historical-data documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/historical-data.md)
  encourages using the API to record additional datasets. This is affirmative
  guidance relevant to independent API use, not an unrestricted reuse license.
- [Public API](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api.md)
  and [WebSocket documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket.md)
  describe independent public clients.
- [Interface Terms, 15 June 2026](https://app.hyperliquid.xyz/terms) §§1.1/1.6
  exclude US users, including Texas, from the site/Interface but distinguish it
  from nonexclusive chain access. This citation does not invite opening the app
  or establish that the same restriction covers an independent hosted API client.
- [Hyperliquid Labs' 21 May 2025 CFTC comment, id 35635](https://comments.cftc.gov/Handlers/PdfHandler.ashx?id=35635)
  supports public verification of on-chain activity, not a hosted API/data license.
- [Foundation Terms](https://hyperfoundation.org/termsOfService) §§1.1(e)/2.4(g)
  restrict US use and automated monitoring of Foundation services; §2.1 excludes
  the L1. No authoritative evidence reviewed establishes that independent public
  market endpoints are included in those services. Excluding the L1 does not
  itself exempt a hosted endpoint.

**[INFERENCE] Personal independent public-market display is reasonable for this
scope, with unresolved hosted-service attribution and contract applicability.**
This is neither blanket US clearance nor a finding that prior written approval
is mandatory for this exact scope. Public accessibility and on-chain verification
alone establish neither. Do not infer rights to trading, research, persistence,
public media, redistribution or AI use from personal viewing; assess each
separately. Keep Coinbase's data/AI restrictions and Kraken's applicable terms
distinct; no cross-venue permission or geographic workaround follows.

The existing owner session observed **nine simultaneous current quotes**:
Hyperliquid BTC/ETH/SOL default perpetuals, Coinbase Advanced BTC/ETH/SOL USD
spots and Kraken BTC/ETH/SOL USD spots. It also showed Hyperliquid BTC native
book/individual prints and all three Hyperliquid quote contexts, with **five
sockets**, no reported refusals, no capture and no credentials. These observations
are not live qualification, continuity proof or permission. The Hyperliquid book
intermittently exceeded the unchanged **five-second** freshness boundary and
recovered on the same connection; the actual cause is unknown. Trades, BBO,
context, book readiness and owner/presentation health remain independent.

See the [exact one-hour Hyperliquid BTC operator launch on port 8028](README.md#exact-three-venue-operator-launch-hyperliquid-btc-one-hour).
No new acquisition, gate run or app visit was performed for this update.
The following original assessment is retained as historical evidence, not a
current expansion or revocation of the separately described personal scope.

## Frozen Phase IV.6 admission: no provider admitted

**Review date: 13 December 2026. Current authorized market-request budget: zero.**
This is a documentation-based scope decision, not legal advice, endpoint verification,
owner acceptance of terms, or permission to connect. The operator has US context;
precise state, residence/location eligibility, age and account standing are not
established. This review conveys no authority to accept provider terms on the
owner's behalf. Public/no-key access, a software license and personal localhost use
are not interchangeable with market-data permission.

## Ten-venue implementation and personal-display matrix

Implementation statements summarize the native-adapter audit at repository revision
[`b1c4b9c`](https://github.com/karisheen/Limit-Orderbook/tree/b1c4b9c91095ebb7aaab8334ea0cba9388bfe4a0/src/workstation/adapters),
not successful live operation or the separate quote-protocol milestone. Examples
identify native products, not verified current listings. All decisions below are
conservative admission assessments **[INFERENCE]**, not claims that every request
would be unlawful or geoblocked. Dates identify the official versions reviewed;
undated protocol pages are mutable documentation read at the review date.

| Venue / native implementation | Capabilities and material limits | Official terms / regional evidence | Personal-display decision and blocker |
| --- | --- | --- | --- |
| **Kraken** — `spot-v2`, BTC/USD spot | AssetPairs metadata; v2 book depth 10/25/100/500/1000 (default 25), ordered updates and CRC32 over **top ten only**; individual trade IDs/taker side. No contiguous book sequence. Existing analytical adapter derives BBO from book. | [Global Terms](https://www.kraken.com/legal/global-terms), **2 Dec 2026**, §§1, 8–9; [regional restrictions](https://support.kraken.com/articles/where-is-kraken-licensed-or-regulated), **1 Dec 2026**. §8 allows own-benefit use; §9 restricts automation and third-party applications without prior written consent. | **Hold.** Obtain custom-client/transient-display consent; the [API notice](https://docs-legacy.kraken.com/api/docs/guides/global-intro/#notices) does not resolve §9. Maine/New York are listed exclusions; actual state and any data-only exception remain unresolved. Recording off does not remove the application restriction. |
| **Coinbase** — `advanced-trade`, BTC-USD spot, not Exchange | Public product metadata; full-depth `level2`, absolute quantities and connection-local sequence including controls; 100,000-level safety capacity. REST book is not a WS bridge. `market_trades` batches individual rows; native maker side is inverted. Unsupported aliases are refused. | [Market Data Terms](https://www.coinbase.com/legal/market_data), **7 Aug 2026**, §§2–3, 12; [US Individual Agreement](https://www.coinbase.com/legal/user_agreement/united_states), **21 Oct 2026**, §§1, 6.1 and Advanced Trading. Data terms expressly grant personal/research self-use and control conflicting agreements. | **Strongest conditional human-only path, not admitted.** Resolve applicable account/eligibility conditions or anonymous-data exemption. No external raw/derived display (§3.2), valuation/benchmark uses (§§3.3–3.4), or AI/automated-system development, validation, benchmarking or operation (§3.5) without required consent. Public no-JWT docs do not waive those conditions. |
| **Binance.US** — `spot-v3`, explicit BTCUSD **or** BTCUSDT | Separate US host and opt-in catalog. Native metadata; depth5/10/20 replacement snapshots (default 20), **not** Global diff reconstruction; individual `@trade`, not `aggTrade`. Bounded sampled BBO, not full depth. | [Terms landing page](https://www.binance.us/terms-of-use), **2 Dec 2026**, expressly includes APIs/custom API applications; [state availability](https://support.binance.us/en/articles/9842798-list-of-supported-and-unsupported-states-and-regions), **4 Nov 2026**. Current linked [legal PDF](https://static.binance.us/static/files/agreement/termsOfUse/BAMTrading-Terms-of-use-2026-12-02.pdf) and HTML body returned 403 in research. | **Hold.** Complete operative data-use clauses were unavailable; establish state and transient personal-API permission. Account-service exclusions do not decide anonymous data rights. Wisconsin's crypto-only funding status alone does not prohibit viewing USD quotes. [Institutional partner terms](https://www.binance.us/api-partner-terms-of-use) are not this user's license. No perpetual-context permission or product is established. |
| **Hyperliquid** — `info`, BTC perpetual or separately identified native spot | Metadata retains pair/token IDs. BTC perpetual is **USDT-quoted / USDC-settled**, not USD spot. Slow20 `l2Book` replacement snapshots; no continuity/checksum. Trades dedup by `(time, coin, tid)`; side mapping has secondary-source provenance. Context is separate from book/tape. | [Interface Terms](https://app.hyperliquid.xyz/terms), **15 Jun 2026**, §§1.1, 1.6, 1.9: US persons may not access/use the official Interface; it is not the exclusive chain-access method. [Public API documentation](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api.md) is not an affirmative hosted-data license. | **Official frontend excluded; hosted API unresolved.** Do not infer either universal API prohibition or API permission from Interface-specific terms. Resolve applicable hosted-API terms and US read-only use; no direct-API workaround for frontend restrictions. No recording/export grant established. |
| **Binance Global** — `spot-v3` and `usdm-v1` | Verified spot bridges REST 5,000 levels/side to WS diff ranges; streaming-only spot and USD-M instead use top-N replacements. Spot `trade` is individual; USD-M `aggTrade` is aggregate and normalized rows do not retain count/range. USDT perpetual is not spot. | [Global Terms PDF](https://bin.bnbstatic.com/static/cms/cg08ou2ak0tn7mcplvfg/file/f7c3c8a8fbda48eaa272ff503b8c2e54c6c98ad4f0f2a1e5da3667af5962c7de.pdf), **effective 27 Oct 2026**, §§2.1, 25.5, 27; [prohibited countries](https://bin.bnbstatic.com/static/cms/cg08ou2ak0tn7mcplvfg/file/2dead3dd5d9bccb32694e2f0fe5c7f2c6b583e7a6f851296edef7088340e6df5.pdf), **5 Jan 2026**. See source qualification below. | **No US subset established**, including data-only `binance.vision` hosts. US location/residence/citizenship restrictions have no reviewed public-data exception. Noncommercial IP language does not override eligibility. Current attachment status and accountless scope also need resolution; do not substitute Binance.US. |
| **Bybit** — `v5-spot` / USDT `v5-linear` | Metadata and depth1/50/200/1000 (default 50); depth1 snapshots, deeper deltas; `u=1` resets. Increasing `u`/`seq` are **not contiguous loss detectors**. `publicTrade` batches native individual IDs. Metadata peer fallback is not denial recovery. | [Restricted countries](https://www.bybit.com/en/help-center/article/Service-Restricted-Countries), **16 Oct 2026**; [API Terms](https://www.bybit.com/en/legal/service-specific-terms/API-Terms), **16 Jan 2026**, [full PDF](https://www.bybit.com/common-static/compliance/legal/BYBIT/df1923006718fbba8ba70d7d762b9866.pdf), §§2.3, 5.1, 6.5–6.6; [BTL landing page](https://www.bybit.com/en/legal/terms-of-service/Bybit-BTL-Platform-Terms-and-Conditions), **24 Nov 2026**, embedded full text unavailable. | **Blocked for US use.** Official [integration guidance](https://github.com/bybit-exchange/docs/blob/93e148eef9d57f8a1e03cea593e5acc47acba588/docs/v5/guide.mdx) explicitly restricts US IPs. Even eligible users need clarification of account-key framing, replacement-client and availability/performance-monitoring restrictions. No peer-host bypass. |
| **OKX international** — `v5-spot` / linear `v5-swap` | `books5` replacements only; no checksum/continuous-depth proof. Swaps retain **contract** quantities and `ctVal`. `trades` may aggregate matches; parser validates supplied count but normalized Trade does not retain it. | [API Agreement](https://www.okx.com/help/okx-api-agreement), **28 Jul 2026**, §§3.2, 9.4 explicitly covers no-account public data, restricted to personal noncommercial trading/account-management use; [global Terms](https://www.okx.com/help/terms-of-service), **12 Dec 2026**; [US disclosures](https://www.okx.com/en-us/help/us-risk-and-compliance-disclosures), **18 Jun 2026**. | **International adapter not admitted for US use.** US disclosures prohibit foreign affiliated services. Permitted US spot is a different regional service, not permission for these international hosts/SWAP. Eligible international users still face third-party display and competing-analytics restrictions; pure research is not an unrestricted grant. |
| **KuCoin** — `classic-spot`, BTC-USDT | Implemented adapter is **REST only**: level2_20/_100 replacements and recent trade history; no token/socket bootstrap, no continuous tape, unknown taker side. Documented Classic WS is a separate unimplemented capability. | [Terms](https://www.kucoin.com/legal/terms-of-use), **29 Oct 2026**, arts. 11, 17(5), 24, 89–93: registration, US exclusion, quotation/trade information in Services, copying/systematic-collection restrictions. | **Blocked.** No reviewed US/no-account data exception or collection grant. Anonymous public-token issuance would still be provider access. Classic full-depth bootstrap is private; newer public UTA depth does not upgrade this adapter or establish cross-family sequence compatibility. |
| **Bitget** — `v2-spot` / `v2-usdt-futures` | `books5` replacements, optional sequence, no checksum/contiguous-gap contract. Native trade IDs/taker side; snapshot rows remain history. USDT-futures quantities remain **base**, not integer contracts. V3 REST docs do not migrate the existing V2 adapter. | [Terms](https://www.bitget.com/support/articles/360014944032-terms-of-use), **4 Nov 2026**, §§1–3, 5.1, 10.1; [API Key Terms](https://www.bitget.com/support/articles/12560603797947), **6 Oct 2025**, apply to API use, §§3.2(b), (k), (l), 10.3. | **Blocked.** US access exclusion plus independent restrictions on data derivatives, replacement user experience and monitoring. Personal/internal IP grant does not override these. Written exception must cover the actual client/use, not merely an API key. |
| **Deribit** — `jsonrpc-v2`, BTC/ETH inverse perpetuals | USD quote/base-coin settlement; exact USD amount conversion yields **contracts**. Catalog default grouped depth20/100ms replacement book; direct unlimited mode has `prev_change_id` deltas but is not selected by omitted catalog depth. Trade IDs/taker direction retained; neither mode is raw event-complete flow. | [FZE Membership Terms](https://support.deribit.com/hc/en-us/articles/25944532191645-Deribit-Exchange-Membership-Terms-Deribit-FZE), **version 13 Aug 2026**, page updated **12 Dec 2026**, §2.10 expressly permits personal market/derived-data use; [restricted jurisdictions](https://support.deribit.com/hc/en-us/articles/25944487427741-Restricted-Jurisdictions), **6 Oct 2026**, excludes US access/use. | **Blocked despite the personal-use grant.** Resolve a written US public-data exception and applicable account scope first. Public non-raw channels require no technical account; `raw` requires authentication. Delayed Block RFQ trades can arrive out of sequence; do not turn every late print into a corruption claim. |

**Shared semantic boundary:** metadata is not observation, ACK is not readiness,
current BBO is not complete depth/tape, and recovered state does not repair missing
history. Preserve native decimals, units, source identity and independent clocks.
Do not promote Binance USD-M/OKX aggregate rows to individual fills, equate a batch
with one execution, or substitute USD/USDT/USDC, spot/perpetual or regional venues.

## Technical quotas: documentation, not permission or a workload target

All limits below remain subject to provider changes and applicable aggregate/IP
counting. No live headers, limit endpoint or instrument catalog was fetched for
this document. Costs are request weights where specified, not request counts.

| Venue | Relevant published ceilings and qualifications |
| --- | --- |
| **Kraken** | [Public REST guidance](https://support.kraken.com/articles/206548367-what-are-the-api-rate-limits-) (**1 Oct 2026**): **1 request/s or less**; trades/OHLC IP+pair, other public endpoints IP-counted. [WS introduction](https://docs.kraken.com/exchange/guides/websockets/introduction): approximately **150 connection attempts/rolling 10 min/IP**, ten-minute ban on excess; after maintenance reconnect no faster than five seconds. |
| **Coinbase Advanced** | [Current App WS limits](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-rate-limits): **8 connections/s/IP and 8 unauthenticated messages/s/IP**. [Business page](https://docs.cdp.coinbase.com/coinbase-business/advanced-trade-apis/websocket/websocket-rate-limits) conflicts at **750 connections/s**; use the stricter eight. [REST guide](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/rest-api) gives a **one-second cache, not a request quota**; current public Advanced REST numerical quota was not established. Do not import Exchange limits. |
| **Binance.US** | [REST limits](https://docs.binance.us/#rate-limits-rest): **6,000 weight/min**, raw-request example **61,000/5 min**; operational limits come from `exchangeInfo.rateLimits`. Metadata **20**, single-symbol bookTicker **1**, recent trades **25**, depth **5/25/50/250** for ≤100/500/1000/5000. [WS limits](https://docs.binance.us/#websocket-rate-limits): **5 client-to-server messages/s**, including ping/pong/control; **1,024 streams/connection**, 24-hour lifetime. |
| **Hyperliquid** | [Limits](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/rate-limits-and-user-limits.md): **1,200 REST weight/min/IP**; l2Book **2**, meta/metaAndAssetCtxs **20**. WS **10 connections**, **30 new/min**, **1,000 subscriptions**, **2,000 client messages/min across sockets**, **100 in-flight posts**, per IP. History/recent-trade response items can add weight; trading-action limits are not info quotas. |
| **Binance Global** | [Pinned spot REST](https://github.com/binance/binance-spot-api-docs/blob/bbc11e79619c2f8e864e20f03222d67992ebcce2/rest-api.md): metadata **20**, implemented 5,000-depth bootstrap **250**, recent trades **25**; dynamic IP-weight ceilings. [Spot WS](https://github.com/binance/binance-spot-api-docs/blob/bbc11e79619c2f8e864e20f03222d67992ebcce2/web-socket-streams.md): **5 client messages/s**, **1,024 streams**, **300 attempts/5 min/IP**, 24 hours. [USD-M REST](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data): metadata **1**, depth5/10/20/50 **2**, aggTrades **20**; [USD-M WS](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Connect.md): **10 messages/s**, **1,024 streams**, 24 hours. Spot/futures heartbeat timing differs. |
| **Bybit** | [Pinned rate rules](https://github.com/bybit-exchange/docs/blob/93e148eef9d57f8a1e03cea593e5acc47acba588/docs/v5/rate-limit/rate-limit.mdx): **600 HTTP requests/5 s/IP**, **500 WS connections/5 min**, **1,000 concurrent market-data connections/IP per market class**. [WS guide](https://bybit-exchange.github.io/docs/v5/ws/connect): ≤**21,000 subscription-argument characters**, spot ≤**10 arguments/request**. Geography 403 is not a retry/cooldown invitation. |
| **OKX** | [Instruments](https://www.okx.com/docs-v5/en/#public-data-rest-api-get-instruments): **20/2 s/IP+type**; [books](https://www.okx.com/docs-v5/en/#order-book-trading-market-data-get-order-book): **40/2 s/IP**; [trades](https://www.okx.com/docs-v5/en/#order-book-trading-market-data-get-trades): **100/2 s/IP**. [WS](https://www.okx.com/docs-v5/en/#overview-websocket-connect): **3 connections/s/IP**, **480 subscribe/unsubscribe/login requests/hour/connection**. The 30-connections/channel rule concerns listed private channels, not this public books5 feed. |
| **KuCoin Classic** | [Rate page](https://www.kucoin.com/docs-new/rate-limit-rule-classic), **11 Oct 2026**: public REST **2,000 weight/30 s**, but prose also describes one-second windows—unresolved inconsistency. Partial book **2**, history **3**, public token **10**. WS **800 concurrent/IP**, **100 client messages/10 s/connection**, **100 topics/request**, **400 spot/margin topics/connection**; documented, not implemented here. |
| **Bitget** | [REST guide](https://www.bitget.com/docs/uta/rest-api) / [market catalog](https://www.bitget.com/docs/catalog/market/market-data): **8,000/IP/min overall**, **20/s public-market aggregate** and endpoint-specific limits; do not add endpoint budgets or infer V2/V3 equivalence. [Classic WS](https://www.bitget.com/docs/classic/websocket/intro): **300 attempts/5 min/IP**, **100 concurrent/IP**, **240 subscription requests/hour/connection**, **1,000 channels** (recommended <50). Client limits per five seconds: ping **10**, login **2**, subscribe/unsubscribe **50 each**, not an old blanket 10/s. |
| **Deribit** | [Rate limits](https://docs.deribit.com/articles/rate-limits): ticker/book methods share **1/s sustained, burst 5**, also consuming default non-matching-engine **20/s, burst 100**; subscribe approximately **3.3/s, burst 10**; instruments **1/s, burst 50**. Public unauthenticated counts are per IP. [Usage policy](https://docs.deribit.com/articles/api-usage-policy): **500 channels/subscription**; repeated rate failures can cause bans. |

These are not implemented aggregate budget guarantees. A future authorization must
account for all processes/tabs, metadata, bootstrap, fallback, heartbeat, reconnect
and candle/history calls before I/O. Refusal ends a bounded attempt; no quota
probing, credential creation, IP rotation or alternate-host/geography workaround.

## Strongest conditional human-only path — not a commissioned smoke

**[INFERENCE] Coinbase BTC-USD snapshot-only is the narrowest supported candidate**
after the owner resolves applicable terms/account/state eligibility and separately
authorizes acquisition. Its affirmative self-use data grant is stronger than
Kraken's unresolved custom-application clause. This does **not** commission a public
endpoint smoke, automated reliability qualification or market-backed AI research.

A later decision could name one human viewer, a loopback-only display, one
[public product request](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-product)
and optionally one
[public ticker request](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/get-public-market-trades)
with `limit=1` at least five seconds later: **two REST requests maximum, one attempt
each, 60 seconds total, 1 MiB aggregate ingress**. These are proposed local bounds,
not provider-granted quotas or verified controls. Enforce them during reads, not
after unbounded buffering. Label observations as aging snapshots, not synchronized
live depth/tape. No computed fair value, midpoint/benchmark/composite, portfolio
valuation or analytical study belongs in this narrow first scope.

Keep provider observations out of model inputs, screenshots, telemetry, exports,
logs, browser persistent storage, captures and replay. No external viewers,
public demo or shared tunnel; clear bounded transient state on expiry. This is a
proposed no-application-persistence scope, **not** forensic proof against OS swap,
crash dumps or caches. Coinbase §3.5 means a human display must not be repurposed to
develop, validate, benchmark or operate an automated/AI system. No blanket personal
recording prohibition or universal seven-day Coinbase rule was found; retention
would nevertheless require a separate authorized assessment.

Streaming is a different decision: Coinbase ticker is match-triggered, ticker_batch
has no BBO, and level2 has no documented server-side depth limit. A full initial
snapshot must fit an approved budget or be refused, not truncated and called
synchronized. Resolve Kraken consent, Binance.US complete terms/state or
Hyperliquid hosted-API applicability separately; none is a fallback permission.

## Offline authored targets are not live permission

The [design-reference study](research.md#chosen-milestone-bounded-quote-infrastructure-without-default-network-access)
explains the bounded, presentation-only architecture; its static comparisons do not
qualify live operation or grant provider rights. Phase IV.6 A targets four
**authored-protocol** families only:

- Kraken `spot-v2` BTC/USD: [ticker](https://docs.kraken.com/exchange/api-reference/spot-websocket-v2/ticker.md), explicit `event_trigger=bbo`; not proof of every quantity change.
- Coinbase `advanced-trade` BTC-USD: [ticker](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/ticker.md), match-triggered BBO/context; no independent pool invented from a USD/USDC alias.
- Binance.US `spot-v3`, one explicit USD or USDT identity: [bookTicker](https://github.com/binance-us/binance-us-api-docs/blob/6b62304a9d31ddd70f8112a3afcaca18c871ea88/web-socket-streams.md); retain receive time when source timestamp is absent.
- Hyperliquid `info`, separately selected default perpetual or native spot: [bbo/context protocols](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api/websocket/subscriptions.md); block-triggered nullable sides, independently aged context. Neither reference mid nor mark becomes executable BBO. Existing slow20 book behavior is distinct; implemented fast5 lacked confirmation in the reviewed current subscription page.

Metadata and payloads are authored, not downloaded provider examples or observed
listings. The bounded presentation-only monitor requires an injected transport;
there is **no default provider connection**. It does not replace analytical
book/trade ownership, satisfy rights admission, establish live freshness, or supply
execution evidence. A configured endpoint string is not an authorized request.

## Research integrity and unchanged PR10.1 boundary

Documentation/legal-page retrieval is distinct from market acquisition. A metadata
catalog, public-token POST, provider ping/server-time query, market REST call or
subscription would cross the current zero-market-request boundary, even without
credentials. This admission assessment rests on documentation, not new provider
probes, market requests, tests or gate results.

**Zero network use or absence of application loading is not established across the legal research.**
The generic reader unexpectedly reported automatic headless rendering of
Hyperliquid's app-hosted terms page, including application-shell text. This was
reported as a retrieval-tool issue; subsequent retrieval was nonexecuting and
static. No deliberate market endpoint, wallet or trading action was reported, but
incidental renderer network traffic was not established absent. This uncertainty
is not a clean network-isolation attestation and does not authorize repeating the
visit. The [design-reference evidence boundary](research.md#evidence-and-scope)
applies to the inspected design references, not to this legal-page retrieval.

Other material source qualifications remain visible: Binance.US's current full
legal body was inaccessible; Binance Global's official-CDN PDFs have internal/search
“Draft” titles and were not independently matched to the live HTML attachment;
Bybit's current platform terms exposed only a landing page; nonlocalized OKX legal
URLs redirected to US locale without thereby settling the applicable entity.
Binance spot docs were pinned to `bbc11e79619c2f8e864e20f03222d67992ebcce2`
(11 Dec 2026), Bybit to `93e148eef9d57f8a1e03cea593e5acc47acba588`
(10 Dec 2026), and Binance.US streams to
`6b62304a9d31ddd70f8112a3afcaca18c871ea88`; no latest release was found for those
documentation repositories. These pins stabilize citations, not legal permission.

The existing [PR10 live-admission refusal](../live-market-reliability-pr10/live-admission.md)
stands: no established retention/replay grant, no approved viable storage destination
(the reviewed reserve failed), and no proven aggregate pre-I/O enforcement. Its
conditional capture/disposal limits are neither waived nor automatically applied to
this separately proposed volatile display. **No acquisition, pilot, PR10.1, Phase V,
execution, public distribution of provider data or ordinary `serve --network` is
authorized.** The distribution restriction concerns provider data, not publication
of the software; this assessment grants no additional software or data reuse
rights. Authored infrastructure cannot silently reopen any of those gates.
