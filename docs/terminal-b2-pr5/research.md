# PR5 quantitative Research evidence

## Question and evidence boundary

**Question:** for the same selected synthetic population, feature rule, outcome horizon and chronological split, what changes when an explicit fee assumption becomes unknown? Separately, what changes when the named `fee_slippage` scenario is made more expensive?

This is a bounded evidence report, not the independent PR5 acceptance review. The initial collection, before layout repair, used production App JavaScript SHA-256 `55cafd676f18a4c5281d7c14cf74cd849b506aa0decec9657995b35328ccfc99`, based on `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc`. Evidence comprises the retained public-safe study summary, three paged native CLI reports, the supplied independent held-out calculation, and the owner-scoped loopback Research capture manifest with decoded responses, comparisons, pages and write audit. Private attempt identifiers, source identifiers, machine paths and raw media are deliberately omitted.

The source is **test-only, deterministic synthetic recording evidence**, not exchange history: 289 observations, 3,468 outcome-label records and 1,296 candidate/group trial rows per completed report. These are not 1,296 independent experiments or 3,468 independent trades. The display session's synthetic demo is not the historical report's population. No real-data, OS/live-session, execution or portfolio result is established.

The relevant implementation displays native exact strings and renders `null` as “Unavailable”; support-bar arithmetic is display-only count arithmetic. Comparison cards retain separate report/configuration/observation/label identities and warn that different configurations are not interchangeable economics. See [the delivered comparison view](../../frontend/src/ResearchReportView.tsx) and [native research applicability](../CONTRACTS.md#offline-research-and-applicability).

## Controlled design and identities

All three completed studies use the same synthetic Coinbase BTC/USD spot book population, base quantity `0.001` BTC, 25 bps depth band, 5-second sample interval, 60-second feature window, thresholds `0`, `0.25`, `0.5`, and horizons 1/5/30/60 seconds. Maximum observations is 500; minimum support is 30. Chronological train/validation fractions are `0.5`/`0.25`, with a 60-second embargo and native closed-outcome-interval purging.

Observed split counts are identical: **train 132, validation 47, test 60, purged 26, embargoed 24**, totaling 289. Duration is `1440005001000` ns; train and validation boundaries are `720002500500` and `1080003750750` ns respectively. These are source-relative research boundaries, not market-session wall timestamps.

- **Known fee:** explicit assumed USD fee rate `0.0005` (5 bps), not an observed account tier. Base scenario has zero added fee/slippage and zero latency. `fee_slippage` adds 2 bps fee and 2 bps slippage; the separate latency scenario is 1 second.
- **Unknown fee:** fee configuration is empty, not a zero-fee schedule; other configuration is unchanged.
- **Stress:** retains the assumed fee rate, but `fee_slippage` adds 8 bps fee and 8 bps slippage. Its separate latency scenario changes to 2 seconds. Thus whole reports are not a one-parameter fee experiment; the comparison below isolates the same zero-latency `fee_slippage` row. Observed split counts remain identical despite that other scenario change.

Source and **observation hashes match across all three**. Configuration, label and report hashes differ. Holding “labels constant” here means holding the selected observation population, label assignment/horizon, split and gross-markout comparison fixed—not pretending fee-dependent label payloads are byte-identical. Each report still has 3,468 labels, but their net availability, cost-adjusted values and reasons legitimately change, so their label hashes do not match. Equal observation hashes alone do not establish equal economics; a report hash identifies the finished report, not just its population. Configuration-file SHA-256 and native configuration hash are also distinct fields, not interchangeable identities.

## Exact representative native rows

These are explicitly inspected candidate rows, **not selected winning strategies**. Both use `event_ofi`, threshold `0`, horizon `1000000000` ns, split `test`, group `all`. Row numbers are one-based native ordinals, not rankings.

| Native row / study | Scenario | Eligible | Selected | Labeled | Net | Non-overlapping | Gross mean bps | Hit rate |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 441 / known fee | `base` | 60 | 60 | 59 | 59 | 59 | 0 | 0 |
| 441 / unknown fee | `base` | 60 | 60 | 59 | 0 | 0 | 0 | null |
| 441 / stress | `base` | 60 | 60 | 59 | 59 | 59 | 0 | 0 |
| 453 / known fee | `fee_slippage` | 60 | 60 | 59 | 59 | 59 | 0 | 0 |
| 453 / stress | `fee_slippage` | 60 | 60 | 59 | 59 | 59 | 0 | 0 |

Exact native expected net payoff, in bps:

```text
row 441, known fee and stress base:
-10.666512151170057955015306728636667865217522550004296142768631653700587631289101

row 441, unknown fee:
null

row 453, known fee, fee_slippage:
-18.666512151170057955015306728636667865217522550004296142768631653700587631289102

row 453, stress, fee_slippage:
-42.666512151170057955015306728636667865217522550004296142768631653700587631289102
```

For each displayed finite-net row, average loss and matched-long/matched-short baselines equal its expected net payoff; average win is null. No-trade baseline is `0`. For unknown-fee row 441, average loss and both matched directional net baselines are null as well. A zero gross mean does not make an unknown net value zero.

Row 441 known-fee/stress-base and both row 453 variants exclude **`end_of_source: 1`**. Unknown-fee row 441 additionally records **`unavailable_effective_price: 59` and `unknown_fees: 59`**. Those two reasons describe the same affected labeled population; they must not be added into 118 distinct rejected observations. Its 60 feature-eligible selections and 59 gross labels survive, while net support and net non-overlap support become zero. “Eligible” here is native trial feature support, not permission to trade or evidence of funded execution.

The supplied independent held-out calculation recomputed row 441 from persisted native observations and labels, independently of the report's `_statistics` implementation. Its **27 exact field/exclusion comparisons** cover nine outputs in each of the three studies: eligible, selected, labeled, net and non-overlapping counts; gross mean; expected net payoff; hit rate; and exclusions. The retained results agree with the row-441 values above. This report reads that supplied calculation; it does not claim to have rerun it. Row 453 is supported by the persisted native CLI pages and captured HTTP/UI comparison, not by that 27-comparison calculation.

The cost-stress result is a deterministic modeled-cost contrast: unchanged observed row support and gross mean, more negative net payoff. It is not a significance test, evidence of predictive edge, or an estimate of real execution costs. No confidence interval, p-value or profitability claim is supplied.

## Exclusions, unsuccessful outcomes and unavailable accounting

Report-wide reasons must not be confused with the representative row's reasons. All three retain, among others, `book_continuity_or_quality_break: 69`, `book_window_warming: 25`, `continuity_changed: 12`, `end_of_source: 63`, `trade_window_warming: 26`, and `unknown_aggressor_flow: 263`. Unknown fees add `unknown_fees: 3324` and `unavailable_effective_price: 3324` at label scope. These overlapping, differently scoped reason counts are not an additive attrition funnel from 289 observations.

All three scans have attempt status **`completed`**, but report outcome **`insufficient_evidence`**. All twelve hypothesis/horizon selections have null threshold and reason `insufficient_support_or_no_positive_train_payoff`. A completed computation is not a successful strategy. Native synthetic provenance independently precludes evidence of edge, even if a fixture produced a positive markout.

A separate genuine native scan failed opening an unavailable source. Its persisted attempt is **`failed`**, with `FileNotFoundError`, null report hash and no immutable report. The UI retained that failure rather than replacing it with a successful report or treating it as a zero-return trial. The private failure path is not reproduced here.

Every completed report has **`turnover: null` and `drawdown: null`**, with `no_sequential_funded_portfolio_model`; the UI shows “Unavailable.” Independent unfunded taker round trips have no shared inventory, funding path or market-impact model. Short-direction markouts establish neither borrow nor margin access. These results are neither paper fills nor portfolio returns.

## Reproducing the inspection without running an experiment

In the Research view, inspect the known-fee attempt, submit **Go to trial number 441**, and pin that row as A. Inspect the unknown-fee attempt, submit 441, and pin B. For cost stress, pin **453** from known-fee and stress attempts instead. Check each pin's hypothesis, horizon, scenario, split, group, original identities, exact configuration, support, exclusions and nulls. The captured 12-row windows are offsets **432** (rows 433–444) and **444** (rows 445–456); explicit previous/next paging preserved the pinned comparison. Do not infer matching economics merely from the shared scenario name.

For local inspection, set `STATE_DIR` to an existing inspection copy of the study state and privately obtain the role-to-attempt mapping. These commands select persisted results; they do not invoke the experiment builder:

```sh
python -m src.workstation.cli research list --state-dir "$STATE_DIR" --limit 100
python -m src.workstation.cli research show "$KNOWN_FEE_ATTEMPT" --state-dir "$STATE_DIR" --offset 432 --limit 12
python -m src.workstation.cli research show "$UNKNOWN_FEE_ATTEMPT" --state-dir "$STATE_DIR" --offset 432 --limit 12
python -m src.workstation.cli research show "$KNOWN_FEE_ATTEMPT" --state-dir "$STATE_DIR" --offset 444 --limit 12
python -m src.workstation.cli research show "$STRESS_ATTEMPT" --state-dir "$STATE_DIR" --offset 444 --limit 12
```

The retained full CLI pages use offsets 0/500/1000 with limit 500, exposing all 1,296 rows rather than only winners. The [CLI implementation](../../src/workstation/cli.py) opens the ordinary store even for queries: “inspection” here is not a claim of filesystem-enforced read-only SQLite access. Use existing copied state, not a new/default state directory or the sole evidence copy. `research run` creates durable attempts and is deliberately absent from this inspection recipe. The generic demo builder does not reproduce this particular synthetic recording's numbers.

The initial, pre-layout-repair manifest contains 60 Research frames and 42 decoded Research responses, including both comparisons and native pages. Its write audit reports **no forbidden writes**; only creation/retirement of three native demo owners was permitted, and all three retirement receipts report registry absence. Paper, journal, replay and research-execution mutations were forbidden during this capture. This is the captured audit's bounded observation, not proof about every possible browser action or an atomic financial-state measurement from screenshots.

## Disposition

The inspected evidence supports the bounded native Research values and disclosures: exact unfavorable results, unknown-fee unavailability, native paging, retained failed attempts and explicit synthetic/portfolio limitations. Those captured DTO values remain valid evidence, but the initial build's visual disposition is **HOLD**; this report does not certify its layout. Final repaired-build evidence belongs in the verification record, separately from this initial collection. This evidence does **not** support statistical significance, a reliable edge, financial eligibility beyond the stated native trial population, or PR5/release acceptance. No critical or major finding from the separate independent review is waived by these comparisons. No tests, gates, formatters, services or experiments were run to author this report.
