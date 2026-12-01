# PR5 independent accounting reconstruction

## Disposition and evidence boundary

**Accept the bounded synthetic accounting/restart qualification, not release or venue readiness.** The corrected independent oracle records **600 prepare checks and 140 restart checks, zero differences in either phase**, across ten separately populated families and two real server-process lifetimes. Prepare made 388 owner-scoped loopback HTTP requests; restart made 113. The local service uses session/generation fences; this is not a credentialed-login or authentication claim. These are retained qualification results inspected for this review, not checks rerun by this document's author. No tests, gates, formatters or services were run to write this report.

**Initial collection presentation:** App-js SHA256 `55cafd676f18a4c5281d7c14cf74cd849b506aa0decec9657995b35328ccfc99`, based on `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc`. This identifies the initial financial scenes, not a subsequently repaired presentation bundle. Native accounting and the retained oracle evidence are unchanged by the subsequent presentation-only repairs; those repairs require their own presentation evidence. Accounting authority remains native Python; this report does not attribute existing financial engines to PR5. The [PR1 preservation boundary](../terminal-b2-pr1/decision.md) and [PR4 handoff](../terminal-b2-pr4/handoff.md) prohibit turning market progress, a recovered feed or an event selection into accounting recovery.

Evidence inspected: corrected oracle preparation/restart public summaries; selected private preparation configuration, fills, funding, liquidation and archive fields; and original financial-journey decoded receipts. Private identifiers, local addresses, database locations and media are intentionally omitted. The public summaries contain expected/actual values, family outcomes and the two clock reconciliations. The financial-journey manifest explicitly disclaims independent reconciliation and restart durability: its **45 initial-collection frames** belong to the asset above and are a different observation population, not 45 additional oracle families or evidence of later presentation repairs.

### What is independent

- Financial expectations use separately expressed Decimal arithmetic over exact configuration, quantities, price levels, fees, marks and dated funding assumptions. The calculations below expose those inputs and equations rather than treating a native P&L label as its own proof.
- `RecordingReader` is shared for verified source decoding. This is **not** an independently implemented wire decoder, venue adapter, recorder or market-data reducer. Agreement therefore cannot exclude a defect shared by that decoding boundary.
- The corrected oracle checks bounded native HTTP populations, with each of its populated families fitting the requested 100-record windows. It compares retained snapshots/archives across process restart. This is stronger than closing a tab but not a power-loss, corrupted-store or every-version migration test.
- The operator performed the restart; qualification checks listener ownership, process lifetime and disappearance of the earlier session identities. Prepare deliberately retained one owner; restart reports zero retained owners. A second browser document alone would not establish this evidence.

The original PR3 recording identity ends in SHA256 `daf20332613f44d7323e213dbbb7c4ec7ff239bb31e962c78bddf77a5a6c9398`; it contains **1,744 deliveries**, verified in both phases. The continuity case opens at **D582**, retains accounting at **D874**, and observes market **D882**. Do not substitute PR3's historical visual cut D1672/1744 for this financial cut. The other nine oracle families use the synthetic demo, not that recording. Original source provenance and receive/exchange-clock construction are described in [PR3 populations](../terminal-b2-pr3/populations.md).

## Ten-family outcome table

Each row occurs once in prepare and once in restart. Counts are orders / fills / funding payments / protective liquidations. “Preserved” means the corresponding retained outcome is present in the successful restart qualification, not a newly executed order after restart.

