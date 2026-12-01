# PR5 independent financial-integrity review

## Disposition and reviewed candidate

**Final bounded financial disposition: APPROVE the final candidate identified in the final-asset addendum below; F1 remains closed.** The initial candidate was **WITHHELD** for the major denomination defect retained below. Correct arithmetic and successful workflow checks did not waive it; matching replacement-build source, native receipts, DOM and an actual review image established its correction. No critical arithmetic discrepancy or remaining major financial-integrity defect was found within this review's inspected scope. This is not overall PR5 acceptance, release approval, exchange qualification or validation of a trading strategy.

Initial reviewed production App JavaScript SHA-256: `55cafd676f18a4c5281d7c14cf74cd849b506aa0decec9657995b35328ccfc99`, based on `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc`. I read the delivered authorization implementation, source components and Python authority, rather than treating the design decision as implementation evidence. The initial withholding and evidence below remain historical findings; replacement evidence is separately identified, not silently substituted.

Evidence references below are private packet aliases, not public downloads: **finance-1** (45 original frames, DOM and native receipts), **research-1** (60 captures and report receipts), **oracle-2**, **oracle-3 prepare/restart**, and **studies** (original durable observations/labels, paged reports and independent heldout summary). I inspected existing evidence and performed small read-only Decimal calculations. I did not run a gate, test suite, collector, service or financial mutation. Gate totals mentioned below are the integration owner's retained results, not my executions. Machine paths, owner/run/note identifiers and private URLs are intentionally omitted.

## Required correction

### F1 — Major: spot confirmation contradicts native settlement denomination — CLOSED on corrected build

In finance-1 frame 02, the ETH/USDT spot capability explicitly returns `settlement_asset_id: "USDT"`, with matching selected instrument and metadata version. On that same review, both the order-ticket context and “Price / quote / settlement” say **settlement not applicable**. The captured spot descriptor's optional `settlement` field is null; that does not negate the native capability's financial denomination.

The reviewed `PaperPanels.tsx` ticket and confirmation use optional `instrument.settlement` and a spot “not applicable” fallback, while the capability banner correctly uses the native result. Python `runtime.py::_paper_capability` explicitly supplies `(instrument.settlement or instrument.quote).asset_id`. Thus this is an observed pre-submit financial-label contradiction, not an inferred exchange settlement requirement and not a demonstrated cash-posting error.

**Required correction at initial review:** consistently display the matching native capability's denomination in the active ticket and final confirmation; retain honest unavailable behavior when matching capability is absent. Do not infer no denomination from missing optional metadata, substitute another market's asset, or infer USD/USDT/USDC parity. Closure required the replacement build identity and a real spot query/review assertion against its returned capability, plus retention of perpetual quote-versus-settlement distinctions. The addendum records that evidence; the original build and contradictory frame are not retroactively approved.

### Other retained failures — not converted into success

The supplied focused run records 12 passed and four failed, including seven passing financial-review scenarios. Its failed perpetual assertion expected a concatenated debt label; the independent finance receipt contains the actual `24.360594` debt. Two worksheet tests timed out waiting for a Profile tab; a workflow test expected earlier Research wording. These observations help distinguish the failures from a demonstrated ledger arithmetic error, but do **not** establish that the entire failed journeys passed. The integration owner must classify/correct the affected assertions or behavior and retain fresh bounded evidence. Product/visual disposition remains separate.

## Authority, exactness and authorization

