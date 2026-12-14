# Venue decision guide: Texas personal display

Reviewed **13–14 December 2026** for one Texas adult's private, noncommercial,
read-only viewing and transient analysis. This is a source-based scope assessment,
not legal advice, acceptance of terms, live qualification or permission for an
assistant to fetch markets. **[INFERENCE]** labels admission judgments rather than
provider rulings. The Phase IV.6 decision in [admission](admission.md) is historical;
its no-provider result is not a categorical ban on public-data viewing.

**Choose the actual service, not the brand.** Trading/account eligibility, public
API access, data-use rights, price and software support are different questions.
No-key does not mean unrestricted; trading ineligibility alone does not decide
anonymous data rights. None of the alternatives below is an automatic fallback.
The [owner guide](README.md) describes implemented scope and unchanged budgets.

## Current operational choice: Gemini US spot only

Gemini's scope below is **spot only**, not the sole supported display option.
The [integrated opt-in launch](README.md#integrated-opt-in-launch-hype-primary-cde-prices-and-funding-reference)
keeps existing venue-specific conditions while separately enabling four-root CDE
prices and manual PerpFinder funding reference; neither is a new native
full-depth perpetual feed or live-qualification result.

**[INFERENCE] Gemini's affirmative public-data grants support this owner's private
US spot display and ordinary transient price/market analysis.** This is stronger
than merely finding an unsigned endpoint; it is not provider approval of this
software or an unconditional zero-fee guarantee.

| Question | Evidence and exact boundary |
| --- | --- |
| Texas | [Official availability](https://www.gemini.com/areas-of-availability/texas-us) expressly includes Texas, USD and MTL #3136. This does not qualify derivatives or every Gemini affiliate's products. |
| Account, key, form | [API Agreement, 12 Oct 2025](https://www.gemini.com/legal/api-agreement) grants a worldwide royalty-free limited API license and expressly says market data needs **no key**. Age 18, legal capacity, applicable law and agreements remain conditions. The API Use Form is requested, not stated as a public-data-license precondition; no account, form submission, signed API service or OEMS arrangement is introduced here. |
| Personal analytics | [Market Data Agreement, 12 Oct 2025](https://www.gemini.com/legal/market-data-agreement) expressly permits personal/internal information and analysis of prices, markets and related financial products. [Trust User Agreement, 7 Dec 2026](https://www.gemini.com/legal/gemini-trust-user-agreement) recognizes public API market data and excepts the API/Data agreements from its proprietary-use restrictions. The data agreements remain subject to applicable User Agreements; account/KYC provisions are not substituted for the specific public-data offer. |
| Fees | The Data Agreement incorporates a fee schedule. Its [market-data fee link](https://www.gemini.com/fees/market-data-fee-schedule) redirected to the generic fees list in the research; the Trust agreement's older link returned 404. **No anonymous market-data fee was identified, but a current zero-fee schedule was not established.** Royalty-free API licensing is not a guarantee against data fees. No paid plan, purchase or fee-bearing entitlement is enabled. Stop and resolve any applicable charge or changed terms rather than accepting it silently. |
| Prohibited versus locally excluded uses | The Data Agreement prohibits financial-product creation/pricing, benchmarks/reference rates/indexes, falsifying/modifying native data and dissemination absent the applicable agreement. Preserve original values and distinguish private calculated studies. This phase additionally excludes AI/model inputs, benchmark work, execution, accounts, OEMS services and all distribution. These local exclusions are not an invented blanket Gemini ban on every private calculation or every AI use. |
| Recording/media | The agreement affirmatively permits receiving, downloading, storing and copying for Permitted Use. **The display profile nevertheless does not record or export.** Public screenshots, video, dashboards, fixtures and data/derived-feed dissemination are not authorized by personal viewing; attribution alone is insufficient. Ask [bizdev@gemini.com](mailto:bizdev@gemini.com) about a separate redistribution agreement if that scope is ever wanted. |

### Supported display contract, not an observation claim

- Explicit opt-in: `--authorized-venue gemini --primary gemini:ws-v1:spot:BTCUSD
  --confirm-personal-display`. Use the [complete launch](README.md#gemini-us-spot-personal-display).
  Gemini is not ordinary auto-discovery and does not change the authored four-venue,
  twelve-watch default. No Artemis/perpetual product is admitted by this switch.
- [Symbol list](https://docs.gemini.com/trading/rest-api/market-data/list-symbols.md)
  supplies candidates; [symbol details](https://docs.gemini.com/trading/rest-api/market-data/get-symbol-details.md)
  must verify the exact **uppercase** native symbol, spot type, currencies,
  increments and listing status. Startup verifies BTCUSD/ETHUSD/SOLUSD only when
  listed, plus an exact requested primary. Other listed candidates require an
  explicit one-symbol verification; no guessed base asset or catalog-wide detail
  fanout. Verification adds metadata, not a watch, selection or subscription.
- [Current streams](https://docs.gemini.com/websocket/streams.md) and
  [AsyncAPI contract](https://developer.gemini.com/specs/asyncapi/websocket.yaml):
  exact socket `wss://ws.gemini.com`, no query. Lowercase topics use JSON
  `{"id":"1","method":"SUBSCRIBE","params":["btcusd@bookTicker"]}`;
  `{"id":"1","status":200}` acknowledges subscription, not fresh data.
  One shared quote connection carries watched `@bookTicker` topics. Selected
  analytics use separate `@depth20` and `@trade` connections/topics. Rejection is
  terminal, not a reason to change host, key or product.
- Depth20 is a **one-second top-20 replacement** view, not full depth, delta
  reconstruction or event-complete order flow. Trade prints are separate from BBO;
  BBO supplies no invented last, funding, mark, oracle or open interest. Source
  nanosecond times, local receipt and monotonic freshness remain distinct. An ACK,
  control frame, current quote or candle cannot certify book/tape completeness.
- [Spot candles](https://docs.gemini.com/trading/rest-api/market-data/list-candles.md)
  support **1m, 5m, 15m, 30m, 1h, 6h** at
  `/v2/candles/{UPPERCASE}/{interval}`. No synthetic unsupported interval, derivative
  candle substitution or filling replay gaps with current data.
- Published public REST ceiling: **120 requests/minute**. The display paces Gemini
  REST starts at least **one second apart**, under the same shared transport and
  absolute session budget as metadata, quotes and analytics. That local pacing
  is not an IP-wide guarantee; no exhaustive public WS quota was established.
  Keep the five-second freshness boundary, independent channel health and terminal
  refusal/expiry handling. No live listing, liquidity, latency or uptime is claimed.

## Priority exchange comparisons

The decisions below are **[INFERENCE]** for this exact Texas/no-account/custom
viewer scope, not universal findings that viewing a venue's prices is illegal.
Existing adapter descriptions summarize the historical audit, not newly observed
feeds. Technical changes do not themselves change rights.

| Service | Actual grant or restriction; legitimate next step | Public protocol and quality boundary |
| --- | --- | --- |
| **Binance Global spot** | [Dedicated data-only hosts](https://developers.binance.com/en/docs/products/spot/faqs/market_data_only) explicitly need no authentication. [Global terms](https://bin.bnbstatic.com/static/cms/cg08ou2ak0tn7mcplvfg/file/f7c3c8a8fbda48eaa272ff503b8c2e54c6c98ad4f0f2a1e5da3667af5962c7de.pdf) grant conditional personal/internal IP use, but eligibility incorporates the [US prohibited-country list](https://bin.bnbstatic.com/static/cms/cg08ou2ak0tn7mcplvfg/file/2dead3dd5d9bccb32694e2f0fe5c7f2c6b583e7a6f851296edef7088340e6df5.pdf). **Hold:** seek authoritative US/Texas data-only applicability for the dedicated service, not a trading account. PDFs are official-CDN documents with “Draft” provenance concerns; their relationship to current operative HTML was not independently matched. | Deliberate `data-api.binance.vision` / `data-stream.binance.vision` spot service, not a workaround. [Spot WS](https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-streams.md) has BBO, individual trades and diff depth; the audited verified spot mode bridges a 5,000-level REST snapshot. Streaming-only top-N mode is weaker. |
| **Binance Global USD-M** | Public futures documentation is not a US data-use exception. **Hold separately from spot**; request exact USD-M data rights. Do not transfer spot host permission or invent a futures Vision host. | Separate [USD-M interface](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/general-info); current routing needs a documentation refresh before new work. Audited `usdm-v1` uses top-N replacements and aggregate `aggTrade`, not individual-print completeness. |
| **Binance Vision historical** | [Dataset Terms, 26 Aug 2026](https://github.com/binance/binance-public-data/blob/master/TERMS_AND_CONDITIONS.md) expressly grant free access and **CC BY-NC-SA 4.0**, including personal historical backtesting and noncommercial research. This is a real improvement over “no data grant found.” Clarify incorporated Global geographic terms, covered datasets and the tension between CC rights and enumerated uses before acquisition. | Historical archives, not a live-feed license. Attribution/share-alike and third-party-source conditions apply to covered derivatives/publication. No archive downloaded; no permission to record arbitrary live streams or perform every AI use follows. |
| **Binance.US spot** | [State page](https://support.binance.us/en/articles/9842798-list-of-supported-and-unsupported-states-and-regions) excludes Texas **registration/verification**; that alone is not an anonymous-data ban. [Current terms](https://www.binance.us/terms-of-use) include custom API applications, but the complete linked December legal PDF remained inaccessible. **Hold:** obtain it and an unsupported-state/noncustomer data-use answer. [Free history offer](https://support.binance.us/en/articles/9843310-introducing-historical-market-data-from-binance-us-download-for-free) addresses customers, not a clear Texas exception. | [Public `NONE` methods](https://docs.binance.us/) need no key; other `MARKET_DATA` methods may. Audited US depth5/10/20 replacements and individual `@trade` are distinct from documented diff reconstruction and Global feeds. Explicit USD versus USDT identity; no aliases. |
| **Bybit spot/linear** | [Integration guidance](https://bybit-exchange.github.io/docs/v5/guide) expressly restricts **US API IPs**, beyond trading onboarding. [API Terms](https://www.bybit.com/common-static/compliance/legal/BYBIT/df1923006718fbba8ba70d7d762b9866.pdf) also restrict replacement clients and availability/performance benchmarking, and do not grant content IP rights. **Blocked on specific API terms:** ask for an actual US data-service exception; no VPN/regional-host retry. | [Public WS](https://bybit-exchange.github.io/docs/v5/ws/connect) needs no authentication. [Book](https://bybit-exchange.github.io/docs/v5/websocket/public/orderbook): depth1 replacements, deeper deltas, `u=1` reset; `u`/`seq` are not promised contiguous loss counters. RPI liquidity excluded. Trade batches retain individual IDs. [Changelog](https://bybit-exchange.github.io/docs/changelog/v5) records November Tokyo migration, not a diagnosis of local feed delays. |
| **OKX international** | [API Agreement](https://www.okx.com/en-us/help/okx-api-agreement) expressly governs no-account public data; §9.4 limits use to personal noncommercial trading/account management. [US disclosures](https://www.okx.com/en-us/help/us-risk-and-compliance-disclosures) prohibit foreign-affiliate services. **Hold:** no independent data-only exception established; international swaps do not become US spot. | Audited international `books5` replacements lack continuous-depth proof; `trades` may aggregate executions. Contract units/`ctVal` must survive normalization. |
| **Distinct OKX US spot** | [Texas announcement](https://www.okx.com/en-us/learn/okx-available-in-texas) and [US licenses](https://www.okx.com/en-us/help/us-licenses) establish September Texas availability, not a geographic workaround. **Concrete candidate, not enabled:** ask OKX INC. whether the API Agreement covers an independent **nontrading** no-account viewer/analytics purpose. §9.4 anticipates nonusers; do not invent mandatory account opening. | [Regional guide](https://app.okx.com/docs-v5/en/) specifies `us.okx.com` and `wsus.okx.com`, unauthenticated public modules, `books5`, BBO, and separate incremental `books`. Faster 10ms depth modes require VIP4+/login. `trades-all` is a distinct business-channel contract, not the existing aggregate tape. New regional identity/catalog work is required. |
| **Bitget spot/futures** | [General Terms](https://www.bitget.com/support/articles/360014944032-terms-of-use) include APIs and quotation services in the US-excluded Platform. Personal/internal IP permission remains conditional. [API Terms](https://www.bitget.com/support/articles/12560603797947) independently restrict data derivatives, replacement UX and monitoring. **Blocked:** an exception must address geography and those uses, not merely provide a read-only key. | [Public WS](https://www.bitget.com/docs/classic/websocket/intro) needs no login. Audited V2 `books5` is replacement depth. [Futures depth](https://www.bitget.com/docs/classic/websocket/contract/public/Order-Book-Channel) now documents `pseq` for incremental `books`, but says zero for partial books; its example conflicts. Do not upgrade books5 continuity or silently migrate to V3/UTA. Futures sizes remain base units. |
| **Deribit inverse perps** | [Membership §2.10](https://support.deribit.com/hc/en-us/articles/25944532191645-Deribit-Exchange-Membership-Terms-Deribit-FZE) affirmatively permits **personal market and derived data**; [usage policy](https://docs.deribit.com/articles/api-usage-policy) expressly recognizes accountless market data. [Jurisdiction policy](https://support.deribit.com/hc/en-us/articles/25944487427741-Restricted-Jurisdictions) broadly excludes US platform/services access. **Best offshore clarification lead:** ask [info@deribit.com](mailto:info@deribit.com) whether the anonymous data service is independently US-eligible. | Audited grouped depth20/100ms is replacement depth. [Ungrouped book](https://docs.deribit.com/subscriptions/orderbook/bookinstrument_nameinterval) separately offers predecessor-linked deltas; authenticated `raw` is now documented as 1ms aggregation, not event-complete flow. USD amounts, contract size and coin settlement are distinct. |
| **KuCoin Classic / UTA** | [Terms](https://www.kucoin.com/legal/terms-of-use) cover quotations, require registration for Services, exclude US-resident Users and require permission for systematic collection. **Hold:** ask for anonymous US public-data applicability and article 91 clarification; no API-specific IP prohibition was independently established. Futures account conditions alone do not answer this question. | Classic public WS uses an anonymous token bootstrap, itself provider access. Audited adapter is **spot REST only**, replacement depth/recent history, not continuous tape. [Changelog](https://www.kucoin.com/docs-new/change-log): UTA full REST book became public in November; December WS changes can suppress reverted in-window changes. Neither upgrades the Classic adapter nor proves event-complete flow. |

### Published quotas: not permission, targets or extra local allowance

Aggregate across clients/IPs as applicable; bootstrap, reconnect, heartbeats and
history count. Provider limits change. Unknown is not unlimited.

| Service | Relevant documented ceiling / qualification |
| --- | --- |
| Binance Global spot | [WS](https://github.com/binance/binance-spot-api-docs/blob/master/web-socket-streams.md): 5 client messages/s including ping/pong/control, 1,024 streams, 300 connection attempts/5min/IP, 24h sessions. [REST](https://github.com/binance/binance-spot-api-docs/blob/master/rest-api.md): dynamic IP weights; metadata 20, depth5000 250, recent trades 25. Refresh USD-M routing/limits independently. |
| Binance.US | [Limits](https://docs.binance.us/#rate-limits-rest): 6,000 weight/min, 61,000 raw requests/5min; metadata 20, recent trades 25, depth weight 5/25/50/250 by depth tier. WS 5 client messages/s, 1,024 streams, 24h sessions. |
| Bybit | [Rate rules](https://bybit-exchange.github.io/docs/v5/rate-limit): 600 HTTP/5s/IP, 500 WS connections/5min, 1,000 concurrent market sockets per class/IP; spot ≤10 subscription arguments/request. |
| OKX | [Regional guide](https://app.okx.com/docs-v5/en/): instruments 20/2s/IP+type, books 40/2s/IP, trades 100/2s/IP; 3 WS connections/s/IP, 480 subscription/unsubscription/login requests/hour/connection. Public cache responses can arrive older than prior requests. |
| Bitget | [REST](https://www.bitget.com/docs/uta/rest-api): 8,000/IP/min overall, 20/s public aggregate plus endpoint limits. [WS](https://www.bitget.com/docs/classic/websocket/intro): 300 attempts/5min/IP, 100 concurrent, 240 subscription requests/hour/connection; five-second client limits ping 10, login 2, subscribe/unsubscribe 50 each. |
| Deribit | [Rate limits](https://docs.deribit.com/articles/rate-limits): ticker/book 1/s burst5, also consuming default 20/s burst100 pool; instruments 1/s burst50; subscribe ≈3.3/s burst10. Anonymous counts per IP; 500 channels/subscription. |
| KuCoin | [Classic rules](https://www.kucoin.com/docs-new/rate-limit-rule-classic): public 2,000 weight/30s conflicts with one-second-window prose; do not infer 2,000 requests/s. WS 800 concurrent/IP, 100 client messages/10s/connection, 100 topics/request, 400 spot topics/connection. [UTA limits](https://www.kucoin.com/docs-new/rate-limit-rule-uta) are separate. |

**Recording and media:** Deribit explicitly permits personal derivation but requires
approval for nonpersonal publication/forwarding; no blanket personal-recording ban
was established there. KuCoin's systematic-collection restriction is affirmative.
Bybit/Bitget replacement-client, monitoring and data-use restrictions need their own
resolution, not just storage disabled. OKX requires written consent for third-party
display/publication even when free; its AI restriction specifically targets
commercialized/third-party AI, not all private AI. Binance live-data publication and
retention rights remain unresolved; Vision's archive license cannot be transferred
to live recording or Binance.US. This project permits none of these captures,
public-media uses or model inputs through the display profile.

## Domestic derivatives: product facts and narrow opt-in

| Route | Rights/access decision | Quality, quotas and next work |
| --- | --- | --- |
| **Coinbase CDE through Advanced** | [Advanced public endpoints](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-endpoints) expressly include **US futures, no JWT required**. [Market Data Terms](https://www.coinbase.com/legal/market_data) name CDE and grant conditional personal/research self-use; no trading-account prerequisite was established for public methods. Separate `--coinbase-us-perps` opt-in requires Coinbase authorization; not provider approval. | Only verified **BIP/ETP/SLP/XPP**, genuine ticker prices, no assumed quantities or analytics. No INTX. [WS limits](https://docs.cdp.coinbase.com/coinbase-app/advanced-trade-apis/websocket/websocket-rate-limits): 8 connections/s/IP and 8 unauthenticated messages/s/IP; REST one-second cache is not a numerical quota. Ticker is match-triggered, not complete BBO history. |
| **Kraken US retail via Bitnomial** | [US perps support](https://support.kraken.com/articles/us-perpetual-futures) says products are **Bitnomial-listed**, not Kraken international. [Global Terms §§8–9](https://www.kraken.com/legal/global-terms) permit own-benefit use but restrict automation/custom apps without consent; upstream rights remain separate. Ask [marketdata@kraken.com](mailto:marketdata@kraken.com) for the exact approved public-client route. | No anonymous retail Kraken derivative WS feed established. [December developer launch](https://docs.kraken.com/exchange/changelog) is explicitly market-maker-only; onboarded SBE/FIX is not spot-v2 or retail JSON WS. Public instrument metadata alone is not a book/tape entitlement. |
| **Kraken international** | Separate [regional eligibility](https://support.kraken.com/articles/360023786632-kraken-derivatives-eligibility) and hosted-data rights; no Texas data-only exception established. Neither an omission in one exclusion list nor US brokerage availability settles it. | [Changelog](https://docs.kraken.com/exchange/changelog) deprecates international Futures WS v1 in November, retiring March 2027 for Unified WS. Migration is not US access permission or native Bitnomial connectivity. |
| **Direct Bitnomial** | [Public Internet APIs](https://bitnomial.com/exchange/docs/api/overview) do not require DMA. [Terms](https://bitnomial.com/terms) affirm personal informational/noncommercial unaltered use, but separately restrict automated extraction, copying/storage and derivatives. **Concrete clarification candidate:** ask [help@exchange.bitnomial.com](mailto:help@exchange.bitnomial.com) to reconcile these clauses for the documented custom REST/WS client; geography/account opening is not the identified blocker. | [REST](https://bitnomial.com/exchange/docs/api/rest/overview): 200 requests/5min, 403 on excess; counting key not established. [JSON WS](https://bitnomial.com/exchange/docs/api/websocket/overview/) needs subscription within 10s, with exact channel/symbol scope. Snapshot readiness can wait for reconciliation. Ack IDs may repeat, gap or arrive out of order; they are not binary feed sequence IDs. No WS quota or lossless JSON-tape guarantee established. Index/benchmark rights are separate from native BBO. |
| **Crypto.com / CDNA US perps** | [October US launch](https://crypto.com/en/company-news/ogcom-and-cryptocom-expand-derivatives-offering-with-launch-of-regulated-crypto-perpetuals-for-the-us-market) is a real domestic product. [DCM-margined preview docs](https://exchange-developer.crypto.com/dcm-margined/v1/docs/api/rest-common-api-reference) document public no-key methods. Exact free personal analytics terms remain unresolved; do not borrow the separate Predictions data license or international Exchange terms. | Separate `dcm-margined` source; documented public REST 100/s/method/IP and market WS 100 requests/s are ceilings. REST depth≤50 is sampled, not proven continuous book reconstruction; WS host alone is not a complete parser contract. |
| **CME / broker displays** | [Realtime API](https://www.cmegroup.com/market-data/real-time-futures-and-options-data-api.html) is licensed/paid: advertised $0.50/GB plus applicable ILA fees. Broker UI promotions do not grant independent anonymous API rights. | 500ms-conflated BBO/trades/stats, not event-complete depth. Spot-Quoted Futures are not proof of a free non-expiring feed. |

### CDE lifecycle correction: resolved rules, unresolved wire mapping

The four roots **BIP / ETP / SLP / XPP** became genuinely **non-expiring on
17 June 2026**, under [Notice 26-28](https://assets.ctfassets.net/k3n74unfin40/0qka4hbJqLWnLmJAV9LQk/3e66fbcfc17f3a840314c051d15eee2b/CDE_Market_Notice_26-28_Perp_Style_Futures_Expiry_Change.pdf)
and [self-certification 2026-42](https://www.cftc.gov/filings/orgrules/rules0617266784.pdf).
Their former five-year maturity explains stale help text; it is not their current
economic expiry. [Notice 26-34](https://assets.ctfassets.net/k3n74unfin40/6swisRawwrGbLyzYloacJD/f49c88a52c92d783ff4b7f0b5fd7b72b/CDE_Market_Notice_26-34_Perp_Futures_Reference_Expiration_Date_Update.pdf)
sets **30 December 2089** as an operational reference date from September 11,
with **symbols/product codes unchanged**, not a new economic maturity. Ordinary
dated futures remain dated; the [October six-index conversion](https://assets.ctfassets.net/k3n74unfin40/2sRoZMeIy9pkFuSqCO2hTD/504ebb20d57091e0795bcb74630bbfd7/CDE_Market_Notice_26-38_Perp_Style_Futures_Expiry_Change.pdf)
is a separate class, not a universal rule for CDE.

[Contract specifications](https://help.coinbase.com/en/derivatives/perpetual-style-futures/contract-specifications)
establish 0.01 BTC / 0.10 ETH / 5 SOL / 500 XRP per contract and USD cash-settled
economics. They **do not establish Advanced WS quantity encoding**. Its book,
trade, BBO-size and volume fields still need contract-versus-underlying mappings;
do not multiply every raw size by the rule multiplier. Advanced metadata uses
`FUTURE` and top-level `FCM`, not an invented `CDE` enum. Exact full public IDs,
post-conversion serialization and funding/OI units remain unconfirmed by static
examples. Native FIX/UDP context exists but is not an anonymous Advanced funding
channel. The opt-in therefore admits **prices only**: ticker bid/ask, exact
mid/spread and last if supplied. It refuses quantity/volume interpretation,
individual tape, analytical depth, context, candles and primary selection.
No current listing or successful market request is claimed.

[Public product metadata](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/public/list-public-products)
uses the existing Advanced host with `product_type=FUTURE`; a filter alone does
not establish admission. Require verified four-root CDE identity and compatible
US `FCM` metadata, never INTX or a generic `-CDE` suffix alone.
Preserve the exact uppercase native ID in
`coinbase:advanced-cde:perpetual:<opaque-uppercase-native-product-id>`.
[Prime's official example](https://docs.cdp.coinbase.com/prime/concepts/trading/trading-derivatives),
`BIP-20DEC30-CDE`, is not a current Advanced catalog claim; no code synthesizes
ETP/SLP/XPP IDs or rewrites date suffixes. Only the first eligible BIP is an
additional starter when opted in; default authored fixtures remain unchanged.
The [CDE notices](https://www.coinbase.com/derivatives/market-notices) establish
lifecycle separately from Advanced's
[ticker schema](https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/websocket/ticker),
which does not specify CDE-specific quantity units. Neither establishes current
Advanced listings or provider approval.

Coinbase's data grant does **not** cover third-party data/derived-chart dissemination,
benchmarks/fair-value/valuation uses or AI/automated-system development and operation.
No blanket personal-recording prohibition or universal seven-day retention limit
was found; this project's capture refusal nevertheless remains. Direct Bitnomial's
storage/derivative restrictions need resolution; Kraken's upstream terms also
matter. None of these alternatives authorizes recording or public media here.

## Independent delivery and supplementary data

These are separate providers, not alternate hosts for a denied exchange. No free,
anonymous independent substitute for qualified native event-complete perp depth
and prints was established. Secondary reference values cannot repair native book
freshness or be presented as executable quotes.

| Provider | Auth, cost, useful coverage | Rights, quality and legitimate next step |
| --- | --- | --- |
| **Hydromancer live** | [Pricing](https://hydromancer.xyz/pricing): $300/$1,200/$2,500 monthly tiers; provider token required. Selected HyperCore BBO/L2/L4/trades/context; heavy all-market feeds are add-ons. | [Terms](https://hydromancer.xyz/terms) permit data in own products/operations, not standalone redistribution without consent. Reservoir's CC license is **not live-feed licensing**. [Recovery](https://hydromancer.xyz/docs/websocket/session-management-and-reconnection.md): connection-local sequences, cursor/gap handling; BBO/L2 snapshots/context are live-only, not universally replayable. Paid/authenticated scope excluded; clarify retention/media/AI separately. |
| **Bitquery Hyperliquid** | [Plans](https://bitquery.io/pricing): token required; Personal $49/month is query-only, streaming starts Pro $99. Seven-day trial has only 17 total stream-minutes, not a sustainable free feed. Limits 30/90/240 requests/min by tier. | [API terms](https://bitquery.io/terms-of-service) allow internal reports/products subject to service-order scope; Personal is noncommercial. Resolve self-service applicability and retention/republication. Indexed maker/taker rows can share trade IDs; snapshots and candle precision differ from native events. Separate Data Store/MCP offerings do not confer universal API/AI rights. |
| **Tardis** | [Historical coverage](https://docs.tardis.dev/historical-data-details/hyperliquid) and limited free samples; normal history requires entitlement. [Free realtime normalization](https://docs.tardis.dev/tardis-machine/streaming-real-time-data) connects **the user's machine directly to venues**. | [License](https://docs.tardis.dev/legal/terms-of-service) affirmatively permits personal research/storage and bounded non-reconstructible derived publication; raw redistribution prohibited. General internal AI grant has an explicit **Coinbase exclusion**. Not independent live delivery or an upstream geography/rights workaround; a `book_snapshot_25` file can originate from only five levels. |
| **Coin Metrics Community** | [Community API](https://docs.coinmetrics.io/packages/coin-metrics-community-data), no key; 10 requests/6s/IP; limited network/market/reference data. | Explicit **CC BY-NC 4.0** is the clearest free noncommercial storage/adaptation/attributed-sharing lead. Only the Community subset; not native executable perps or a commercial/model-provider sublicense. |
| **PerpFinder, independent supplier** | [Public API](https://perpfinder.com/docs/api): free/no key; funding/OI 40/min/IP. `--perpfinder` enables only manual funding comparison for the selected verified HL default perpetual, with a **30-second cooldown** and existing shared budget. | [Numerical-data license](https://perpfinder.com/terms) expressly permits free numerical display/republication with linked **[Data: PerpFinder](https://perpfinder.com)** credit. Aggregated reference only, not native exchange coverage or direct offshore access. Preserve quality, actual intervals and supplied times; no invented coverage or native freshness. No capture/export is enabled by this grant. |
| **DEX Screener** | [Reference](https://docs.dexscreener.com/api/reference): public spot-pool summaries, not perp tape/depth; 60/min for reviewed profile/meta routes. Pair-route numerical quota was not independently established. | [API terms](https://docs.dexscreener.com/api/api-terms-and-conditions) grant API use, including noncommercial; competing services/unauthorized third-party access restricted. Clarify persistence/raw redistribution/AI rather than assuming an unlimited data license. |
| **DefiLlama / CoinLore / Sharpe** | [DefiLlama](https://api-docs.defillama.com/) provides free reference/context endpoints, no reliable free numerical quota established. [CoinLore](https://www.coinlore.com/cryptocurrency-data-api) is no-key, roughly 1/s, slow reference data. [Sharpe](https://docs.sharpe.ai/authentication.md) is now paid/authenticated, not the old free offer. | [DefiLlama terms](https://defillama.com/terms) allow personal access but restrict copying/mirroring/republication; clarify derived persistence. CoinLore's API grant conflicts with [site automation/copying terms](https://coinlore.com/terms-of-use). Neither unresolved contract should become an implicit fallback. |

PerpFinder's [published numerical-data terms](https://perpfinder.com/terms)
grant use of its numbers with linked attribution; its
[API documentation](https://perpfinder.com/docs/api) describes aggregated funding
rather than native exchange depth or an entitlement to an upstream venue feed.
The implemented request is backend-only through controlled HTTP authority:
`https://perpfinder.com/api/data/funding-rates?asset=BTC&limit=1` is the route
shape, with `BTC` replaced only by the selected verified exact HL default base
ticker, not an alias or a browser-supplied asset. No startup/polling request,
automatic retry, bulk coverage discovery, additional native adapter or watch is
introduced. Supplier `updated_at`, quality and interval age are not venue-event
timestamps, native HL funding or proof of current coverage. Missing/raw rates
remain distinct from supplied one-hour-normalized rates; no guessed
annualization or payment countdown. Refusal, expiry and limits still stop access.
The broader reviewed GMX/OI/slippage offerings are **not** enabled by this option;
upstream sublicensing diligence remains relevant to any future public product.

## Public-chain architectures and HIP-3

A blockchain's public state does not license a hosted RPC service, compiled
provider database, third-party oracle/index or frontend. HyperEVM receipts are not
a complete HyperCore order stream; AMM swaps do not become a central-limit book.

| Choice | Actual constraint / next step |
| --- | --- |
| Local Hyperliquid non-validator | [Official node](https://github.com/hyperliquid-dex/node) reference: **16 vCPU, 128 GB RAM, 500 GB SSD**, about 100 GB/day default logs. Not a 2-core/8-GiB design. Local Info lacks built-in WS/history and does not support `l2Book`; streaming requires node-output interpretation/relay, not a hostname swap. |
| Remote filtered consumer | **[INFERENCE]** Exact-market bounded provider/relay consumption is plausible on a small machine, not measured capacity. Preserve provider identity, snapshot/height alignment, gaps, replay age and bounded queues. No whole-chain/all-wallet mirror. |
| Foundation non-validator peering | [Requirements](https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/nodes/foundation-non-validating-node): 10,000 HYPE stake, maker Tier 1 and discretionary legal/access criteria. Outside read-only/no-account/no-trading scope. |
| HIP-3 generic builders | [HIP-3](https://hyperliquid.gitbook.io/hyperliquid-docs/hyperliquid-improvement-proposals-hips/hip-3-builder-deployed-perpetuals) delegates specifications to deployers. Collateral does not establish quote denomination, quantity multiplier, payoff or lifecycle. Generic builder normalization remains fail-closed. |
| XYZ / Kinetiq | [XYZ specs](https://docs.trade.xyz/perpetuals) describe USD-denominated, USDC-settled no-FX quanto products, but FX/inverse/scaled exceptions need exact review. [Kinetiq BVIV](https://markets.xyz/docs/bviv-volmex-bitcoin-implied-volatility-index) is volatility points, **1 USDC per point per contract**, not BTC/USD spot. Exact versioned specifications could support separate future work, not blanket builder admission. |
| Other builders | [Entropy equity specs](https://docs.entropy.io/market-types/equity-perpetuals.md) add USD evidence but [US restrictions](https://docs.entropy.io/legal-and-disclaimers/restricted-jurisdictions.md) remain. [Paragon](https://docs.paragon.trade/resources/specifications.md) has unresolved notional-unit/P&L consistency and [US exclusions](https://docs.paragon.trade/legal/terms_of_use.md). [Felix](https://usefelix.gitbook.io/perps/getting-started/flx-hip-3-sunset-guide.md) and [Ventuals](https://docs.ventuals.com/) publish sunset notices; old specs are not current listings. Ventuals USDH settlement disproves a universal USDC assumption. [Stratium](https://docs.stratium.xyz/hip-3-perpetuals/contract-specifications) defers exact specs until launch. |

Any future builder record must bind namespace/symbol, lifecycle, underlying unit,
quote, size/multiplier, payoff, settlement/collateral token, FX convention, oracle,
funding and source rights. A familiar ticker is not contract equivalence or an
independent execution venue. None of this enables builders in the current display.

## Other native alternatives and next decisions

| Alternative | Source-based disposition |
| --- | --- |
| dYdX hosted indexer | [Operator terms](https://dydx.trade/terms) expressly cover subdomains, restrict US perpetual services and automated monitoring. [Public protocol](https://docs.dydx.xyz/interaction/data/watch-orderbook) is real, but no canonical global book offset is promised and books may cross. **Do not admit that host** without a data-only exception; separate chain/software rights are not its hosted-service license. [HTTP limits](https://docs.dydx.xyz/concepts/trading/limits/rate-limits): 100/10s/IP, not unlimited public use. |
| Drift / Velocity | Current Drift docs redirect to Velocity; [terms](https://docs.velocity.exchange/protocol/legal-and-regulations/terms-of-use) include APIs and US perp-related-service restrictions. [DLOB](https://docs.velocity.exchange/developers/ecosystem-builders/orderbook-and-ws) distinguishes resting, virtual-AMM and indicative liquidity and announces migration; Data API orderbook WS is unimplemented. **Hold operator identity/rights/schema**, not a categorical ban on public-chain viewing. Gateway limits are undocumented. |
| Lighter / Orderly / native GMX | [Lighter](https://lighter.xyz/terms) explicitly includes APIs in US-excluded Services; [Orderly](https://orderly.network/docs/introduction/terms-of-service) prohibits US service/IP access. [GMX interface terms](https://gmx.io/terms-and-conditions) exclude US users; applicability to independent data gateways is unresolved, not a universal chain-data ban. PerpFinder's separately licensed GMX context is a different product. |
| Gemini perpetuals / Artemis | [Artemis agreement](https://www.gemini.com/artemis/legal/user-agreement) includes public data and a personal worldwide data license, but platform-access/Exchange User geography requires separate reconciliation. Do not reject all public data solely from trading eligibility, or extend US **spot** admission to swaps. Fee-schedule uncertainty also survives. No derivatives implementation or access is enabled here. |

**Legitimate sequence:** use the specific existing grants for their actual scope;
resolve the named contract/purpose/fee questions through official documentation or
an owner-directed inquiry; commission separate product work only where warranted.
Recheck mutable terms, schemas and quotas before later authorized acquisition.
No credential creation, paid trial, account onboarding, proxies, alternate geography,
refusal retries, archive downloads or market probes are needed to clarify rights.

**Evidence limits:** this guide consolidates static research, not successful
connections, listings or live results. Earlier research reported incidental reader
rendering fallbacks; it is not a clean network-isolation attestation. Inaccessible
legal bodies, contradictory quota/schema examples and historical adapter limits
remain explicit rather than being filled from live payloads. Existing tests/CI,
qualification evidence, capture gates and the ordinary financial paths are unchanged.