| Family | Counts | Exact observed outcome | Disposition |
|---|---|---|---|
| Spot buy/sell (`spot_roundtrip`) | 2 / 2 / 0 / 0 | BTC remaining `0.01`; USD basis `600.61001`, realized P&L `-1.22`, unrealized `-0.62001`; cash `999398.16999` | Reconstructed; preserved |
| Unknown fee (`unknown_fee`) | 1 / 0 / 0 / 0 | `unknown_fees`, `ioc_remainder_cancelled`; USD free balance unchanged `1000000` | Correct refusal, not zero-fee execution; preserved |
| Explicit zero fee (`zero_fee`) | 1 / 1 / 0 / 0 | BTC `0.02`; fee `0`; USD basis `1200.02`, unrealized `-0.04`, cash `998799.98` | Known zero distinct from absent schedule; preserved |
| Unknown initial basis (`unknown_basis`) | 1 / 1 / 0 / 0 | Sell `0.02` from `0.1` BTC; remaining `0.08`; basis, realized and unrealized P&L null | Unknowns retained, not fabricated loss/profit; preserved |
| Perpetual long (`perpetual_long`) | 1 / 1 / 0 / 0 | BTC `0.02`, entry `60001`; USDC margin `600.01`, fee `1.20002`, equity `599.97`, free `999398.78998` | Reconstructed; preserved |
| Perpetual short (`perpetual_short`) | 1 / 1 / 0 / 0 | BTC `-0.02`, entry `59999`; USDC margin `599.99`, fee `1.19998`, equity `599.95`, free `999398.81002` | Reconstructed; preserved |
| Residual protection (`protective_residual`) | 1 / 2 / 1 / 1 | Short `6` BTC, protective buy `5`, residual `-1`; USDC funding `324005.4`, penalty `1500.04`, collateral `-145821.448`; depth/residual reasons | Partial protection is not a completed liquidation; reconstructed and preserved |
| Isolated debt (`protective_debt`) | 1 / 2 / 1 / 1 | Flat quantity; USDC debt `487.26812`, funding `1080.018`, penalty `6.0001`; free `999398.81002` unchanged | Debt retained rather than charged to unrelated free funds; reconstructed and preserved |
| Funding overrun (`funding_overrun`) | 1 / 1 / 0 / 0 | Accounting D206 versus market D208; `funding_catchup_limit`, `paper_frozen`; mark/equity/maintenance/unrealized/shortfall null | Fail-closed frontier retained; corrected clock expectation, preserved |
| Continuity freeze (`continuity_freeze`) | 1 / 1 / 0 / 0 | Original PR3 source: accounting D874 versus market D882; `observation_gap`, `paper_frozen`; BTC `0.02`, entry `60037`, margin `600.37`; mark-dependent values null | Fail-closed frontier retained; corrected clock expectation, preserved |

**Non-attribution:** none of these rows establishes live fills, executable venue access, exchange risk-tier fidelity, investment performance, or an effect caused by a journal annotation. The inspected linked note explicitly says “Manual rationale; not execution evidence” and has absent entry/stop values. Linking an order/run/source to a note does not make its text causal financial evidence. Archive reads and source labels do not authorize resumed mutation. This table also does not certify the separate Research study or all presentation controls. No unresolved critical/major accounting discrepancy is waived by these counts; a newly found discrepancy would require its own correction and qualification.

## Reproducible Decimal arithmetic

All numeric literals below are exact base-10 strings. Reproduction uses Python `Decimal`, `localcontext`, precision **80**, `ROUND_HALF_EVEN` (`decimal-v1-p80-half-even`); never `Decimal(float)`, binary-number UI conversions or rounded VWAP as cash. For example:

```python
from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN

with localcontext() as ctx:
    ctx.prec = 80
    ctx.rounding = ROUND_HALF_EVEN
    buy = D('0.02') * D('60001')
    buy_fee = buy * D('0.001')
    basis = buy + buy_fee
    sell = D('0.01') * D('59999')
    sell_fee = sell * D('0.001')
    released_basis = basis * D('0.01') / D('0.02')
    realized = sell - sell_fee - released_basis
    remaining_basis = basis - released_basis
    unrealized = D('0.01') * D('59999') - remaining_basis
    free_cash = D('1000000') - buy - buy_fee + sell - sell_fee
```

This code is a reproduction recipe, not a claimed execution in this review. Numeric equality accepts canonical trailing-zero removal; missing values must still compare as missing, never as Decimal zero.

### Spot buy, sell, basis and cash: independent oracle

Coinbase BTC-USD at demo D169: quantities BTC, prices USD/BTC, fees/cash/basis/P&L USD; no derivative settlement denomination is invented. Both consumed-depth receipts have one level, no inferred market-wide liquidity.

| Calculation | Exact result |
|---|---|
| Buy notional: `0.02 × 60001` | `1200.02` USD |
| Buy fee: `1200.02 × 0.001` | `1.20002` USD |
| Initial acquired average-cost basis | `1201.22002` USD |
| Sell gross: `0.01 × 59999` | `599.99` USD |
| Sell fee: `599.99 × 0.001` | `0.59999` USD |
| Proportional basis released: `1201.22002 × 0.01 / 0.02` | `600.61001` USD |
| Realized: `599.99 − 0.59999 − 600.61001` | `-1.22` USD |
| Remaining basis: `1201.22002 − 600.61001` | `600.61001` USD |
| Gross best-bid valuation: `0.01 × 59999` | `599.99` USD |
| Unrealized: `599.99 − 600.61001` | `-0.62001` USD |
| Free cash: `1000000 − 1200.02 − 1.20002 + 599.99 − 0.59999` | `999398.16999` USD |