- Python owns funds, fee/date eligibility, native constraints, depth consumption, accounting, risk and funding. `paper.py` executes under its declared Decimal context; `perpetual.py` supplies explicit settlement valuation and P&L. I found no browser fill engine in PaperPanels, PaperAccounting or ExecutionLedger. Their financial outputs remain native strings. The ledger's `Number` conversions are confined to disclosed consumed-quantity geometry, with an unavailable scale for invalid/nonfinite values; they do not populate requests or monetary totals.
- Review captures the exact draft and pins session/generation/source, instrument/metadata, run/revision, accounting clock/reasons and capability. Input handlers discard review; disabled ownership or unwritable accounting revokes it. Submission consumes authorization before sending. A new delivery alone is intentionally not a new draft: the review explicitly warns that accounting may advance and it is not an execution quote. Current native eligibility still decides execution.
- Enter is blocked for financial mutation controls; separate pointer/Space confirmation remains. Reduce-only preparation stages a ticket, not a close. Pending cancellation has its own explicit confirmation and is invalidated with native revision changes. The retained financial-review scenarios support exact-text submission, precision independence, ambiguous committed-order handling, visibility/instrument/rewind/session revocation and cancellation consuming stale review.
- Reads are completion-paced and scope-fenced. Mutations take exclusive ownership, are not automatically retried and disclose possible commitment after interrupted/failed transport. A completed HTTP request is not presented as proof of a fill. Native orders retain rejection/cancellation reasons, including unknown fees, insufficient funds and IOC remainder cancellation.
- Configuration creates new explicitly funded intent; it does not inherit the parent's money or exposure. Blank assumptions are not zero. Fee basis points, model fractions, exact nanoseconds and source dates remain distinct. Capability support means interpretable economics, not available funds, an eligible book or executable venue access.

## Denominations, economics and independent monetary samples

Observed populations are offline synthetic: the 180-second/38-stream demo for finance journeys and a verified **test-only synthetic recording** for study and continuity evidence. Their venue-shaped metadata is not proof of live venue behavior. Concrete coverage includes Binance-shaped ETH/USDT spot, Coinbase-shaped BTC/USD spot and default-namespace Hyperliquid-shaped BTC perpetual: USDT/BTC quote prices, with money in the captured native Hypercore USDC settlement asset. USD, USDT and that native USDC identifier are not netted or converted.

Code inspection additionally supports ordinary quote-settled linear and base-settled inverse quote-face perpetuals with verified interpretable valuation/fixed lots. Hyperliquid `quanto_no_fx` requires default namespace and recognized contract-specification provenance; it represents declared native payout economics, not an invented FX trade. Unsupported/builder/unknown economics remain rejected. Those wider code paths are **not** claimed to have populated runtime evidence in this packet.

I recomputed these examples with Decimal independently of the production financial functions:

| Evidence and native units | Independent calculation and observed result |
|---|---|
| Oracle BTC/USD spot roundtrip | Buy `0.02 × 60001 = 1200.02`; fee `1.20002`. Sell `0.01 × 59999 = 599.99`; fee `0.59999`. Remaining average-cost basis `600.61001` USD; realized `−1.22` USD; gross-bid unrealized `−0.62001` USD; free cash `999398.16999` USD. Original native receipt and oracle agree. |
| finance-1 ETH/USDT partial IOC | Two `0.01` buys and a cash-limited `0.312` fill at `3001`, fee fraction `0.001`: acquired `0.332` ETH, basis `997.328332` USDT, cash `2.671668`, gross-bid unrealized `−1.660332`. Requested final quantity `1`; cancelled remainder `0.688`, not a resting order. |
| Oracle perpetual long/short | Long `0.02` at `60001`, leverage `2`: margin `600.01`, fee `1.20002`, bid-proxy loss `−0.04`, equity `599.97`, maintenance `11.9998`, in native USDC. Short at `59999` uses ask `60001`, not bid: loss `−0.04`, equity `599.95`, maintenance `12.0002`. |
| finance-1 funding credit and close | Long `0.001`, proxy `59999`, modeled rate `−0.0001`: payment `−0.0059999` USDC credits collateral. Close gross P&L `−0.002`; combined trading fees `0.12`; free balance `9999.8839999` from `10000`. Funding credit is not trading P&L. |
| finance-1 protective debt | Modeled debit `0.001 × 59999 × 0.9 = 53.9991`; collateral `30.0005`, close loss `0.002`, close fee `0.059999`, separate penalty `0.299995`: retained debt `24.360594`. A flat position is not a debt-free account. |
| Oracle protective residual | Short `6` receives a `324005.4` debit; only `5` can close through retained depth, not all `6`. Close notional `300008`, ordinary fee `300.008`, penalty `1500.04`, realized loss `13`; collateral `−145821.448`, remaining signed quantity `−1`, proxy equity `−145823.448`, shortfall `145823.448`. No invented completion. |

Unknown fees produced no fills and unchanged funds; an explicitly sourced zero fee produced a real zero fee, not null. Selling initial inventory with unknown basis retained null basis/realized/unrealized P&L and `0.08` BTC remaining. A sale's proceeds are not its profit. Spot marks are gross best bid, not fee-net realizable liquidation proceeds. Perpetual realized P&L is gross, with trading fees, signed funding and protective penalties separately visible.

