# Auction desk: local owner review

[Phase IV: integrated qualification](#phase-iv-integrated-qualification) compares
the later production terminal with `b8106040`. The original trader-first review
below remains a separate historical experiment.

**Baseline:** qualified `b57d12068cd37e632386cb461fdf42572bd29fd4`. **Evidence:** production React assets served by the Python API in Chromium 145, using authored inputs only. No provider market-data acquisition, paid feed, live execution or PR10.1 integration. This is software and presentation qualification, not proof of trading utility on real markets.

## What changed in use

| Same task and measurement | Qualified main | Trader desk |
| --- | ---: | ---: |
| Open instrument picker, 1,206 catalog identities: mounted options | 1,206 | 60 |
| Picker click → second animation frame with list present: median / p95 | 170.0 / 303.6 ms | 29.6 / 48.9 ms |
| Prepare and diff 1,500 price bars with three corrections: median / p95 | 18.68 / 20.41 ms | 11.02 / 12.66 ms |
| Inspect adjacent replay candle by keyboard: median / p95 | 30.8 / 32.8 ms | 30.2 / 33.5 ms |
| Desktop price and volume plot, 1,440 × 900 | 1,023 × 211 CSS px | 1,026 × 268 CSS px |
| Phone plot: top offset / height, 390 × 844 | 483 / 300 CSS px | 473 / 333 CSS px |
| First desktop directory row, six-market controlled catalog | 226 CSS px | 71 CSS px |

- **Discovery:** 1,200 invented metadata rows plus the six controlled Kraken cases, one document, same backend and locked browser. Ten warm opens per build after one discarded open; nearest-rank percentiles. Last-page keyboard access, disabled rows and exact-ID search remain available without mounting the catalog. Searching never admitted another market: two physical keys, the primary book and trades. Animation callbacks are paint opportunities, not GPU completion or exchange latency.
- **Chart preparation:** deterministic decimal prices/quantities, gaps, renewed objects, historical/forming corrections and rollover. Six warmups, 21 samples of two preparations per case on Node 22.22.0. All eight paired output checksums matched. The 300-bar correction case moved from 3.27 to 1.78 ms median. These are projection/diff timings, not native ingest or end-to-end latency. **No material keyboard-latency change** was observed in 20 alternating Left/Right inspections per build.
- **Visual comparisons:** the Kraken preview matches fixture, product, zoom, viewport and starting preferences; the two runs have different wall times and are not simultaneous market observations. The stronger replay pair uses identical recording bytes, Coinbase BTC-USD, 1m, delivery **1518**, paused, in independent native sessions. At 1,440 × 900, 1,280 × 800 and 390 × 844 the actual price-chart UTC axis and Layers/Theme hit targets were visible. The laptop plot is 189 CSS px high; narrower readouts still scroll locally. The first candidate's larger bounding box concealed a clipped axis; those pixels were rejected, not counted as a gain.

## Evidence you can inspect

The PR9.1 replay has unknown-side volume in **22/22** one-minute bars at the matched cut. All 22 deltas are withheld. A separate practice recording has **20 known and two withheld** at the same numbered delivery. Its selected ambiguous bar contains **0.018 BTC unknown**: the exact ledger reads `—`, not zero. The practice recording's raw and normalized events agree through 1,672 deliveries; seeks at 1,518 and 1,672 also agree on state, book and clock hashes. This includes four deliberate stream discontinuities and two new book epochs. Agreement between readers does not reconstruct missing observations.

The recorded comparison displays a **60,005 USD spot midpoint** and a **60,005 USDT perpetual mark**. Equal numerals do not imply zero basis. No eligible costed FX conversion was supplied; the differential is withheld. Exchange-clock ticker bars have no attributed delta, regardless of whether they keep updating while the book is stale.

**Independent reviews:** initial holds concerned cropped axes/phone controls, hidden price-history limitations, predecessor-scale retention, mutation of chart update points, undated delta labels and stale discovery status. The corrected product review cleared the three viewport cases. The technical recheck confirmed scoped scale lifetimes, study-specific precision handling, exact point ownership and GET-only discovery recovery. One lifetime probe over 80 renewals with forced GC retained the first scale on main, not on the candidate; this is not a general heap or soak guarantee. The discovery error-path test injects only a local refusal and failed local status read; it is not a provider observation.

## Final qualification

| Gate | Qualified main | Local candidate |
| --- | ---: | ---: |
| Offline Python passes | 3,230 | 3,234 |
| Frontend unit passes | 556 | 568 |
| Chromium passes | 199 | 203 |
| Existing live-only Chromium skips | 3 | 3 |

`./tools/check.sh -q --tb=short --durations=10` passed with Python 3.13.5, Node 22.22.0 and npm 10.9.4: Ruff lint and format (169 files), pytest, mypy (72 sources), frontend lint, unit tests, TypeScript and the Vite production build. The existing Starlette deprecation warning and bundle-size advisory remain. The complete `npm --prefix frontend run test:e2e` run collected **206 scenarios**, one worker and zero retries: **203 passed, none failed, three skipped** in 26.1 minutes. Real recording, network startup and provider streaming-only selection were not enabled.

The new Hypothesis tests compare native candle attribution to an independent integer-quantity oracle across delivery prefixes, clock changes, retention, cohort boundaries, duplicate prints and subscription history. Separate tests distinguish exact zero, unknown side and unrepresentable inverse-contract flow. The browser regressions cover real source selection, shared study inspection and missing FX; the isolated 429/503 case verifies that refreshing local discovery status does not retry provider discovery. The ordinary test backend had zero remaining document owners.

Candidate application source SHA-256, using the same 219-file production scope as [PR10](../live-market-reliability-pr10/qualification.md#local-regression-and-reproduction): `4c609a8187018d20dcf1fa7338fcac2685804e9cf3e6b3e0f8f03ab27c044d4e` (not a Git commit). Both owner previews served the final build's four JS/CSS assets byte-for-byte. The recorded preview also opened the separately dated, synthetic Market Intelligence publication without acquiring a feed.

## Reproduce the comparisons

Use the [operator guide](README.md) for the two native recordings and the [interactive walkthrough](walkthrough.html). The owner-local copy of that same HTML can display the paired and candidate-only captures. No private PNG, recording or publication is included here. To repeat the small renderer benchmark with the provisioned toolchain:

```sh
umask 077
BASE=$(mktemp -d "${TMPDIR:-/tmp}/desk-baseline.XXXXXX")
BASE=$(cd "$BASE" && pwd -P)
printf '{"type":"module"}\n' > "$BASE/package.json"
git show b57d12068cd37e632386cb461fdf42572bd29fd4:frontend/src/price-series.ts > "$BASE/price-series.ts"
(cd frontend && node --import tsx ../tools/measure_price_series.mjs "$BASE/price-series.ts")
(cd frontend && node --import tsx ../tools/measure_price_series.mjs)
```

**Owner decision:** try choosing an exact market, finding the side behind a price move, and explaining the withheld basis without opening System. The existing [live-admission constraints](../live-market-reliability-pr10/live-admission.md) still apply: rights, admissible storage and enforceable acquisition bounds are not supplied by a redesign. No 24-hour coverage, live liquidity or predictive advantage is claimed.

## Phase IV integrated qualification

**Keep the faster revisits and quieter paused desk. Do not claim uniformly
instant navigation.** A: `b8106040b839f82a9cdb32be60dd7a9d52ec798a`.
B: `3d1201d6d6aa9e673667fbe6f2c41b80c4862c40`. Locked Chromium 145.0.7632.6,
Node 22.22.0, Python 3.13.5, two-core Intel Mac, 8 GiB. Production assets and
real local handlers. All inputs authored; no provider data, trading, network
bootstrap or PR10.1. Serial A then B, no deliberate OS cache flush, no removed
outliers. Numbers are descriptive, not confidence bounds or market evidence.
Percentiles use nearest rank; p95 equals the maximum with nine observations.

### Replay at the desk

Three fresh documents per build at each of 1440×900, 1920×1080 and 390×844.
Open the synthetic demo, load the [same generated PR9.1 recording](README.md#pr91-generated-native-replay)
via Capture & Replay, seek 1518, open 1m Market, select Trade delta and press
End then Left. Inspect Compare markets, Microstructure resting liquidity,
Simulation costs, Research core analytics and System workflow evidence. Return
to Capture & Replay and explicitly seek 700, 1518, 1672 and 1518, in order.
Each seek starts just before the automation click, after filling the input,
and ends after the successful reply, exact paused owner/cursor in the
transport and two browser animation callbacks. **Not** time to redraw every pane.
The sum is per document; it excludes the rest of the workflow.

| Nine observations per row, ms | A median / max | B median / max | Median ratio A/B |
| --- | ---: | ---: | ---: |
| First 1518 | 3570 / 4211 | 3618 / 3946 | 0.99 |
| Back to 700 | 1672 / 1987 | 1783 / 2035 | 0.94 |
| Return 1518 | 3620 / 4749 | 257 / 409 | 14.10 |
| Advance to 1672 | 3856 / 4388 | 651 / 872 | 5.92 |
| Return 1518 again | 3535 / 4438 | 246 / 271 | 14.36 |
| Five seeks summed | 16589 / 18568 | 6599 / 6942 | 2.51 |

For the first return, click dispatch through HTTP response alone took
3582 → 202 ms median. This is not the [isolated worker's 88 ms](../CORE_PERFORMANCE.md#phase-iv1--terminal-observer-navigation).
Start through first historical delta inspection, including the initial screenshot
and explicit source switch, took 9.75 → 8.82 s median (11.51 → 9.74 s max).
Opening resting liquidity through a painted identity remained expensive:
1088 → 1058 ms median. The nine replay visualization ACKs per build had
receive-to-opportunity p50/max 82.9/129.0 → 68.7/84.6 ms.

All 18 journeys passed. Across 45 paired cuts, matched full selection including
metadata version, cursor, source descriptor except server-assigned ID, health
and serialized book SHA-256. Each document checked its own owner, not a
cross-session ID. Complete basis rows with clocked references and the selected
flow readout matched across all nine pairs. The previous bar had 0.06 buy,
0.066 sell and **0.063 BTC unknown**, so no signed delta. Equal 60005 numerals
in USD and USDT still withheld basis without costed FX. These are consumer
checks, **not authorization to reuse**. See [exact authority and continuation
models](../FORMAL_CORRECTNESS.md#terminal-observer-cuts) for the independent
tests and ordered fallback, including changed commands, rejected restore,
eviction, lexical changes, loss and recovery.

### Chromium interaction distributions

Use the [production navigation driver](../DEVELOPMENT.md#measuring-task-navigation-in-chromium)
from B on each checkout, registering the same replay beside the demo. The A
driver differed only in two usage strings. Use a ready server, fresh browser,
UTC, default workspace and paused D169. Three repetitions per width in the
order above. Open Market, then Microstructure → Capture & Replay → Simulation
→ Research → System → Market. Repeat the cycle twice, 500 ms dwell. One
separate traced 1440 run with one warm cycle, and another with 30 warm cycles
without tracing. The latter is a short extended control, not a soak test.

Startup runs from page navigation to the frame after usable Market evidence.
Cold is the first visit to each of the five other tasks; the first return to
Market is not counted as warm. Click time starts at trusted event delivery;
the end is the frame **after** observing the active destination and its usable
controls or matching presentation. Includes the retained-view case. Excludes
automation before click, OS/server launch and discovery preflight. It is not
a physical display timestamp. All 171 scheduled steps per build passed in
the short cohort. Times below are ms.

| Width | Startup, all three A → B | First Micro median A → B | Warm p50 / p95 / max A → B, n=36 each | API calls A → B |
| --- | --- | ---: | --- | ---: |
| 1440 | 1330,1404,1158 → 1297,1109,1034 | 251 → 159 | 29.4/69.5/76.5 → 29.4/63.8/67.3 | 388 → 132 |
| 1920 | 1347,2541,1226 → 1029,1216,1083 | 234 → 157 | 27.8/65.9/68.2 → 28.6/62.1/66.6 | 401 → 132 |
| 390 | 1145,1182,1155 → 958,903,911 | 221 → 141 | 26.8/61.4/69.8 → 27.2/60.1/63.7 | 364 → 132 |

- Cold p50/p95/max (45 per side): **32.0/251.1/617.5 → 33.5/158.7/160.3**.
  Warm (108): **28.1/65.9/76.5 → 28.2/62.0/67.3**; 78 → 91 below 50 ms.
  First useful sample alone was 18.1/47.5/63.0 → 15.9/46.0/48.9; it is
  not the next-frame measure. B warm medians: Micro 26.0, Capture 26.0,
  Simulation 27.4, Research 44.6, System 27.2, Market **56.3**. Micro warm
  p95 worsened 31.3 → 43.1. Startup median 1226 → 1034; only 3/9 B starts
  under one second, all narrow. Source startup itself still takes seconds.
- Page API calls 1153 → 396: market-data 776 → 63, ladder 72 → 36,
  candles unchanged at 36; recording, Paper query, Paper runs and Research
  query each stayed at 27. Known response bytes 11,657,352 → 2,261,963;
  missing body sizes were the 78 → 72 conditional 304 metadata responses,
  not silently dropped errors. No unfinished API requests. This excludes
  WebSocket frames, assets and out-of-band cleanup.
- Short-run median CDP ScriptDuration 1429 → 781 ms, TaskDuration 3545 →
  2378 ms, LayoutDuration 224 → 184 ms, peak sampled JS heap 24.17 →
  15.80 MiB. Separate React diagnostic commits 229 → 140; renderer-main
  trace Layout events 174 → 166 (238 → 157 ms), Paint events 565 → 456
  (154 → 105 ms). Overlapping scopes, not additive or a React CPU timer.
  The lower JS heap does not offset the [backend RSS increase](../CORE_PERFORMANCE.md#phase-iv1--terminal-observer-navigation).
- Interaction/dwell animation-frame gaps p95/max 16.8/200.0 → 16.7/50.1;
  15/6069 → 10/5839 above 33.34 ms. Screenshot and setup gaps remain
  separately recorded. Visualization ACK p50/p95/max **27.5/53.8/77.7**
  (28) → **25.8/35.8/36.8** (27). Count every observed ACK, not one per
  click. Do not promise sustained 60 FPS or discard the second visible
  opportunity to manufacture sub-frame paint.

| Extended document, 1440×900, 180 warm clicks | A | B |
| --- | ---: | ---: |
| Document time, seconds | 128.26 | 122.75 |
| API calls / market-data | 1137 / 767 | 395 / 62 |
| Known API body bytes | 10,646,949 | 1,363,447 |
| CDP script / task duration, ms | 8180 / 20950 | 3846 / 13009 |
| Unforced JS heap, first cycle / peak / final, MiB | 17.17 / 36.89 / 25.81 | 10.03 / 24.63 / 13.97 |
| Warm p50 / p95 / max, ms | 28.1 / 74.3 / 105.6 | 30.1 / 62.2 / 77.0 |
| Below 50 ms | 134 | 154 |
| Animation-frame gap p95 / max, ms | 16.8 / 66.7 | 16.7 / 50.1 |
| Visualization ACK p50 / p95 / max, 31 each, ms | 28.4 / 33.9 / 37.6 | 17.4 / 27.2 / 31.2 |

**Advancing controls are different.** From `frontend`, with the provisioned
offline toolchain, run `./node_modules/.bin/playwright test e2e/live-reliability.spec.ts --grep '20 exact switches/restores|exact pin, independent channels' --workers=1 --retries=0 --repeat-each=2`.
Authored loopback protocols at 1440 and 390. Both builds passed 8/8, completed
80/80 scheduled selections/restores including expected refusals, no stale
flashes. Eligible selection → native-ready only (16 each) p50/max 1547/1918
→ 1438/1745 ms. Stale disclosure (four each) p50/max 5089/5191 → 5050/5178 ms.
Across **all** controlled paint measurements p50/p95/max **33.7/59.4/63.1**
(37) → **36.1/63.4/73.1** (42). The tail got worse. Differing paint populations
are not paired market snapshots. The 33.3 ms stretch goal held only in some
workloads. [Intermediate failures and rejected scheduling approaches](../CORE_PERFORMANCE.md#phase-iv2--production-browser-work)
remain distinct from these end-to-end results.

### Finding and inspecting evidence

At 1440 and 390, enter `core analytics`, `costs`, `journal`, `alerts`,
`compare markets`, `market intelligence`, `paper` in Find, in that order in
one document. Before the researcher changes (`5408479a`), 1/7 reached the
intended panel, 0/7 focused its tab. B reached and focused 7/7 at both widths.
The only mutating request was session creation. Restore inspector choice and
rail expansion, never a previous session's evidence or authority.

In the synthetic demo choose 1m, Find → Desk guide → Open delivery transport,
explicitly seek D5000, find `trade delta`, **activate** the focused study,
then End, Left and find `basis`. Navigate to offline reports and inspect
current analytics. In this different sample 0.3 BTC buy and 0.3 BTC sell,
zero unknown, give a real zero. Scripted navigation through withheld basis,
including screenshots, took 5.78/4.97/4.37 s at 1440/1920/390. The subsequent
analytics handoff kept the same session, cursor and instrument. **Not** a
two-minute novice study. The only additional mutation was the explicit seek.

### Midnight composition and review

Matched production captures at D1518. The table compares `99ddac4e` with
the final appearance, clipping against viewport and scroll ancestors, not
just measuring CSS boxes. Heights in CSS pixels, rounded. On the phone the
comparison scrolls into view, **not** a simultaneous split.

| Viewport | Price plot height | With Trade delta + Compare | Visible comparison UTC axis |
| --- | ---: | ---: | ---: |
| 1280×800 | 206 → 242 | 23 → 145 | 17 → 28 |
| 1440×900 | 286 → 304 | 55 → 201 | 28 → 28 |
| 1920×1080 | 414 → 432 | 196 → 214 | 28 → 28 |
| 390×844 | 333 → 355, top 469 → 447 | stacked | — |

- Kept Midnight, the integrated auction desk and all six themes. The
  competing Price focus layout removed the simultaneous book and prints;
  unconditional Fit magnified short samples. Keep both explicit choices.
  Bounded initial spacing, a single time guide and separate study scales
  make the observed interval readable without inventing history. In short
  splits, lower panels and deep evidence require scrolling.
- [Bookmap](https://bookmap.com/knowledgebase/docs/KB-SettingUpAndOperating-HeatmapMainChart)
  and [Quantower](https://help.quantower.com/quantower/analytics-panels/chart/volume-analysis-tools/time-statistics)
  informed the distinction between resting size, touch and executions.
  Prioritize the latest displayed print, mark the best sides, align native
  reference values, retain withheld and partial states. A fixed measurement
  line in a focused lens costs up to 24 px of plot rather than obscuring
  the bin, units or freshness. Long values still scroll locally.
- [Velo](https://docs.velo.xyz/features/chart/overview/),
  [TradingView](https://tradingview.github.io/lightweight-charts/examples/panes/multiple-panes)
  and [Sierra Chart](https://www.sierrachart.com/index.php?page=doc/ChartSettings.html#Tab_Linking)
  informed workspace continuity, common-time inspection and explicit linking.
  No automatic market substitution, merged clocks or vendor speed claims.
  The [reference boundaries](README.md#references-transfer-the-workflow-not-its-market-claims)
  still apply.

The owner-local evidence bundle contains the interactive `visuals/index.html`
with original PNG pairs and alternatives, per-run browser/HTTP receipts, traces,
workflow captures, aggregate `integrated.json`, and reproduction scripts.
From the checkout root, `node "$bundle/protocols/integrated.cjs"` rechecks
the recorded cut pairs and screenshot digests and emits the distributions
as `[count, p50, p95, max]`. For a new journey run
`node "$bundle/protocols/desk.mjs" PORT /absolute/new-directory WIDTH`
against each isolated build, starting with the same authored recording.
Keep screenshots, session IDs, requests, source paths and recordings private.

### Delivery evidence

| Change | Protected PR run | Main push |
| --- | --- | --- |
| [#48 observer](https://github.com/karisheen/Limit-Orderbook/pull/48) | [passed](https://github.com/karisheen/Limit-Orderbook/actions/runs/49080825238) | [ff589afe](https://github.com/karisheen/Limit-Orderbook/actions/runs/49081600841) |
| [#49 scheduling](https://github.com/karisheen/Limit-Orderbook/pull/49) | [passed](https://github.com/karisheen/Limit-Orderbook/actions/runs/49088717800) | [5408479a](https://github.com/karisheen/Limit-Orderbook/actions/runs/49089511957) |
| [#50 researcher](https://github.com/karisheen/Limit-Orderbook/pull/50) | [passed](https://github.com/karisheen/Limit-Orderbook/actions/runs/49091626406) | [99ddac4e](https://github.com/karisheen/Limit-Orderbook/actions/runs/49092497323) |
| [#51 visual](https://github.com/karisheen/Limit-Orderbook/pull/51) | [passed](https://github.com/karisheen/Limit-Orderbook/actions/runs/49097653909) | [failed: recovery observation](https://github.com/karisheen/Limit-Orderbook/actions/runs/49098539025) |
| [#52 recovery observation](https://github.com/karisheen/Limit-Orderbook/pull/52) | [passed](https://github.com/karisheen/Limit-Orderbook/actions/runs/49099710382) | [3d1201d6](https://github.com/karisheen/Limit-Orderbook/actions/runs/49100533280) |

The qualified application base passed 4395 Python, 574 frontend and 205/208
Chromium scenarios; three pre-existing live-only skips, one attempt each.
The minimum discovered Chromium count rose from 207 to 208 with the new
directory regression. No protection bypass, weaker threshold or additional skip.

- Two #49 candidates failed on [layout persistence](https://github.com/karisheen/Limit-Orderbook/actions/runs/49086578535)
  and [freshness after re-entry](https://github.com/karisheen/Limit-Orderbook/actions/runs/49087639832).
  Require the actual intended view before reload and a painted identity
  after returning; neither an earlier grid write nor stale text proves it.
- The first compact split had only 101 px of plot and failed the new 110 px
  minimum. Reflowed secondary evidence instead of reducing the assertion.
  [#51's first run](https://github.com/karisheen/Limit-Orderbook/actions/runs/49095704847)
  failed exact restoration pixels. Locally identical OI cursor draws changed
  two pixels; removing the marker ring alone still failed the actual chart.
  A continuous vertical guide with the original marker and ring gave identical
  PNGs for 1–12 isolated draws and before/after suspension. Both positioning
  panes are now required; no tolerance or mask.
- Main after #51 showed the correct replacement session, draw, paint,
  freshness and accepted ACK (22.7 ms) before the next normal refresh replaced
  that view. The test waited on unrelated controls and then asked for a retired
  ID. #52 observes the first replacement paint atomically against the exact
  first response and additionally requires its server ACK. Transport loss,
  automatic recovery, freshness and owner checks remain mandatory.