The mark is gross best bid, not fee-adjusted guaranteed liquidation proceeds. Initial inventory in the unknown-basis family was not purchased by this run: proceeds and remaining quantity can be known while basis and both P&L fields stay null.

### Original financial-journey spot receipt and partial/cancel assumptions

The separately collected public-control journey instead uses Binance ETHUSDT, **1000 USDT explicitly synthetic allocation**, ETH lot `0.001`, and assumed dated fee `0.001` in USDT. Do not merge it with the oracle's Coinbase BTC/USD cash.

- First market buy: `0.01 × 3001 = 30.01` USDT; fee `0.03001`; basis `30.04001`; free `969.95999`. Mark `2999` gives `0.01 × 2999 − 30.04001 = -0.05001` USDT. These are the actual receipt fields.
- A second marketable-limit buy `0.01` at limit `3001` leaves `939.91998` USDT. A subsequent market request for `1` ETH fills only `0.312`: `floor(939.91998 / (3001 × 1.001) / 0.001) × 0.001 = 0.312`. Notional `936.312`, fee `0.936312`, remainder `0.688`; free `2.671668`, total ETH `0.332`, basis `997.328332`, unrealized `-1.660332`. The receipt retains all three reasons: `insufficient_cash`, `known_depth_exhausted`, `ioc_remainder_cancelled`. The generic depth reason is not evidence that the displayed market had only `0.312` ETH; cash is the binding calculation here.
- These fills occur at D169 with zero feed, decision and order latency. Consumed quantities remain reserved against the same observed levels; repeatedly reading an unchanged book does not replenish them.
- The separate pending/cancel run has zero feed/decision delay and **10,000,000,000 ns order delay**. Submission mono `3000000000`, planned arrival mono `13000000000`; wall `1793545281085000000` → `1793545291085000000`, same source clock. At the still-paused D169 the order is pending, then `cancelled` with `user_cancelled_before_arrival`; filled quantity `0`, remainder `0.01`, no fills and cash unchanged `1000`. Real browser waiting is not replay-clock advance. This proves a durable modeled cancellation before arrival, not exchange cancel latency, a race-at-arrival result or passive execution.

### Perpetual opening, funding and free settlement

For these Hyperliquid BTC fixtures, quote prices are **USDT/BTC**, quantity **BTC**, and collateral/fees/funding/P&L are in the exact native settlement token whose ticker is **USDC**. Multiplier `1`, leverage `2`, maintenance rate `0.01`, protective penalty rate `0.005`, trading fee rate `0.001` are explicit dated simulation assumptions. Recognized native `quanto_no_fx` payout semantics are not a claim that USDT and USDC are fungible or that an FX conversion occurred.

Oracle long: entry `60001`, quantity `0.02` gives margin `1200.02 / 2 = 600.01`; fee `1.20002`; free settlement `1000000 − 600.01 − 1.20002 = 999398.78998`. Executable-side proxy mark `59999` gives unrealized `0.02 × (59999 − 60001) = -0.04`, equity `599.97`, maintenance `0.02 × 59999 × 0.01 = 11.9998` USDC. The short uses signed `-0.02`, entry `59999`, adverse ask `60001`: margin `599.99`, fee `1.19998`, unrealized `-0.04`, equity `599.95`, maintenance `12.0002`, free `999398.81002`.

The actual financial-journey **credit** receipt has a different allocation/size: initial `10000` settlement units, long `0.001` BTC at `60001`. Opening margin `30.0005`, fee `0.060001`, free `9969.939499`. A deliberately authored funding event at wall **`1793545281085006000`**, mono **`3000006000`**, uses signed rate `-0.0001` and mark `59999`:

`payment = signed_quantity × multiplier × mark × rate = 0.001 × 1 × 59999 × -0.0001 = -0.0059999` USDC.