Native execution checks known fee dates and risk/funding model dates against source-time arrival, rejects missing date clocks/future assumptions and unsupported fee assets, and respects quantity/price constraints. Spot fees are base/quote; perpetual fees use settlement. Conservative bid/ask proxy marks require an eligible compatible book; invalid/unavailable marks retain null valuation and reasons. They are not exchange marks or guaranteed full-size liquidation prices. Proposed risk is separately labeled a manual hypothetical quote-denominated scenario, not an order or maximum-loss guarantee; stale/failed results remain labeled prior evidence.

## Funding, freeze and clock challenge

I did **not** accept oracle-2's failed status as a pass or dismiss its two mismatches. Its frozen snapshot comparison expected null wall time from a market query while actual accounting retained a projected wall time. Inspection of `paper.py::_command_clock`, the original admitted source record and oracle-3's explicit reconciliation resolves this as a faulty comparator assumption, not future information or a new payment:

- Funding-overrun anchor mono `2000006000`, wall `1793545280085006000`; accounting mono `3000037000`. Same-clock difference `1000031000` gives wall `1793545281085037000` exactly.
- Continuity anchor mono `476002001000`, wall `1793545754087001000`; accounting mono `721001001000`. Difference `244999000000` gives wall `1793545999086001000` exactly. The original recording's admitted native book record contains that anchor; it precedes the frozen prefix.

No current process/browser wall time is needed. Oracle-3 retains 600 prepare and 140 restart checks with zero reported discrepancies; these are supplied qualification results, not my gate counts. The corrected clock explanation is specific to those records, not permission to impute every null time or payment.

Funding uses explicit `none`, periodic or dated-event models, with signed fractions and same-clock source boundaries. At a boundary, unavailable marks yield null unresolved payments and reasons. Capacity is preflighted before monetary mutation. In finance-1's frozen example, the market envelope reaches delivery 283 while accounting remains at 184: `9001` total payments, only `100` shown, `8901` omitted. Recalculated per-boundary debit `0.000000059999 × 9001 = 0.000540050999` agrees with cumulative funding; the omitted rows are not zero or evidence of later settlement. The separate oracle-overrun case has zero payments retained: these are different prefixes, not contradictory totals. Frozen marks/shortfall are unavailable, exposure remains, and refresh does not thaw accounting.

## History, restart, manual origin and handoff

Native archives are read-only historical accounting and never seed active replay state. Publication rejects backward/stale transitions. Resume rebuilds an independent candidate through the actual cursor; frozen, inactive, wrong-clock or delivery-incomplete candidates reject before active replacement. Future commands are a mutation fence on an otherwise valid earlier prefix, not permission to import future fills. Successful resume requires the new owned generation; the UI distinguishes requested from confirmed.

I compared original oracle-3 prepare and restart records: all ten families retain equal archived snapshots, final snapshots and manual notes. This supports those persisted records across the supplied process restart, not crash safety under every failure mode. New sessions do not silently adopt runs. The native journal store rejects origin/link changes; the UI distinguishes current, other-source and future-to-cursor manual notes. Editing text does not turn a later annotation into earlier causal evidence. Archive orders are not offered as active journal links.

The handoff carries a transient admitted context only. Its caller navigates and stores display context; it does not seek, configure, resume, submit, save a note, import prices or select a research trial. The retained focused scenarios exercise the six destination paths across three widths without financial intent creation. Source/ownership changes discard stale context. Durable saves remain explicit native actions; browser layout/navigation choices are not rollback of financial history.

## Research: independently checked, not economically validated

The UI verifies selected attempt/report hash, generation and page offset; report pages are 12 native rows. Pins retain original attempt/report/source/configuration/observation/label identities, trial parameters, assumptions and limitations across explicit pages/attempts within scope. They do not relabel an old trial as the current report or compute ranks/deltas. Cross-configuration comparisons warn that they are not like-for-like. Failed/running attempts without immutable reports are not zero-return successes. The retained research write audit reports no forbidden financial/research-execution writes.

