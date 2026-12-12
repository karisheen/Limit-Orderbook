# Auction desk: local owner review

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