Positive payment is a debit; negative is a credit. Thus collateral becomes `30.0005 − (-0.0059999) = 30.0064999`; unrealized `-0.002`, equity `30.0044999`, maintenance `0.59999`. Free settlement stays `9969.939499`: funding affected isolated collateral, not an independent cash deposit. The D283 query is later than the payment boundary. A displayed source funding rate or a context event is not this authored payment schedule.

### Residual protective liquidation: independent oracle

At demo D251 a short `6` BTC fills at `59999`: notional `359994` USDT; margin `179997`, opening fee `359.994`, free settlement **`819643.006` USDC**. Dated funding at wall **`1793545283085006001`** (one ns after the model's as-of), mono `5000006001`, uses signed rate `-0.9` and adverse mark `60001`:

- Debit: `(-6) × 60001 × (-0.9) = 324005.4` USDC.
- Only `5` BTC of protective buy is supported by unconsumed observed asks: `2 × 60001 + 3 × 60002 = 300008` USDT, fee `300.008` USDC. Do not reconstruct cash from rounded average price.
- Gross realized closing loss: `5 × 59999 − 300008 = -13` USDC.
- Separate penalty: `300008 × 0.005 = 1500.04` USDC, not the trading fee.
- Residual initial margin: `179997 × (1 − 5/6) = 29999.5` USDC.
- Collateral before any funded release: `179997 − 324005.4 − 13 − 300.008 − 1500.04 = -145821.448` USDC. No positive funded share exists to return to free settlement; it remains `819643.006`.
- Residual signed quantity `-1` BTC; proxy unrealized `-1 × (60001 − 59999) = -2`; equity `-145823.448`; maintenance `600.01`; reported shortfall `145823.448`. Debt remains `0` because the position is not flat. Cumulative trading fees are `359.994 + 300.008 = 660.002`.

The D252 receipt records requested protection `6`, filled `5`, remaining `1`, `known_depth_exhausted` and `protective_liquidation_residual`. Negative collateral is not silently zeroed; partial protection is not success at fully flattening exposure.

### Flat isolated debt, penalty and unchanged free settlement

Oracle short `0.02` BTC at `59999`: margin `599.99`, opening fee `1.19998`, free `999398.81002` USDC. At wall **`1793545281085000001`**, funding debit `(-0.02) × 60001 × (-0.9) = 1080.018`. Protective buy `0.02` at `60001` costs `1200.02` USDT; closing trading fee `1.20002`, penalty `1200.02 × 0.005 = 6.0001` USDC; gross P&L `-0.04`.

`599.99 − 1080.018 − 0.04 − 1.20002 − 6.0001 = -487.26812` USDC.

Flat quantity, margin and isolated collateral become `0`; **debt/shortfall `487.26812` survives**, cumulative fees `2.4`, funding `1080.018`, liquidation fees `6.0001`. Free remains `999398.81002`, not `998911.5419`: the deficit is not silently taken from unrelated free funds.

The original financial-journey adverse **long** is distinct: `0.001` at `60001`, funding rate `+0.9` at mark `59999` gives debit `53.9991`; close notional `59.999`, fee `0.059999`, penalty `0.299995`, loss `0.002`. `30.0005 − 53.9991 − 0.002 − 0.059999 − 0.299995 = -24.360594`, exactly its debt. Free remains `9969.939499`; cumulative trading fees `0.12`. The short oracle is not presented as a reproduction of this different long receipt.

## Clocks, absent values and retained failures

### Event, receipt and frontier are different facts

For the oracle BTC spot fill, book event wall is `1793545280000000000`, book receive wall `1793545280085026000`, receive mono `2000026000`, ingest ordinal `157`, event index `0`. Fill/arrival wall is `1793545281085000000`, mono `3000000000`, at delivery **169**. The query snapshot at D169 retains mono `3000000000` but wall **null**. None of event time, receive time, arrival time, delivery index, ingest ordinal, or browser receipt time can substitute for another. In particular, a null query wall does not erase a dated fill wall.

Source clock identity is required for monotonic subtraction. Calendar receipt timestamps describe observation, not financial event causality. Accounting frontiers can lag market frontiers deliberately. In the original financial-journey freeze, outer market D397 coexists with accounting **D184**, mono `3000015000`, wall `1793545281085015000`. It has **9001 total funding payments, only 100 delivered and 8901 omitted**; funding paid `0.000540050999`, collateral `29.999959949001`, mark/equity null. This is **not** the oracle overrun's zero-payment family and is not covered by its complete-100-row assertion. The visible 100 records cannot independently reconcile all 9001 payments.

Zero means observed/model-defined zero within this scope: explicit fee rate zero, zero fills after refusal, flat quantity, or no payment yet applied. Null means absent/unavailable: unknown cost basis, inapplicable entry/mark on a flat position, or unusable mark-dependent values after freeze. A zero cumulative funding field under an overrun is not proof that no obligation exists outside the admitted accounting frontier.

### Initial lazy-store refusal — retained, not rewritten as a pass

The qualification owner's retained first attempt stopped after **one registry precheck and two HTTP requests** with “native durable store absent or symlinked.” Before the first native client the server had initialized only recording storage; the oracle had assumed financial stores already existed. This was an evidence-setup failure, not a completed financial run or a proven accounting defect.

The correction creates a deliberate native demo owner through the API, reads Paper and the all-source Journal, closes that owner, **then strictly verifies that all native durable rows are empty**. It does not create/edit database files directly, insert fixtures into a ledger, waive the emptiness check or discard prior account state. These initial-attempt details are retained owner-supplied qualification history; the final summaries inspected here are the corrected evidence.

### Two clock disagreements — exact causal correction

The intermediate attempt had **582 checks and two differences**: the freeze comparison expected the earlier query's absent wall time to remain absent, while native frozen receipts had a wall derived from an already admitted book clock anchor. This mismatch could not be waved away as “both clocks look plausible.” The corrected oracle preserves the original query wall as null, independently reconstructs the frozen wall using an earlier admitted native book's receive pair, and checks source/clock identity and retained mono time:

`expected_frozen_wall = admitted_anchor_receive_wall + (query_mono − admitted_anchor_receive_mono)`.

| Family | Previously admitted anchor | Exact calculation | Corrected native wall |
|---|---|---|---|
| Funding overrun | Anchor delivery D169, ingest ordinal 137; receive mono `2000006000`, wall `1793545280085006000` | `1793545280085006000 + (3000037000 − 2000006000)` = anchor + `1000031000` | `1793545281085037000` at accounting D206 |
| Continuity freeze | Anchor delivery D582, ingest ordinal 579; receive mono `476002001000`, wall `1793545754087001000` | `1793545754087001000 + (721001001000 − 476002001000)` = anchor + `244999000000` | `1793545999086001000` at accounting D874 |

Both reconciliation records explicitly retain `query_wall_ns: null`, unchanged clock identity and matching source clock. The correction is to the oracle's causal expectation, **not** production economics, source bytes, persisted clocks, or a relabeling of null as zero. It uses no future observation to justify the earlier frontier. Corrected prepare reports 600 checks/zero differences; the separate process-lifetime restart reports 140/zero. The failed initial and intermediate attempts remain part of the evidence history.

## Supported scope, not a venue certificate

The [financial contract](../CONTRACTS.md#paper-funds-fees-time-and-consumed-liquidity) supports exact verified spot IOC and modeled isolated, one-way perpetual accounting. Ordinary linear contracts settle in quote: exposure `q × m`, P&L `q × m × (P − E)`, opening margin `abs(q) × m × E / leverage`. Inverse quote-face contracts settle in base with conversion `none`: P&L `q × m × (1/E − 1/P)`, margin `abs(q) × m / (E × leverage)`; additional inverse entries use harmonic rather than arithmetic weighting.

Default-namespace Hyperliquid linear `quanto_no_fx` is supported only with recognized official contract-specification provenance and native payout denomination. Unknown/builder economics and unsupported settlement are rejected. An instrument's intrinsic support is not proof of a fresh eligible book, complete fee/risk/funding assumptions, free collateral or venue execution access. The ten-family evidence here exercises spot and the recognized Hyperliquid form; **it does not independently qualify every ordinary-linear or inverse product** merely because their formulas are documented.

There is no cross-margin, cross-venue transfer, spot borrowing, passive queue priority or market-impact model in this evidence. Risk parameters are authored assumptions, not venue tier schedules; marks are eligible executable-side proxies, not exchange marks. No OS-isolation, live-market, portfolio, deployment or release claim follows. Any unresolved major/critical issue in the other independent PR5 reviews remains blocking regardless of this bounded accounting disposition.