I inspected all three 1296-trial reports' original paged records and the underlying persisted observations/labels. For heldout native trial 441 (event OFI, threshold `0`, one-second horizon, base scenario, test/all), independent Decimal reconstruction from entry/exit effective-price receipts gives:

- Known fee: 60 selected/eligible, 59 labeled/net/nonoverlapping, gross mean `0`, net mean `−10.666512151170057955015306728636667865217522550004296142768631653700587631289101` bps; one end-of-source exclusion.
- Unknown fee: the same 59 gross labels, **zero** net observations; net payoff/hit rate null, with 59 unknown-fee and unavailable-effective-price exclusions. No-trade baseline `0` is a distinct observed/report convention, not a substitute for those nulls.
- The stress configuration's **base** trial has the same payoff; it is not itself a stress comparison. The actual pinned fee/slippage scenarios return approximately `−18.666512…` versus `−42.666512…` bps. Their per-leg extras produce roundtrip costs of `8` versus `32` bps. Do not attribute a base-row equality to absent stress effects.

For a concrete original-source sample, native bid/ask `60033/60037`, midpoint `60035`, size `0.001` and fee fraction `0.0005` yield effective buy/sell `60067.0185/60002.9835`; the one-second payoff is `−10.666278004497376530357291579911718164404097609727658865661697343216457066711085` bps. The raw native record supplies those prices; both entry and deadline exit use that already admitted book, not a later quote. Repeating the arithmetic over the 59 eligible stored labels reproduces the heldout mean above without importing production accounting/statistics functions.

Code inspection confirms earlier deadlines settle against the previous delivered prefix, boundary deadlines against admitted current evidence; continuity breaks censor pending outcomes. Closed intervals include maximum horizon plus maximum latency for split purge, with later-partition embargo. Train/validation choose thresholds; test is not fitted. Holding is a configured directional markout horizon with scenario latency, not a funded position-duration ledger. Exclusion reasons can overlap and are not additive population losses. Nonoverlap counts do not imply every reported mean uses only nonoverlapping trades.

All three studies remain `insufficient_evidence`. Synthetic source, independent unfunded taker roundtrips, absent shared inventory/impact/borrow, null funded turnover/drawdown and `no_sequential_funded_portfolio_model` are substantive limits. Correct receipt arithmetic and faithful comparison presentation cannot establish executable alpha, profitability, portfolio performance or funding-arbitrage validity.

## Closure boundary

The original F1 finding, contradictory frame, oracle-2 failures and failed focused results remain part of the record. F1 closure applies only to the replacement evidence below. The reviewed samples support the separation of exact native authority, explicit intent and read-only evidence within the stated source/product/window limits. No OS isolation, live behavior, complete-history, full economic-model or release claim follows. Unrelated layout or integration-gate failures remain their owners' decision boundaries, not grounds for claiming an entire collection passed.

## Corrected-build financial re-review addendum

**Candidate:** App JavaScript SHA-256 `25382702a79018cc5d10f40ff8803a28c5033ad72c89714db76378bc27100b9e`; App CSS SHA-256 `be8f4d2cd4d522f7dc934f63ba788005298ec96d028223099f2c73f2d9f902a2`. I independently read/hash-identified the delivered JavaScript and inspected the replacement source, finance-2 frame 02's native receipts, DOM and original PNG. The reopened-ledger receipt independently records these delivered asset identities.

### F1 closure evidence

The replacement ETH/USDT spot native capability still returns settlement `USDT`, matching the selected instrument/metadata. The actual ticket now visibly says “quote USDT · settlement USDT”; the separate final-review row says the same. The DOM retains the reviewed source/session/generation, run/revision, exact instrument/metadata and delivery/clock under “Exact reviewed authority — source, run and metadata.” The native snapshot is configured at revision 0 with no orders; this is genuine pre-submit review evidence, not an invented fill or a rendered success state.

Both delivered ticket and confirmation now use the matching capability's settlement asset ID. The source permits a ticker annotation only when metadata's asset ID matches that exact ID; absent matching capability remains unavailable. Perpetual presentation explicitly calls it settlement collateral and continues separating captured USDT/BTC entry/proxy prices from native USDC monetary amounts. The replacement archived-perpetual image independently shows that distinction. Thus the observed F1 contradiction is corrected without assuming currency parity or changing financial authority.

**Disposition: F1 closed, not waived.** Finance-2 later stopped at a phone resize/focus step; this review does not call that collection fully qualified. The supplied focused-2 workflow also reached its later Research assertion after its native-derived settlement assertion, but F1 closure rests on the directly inspected review evidence, not an inferred full test pass.

### Original finance state reopened, without adoption or writes

The supplemental **reopened-ledger-1** receipt and two original images show a new native owner on the original finance state after the operator-supplied server restart. I independently compared its expected/actual records: the original spot partial-IOC archive, frozen perpetual archive and linked manual journal entry are exactly equal in their accounting/origin payloads. The new owner's active snapshot is unconfigured with empty balances both before and after inspection. Captured request endpoints contain no paper configure/order/cancel/resume or journal write.

The actual archive image explicitly labels read-only historical accounting at delivery 184, retains `paper_frozen`/`funding_catchup_limit`, distinguishes unavailable current-market alignment and shows null risk valuation rather than zero. The journal image labels manual authorship and preserves original origin/links despite the new owner. This adds a real browser reopening of the same original state to the earlier oracle restart evidence; it does not claim that the collector itself performed or independently attested the process restart.

### Recorded-source risk/handoff supplement

**registered-risk-1** supplies 14 actual worksheet captures at 1440px and 390px. Its registered source is the verified test-only synthetic recording, not a live source. The native Capture & Replay → Simulation handoff preserves the registered owner, exact primary and admitted delivery 592; the final owner remains at that prefix, without authorizing a review or creating financial intent.

I independently recalculated the concrete BTC/USD hypothetical scenario: entry `59964`, stop `59960`, base `0.01` and explicitly dated fee `12.500000000000000001` bps per leg produce gross loss `0.04`, fee cost `1.499050000000000000119924` and estimated loss `1.539050000000000000119924` USD. For budget `10.000000000000000001` USD, native lot-floor size `0.064` produces `9.8499200000000000007675136` USD; the next lot would cost `10.0038250000000000007795060`, above budget. Returned buy and sell budget-to-base roundtrips agree. Unknown fees retain null estimated loss and null budget-derived size, not zero costs. These native receipt reconciliations support exact read-only scenario presentation and conservative sizing, not execution, stop liquidity, portfolio risk or a guaranteed loss bound.

**Final scope:** approve the corrected build's bounded financial-integrity presentation and the specifically reconciled evidence. All earlier source, population, window, predictive-validity and no-live limitations remain. Independent product/layout acceptance and completion of remaining integration checks are not asserted by this financial disposition.

## Final-asset balance-visibility addendum

**Final candidate:** App JavaScript SHA-256 `a25bf85df7b9a391ca856226d18af0c701cdf2f33797f6dd0b857372c0c7bb9d`; App CSS SHA-256 `f5530f3351e44b4e5f3427efbe22d689eb6e4b09feb2fa622d98820e569f7f74`. I independently hash-identified both local production assets, matched them to the actual assets recorded by **final-balance**, and inspected the final delivered settlement-review rendering. F1's corrected quote/settlement projection remains present.

The integration owner identifies the intervening production change as removal of an inherited global 570px table minimum. My bounded review of final-balance's native receipts, recorded geometry and original desktop/phone images confirms that the exact archived free settlement balance `9969.939499` and its native USDC asset disclosure are visible together at 1440px and 390px without horizontal scrolling. Captured balance scrollers have `scrollLeft: 0` and equal scroll/client widths (`330/330` desktop, `336/336` phone); document widths match their viewports. These are the stated captured cases, not an all-layout claim.

This is **archived free collateral at accounting delivery 184**, not newly available funds for the reopened owner. I independently compared the final receipt's original/reopened spot archive, frozen-perpetual archive and manual note: their accounting/origin payloads remain exactly equal. The new owner's initial/final active snapshots remain unconfigured with empty balances; the recorded request endpoints contain no paper configure/order/cancel/resume or journal write. The historical freeze, source-time boundary, unavailable valuation and manual provenance are not changed by making the balance column visible.

**Disposition:** extend the bounded financial approval to these final asset hashes. No new gate, collector or mutation was run by this reviewer. Prior limitations and separate product/layout/integration decisions remain unchanged; the original failed evidence is retained, not relabeled successful.
