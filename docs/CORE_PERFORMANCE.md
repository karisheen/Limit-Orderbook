# Core reducer performance

This page preserves milestone-era measurements and reproduction commands.
Their source/tool hashes, inputs and environments scope each result; none
certifies the current head or an unconditional sustained-capacity/latency
guarantee. Current implementation includes the later workload-isolation changes
below. Newer [terminal stabilization measurements](STABILITY_REVIEW.md) include
exact-output CPU comparisons and finite full-cohort live acceptance; the older
tables on this page retain their original release scope and are not fresh reruns.

The [Phase IV integrated results](trader-first-terminal/qualification.md#phase-iv-integrated-qualification)
compare `b8106040` with the final qualified application, including real browser
replay returns, renderer traces, task latency and advancing controls. The
component comparisons below deliberately have different bases and populations.

## Phase IV.7 — Synthetic stabilization boundaries

Prior source: main `37219e4ed58841e719e39764adc67856e3fb34fe` **plus local
rolling/quote amendments before stabilization**, not that clean commit alone.
Candidate sequence: `fad95d6` / `2279551` / `2a81ab1`. These retained authored
synthetic receipts are neither provider observations nor current-head reruns.
The microscopic, pressure and browser populations below are separate.

**Microscopic recipe.** One Coinbase Advanced Trade synthetic BTC-USD reducer
per depth, reset at epoch 0; tick 1, lot 0.01. Snapshot quantity is Decimal 1
at bids `50000-d`, asks `50000+d`, `d=1..depth`, for 250, 4000 and 16000
levels **per side**. Snapshot sequence is 0; source mode is `ws_delta`,
connection sequence `last=str(n)`, ordinal and synthetic monotonic ns `n+1`.
Then `n=1..36`: odd n is a heartbeat, even n sets bid 49999 to Decimal n
(18 controls and 18 single-row absolute deltas; no inserts or deletes).
`perf_counter_ns` brackets each apply; retain the returned book before releasing
the previous one, 36 samples each, with the snapshot retained before the loop.
The recorded retain interval also includes the post-apply sample append and
recovery/full-depth assertion; it is not an isolated allocator benchmark.
Final release asserts zero charged bytes. Snapshot/event setup is untimed.

| Depth/side | Control p50 ms, prior → candidate | Delta p50 ms | Retain p50 ms | Release p50 ms |
| --- | --- | --- | --- | --- |
| 250 | 0.1929 → 0.0379 | 0.2602 → 0.1248 | 0.0652 → 0.0597 | 0.0718 → 0.0703 |
| 4000 | 2.1890 → 0.0584 | 2.4798 → 0.3203 | 0.7668 → 0.7466 | 0.9777 → 0.9779 |
| 16000 | 9.3361 → 0.0905 | 11.1206 → 1.1077 | 4.1892 → 3.6300 | 4.7088 → 4.6117 |

At 16000/side, a separate cProfile region constructs/applies five ask-50001
quantity updates, `n=37..41`, without reservation timing. Prior: 323166 calls,
0.214 s total; five `Book.__post_init__` calls consumed 0.200 s cumulative,
through dataclass replacement revalidating already-validated immutable sides.
Candidate: 2406 calls, 0.010 s total; constructor revalidation is absent from
the reported top eight. Public-constructor validation is not a bypass target.
Exact object-identity reservation remains depth-sensitive: retain/release still
cost milliseconds at 16000/side. This is not constant-time or a general speedup.
A final heartbeat (`n=42`) and display evaluation at synthetic 7000000000 ns,
after the last real update at 42 ns, reported stale **false → true**.
The freshness threshold remains **5 s**; transport activity cannot refresh it.

**Finite pressure.** Five requested seconds, 6000/side Coinbase input alongside
Kraken's depth-25 native subscription, with six BTC/ETH/SOL quote watches
across both venues on, then off. Do not read 6000 as Kraken retained depth.
Authored rates: Coinbase books 20 Hz × four delta rows, Kraken books 4 Hz,
trades 10 Hz, quotes 2 Hz, heartbeats 1 Hz. Serial request lanes use registry
1 s, frames/ladder 0.25 s, market data 0.15 s, consumers 2 s and price 5 s.
All completed native frames are observed; full-depth oracle/market joins run
after load. Encode/send shares the event loop; setup includes snapshot work.
ASGI request pressure is not browser paint or WebSocket serialization.

The prior watches-on control **failed** `readiness_clock_not_joined_to_market_evidence`
for Coinbase book freshness; pure Kraken heartbeats were separately identified
as historical readiness stamps (two on, three off). Watches-off was explicitly
`diagnostic_only_not_validation`, not a passing candidate. Both retained cases
passed with no failures, zero sampled owner overflows and clean transport/task
cleanup. Readiness must join actual book updates or admitted non-history prints
within the same instrument, channel, clock, epoch and stream, not heartbeats.
Coinbase native reduce p50 was 4.300 → 1.284 ms (on), 4.387 → 1.192 ms (off);
tails and other lanes were mixed, not a whole-application latency improvement.

Natural `owner_busy` remained: candidate on had one Kraken busy frame; off had
two Coinbase busy frames. A **50 ms frame-acquisition guard** is not a response
deadline: cancelled lock waits exceeded it. Last-completed presentation is
unavailable/ineligible while busy, not newly current evidence. A separate
scripted **2.2 s held-owner-lock** showed “presentation busy · retained view”
for both lanes; **10 s quiet tape** then showed stale actual prints beside an
eligible native book and current quote, before both native lanes resumed current.
The owner was unchanged. These fixed status labels describe independent evidence,
not substitute freshness; the scripted durations are not measured latency bounds.
Sequence correction is a correctness boundary, not permission to skip continuity.
Diagnose native receive/queue/decode/reduce → owner wait/observer → publication
→ browser receipt/ACK separately; this diagnostic ladder is not one shared clock.

**Illustrative Chromium window, not a matched A/B.** Eight requested seconds
after UI selection, before versus source-accepted: 36 frames each, 33 → 36 ACKs,
3 → 0 pending at stop. CDP same-clock receive-to-ACK p50/p95:
243.05/526.96 → 114.49/216.05 ms. rAF mean/max: 38.91/233.3 → 20.39/133.3 ms;
gaps over 50 ms: 46/206 → 6/394. Candidate rAF percentiles retain only the
first 256 gaps (138 omitted); these are paint opportunities, not GPU completion.
Both report zero browser errors and **native_readiness_certified=false**;
the source-accepted window includes one noncurrent trade-readiness sample.
Different advancing populations/setup make this illustrative, not apples-to-apples
or causal evidence. The later operator **budget-label-only correction** is
outside this window; these observations neither measure nor certify that fix.

## Phase IV.2 — Production browser work

[Reproduction and raw evidence fields](DEVELOPMENT.md#measuring-task-navigation-in-chromium).
A = qualified observer main `ff589afe`; B = frontend scheduling change. Locked
Node 22.22.0 and Playwright Chromium, production Vite assets, same Mac,
ordinary CLI server with the same generated PR9.1 replay registered. Fresh
browser/context per run, already-ready synthetic **demo**, Coinbase BTC-USD
paused at D169, 500 ms dwell after each action. Three runs per build and width,
serial A then B; a separate trace and 30-cycle document per build at 1440.
No OS cache eviction. Figures are **not** cold server startup, live capacity,
compositor completion or measurements of human task time.

Each run starts in Market, then visits Microstructure, Capture & Replay,
Simulation, Research, System and Market, repeating that cycle twice. Cold is
the first visit to each non-Market task; the first return to Market is neither
a cold visit nor a warm repetition. Warm uses 36 clicks per width per build.
Trusted click → first rAF with the intended active task and its usable controls
or chart → next frame. A returning pane can be showing the retained matching
view, not a newly fetched observation. Startup is document navigation to this
Market opportunity. HTTP counts include all page API requests, not assets,
WebSocket messages or out-of-band setup/cleanup.

| CSS viewport | Useful Market A → B, all ms | First Microstructure median ms | Warm p50 / p95 ms | API requests, all runs | Script CPU median ms |
| --- | --- | ---: | --- | --- | ---: |
| 1440×900 | 1222,1442,1231 → 1056,1122,1154 | 274 → 170 | 30.1 / 74.1 → 27.4 / 69.4 | 130,130,129 → 44,44,44 | 1426 → 877 |
| 1920×1080 | 1017,1170,1450 → 1309,1124,1110 | 234 → 162 | 31.8 / 69.5 → 29.5 / 78.7 | 130,133,131 → 45,45,45 | 1460 → 956 |
| 390×844 | 1029,1039,1114 → 1090,1021,997 | 258 → 159 | 26.5 / 62.9 → 27.5 / 64.0 | 122,122,123 → 44,44,44 | 1355 → 897 |

**Retain for work avoided, not universal latency.** Paused, caught-up reads
continue at a lower cadence with explicit wakes; no page is dropped from an
active drain. New views do not pay a 120 ms edit debounce. Start financial
and research delegates only on demand and preserve their real mounted drafts
and deactivation effects. A separate React commit-hook diagnostic recorded
230 → 142 commits, with Chromium main-thread Layout 177 → 152 calls and
Paint 568 → 478. These trace scopes overlap; do not sum them. Peak sampled
unforced JS heap medians fell 24.5 → 16.0 MiB (1440), 23.7 → 16.3 (1920),
21.8 → 15.5 (390). Not retained-heap or process RSS claims.

Pooled warm nearest-rank p50/p95/max **29.2/68.5/81.4 → 27.6/73.3/87.6 ms**;
**81 → 80 of 108** below 50 ms. Genuine visualization ACK p95/max across
27 observations per build **49.6/83.4 → 36.8/40.4 ms**. Keep reception before
decode, successful draw, exact identities and two visible opportunities; never
relocate the clock or acknowledge a hidden canvas to meet a target. All 19
screens/steps completed per run. A's third 1440 run reported a cancelled ladder
read when leaving the pane; it remains in all denominators, not a clean receipt.

| Extended single-document control, 1440 | A | B |
| --- | ---: | ---: |
| Wall, seconds | 127.38 | 125.80 |
| API / market-data requests | 1143 / 773 | 398 / 63 |
| Known API response body bytes | 10,725,701 | 1,376,573 |
| CDP ScriptDuration / TaskDuration, ms | 8101 / 20756 | 4365 / 15793 |
| Sampled JS heap after first cycle / peak / final, MiB | 17.12 / 35.25 / 28.52 | 10.19 / 25.13 / 25.03 |
| Warm p50 / p95 / max, 180 clicks, ms | 28.4 / 67.1 / 78.3 | 28.6 / 64.9 / 71.3 |
| Interaction + dwell rAF gaps, p95 / max, ms | 16.7 / 83.3 | 16.7 / 66.7 |
| Visualization ACK p95 / max, 31 each, ms | 34.9 / 35.0 | 33.4 / 39.5 |

Four of 6853 vs two of 6782 interaction/dwell gaps exceeded 33.34 ms.
The script preserves setup and screenshot gaps separately. Full heartbeat
Frames, cursor ownership checks and chart updates remain; this is not sustained
60 FPS or a sub-frame guarantee. The warm p95 regressed in the short cohort.

**Rejected pilot:** requesting the source directory while the plot bundle
loaded did not reliably shorten startup (1440: 1556,1308,1116 ms; 1920
outlier 2338 ms) and could retain a loading descriptor across startup. Removed
it. Immediate reads without a reset/intent fence could query a previous lens
or price step; a pilot also logged a ladder cancellation on cycle 30. On the
retained build an instrument change after manual grouping issued a fresh
auto-centered query and a directory handoff from System to Price issued no
old-lens visualization requests. Do not remove ongoing native checks, retain
offscreen chart canvases or skip command/generation fences for faster returns.

**Controlled live-shaped negative and correction.** Two repetitions of both
`live-reliability.spec.ts` exact-pin and 20-switch scenarios at 1440 and 390,
one worker, zero retries, authored loopback protocols. On the intermediate
build, 7/8 passed: one narrow exact-pin sample took **128.1 ms** against 100;
the document's largest rAF gap was 183.3 ms, not proof it caused that delay.
The other narrow repetition took 22.6 ms. Its paused 30-cycle control had
39.7 ms ACK p95, 42.1 ms max. Do not replace this failed result with a rerun.

An independent 12-switch Price → Resting probe per width found just 1–5 ms of
drawing on most views, but first draws started 91/107 ms after network response
end at 390/1440. Network end is earlier than the app's completed-body receipt.
Avoid racing the initial plot resize and commit a new draw before the browser
paints that React update. Retained redraws still coalesce. The probe's click
time did **not** uniformly improve: a later 1440 switch took 1022 ms, including
197 ms to issue the request and 787 ms to its response end. These continuously
advancing inputs are not matched snapshots.

With that change all 8 scenarios passed; both builds completed 80/80 scheduled
switches/restores, no stale flashes. Pooled p50/p95/max across the original
`b8106040` and retained controlled builds respectively: **33.7/59.4/63.1 ms**
(37 paints) and **34.9/70.8/94.3 ms** (39). The controlled tail **worsened**;
do not generalize the paused result to advancing markets. The two-frame gate,
admission clocks, visibility and failures were not relaxed. No external feeds.

## Phase IV.1 — Terminal observer navigation

[Authority and limits](REPLAY.md#terminal-navigation-cuts) · [Independent controls](FORMAL_CORRECTNESS.md#terminal-observer-cuts)

Three fresh interpreters on each side, serial **AAABBB** on the two-core Intel Mac,
Python 3.13.5, hash seed 1, GC on. A is `b8106040`; B is the observer change.
Identical [driver](../tools/benchmark_navigation.py), no warmup or discarded runs.
One paused 180 s synthetic source, 6,970 delivered transactions, six observers,
no Paper run or alert commands. Each column lists **every run in order**.
Request times include TestClient and response construction, not browser/network;
startup starts at lifespan entry after imports, stops at source-ready, and is
not first useful data. Peak process RSS includes untimed evidence collection.

| Operation | A (ms unless marked) | B (ms unless marked) | Median A/B |
| --- | --- | --- | ---: |
| Source startup | 2599.93, 3139.22, 2540.64 | 2491.14, 2399.18, 2335.50 | 1.08 |
| Create BTC-USD | 137.68, 188.41, 139.20 | 98.87, 91.01, 86.12 | 1.53 |
| First D5000 | 2446.91, 2918.27, 2333.24 | 2185.22, 2141.32, 2147.80 | 1.14 |
| Back D1200 | 554.52, 605.79, 540.98 | 501.53, 590.06, 564.52 | 0.98 |
| Return D5000 | 2297.96, 2428.29, 2217.39 | 86.49, 84.33, 84.37 | 27.24 |
| First ETH-USD | 2391.73, 2181.94, 2371.97 | 2079.17, 2117.95, 2169.61 | 1.12 |
| Return BTC-USD | 2340.33, 2340.41, 2398.22 | 92.64, 84.96, 85.03 | 27.53 |
| Seek D5001 | 2337.64, 2221.89, 2412.19 | 212.39, 206.48, 210.52 | 11.10 |
| Step D5002 | 36.15, 31.29, 35.19 | 34.63, 32.82, 30.90 | 1.07 |
| Eight requests, wall | 12542.93, 12916.30, 12448.38 | 5290.94, 5348.94, 5378.87 | 2.34 |
| Eight requests, process CPU | 12269.09, 12336.22, 12091.47 | 5184.74, 5256.11, 5272.35 | 2.33 |
| Lifetime peak RSS, MiB | 91.20, 93.16, 93.16 | 104.75, 103.73, 104.70 | 0.89 |

All six runs matched on selection, readiness, cursor, lexical books and analytics
and presentation fingerprints at all eight operations. In a separate instrumented
process per side, callback counts per observer were
`338/5000/1200/5000/5000/5000/5001/1` → `169/5000/1200/0/5000/0/1/1`.
At first D5000, inclusive VisualHistory + analytics thread CPU was 1336 → 1058 ms.
A scaled profile found 22,188 trims over 850 deliveries; keep same-clock expiry
even on peer callbacks, but avoid idle queue setup, repeated event filtering and
the unconditional book-key set. Selection precedes bootstrap rather than repeating it.

**Trade-off:** returning to a visited cut is fast; cold instrument selection
still costs seconds. D1200 regressed slightly and B retained more memory. Do not
infer a startup win from run order or a tail guarantee from three samples. Exact
hits still construct and validate fresh owners. Suffix admission also accounts
the retained graph. Reject sharing live owners, canonical-hash shortcuts and
independently decoding aliased visual books. A persistent tree or eager precompute
would add new invalidation, residency and publication costs without eliminating
the measured first-pass work. No speed claim for configured accounting.

To repeat, place the same driver in both isolated source trees and run each
command with the provisioned Python from that tree. Retain output privately.
The optional shorter profile is diagnostic only.

```sh
umask 077
out=$(mktemp -d)
for i in 1 2; do .venv/bin/python -B -m tools.benchmark_navigation > "$out/$i.json"; done
.venv/bin/python -B -m tools.benchmark_navigation --observers > "$out/3.json"
```

**Separate disk control.** Generate [PR9.1](trader-first-terminal/README.md#pr91-generated-native-replay)
once, keep those same 68 declared files outside the checkout and open independent
owners. Order `ABBAAB`; new interpreter per sample. Time the runtime's
`_capture_descriptor`, `create("replay", source_id, coinbase_btc_usd_id)` and
awaited `session.control(str(session.generation), action, delivery_index=str(n))`
through the returned frame, **without** HTTP or the demo loader. Fingerprint
all reducer-state bytes, auxiliary state, clock hash, six observer checkpoints,
visual byte count and trade floor after each operation outside timing.
All six runs agreed at the six checkpoints. The step followed D1672, including
real fixture discontinuities; replay agreement does not recover lost history.

| Operation | A ms, in run order | B ms, in run order |
| --- | --- | --- |
| Catalog verify | 3245, 3492, 3795 | 3102, 3342, 3477 |
| Create incl. second verification | 2809, 3063, 6037 | 3081, 2664, 3025 |
| Seek D1518 | 3122, 3416, 3750 | 3137, 3101, 3452 |
| Seek D700 | 1517, 1551, 1627 | 1431, 1513, 1712 |
| Return D1518 | 3034, 3307, 3362 | 88, 86, 96 |
| Seek D1672 | 3475, 3526, 3674 | 406, 408, 555 |
| Step D1673 | 22, 21, 24 | 20, 16, 20 |
| Return D1518 | 3539, 3219, 3312 | 97, 83, 100 |

## Current workload isolation and retained measurements

Python remains the native book, analytics, replay and paper authority; there
is no Rust HFT engine. The [live-reliability receipt](OMP_UPGRADE_HANDOFF.md#live-reliability-follow-through)
records the following local measurements and their failed preceding attempts:

| Boundary | Implemented isolation | Retained measurement scope |
| --- | --- | --- |
| Required analytical queue | Shared immutable books, side tuples and levels are charged once across queued **and in-flight** ownership, including tracker overhead. Reservations roll back on rejected admission and release at last reference. Caps remain **256 deliveries / 128 MiB**; admitted events are not coalesced. | The same 32-delivery deep-book burst charged 163.49 MB before versus 22.66 MB with tracking overhead; retain/release averaged 111.5 ms for that burst. |
| Catalog transport | Catalog-worker encoded-response LRU, **8 scopes / 64 MiB**, complete metadata/readiness keys and strong ETags; React keeps URL-local validators and only reuses a successfully validated object. | A live catalog returned 17,337,743 bytes with 200, then zero bytes with 304. This is not a catalog-wide response-size guarantee. |
| Paper history | Strict durable-payload validation before caching immutable small summaries and SHA-256 identities; **1000 entries / 8 MiB**. Cold listing uses a catalog-worker-owned read-only SQLite connection, outside analytical ownership. | Five repeated listings on the observed 28-run database fell from 624 ms to 9 ms, with 137 KB of cache charge. This is not a fresh decode latency bound. |
| Hot HTTP JSON | Session-frame and market-data `JSONResponse` encoding runs on the existing catalog/read worker instead of repeating FastAPI's recursive encoding on the event loop. | Earlier scheduling traces attributed about 2.0 s CPU across 210 market-data responses and 1.5 s across 61 session-frame responses to redundant encoding; these are trace totals, not per-request latency percentiles. |
| Live market queries | A frozen completed-prefix view shares immutable native data and copies ownership/retention maps; paging, valuation and DTO construction run on the read worker. Replay readers stay on their owner thread. | Bounded runtime/API regressions and the live receipt support the ownership correction; no isolated speedup or sustained throughput is asserted. |

The final recorded two-client Binance spot/Paper pressure scenario observed
zero overflows over 30 samples per client, queue highwaters 79/63 and 5,001
retained bid levels per client. This finite observation neither proves complete
exchange depth nor upgrades earlier incomplete captures or certifies a 24-hour
soak. Real distinct-data overflow still fails closed. Native reconstruction
depth, financial precision, freshness gates and required-event fidelity were
not relaxed to obtain these results. These analytical-queue bounds are distinct
from the recorder's **4096 items / 128 MiB** and market-history retention bounds.


## Historical starting point (M1)

The recorded baseline is [m1-core-initial-benchmark.json](evidence/m1-core-initial-benchmark.json): Python 3.13.5 on macOS 13.7.8 x86_64, a synthetic 40,000-level book (20,000 per side), and 30 single-price delta transactions.

| Measurement | Milliseconds |
| --- | ---: |
| Initial snapshot | 2229.482293 |
| Delta p50 | 39.861841 |
| Delta p95 | 75.126779 |
| Delta p99 | 95.285309 |

The baseline dataset SHA-256 is `24a7a27e39a718517ddc7449010266ac52c016dba82b286112b4a381b1f7e131`. This is core-only synthetic evidence, not ingest-to-publication or browser latency. The normal-workload p95 target is **25 ms or less**; the recorded baseline does not meet it. Thirty samples provide only preliminary tail-latency evidence.

The implementation worker did not run measurements during concurrent source edits. Subsequent integration measured the same initial workload at snapshot **937.89 ms**, delta p50 **3.51 ms**, p95 **8.49 ms**, p99 **10.55 ms** (`m1-core-optimized-benchmark.json`). A larger finite workload then measured normal-load p95 **9.43 ms** and 2× burst p95 **30.08 ms** (`m1-core-benchmark.json`). These remain core-only results; cold snapshots and end-to-end queue/render/capture are separate.

## Source-level diagnosis and changes

Source inspection, rather than a sampled profile, identified redundant work in `BookReducer.apply`:

- Both full dictionaries were copied before determining whether either side changed, including for controls and ignored updates.
- Both sides were sorted to validate a candidate, sorted again to commit it, and the prior maps were sorted again to detect economic changes: up to six full-side sorts per accepted transaction.
- Both committed dictionaries were rebuilt even when already complete and ordered candidate tuples were available.
- Public `Book` construction rescanned every level's type and ordering. Quality-only replacement repeated that scan despite unchanged immutable economics.
- New `Level` construction repeated bounded Decimal validation already established by `LevelChange`, instrument/protocol validation, and incremental-result validation. This was per changed level, **not** a full-book Decimal reparse on every delta.

The reducer copies only a side receiving a write, once per source message. Untouched dictionary ownership remains with the reducer; no dictionary is exposed through a `Book`. Sorted immutable tuples are cached with the committed maps, reused for untouched sides, checkpoint creation, change comparison, and quality-only publication. A changed side now uses a bounded sparse candidate or one full sort, and the exact candidate supplied to checksum and candidate hooks is published. The candidate dictionary itself becomes committed state after validation; it is rebuilt only if venue-opt-in truncation actually discards levels.

Unmodified `Level` objects are shared safely because both the dataclass and its Decimal fields are immutable. Changed-side copying and tuple construction/comparison still scale with depth; this is not a claim of constant-time updates. Sparse deltas use binary search into the committed tuple and copy unchanged runs only when distinct changed prices per side are **≤min(64, n // 64)** for that side's prior level count `n`. Snapshots and dense changes use full sorting. A payload larger than the sum of the two side budgets conservatively disables sparse construction (including duplicate-heavy payloads); touched sets are collected outside the per-level validation loop. No mutable public view, native rewrite, or second precision convention was introduced. Instrument validators still run for every incoming change, even when its price/quantity is numerically unchanged.

### Historical workspace optimization cycle

The [workspace report](WORKSPACE_IMPROVEMENT.md#final-native-measurements) separates that cycle's final native measurements from the historical M1/M3 results below. Three alternating runs of the identical 20,000-level-per-side, 300-delta workload show median run p50/p95/p99 **5.106/8.557/10.296 → 2.107/3.487/4.272ms** at 100/s and **4.242/7.428/10.785 → 1.912/3.223/4.556ms** at 200/s. Full run ranges, snapshots, CPU/RSS, source/dataset hashes and commands are in that report and the `verified-*` raw evidence, not the intermediate `core-*-final-*` files.

The initial `n // 8` sparse threshold regressed dense updates; a cap of 64 still regressed 128-level sides with 16 changes. The final depth-relative threshold and removal of dense per-level bookkeeping bound that cost. Three repeated 24-sample crossover runs retain exact lexical final-level parity, but tiny-book microsecond overhead and dense variance/regressions remain: this is not a universal speedup. Final raw and normalized replay each complete 4,276 deliveries with the original book/state/clock hashes. The original recording benchmark completed only 1× writer/parity before a 600s process deadline; 2×/saturation and sustainable capacity are not established by this cycle. Browser presentation and public-feed network latency are separate from reducer timing.

## Trusted construction invariants

Public `Level(...)` and `Book(...)` constructors retain their validation. Wire decoding and checkpoint restoration still validate public values. Only the reducer uses private trusted construction:

1. A `LevelChange` has already established a bounded, finite, positive Decimal price and the absolute/incremental quantity policy. Instrument or protocol price checks and instrument quantity/lot checks still run for each change.
2. Incremental arithmetic uses the dedicated Decimal context and revalidates the **result**, including magnitude, precision, and nonnegativity. Zero deletes and never becomes a `Level`; every retained quantity is strictly positive.
3. Candidate maps provide unique Decimal price keys; full sorting or bounded merging with previously validated tuples creates strictly ordered tuples. Latest lexical price and quantity values remain in the stored `Level`, even when an equal dictionary key has an older lexical form.
4. Every event in a message is processed before nonempty/noncrossing, checksum, and candidate checks. Copies are not committed on corruption, sequence failure, or hook rejection. Rejection can publish invalid quality on the old economics, but cannot alter a previously published book.
5. Book identity and epoch come from validated reducer configuration; revision is a nonnegative counter; provenance comes from the accepted envelope. All published levels, tuples, and quality values are immutable.
6. A quality-only replacement retains previously checked sides and provenance. Reset clears both maps and tuple caches. Restore populates caches from validated checkpoint state tuples, preserving exact lexical values; it performs all compatibility/precision checks before changing reducer state.

Consumer tests in `tests/test_workstation_core.py` cover old-book immutability, untouched-side identity and economics, reuse of unchanged levels, public-constructor rejection, trusted-path use, both-side rollback, negative/overflow incremental results, checksum lexical values and failure, full-depth retention, venue truncation, checkpoint parity, full-snapshot versus delta reconstruction, and existing sequence/epoch/protocol-hook contracts.

## Reproducible follow-up benchmark

Run from the repository root using the project's configured Python environment. The following creates a deterministic workload with the baseline's dimensions and prints its own dataset hash. It is a new reproducible fixture, not a claim to recover the original baseline's exact bytes. Event construction and hashing are outside the timed reducer calls; the results therefore exclude decode, network, checkpoint serialization, and UI costs. Snapshot and delta calls are checked for recovery rather than silently timing rejected input.

```python
from decimal import Decimal as D
from hashlib import sha256
from math import ceil
import json
import platform
from time import perf_counter_ns

from src.workstation.book import BookReducer
from src.workstation.events import BookUpdate, LevelChange, SubscriptionKey, synthetic_envelope
from src.workstation.instruments import synthetic_instrument
from src.workstation.wire import dumps

instrument = synthetic_instrument()
key = SubscriptionKey.for_instrument(instrument)
reducer = BookReducer(instrument, key, segment_id="synthetic-segment")
levels_per_side = 20_000
changes = tuple(
    LevelChange("bid", D(30_000 - index), D("1.000"))
    for index in range(levels_per_side)
) + tuple(
    LevelChange("ask", D(30_001 + index), D("1.000"))
    for index in range(levels_per_side)
)
snapshot = synthetic_envelope(
    instrument, BookUpdate("snapshot", changes), key=key, ordinal=1
)
deltas = tuple(
    synthetic_envelope(
        instrument,
        BookUpdate("delta", (LevelChange("bid", D("30000"), D(index + 2)),)),
        key=key,
        ordinal=index + 2,
        mono_ns=index + 2,
    )
    for index in range(30)
)
dataset_hash = sha256(dumps((snapshot,) + deltas)).hexdigest()

start = perf_counter_ns()
result = reducer.apply((snapshot,))
snapshot_ms = (perf_counter_ns() - start) / 1_000_000
assert result.recovery is None and result.book is not None
samples = []
for event in deltas:
    start = perf_counter_ns()
    result = reducer.apply((event,))
    samples.append((perf_counter_ns() - start) / 1_000_000)
    assert result.recovery is None and result.book is not None
    assert len(result.book.bids) == len(result.book.asks) == levels_per_side
samples.sort()
print(json.dumps({
    "scope": "synthetic core-only transaction, not ingest/UI benchmark",
    "platform": platform.platform(),
    "python": platform.python_version(),
    "levels_per_side": levels_per_side,
    "updates": len(samples),
    "snapshot_ms": snapshot_ms,
    "delta_ms": {
        label: samples[ceil(fraction * len(samples)) - 1]
        for label, fraction in (("p50", .50), ("p95", .95), ("p99", .99))
    },
    "percentile_method": "nearest rank",
    "dataset_sha256": dataset_hash,
}, indent=2))
```

Integration should run the core consumer suite and core type checks once after concurrent changes land, then run this benchmark in the same environment before deciding whether further data-structure work is justified. Preserve new measurements separately from the original evidence. A convincing latency acceptance result additionally requires representative live workloads and a larger sample population.

## Historical finite managed-recording benchmark (M3)

`tools/benchmark_recording.py` complements the synthetic reducer benchmark. It reads an explicitly selected finalized managed capture and exercises the production `RecordingReader`, `Recorder` worker, `RecordingProjection`, and both raw and normalized `ReplaySession` paths. It does not import a toy reducer, open exchange connections, replace the source capture, or claim original network/publication latency.

Run with the repository's recording dependencies installed. Both source and output arguments are required; the source is a **session directory**, not its containing store. The output root must not exist and cannot be inside the source session. Each invocation creates its own `baseline`, `burst_2x`, and `unpaced_saturation` managed stores plus `report.json`. Choose a new root for every comparison; do not reuse or remove the evidence from an earlier run.

The two retained full-depth inputs can be exercised with:

```sh
.venv-upgrade/bin/python tools/benchmark_recording.py \
  --source data/m2-smoke/live-cli-gry1ld8s/captures/9b355ab1-b2a2-4dbb-ae67-a47710272382 \
  --output-root data/m3-profile/complete-recording-benchmark \
  --max-source-records 10000 --max-source-bytes 1073741824 \
  --max-load-seconds 180

.venv-upgrade/bin/python tools/benchmark_recording.py \
  --source data/m2-soak/run-1793513547763496000/store/51d3dc95-be2e-4210-ad4a-b1b29e84476c \
  --allow-incomplete \
  --output-root data/m3-profile/incomplete-prefix-benchmark \
  --max-source-records 10000 --max-source-bytes 1073741824 \
  --max-load-seconds 180
```

The retained complete source's manifest SHA-256 is `c1f2b35a0f5c897679cc9aa53a2e6bece6019945e094f1daabb34b67bc237cbf`. The failed soak prefix's manifest SHA-256 is `f970da57bf56929251420243cb46be2d901445d31622d194cfe31dffcbfadc64`: 609 raw frames, 522 normalized events, 432 batches, and 60 checkpoints. Its original `queue_overflow` makes it **incomplete**, regardless of whether every retained byte is subsequently copied. The long collector command duration is not a healthy capture duration. A missing retained Gap does not establish that no input was lost.

These are command recipes, not new measured results or a claim that the failure is fixed. Public capture files remain local/ignored and are not redistributable fixtures. Integration must run the commands after all production changes land and preserve both reports when comparing revisions.

Final-code streaming run: `data/m3-profile/final-complete-streaming/report.json`, retained as [`m3-recorder-final-streaming.json`](evidence/m3-recorder-final-streaming.json). All three finite loads retained **679 raw / 703 batches / 826 events**, with exact raw/normalized records, original final book/state, raw-versus-normalized replay, and strict checkpoint-seek parity. Effective periodic cadence1000 intentionally differs from the source's100; regenerated checkpoint bytes are therefore not identical. Required boundaries produced144 checkpoints. Hardware: MacBookPro14,1, Intel i5-7360U2.30GHz,4 logical CPUs,8GiB RAM; Python3.13.5,macOS13.7.8.

| Final streaming load | Scheduled span s | Producer s | Queue high-water | Writer projection p95 ms | Accepted→worker p95 ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline | 25.016 | 25.036 | 51 | 5.979 | 337.588 |
| 2× | 12.508 | 12.598 | 27 | 4.830 | 11.715 |
| Unpaced finite input | — | 4.391 | 90 | 3.420 | 440.023 |

These are recorder-path timings, not receive→valid or live-network latency. Cold snapshots/checkpoint serialization produce long tails: baseline accepted→worker p99 **706.423 ms**, writer-event-inclusive p99 **381.948 ms**. Zero rejected/unoffered inputs does not establish low latency. Streaming generation limits the unpaced load, so peak sustainable throughput/saturation is **not demonstrated**. Full stage distributions, CPU/RSS, event/depth mix and hashes are retained in the report. The separate bounded predecoded arrival-isolation run is required before claiming the writer handles intended burst arrivals.

Final bounded-predecoded run is retained in [`m3-recorder-final-predecoded.json`](evidence/m3-recorder-final-predecoded.json). The failed soak's original incompleteness remains sticky. Baseline and 2× both retained the entire available **609-raw/432-batch** prefix with exact raw/event/final book/state and checkpoint-seek parity. Baseline producer **6.785 s** versus scheduled **6.773 s**, queue high-water **228**; 2× producer **3.400 s** versus **3.387 s**, queue high-water **256**, synthetic lateness p95 **15.355 ms** / p99 **48.767 ms**. This confirms finite writer-arrival absorption, not a live-pipeline guarantee. Unpaced offers reached the unchanged512-item limit in **0.118 s**, with one rejected offer and **281 raw / 232 batches unoffered**. That truncated output is explicitly incomplete; raw/normalized replay still agreed on its retained prefix. Do not report the unpaced case as full-source parity.

### Workload and resource contract

All three loads use the source's exact session/clock identity, stream specifications, configuration, raw bytes, normalized transaction boundaries, and delivery ordering. The writer regenerates checkpoints through its normal projection. Production queue limits (512 items / 128 MiB), subscribed native depths, and required-event handling are unchanged. The report includes stream/assets/venue metadata, source-mode/event/update mix, maximum observed retained bid/ask levels by stream, receive-time spans, aligned-second peak rates, and measured achieved rates.

The baseline follows a **synthetic receive-monotonic-highwater schedule**. Raw frames are streamed in ingest-ordinal order ahead of the normalized batch that requires them; batches remain in callback delivery order, even when their receive ordinals regress. The schedule advances only to a new receive-time highwater. The 2x burst uses the same input/order with all schedule offsets divided by two. Old captures do not contain actual processing/publication timestamps, so neither schedule is a reconstruction of original callback publication timing. Input read/decoding cost and producer overhead can make deadlines late; that lateness is explicitly reported rather than hidden by per-item relative sleeps.

The third load offers the same finite source without pacing. It measures a finite saturation **attempt**, not a universal throughput limit. `queue_capacity_reached` is reported only for actual `queue_overflow`; otherwise saturation remains unproven because file generation, the producer, or short input may be limiting. A rejected offer ends that load without retrying, discarding required events, enlarging the queue, or silently slowing the source.

Admission defaults are 2 GiB of declared source files and 100,000 source records (the sum of raw frames, normalized batches, normalized events, and checkpoints). Larger sources are rejected before full verification, not silently truncated. After admission, the source receives full production verification. By default, processing retains only streaming iterator lookahead, production bounded reader caches/state, and a bounded timing reservoir (default 20,000 samples per stage; configurable with `--samples`). These are admission/history bounds, not a promise that decompressed resident memory equals compressed file size.

`--max-load-seconds` defaults to 180 seconds per producer schedule, followed by the production finalization deadline. It is checked between atomic operations and before sleeping to the next due item; it is not a hard process kill deadline. Source verification, hashing, replay/parity passes, a single synchronous decode, and file-system operations are outside that producer deadline. The CLI is finite because it traverses only the admitted recording; it is not a live collector or unbounded workload.

#### Bounded predecoded writer-arrival isolation

A reader-limited 2x run does not prove that the writer absorbed the intended 2x arrival rate. Preserve that streaming result, then use an explicitly separate writer-only arrival-isolation run:

```sh
.venv-upgrade/bin/python tools/benchmark_recording.py \
  --source data/m2-soak/run-1793513547763496000/store/51d3dc95-be2e-4210-ad4a-b1b29e84476c \
  --allow-incomplete \
  --output-root data/m3-profile/predecoded-cadence-1000 \
  --preload-byte-limit 134217728 --checkpoint-interval-batches 1000 \
  --max-source-records 10000 --max-source-bytes 1073741824 \
  --max-load-seconds 180
```

Repeat with `--checkpoint-interval-batches 100` and another fresh output root for a same-source comparison. `--preload-byte-limit` is opt-in and may not exceed **128 MiB**; the mode also enforces an independent **100,000 raw-frame-plus-batch item maximum**. The entire already-admitted source must fit both bounds. It is rejected rather than truncated when it does not. The tool accounts fixed list storage plus the production recorder's resident-size accounting for each retained immutable item, conservatively counting shared objects per item. Transient decoding allocations, production reader caches, and other process memory remain separate; this is an accounted retained-workload cap, not an RSS hard limit.

The preload/read/accounting pass runs once before any load timer and is reported separately with wall/CPU/RSS, item/byte totals and stage observations. Its reader is closed before the writer loads. Each load reuses those exact immutable raw frames and batches in the same order, without file generation on the timed arrival path. Public append validation/sizing, production queue limits, writer projection/persistence, output verification, and raw/normalized/checkpoint parity are unchanged. The report labels this mode `bounded_predecoded_writer_isolation`, not end-to-end capture. The same receive-highwater schedule is still **synthetic**; producer overhead/GIL contention can still produce measured lateness. Inspect scheduled span versus actual producer duration and lateness before drawing an absorption conclusion. Keep streaming and predecoded results separate, and do not edit benchmark/production source while a comparison run captures its hashes.


### What is actually timed

The JSON contains runtime/OS/CPU details, dependency versions, invocation/bounds, the tool hash, loaded workstation source-file hashes, source manifest/file hashes, and logical evidence hashes. Record hashing uses length-prefixed workstation wire bytes, preserving raw payload bytes and lexical normalized/checkpoint content while remaining independent of compressed file grouping. No Git state is altered.

| Report stage | Included work |
| --- | --- |
| `source_verification_and_hashing` | Managed integrity verification and streaming logical evidence hashing, outside load timing |
| `reader_batch_next`, `reader_raw_lookup` | Actual production reader calls, including bounded caches, file access and decoding where incurred |
| `load_generator_next_inclusive` | Streaming interleaving/reader work by default; traversal of retained immutable items in explicitly labeled predecoded mode |
| `producer_append_*_inclusive` | Public append validation, resident-size accounting and queue offer; **not** worker completion |
| `producer_queue_offer_*` | Actual production `_offer` call under its existing condition |
| `accepted_to_worker_dispatch_*` | Accepted item timestamp to writer method entry, including the worker's pre-dispatch disk check; not exact deque residence |
| `worker_raw`, `worker_events_inclusive` | Actual production write methods; event work includes nested projection/checkpoint/flush operations |
| `worker_projection_apply` | Actual writer-side projection application, not a copied implementation |
| `worker_flush_events`, `worker_save_projection_inclusive`, `worker_checkpoint_group` | Production Parquet flush/checkpoint stages; nested stages overlap |
| `replay_step_inclusive` | Production replay step including input lookup, projection, provenance/parity work and cursor updates |
| `replay_projection_apply`, `replay_raw_decode_and_projection` | Production normalized projection or raw decoding/projection respectively |
| `finalize_drain_and_seal_seconds` | Queue drain and managed output sealing, outside producer elapsed time |
| `worker_thread_wall_seconds`, `worker_thread_cpu_seconds` | Actual production worker lifetime and thread CPU; worker wall includes waiting for input and finalization, not just busy service |

Observed distributions report count, retained sample count, exact sum/max, and nearest-rank p50/p95/p99. All observations are retained until the reservoir cap; thereafter quantiles use a deterministic reservoir and are explicitly labeled sampled. Iterator/step timings include their final end-of-input call. Missing observations are not fabricated. Timing wrappers, locks and sampling perturb the benchmark; nested timings must **not** be summed as independent work.

Each load reports wall time, whole-process CPU, worker-thread CPU when the worker has terminated, process-lifetime peak RSS, queue count/byte highwaters, written/accepted/unoffered/rejected counts, terminal failure, gaps and incomplete reasons. RSS is not isolated per-load allocation; process CPU includes producer and worker. The three loads run sequentially in the same process, without evicting OS caches. Original capture drop counts and queue highwaters are unavailable from the manifest and are reported as unknown, not zero.

### Parity and incomplete evidence

The source is replayed from the beginning in normalized and raw modes. Each finalized benchmark output is independently verified, hashed, replayed in both modes, and sought to its end with strict checkpoint restoration (`checkpoint_policy="reject"`). Reports distinguish:

- Exact retained raw evidence and normalized delivery evidence.
- Exact regenerated checkpoint evidence, including observer state and checkpoint positions.
- Final source/output book and state parity, and raw/normalized replay state parity.
- Checkpoint-restored final state versus that output's own linear replay.

An output copied from an incomplete source is marked `benchmark_source_incomplete`. Exact original source reasons are stored separately in manifest configuration as `benchmark_source_incomplete_reason_count` and indexed `benchmark_source_incomplete_reason_00`… entries; the new writer's bounded64 diagnostic slots remain available for its own failures. Original source configuration pairs remain unchanged. Inputs whose combined configuration/provenance exceeds256 pairs, or already uses this reserved namespace, are rejected before writer creation rather than losing metadata. An old fatal source reason does not falsely mark the new writer terminal, and successful copying never upgrades an incomplete source. A failure or deadline produces an explicitly incomplete output; unoffered and accepted-but-not-written counts remain visible.

Earlier retained benchmark reports used `source:`-prefixed diagnostic reasons. Their source had fewer than64 reasons, so those recorded measurements remain intact. Final review exposed loss of the64th source reason at maximum capacity; the separate manifest-configuration representation fixes that boundary without changing market inputs, queue/depth limits or successful writer processing. Measurements remain tied to the exact code/tool hashes in each report.

Exit zero means the baseline and 2x loads completed with the required evidence/state/checkpoint parity and without a new terminal recorder failure. It does not mean the input was complete, prove saturation, or certify a live soak. Saturation rejection is an observation and does not by itself fail successful paced-load acceptance. A paced failure or parity discrepancy returns nonzero with `report.json` retained.

For an explicit checkpoint storage/seek tradeoff experiment, append `--checkpoint-interval-batches 100` or `--checkpoint-interval-batches 1000` and use distinct fresh output roots. Omitting the flag uses the production default of **1000 batches**; this tool never changes that default. The report records the optional override, actual output limits, source interval, effective writer interval, and whether those intervals match. The comparison uses the **effective output cadence**, whether selected by the production default or an explicit override. If it differs from the source (including older 100-batch captures), checkpoint byte/position identity is still reported truthfully but is not an acceptance requirement. Matching cadence still requires exact regenerated checkpoint evidence. Raw/normalized evidence, final book/state parity, and strict output checkpoint-to-linear state parity remain mandatory in both cases. Compare file bytes/checkpoint counts and seek time as well as worker throughput when evaluating the tradeoff. Recovery-boundary checkpoints remain governed by production code.

The implementation-stage note that no acceptance runs had yet been executed is superseded by the explicitly identified integration results above. Those historical results do not certify the current workspace cycle or repair an unrelated live soak.

## Terminal rendering benchmark

Build the frontend first, then run the owned-server benchmark while other local
collectors, test suites and verification browsers are stopped:

```sh
.tools/node/bin/node tools/benchmark_terminal.mjs \
  --url http://127.0.0.1:8010 --seconds 30 --speeds 1,2 \
  --instrument binance-global:spot-v3:spot:BTCUSDT \
  --viewport 1440x900 --output data/render-demo-1440.json
```

The command preserves the historical local Node/Python layout. With the
default locked environment, use `node tools/benchmark_terminal.mjs` and add
`--python .venv/bin/python`; the tool otherwise defaults to
`.venv-upgrade/bin/python`. Install the locked frontend dependencies and
Playwright Chromium before running; see [Development](DEVELOPMENT.md).

Repeat at `--viewport 1280x800` with a fresh output path. For an actual managed
capture, add `--manifest /absolute/path/to/manifest.json` and an appropriate
`--start-delivery`; the finite source must contain the entire measured interval
at the requested speed. The demo is explicitly synthetic, not captured traffic.
The selected viewport, full source catalog/identity, native depth, visible
liquidity/trade coverage and exact display controls are retained in the report.

The tool rejects occupied ports, starts and reaps its own Python API child,
disables inherited Python paths and stale bytecode reuse, and verifies the
served frontend bytes against the declared build. `benchmark_runtime.py` hashes
the resolved Python executable, shared Python library, loaded module files and
installed distribution versions before each cohort and at shutdown. Hashing is
outside measured cohorts. Runtime/module, project, dependency-manifest, built
asset or dataset drift prevents certification. Evidence files and screenshots
are exclusive-create, not overwritten by a later attempt.

ACK samples are selected by **request issue time**, not response arrival.
Responses drain for up to 15 seconds after the interval; failed, missing,
duplicate or malformed ACK evidence is not silently discarded. The only
permitted obsolete-generation HTTP rejection is a canonical older generation
of the pinned session, issued strictly before the cohort. Post-cohort HTTP
errors do not become setup exceptions. A canceled preparation ACK is retained
separately and accepted only with that same strictly older canonical generation
and pre-cohort issue fence; no measured ACK cancellation is excused.

The cohort pins session, generation, source, native instrument and playing
speed. It requires advancing replay delivery, selected-book receive-monotonic
time and chart windows across the interval, with no observed progress stall
over three seconds at 1x or faster (scaled inversely for slower playback).
The selected-book source-time rate must be within 10% of
the requested speed; its sampled achieved rate is reported, not inferred from
the speed selector. Minimum evidence counts, API errors, queue/evidence
overflows, frame ACK eviction and early source exhaustion remain separate
acceptance checks.

Pan (`ArrowLeft`) and zoom (wheel) must change their respective declared
geometry and reach an observed painted view. Control-to-paint and subsequent
Follow recovery are measured separately before the steady-streaming cohort.
Cursor responsiveness is sampled during streaming. Browser paint opportunity,
Canvas draw time, renderer CPU/heap observations and server publication-to-ACK
round-trip upper bounds are distinct; none is a GPU presentation timestamp.
The original 250 ms p95 publication-to-render budget is retained as a
conservative publication-to-ACK upper-bound check. A failed upper-bound check
does not prove one-way/GPU latency exceeded 250 ms.

Reports from earlier tool revisions remain evidence for their declared
measurement scope, not certification under these stronger lifecycle and runtime
checks. Current acceptance results belong in the milestone handoff alongside
failed/inconclusive attempts; implementing this tool alone is not a benchmark
pass.

### M4 measured acceptance and retained limits

The corrected absolute-deadline replay passed the declared synthetic180-second,
24-stream workload at both laptop sizes. Each speed had a30-second measured
cohort; all four cohorts passed lifecycle, achieved-rate, evidence, API and
provenance checks.

| Viewport | Requested speed | Achieved source seconds / wall second | Publish-to-ACK p95 ms |
| --- | ---: | ---: | ---: |
| 1440×900 | 1× | 1.0046 | 150.971301 |
| 1440×900 | 2× | 2.0350 | 203.463948 |
| 1280×800 | 1× | 1.0040 | 158.288256 |
| 1280×800 | 2× | 1.9909 | 196.094903 |

This is **not** full-depth recorded-load acceptance. The90-second real
Binance-global/Hyperliquid BTC/ETH/SOL capture (12 book/trade streams, manifest
`d12553c14ee31de1e66db3d2e9247000b81a976826f4f3da8ae072d4622ee5f5`)
retained functional/provenance correctness but measured only0.7685×/0.7320×
under requested1×/2×, with publication-to-ACK p95
438.695485ms/381.673751ms. Both cohorts are **inconclusive for the requested
rate and fail the original upper-bound budget**. The250ms threshold and10%
rate tolerance are unchanged. No depth or source events were removed.

`evidence/m4-real-replay-profile.json` separates production projection/reader
work from visualization/analytics on the same600 deliveries spanning9.176036
source seconds. Under cProfile these took2.958s/6.126s. The added observation
work is measurable, but this isolated profile does not explain all the
HTTP/browser workload slowdown; frame serialization, queries and owner
contention remain separate profiling targets. Full-depth performance and
sustained-capture acceptance remain open for M6, not silently replaced by the
passing synthetic result.

## Measured checkpoint serialization correction

`evidence/m4-wire-capacity-comparison.json` compares the pinned pre-correction
converter with the current converter on the same restored real checkpoints
from the retained incomplete30-minute capture. Three interleaved forced-cold
rounds per variant retained identical serialized and compressed hashes.

| Delivery | Baseline median total ms | Corrected median total ms | Corrected traced Python peak bytes |
| --- | ---: | ---: | ---: |
| 1000 | 601.81 | 601.26 | 18,785,098 |
| 65000 | 762.64 | 718.55 | 30,635,688 |
| 78000 | 763.56 | 715.89 | 34,972,222 |

The bounded per-call Decimal memo now accommodates more native checkpoint
values, and lexical encoding avoids a redundant conversion after validation.
Native-depth, queue and capture-fidelity limits are unchanged. These are
checkpoint construction/serialization/gzip diagnostics, not receive-to-valid
latency, disk/fsync capacity or a successful sustained-capture claim. Three
samples do not establish latency percentiles; the separate tracemalloc pass
perturbs timing and measures Python allocations rather than process RSS.
The original queue-overflow evidence remains failed. Full pipeline/soak
acceptance remains required in M6.

### Full-depth frame transport and observer correction

The production-frame profile `evidence/m4-real-presentation-profile.json` shows DTO conversion dominating frames carrying roughly10,000 native levels and growing display-evidence detail. The terminal already uses separate bounded ladder/history endpoints. Frame transport now publishes100 levels/side,200 profile rows and100 evidence records with explicit omitted counts; metrics, cost walks, native coverage and recording remain full-fidelity. Exact trade-evidence matching is indexed by price/taker side, preserving order and `(start,end]` matching.

| Same real12-stream capture, bounded frame | Requested speed | Achieved source/wall rate | Publish→ACK p95 ms | Workload certification |
| --- | ---: | ---: | ---: | --- |
| 1440×900 | 1× | 1.043115× | 122.492967 | Passed |
| 1440×900 | 2× | 1.521061× | 113.046112 | Inconclusive: under requested rate |

These30-second cohorts keep the original250ms budget and ±10% requested-rate tolerance. Functional, sample, runtime/assets/source and API checks passed, but the2× rate still fails certification; a responsive browser is not proof of sufficient native playback throughput. Raw local evidence: `data/m4-benchmark/bounded-presentation-real-1440.json`.

The subsequent2500-delivery profile covers44.476source seconds. Projection/reader took12.853profiled seconds; adding visualization/analytics took30.456. `_book_event` accounted for11.670cumulative seconds, including236,382 persistence-record constructions. `evidence/m4-real-replay-bounded-profile.json` retains the complete source hashes and call attribution. This motivates binary membership lookup over already validated sorted native levels and private mutable standing-evidence state, frozen only at public snapshot/checkpoint boundaries. Profiling overhead is material; actual browser rate and exact state-hash parity must verify the correction.

The same2500-delivery profile after the observer correction took19.437seconds with visualization/analytics; projection-only stayed12.929seconds. Both modes retained identical native book hashes, exact complete observer/state hashes and final delivery2800 against the before profile. `evidence/m4-real-replay-indexed-profile.json` retains the after code hashes and attribution. This is actual deterministic parity, not inferred from tests; browser-rate certification remains a separate gate.

### Certified real-capture render cohorts

After that correction, both laptop sizes passed actual1×/2× source-rate, functional, sample, API, lifecycle, loaded-runtime and served-asset checks on the same12-stream capture. All30-second cohorts retained the original250ms budget and ±10% rate tolerance.

| Viewport | Requested speed | Achieved source/wall rate | Publication→ACK p95 ms |
| --- | ---: | ---: | ---: |
| 1440×900 | 1× | 1.024933× | 221.510819 |
| 1440×900 | 2× | 2.065725× | 124.768204 |
| 1280×800 | 1× | 1.004050× | 102.686728 |
| 1280×800 | 2× | 2.046775× | 127.937354 |

`evidence/m4-render-attempts.json` retains these results beside every earlier failed/inconclusive attempt, exact commands/hashes/hardware, distributions and controls. Both `m4-real-render-{1440,1280}-2x.png` surfaces were visually inspected. The conservative historical32MiB budget truncates deep-book history well before some requested windows; missing regions remain hatched and disclosed. A busy owner can temporarily publish labeled last-completed diagnostic evidence. Neither condition is hidden by the benchmark. These results close finite playback/render acceptance, not sustained recorder or live-execution readiness.

## M5 measured recorder burst capacity

The merged-M4 public soak again reached the original512-item count bound;
`evidence/m5-merged-m4-soak.json` retains the incomplete capture and verification.
The queue was empty in41/54 sampled health observations. Retained receive-time
bursts reached1,114 raw-plus-normalized items in0.5s and1,566 in2s. Exact live
callback/checkpoint overlap was not measured and remains an inference.

`evidence/m5-recorder-capacity.json` retains the declared hardware/source pins,
original and2× finite schedules, writer/producer CPU, service profiles, queue
samples, drain measurements and exact raw/native/checkpoint parity. At2×,512
slots overflowed while2,048 retained all8,258 offered items, peaked at591 items /
9,226,391 accounted bytes and drained/sealed in0.711s. The independent128MiB
cap, native depth, required-event fidelity and checkpoint cadence are unchanged.
This measured finite-burst correction does not establish a30-minute or24-hour
soak pass. Historical512-item measurements above remain unchanged.

## Later M5 service correction and M6 acceptance

The preceding512/2048-slot results remain historical. A later live run exhausted
2048 recorder slots while the first Arrow table conversion initialized lazily.
Production now prepares an empty table under the real schema before admission
and uses4096 items with the unchanged128MiB byte cap. No raw input, required
normalized transaction, native depth or checkpoint cadence was discarded to
make this pass. The retained failed run, measured correction and fresh complete
18-channel30-minute capture are linked from [current readiness](READINESS.md).

The terminal's separate required analytical sink uses256 items/128MiB, counting
detached in-flight ownership until completion. It submits up to32 already-
admitted deliveries per worker call in original atomic order; it does not
coalesce analytical evidence. Per-immutable-book depth totals and frozen
standing-liquidity tuples are reused only while their native book identity is
unchanged. Freshness, clocks, trade windows, eligibility and checkpoints remain
independently evaluated.

The isolated5,000-bid/5,000-ask,100-clock-query diagnostic measured:

| Implementation | Wall seconds | Process CPU seconds |
| --- | ---: | ---: |
| Before immutable-book cache |3.415724936 |2.935197 |
| After immutable-book cache |0.094367886 |0.091319 |

Both the analytical snapshot hash
`d500b09b8b93c6ff8ebac290dbfc79644bb760bc554fafbf03dc248270af5957`
and checkpoint/state hash
`45f1baad1bf2dd28ac1e48a79545fb6d06abbd500a4fb6d0d59bb94656322c42`
were unchanged. The before profile exposed four million repeated valuations;
the fixed input/clock/script and original failure evidence are retained in
`evidence/m5-depth-service-before.json`, `m5-depth-service-after.json` and
`m5-service-integration.json`. The earlier asynchronous live profile also
included unrelated event-loop work and is not exclusive owner CPU attribution.

The M6 native receive-to-validation and four real1x/2x render cohorts,
including startup failures, causal measurement windows, limited burst margin,
commands/hashes and screenshots, are historical results linked from
[readiness](READINESS.md), not current-head certification.
Do not substitute reducer-only timing, a synthetic scheduling queue, original
recording timestamp age or browser draw submission for those boundaries.
Those declared normal-load measurements justified retaining Python rather than
introducing an unmeasured cross-language component.

## M6 complete-source finite replay

[Full report and embedded harness](evidence/m6-pipeline-90s.json) measured the
then-final native implementation on macOS13.7.8/Darwin22.6.0,
MacBookPro14,1, Intel i5-7360U2.30GHz,4 logical CPUs,8GiB RAM, Python3.13.5.
The complete12-stream Binance-global/Hyperliquid BTC/ETH/SOL source manifest is
`d12553c14ee31de1e66db3d2e9247000b81a976826f4f3da8ae072d4622ee5f5`:
4,252 raw frames,4,276 batches,4,523 events,192 checkpoints. Event mix is
2,371 book updates,2,068 trades,72 controls and12 explicit `owner_stopped` gaps;
zero gaps declare capture loss. Original dropped counts/queue highwaters were
not recorded and remain unknown. Neither venue supplies a book checksum in
these streams; sequence/shape validation is not a checksum claim.

All native depth was retained: Hyperliquid20 levels per side; observed Binance
maxima by book were4834/5000,5016/5002 and5008/5015 bid/ask levels. Native
retained depth is not complete venue-global liquidity. The source's89.207064s
raw receive span averaged47.664387 frames/s and50.702263 events/s; the peak
receive-highwater-aligned one-second bucket had193 raw frames.

Both paced runs decoded every raw frame exactly once, matched every normalized
transaction byte-for-byte and matched final book/state/clock. Scheduling follows
receive highwater in recorded delivery order, preserving994 disclosed receive
regressions rather than reordering source evidence. This is a bounded512-token
metadata queue feeding serial native raw replay, **not** the live feed queue.

| Finite load | Scheduled batches/s | Wall s | CPU s | Peak RSS bytes | Metadata queue highwater | Rejected / remaining |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
|1x|45.004662|97.658637|26.283855|227897344|111|0 / 0|
|2x|90.009325|49.766759|23.790763|217563136|228|0 / 0|

Every one of2,297 committed valid incremental transactions contributes to each
row below. Cold/recovery bootstrap, replacement/reset snapshots, staged updates,
trades and controls/gaps remain separate populations in the full report.

| Load / boundary | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: |
|1x native decode|0.511210|1.518246|4.004929|
|1x native reducer apply/validation|3.155741|7.287113|9.461381|
|1x complete raw replay step, including reader/parity/normalization|6.429200|12.744653|16.911342|
|1x synthetic metadata queue wait|0.269738|59.241244|1292.972496|
|2x native decode|0.463126|1.293993|3.935874|
|2x native reducer apply/validation|2.953460|5.884393|8.815897|
|2x complete raw replay step, including reader/parity/normalization|5.898796|11.143244|17.340272|
|2x synthetic metadata queue wait|4.555066|1754.379602|2354.861307|

Nested stages overlap and must not be added. These queue tails are retained,
not called live-latency passes. The original historical recording predates the
final source: its receive-to-normalized upper bound for valid incremental
transactions was p9567.236081ms/p99989.912102ms, exceeding the initial budgets.
It cannot separate original decode/validation or establish exact receive-to-valid
latency. Original timestamps remain unchanged. The separately captured M6
native live measurement in [readiness](READINESS.md) establishes only its declared
finite normal-load window, not an unconditional latency SLO.

## M6 recorder throughput and explicit saturation

[Complete writer report](evidence/m6-recording-90s.json) uses the same hardware,
complete source and unchanged production checkpoint cadence1000. All8,528
raw/batch inputs were predecoded under a128MiB admission limit; production
resident accounting charged38,146,891 bytes. Reader/decode transients and process
RSS are separate. Runs were sequential, without a concurrent collector/browser.

| Load | Offered batches/s | Written batches/s including startup/drain/seal | Load wall s | CPU s | Process lifetime peak RSS bytes | Queue highwater items / bytes | Complete |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |
|1x|45.001767|43.609867|98.051204|20.164639|258768896|161 / 8181261|yes|
|2x|89.998083|83.540845|51.184543|20.358186|335446016|229 / 8376926|yes|
|Unpaced finite saturation attempt|7784.556587|326.744213|6.319928|6.140228|346251264|4096 / 24957093|**no**|

The highest tested **complete paced** input sustained89.998083 batches/s for
47.512123 producer seconds, with83.540845 written batches/s over its entire
51.184543-second load. This is a finite demonstrated rate, not the absolute
maximum sustainable throughput or a long-run guarantee. Both paced outputs
preserved all raw/normalized/checkpoint logical bytes, all counts and final
book/state; raw/normalized replay and strict output checkpoint seek matched.
Both drained fully with zero rejection, zero accepted-but-unwritten records and
no deliberate drops. Their12 source gaps are explicit owner stops, not capture loss.

The unpaced attempt reached the real4,096-item production limit and rejected one
offer. It retained2,054 raw frames/2,065 batches, left2,198 raw frames/2,211 batches
unoffered and sealed **incomplete** with `queue_overflow` and
`benchmark_offer_rejected`. All accepted records drained; its retained-prefix
replay/checkpoint parity passed, but it does not match the complete source.
The326.744213 partial-write rate is not a healthy sustainable-capacity result.
No retry, hidden backpressure, increased queue or payload clipping converted
this overload into a pass.

| Load / measured boundary | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: |
|1x accepted normalized batch to worker dispatch|1.672749|77.358578|479.059693|
|1x worker event handling inclusive|1.896960|5.899325|14.765342|
|2x accepted normalized batch to worker dispatch|3.776684|394.746105|573.686811|
|2x worker event handling inclusive|1.817219|7.152962|14.229982|
|Unpaced accepted normalized batch to worker dispatch|3342.832984|4671.625415|5331.296837|
|Unpaced worker event handling inclusive|0.269659|3.997970|9.306110|

Dispatch includes pre-dispatch disk checks; inclusive nested stages overlap.
These are writer observations, not live receive-to-valid or browser latency.
Original capture dropped counts/queue highwaters remain unknown. The retained
version1 report incorrectly described original processing/publication stamps as
absent: this writer benchmark **did not analyze them**. The finite pipeline
report above does analyze available original stamps. The tool now emits version2
with `source_processing_and_publication_timestamps_analyzed=false`, not an
availability claim. Original reports were not rewritten. The corrected actual
tool completed all three native2-second demo loads with full source parity;
[smoke evidence](evidence/m6-recording-disclosure-smoke.json), Ruff lint and
format checks passed. Native production source and measurement code were unchanged.

The original complete source was copied non-destructively out of its temporary
worktree into ignored local data; all77 regular files matched SHA256:
[retention receipt](evidence/m6-source-retention.json). Large recordings are not
published to Git. On this workstation, reproduce with a fresh output directory:

```sh
uv run --locked --offline --no-sync python tools/benchmark_recording.py \
  --source data/m6-reference/4498db3b-f4a2-4fff-a32e-a97221fa21ee \
  --output-root data/recording-benchmark-reproduction \
  --max-load-seconds 180 --preload-byte-limit 134217728
```

Other machines must supply a verified source or generate the licensed synthetic
demo; they must not label a different dataset as this measured source.

## Phase II engine measurements

These are finite **synthetic, offline engineering measurements**, not trading,
prediction, live-capacity or browser-latency claims. Earlier sections remain
historical. The tables, hashes and recipes below through “Evidence scope” preserve
the original **pre-review, uncorrected Phase II B**. The later review-corrected
B measurements under [Pre-publication review](#pre-publication-review) also
predate the Paper defect correction and are historical, not measurements of
the new identity in [Paper baseline correction](#paper-baseline-correction).
Acceptance qualification is separate from these timing comparisons. The
[Phase II roadmap](ARCHITECTURE_ROADMAP.md#phase-ii--engine-acceleration)
owns the implementation decisions, independent assurance and remaining opportunities.

### Comparison and reproduction

A is the archived engine from `c635e64ca0654d689b2f3e10947735610ed7121e`;
B is the original pre-review working candidate. Both used the same locked environment:
CPython 3.13.5, macOS 13.7.8, Intel CPU with two physical/four logical cores,
8 GiB RAM and `PYTHONHASHSEED=1`. Each workload ran in a fresh process, from
its selected engine root: the current working directory selects the engine
before `PYTHONPATH="$candidate"` supplies the measurement tools. Process caches
were fresh; OS caches were not evicted. The serial phase order was
**A, B, B, A, A, B**; within every phase it was
**startup, forced, burst, steady, sustained, deep**, then the replay component
benchmark and a separate fresh-process navigation probe. Every engine run used
`--memory`, a separate untimed tracing pass.

| Workload | Shape | Raw / deliveries | Offered delivery rate |
| --- | --- | ---: | ---: |
| startup | Exact 1-second demo, including startup/source controls | 106 / 168 | Unpaced |
| forced | Eight Coinbase/Kraken BTC/ETH streams; 32 book recovery cycles, each with gap, reset and disconnect followed by source change, snapshot and update; other reducers remain cold | 200 / 392 | Unpaced |
| burst | Twelve Coinbase/Kraken USD streams, 121 ticks; initial snapshots and trades retained, startup controls removed | 1,452 / 1,452 | Unpaced |
| steady | Byte-identical raw and normalized history to burst; only offered schedule differs | 1,452 / 1,452 | 500/s |
| sustained | Twelve streams, 385 ticks; Coinbase BTC-USD retains 256 levels/side, changes touch and both level-128 quantities; crosses four default periodic boundaries | 4,620 / 4,620 | 700/s |
| deep | Two streams; Binance buffered bridge into 5,000 levels/side, lexical quantity changes, deletion/reinsertion and off-touch changes; unrelated Kraken recovery boundaries | 10 / 16 | Unpaced |

Rates are synthetic producer schedules, not original receive rates or demonstrated
capacity. Each delivery here contains one event. Bounds were unchanged:
100,000 input items/events/checkpoints, 128 MiB accounted input, 180-second
producer deadline, recorder queue **4,096 items / 128 MiB**, default checkpoint
cadence **1,000 deliveries**. Input construction/admission precedes timing.

This fresh-root recipe reproduces the engine/component protocol without naming
retained private artifacts. Run from the candidate checkout with the locked
`.venv` already installed; the temporary parent is new and every output root
must remain nonexistent until its invocation. Preserve outputs rather than
reusing or deleting an earlier root.

```bash
set -eo pipefail
umask 077
candidate=$PWD
python="$candidate/.venv/bin/python"
experiment=$(mktemp -d)
mkdir "$experiment/A"
git archive c635e64ca0654d689b2f3e10947735610ed7121e \
  src tests/fixtures/workstation/demo-v3.json tools/benchmark_recording.py |
  tar -x -C "$experiment/A"

pass=0
for side in A B B A A B; do
  pass=$((pass + 1))
  engine="$candidate"
  if [ "$side" = A ]; then engine="$experiment/A"; fi
  (
    cd "$engine" || exit
    export PYTHONPATH="$candidate"
    export PYTHONHASHSEED=1
    for workload in startup forced burst steady sustained deep; do
      "$python" -m tools.benchmark_engine \
        --workload "$workload" --memory \
        --output-root "$experiment/$pass-$side-$workload" || exit
    done
    "$python" -m tools.benchmark_replay --samples 3 \
      > "$experiment/$pass-$side-replay.json"
  ) || exit
done
```

The driver and workload generator are `tools/benchmark_engine.py` and
`tools/engine_workloads.py`; both sides use the same candidate-side driver and
workload generator. Recorder instrumentation comes from the sibling
`tools/benchmark_recording.py` or a byte-identical qualified copy; the six-run
archive included that qualified helper, as in the recipe above.
Path-free SHA-256 identities of the measured code:

| Identity | SHA-256 |
| --- | --- |
| A workstation source tree | `8f144bed08fd139b9635b023b7f8a9681beed45ebf341103a961a90694eb551c` |
| B workstation source tree | `169c03bdfe53ec862d387489bd37a808aa3325c073641d2beaafc2ae03d780b5` |
| Engine benchmark driver | `4c4d5ea74122deee3991268787deba86138224f5c0550e7ed4e8fcfcb3b2d508` |
| Workload generator | `82c24275f6b36aebf55cb4d068d637596ea349b943548aff0808a174c525cdde` |
| Recording benchmark helper | `18bab379062016edd91e5ee24391a8ad9aab97307560319c45fe2efcc353f69f` |

### Wall time and production components

All A→B entries below are **medians of three fresh-process observations per
side**, unless explicitly identified as run quantiles. Brackets are observed
min–max, not confidence intervals. No p95 is inferred from three process times.

The report keys are
`wall_s = recording_through_first_normalized_replay_seconds` and
`extended_s = recording_through_verified_replay_seconds`.
`wall_s` runs from recorder initialization through the first verified normalized
step loop: setup, scheduled producer, drain/seal, reader open, verification,
production steps and **between-step lexical hashes/checks**. It stops before
the EOF probe and final state snapshot; input generation is excluded.
`extended_s` additionally includes raw replay, both modes' strict seeks and
continuations, EOF probes and state snapshots. Neither includes the linear
oracle, persisted-evidence hashing or tracing.

| Workload | A `wall_s` [range] | B `wall_s` [range] | `extended_s`, A→B |
| --- | ---: | ---: | ---: |
| startup | 2.810 [2.775–2.912] | 1.869 [1.861–2.107] | 3.739→2.565 |
| forced | 3.107 [3.027–3.117] | 2.282 [2.253–2.660] | 3.916→2.755 |
| burst | 3.751 [3.379–3.786] | 2.827 [2.787–2.869] | 7.257→5.098 |
| steady | 5.858 [5.747–6.471] | 5.296 [5.074–5.304] | 9.417→7.550 |
| sustained | 14.427 [14.197–14.776] | 12.234 [12.108–12.567] | 24.726→18.861 |
| deep | 4.549 [3.907–4.564] | 3.619 [3.381–3.734] | 15.843→13.259 |

Verification is `reader.verify()` alone, excluding reader construction and
subsequent evidence hashing. Seek is the **first strict normalized end seek**,
after both linear replays on the shared verified reader: warm, not cold.
Step totals sum only successful production `session.step()` calls, excluding
between-step hashing, metrics, EOF and snapshot work. These narrow components
must not be substituted for wall time.

| Workload | Verify s, A→B | Warm end seek ms, A→B | Normalized step total ms, A→B | Raw step total ms, A→B |
| --- | ---: | ---: | ---: | ---: |
| startup | 1.178→0.553 | 63.882→40.853 | 38.370→39.340 | 92.706→78.541 |
| forced | 1.225→0.716 | 48.570→10.607 | 95.502→69.684 | 225.357→173.733 |
| burst | 1.655→0.981 | 178.604→18.584 | 368.342→261.965 | 1,008.552→799.710 |
| steady | 1.517→1.078 | 166.657→18.561 | 369.130→292.550 | 1,079.967→800.449 |
| sustained | 5.077→3.436 | 564.784→64.327 | 1,245.258→861.781 | 3,318.062→2,673.340 |
| deep | 1.643→1.321 | 832.834→677.745 | 274.832→251.033 | 618.284→593.913 |

### Recorder costs, queues and tails

Producer time includes schedule sleeps and public append validation/accounting;
it does not await each worker completion. Worker CPU is the owned worker
thread's CPU, not whole-process CPU or worker lifetime wall time. Projection
and checkpoint-group columns are summed inclusive worker-stage observations;
nested stages overlap and must not be added together.

| Workload | Producer ms, A→B | Drain/seal ms, A→B | Worker CPU ms, A→B | Projection ms, A→B | CP group ms, A→B |
| --- | ---: | ---: | ---: | ---: | ---: |
| startup | 8.882→8.686 | 800.023→541.080 | 726.526→492.046 | 19.586→18.938 | 516.753→268.060 |
| forced | 17.610→17.957 | 935.647→743.378 | 863.448→673.919 | 49.437→48.715 | 625.327→438.862 |
| burst | 83.632→78.991 | 649.161→628.036 | 628.609→612.587 | 152.990→148.828 | 10.199→11.052 |
| steady | 2,902.464→2,902.484 | 139.724→141.947 | 1,076.689→1,090.181 | 252.295→257.236 | 15.002→15.057 |
| sustained | 6,598.852→6,599.049 | 188.274→187.563 | 3,334.343→3,243.687 | 839.053→816.978 | 53.618→60.932 |
| deep | 45.259→30.729 | 1,502.640→1,020.817 | 1,345.780→989.780 | 325.942→283.140 | 596.605→283.850 |

Queue entries are median run highwaters, not simultaneous item/byte samples.
Dispatch latency for normalized `events` callbacks is accepted timestamp→worker
method entry, including the pre-dispatch disk check; it is not exact queue
residence or receive latency. Dispatch p95/p99 use the same method as the
per-step quantiles below: medians of each run's nearest-rank quantiles from a
deterministic reservoir of 2,000 observations per stage, not pooled quantiles.

| Workload | Queue HWM items, A→B | Queue HWM bytes, A→B | Dispatch p95 ms, A→B | Dispatch p99 ms, A→B |
| --- | ---: | ---: | ---: | ---: |
| startup | 274→274 | 527,010→527,010 | 600.725→343.547 | 602.421→344.628 |
| forced | 592→592 | 1,164,432→1,164,432 | 771.068→598.550 | 807.886→622.116 |
| burst | 2,899→2,898 | 5,251,179→5,248,192 | 503.398→479.296 | 518.307→494.383 |
| steady | 16→17 | 28,651→31,305 | 0.444→0.429 | 1.009→0.832 |
| sustained | 198→226 | 367,174→418,965 | 36.812→35.755 | 108.264→125.093 |
| deep | 24→26 | 4,296,588→4,300,695 | 1,271.308→799.391 | 1,271.308→799.391 |

The following are **medians of each run's nearest-rank per-step quantiles**,
not quantiles of the three run totals or pooled observations. The deterministic
reservoir holds 2,000 observations per stage; sustained's 4,620-step quantiles
are sampled, while its totals include every step. Other replay histories fit
the reservoir. With only 16 deep steps, p95 and p99 both select the maximum.

| Workload | Normalized p50/p95/p99 ms, A→B | Raw p50/p95/p99 ms, A→B |
| --- | --- | --- |
| startup | 0.195/0.355/0.598→0.205/0.514/0.650 | 0.539/0.887/1.152→0.423/0.945/1.297 |
| forced | 0.279/0.320/0.478→0.206/0.276/0.410 | 0.664/0.960/1.333→0.532/0.755/1.100 |
| burst | 0.273/0.428/0.552→0.203/0.337/0.451 | 0.672/1.004/1.473→0.542/0.792/1.101 |
| steady | 0.274/0.411/0.588→0.202/0.355/0.520 | 0.679/1.165/1.356→0.541/0.878/1.038 |
| sustained | 0.272/0.460/0.694→0.205/0.348/0.453 | 0.677/1.005/1.450→0.550/0.811/1.198 |
| deep | 0.293/269.319/269.319→0.238/245.589/245.589 | 0.720/607.410/607.410→0.588/584.816/584.816 |

Movement is not uniformly favorable: startup normalized total/tails and raw
p95/p99 worsened; steady producer time and checkpoint-group cost barely moved,
while its worker CPU rose. Sustained checkpoint-group cost, queue highwaters
and dispatch p99 rose. Deep still has large snapshot tails. Lower replay
medians do not establish low end-to-end latency or sustainable saturation.

### Storage and Python allocation

CP means compressed checkpoint files only, **not** auxiliary state, SQLite
index or the whole recording. Session totals below sum manifest-declared files
(raw, normalized, CP, auxiliary and catalog); they exclude the manifest itself
and filesystem overhead. Counts and stored bytes were stable across repeats.
A writes storage schema 2; B writes schema 3.

| Workload | Logical CP, both | Full bodies, A→B (B references) | CP bytes, A→B | Auxiliary bytes, both | Index bytes, A→B | Declared session bytes, A→B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| startup | 1,764 | 1,764→91 (1,673) | 1,981,186→279,592 | 201,047 | 647,168→565,248 | 3,296,161→1,512,647 |
| forced | 1,448 | 1,448→107 (1,341) | 1,946,394→428,331 | 217,892 | 700,416→634,880 | 3,075,641→1,492,042 |
| burst / steady | 24 each | 24→24 (0) | 29,823→29,823 | 7,897 | 663,552→659,456 | 1,725,596→1,721,500 |
| sustained | 60 | 60→60 (0) | 112,643→112,643 | 36,200 | 2,007,040→2,002,944 | 5,542,558→5,538,462 |
| deep | 11 | 11→8 (3) | 725,803→420,232 | 2,833 | 57,344→53,248 | 858,408→548,741 |

Logical CP JSONL bytes remained identical after alias expansion: startup
11,314,853; forced 9,706,969; burst/steady 164,252 each; sustained 936,348;
deep 14,213,828. Stored B body+reference JSONL bytes were respectively
632,440+166,585; 917,912+133,020; 164,252+0; 936,348+0;
8,137,077+294. Thus the changing-state cadence workloads have no CP byte
reduction; gains concentrate on unchanged checkpoint bodies.

Reason accounting uses the first effective trigger when boundaries overlap,
CP file `first_delivery`, and the earliest referencing delivery for deduplicated
auxiliary state. Counts are logical reducer records, not callback counts.

| Workload / reason | Logical count, both | CP bytes, A→B | Auxiliary bytes, both |
| --- | ---: | ---: | ---: |
| startup / before source change | 787 | 880,701→168,031 | 88,293 |
| startup / after source change | 855 | 953,954→37,977 | 98,302 |
| startup / gap | 84 | 106,273→33,326 | 10,409 |
| startup / finalize | 38 | 40,258→40,258 | 4,043 |
| forced / gap | 256 | 349,034→140,845 | 36,994 |
| forced / reset | 256 | 343,073→125,475 | 37,017 |
| forced / disconnect | 256 | 345,688→123,888 | 37,008 |
| forced / after source change | 672 | 898,202→34,443 | 105,785 |
| forced / finalize | 8 | 10,397→3,680 | 1,088 |
| burst or steady / cadence | 12 | 14,718→14,718 | 3,483 |
| burst or steady / finalize | 12 | 15,105→15,105 | 4,414 |
| sustained / cadence | 48 | 90,140→90,140 | 25,640 |
| sustained / finalize | 12 | 22,503→22,503 | 10,560 |
| deep / gap | 2 | 105,040→105,040 | 427 |
| deep / reset | 2 | 104,682→104,682 | 427 |
| deep / disconnect | 2 | 104,900→104,900 | 429 |
| deep / after source change | 3 | 305,925→354 | 1,120 |
| deep / finalize | 2 | 105,256→105,256 | 430 |

For forced/deep, the pre-source-change save overlaps the preceding recovery
boundary and contributes no separately attributed logical record or file byte.
It is not an omitted boundary. Startup's distinct pre/post records remain
separately visible above.

Allocation measurements are separate warm-process `tracemalloc` passes.
**Peak is verification-only**; verified-retained is sampled before reader close.
Replay-retained is sampled after normalized replay/state checks, before session
and reader close. These measure Python allocations, excluding preexisting
generated input and native Arrow allocations; they are neither RSS nor a
process-memory bound. Each column is a median, in bytes.

| Workload | Verification peak, A→B | Verified-retained, A→B | Replay-retained, A→B |
| --- | ---: | ---: | ---: |
| startup | 298,666,332→3,408,744 | 13,317,655→3,127,072 | 13,415,020→3,462,827 |
| forced | 298,437,585→4,801,072 | 13,054,027→4,509,323 | 13,079,152→4,584,867 |
| burst | 296,234,529→11,697,997 | 11,005,029→11,028,172 | 11,171,230→11,269,439 |
| steady | 296,234,602→11,698,342 | 11,005,266→11,028,513 | 11,171,121→11,269,791 |
| sustained | 322,059,608→37,599,558 | 36,593,087→36,693,846 | 41,073,023→37,525,979 |
| deep | 314,690,544→29,652,441 | 20,477,803→18,897,946 | 21,855,425→20,282,155 |

The large verification-peak reduction is not an equally large retained-state
reduction: burst, steady and sustained verified-retained allocations rose
slightly.

### Replay components, repeated hashes and cache counterexample

`python -m tools.benchmark_replay --samples 3` uses the 2-second in-memory
synthetic demo, one discarded warmup and three untraced samples with GC enabled
per process. The table gives medians across the three process reports' medians.
Components are independently timed regions, not an additive end-to-end budget.
Projection includes an analytics observer; presentation is an analytics snapshot,
DTO and JSON encoding, not HTTP transport or browser rendering.

| Component | A ms | B ms |
| --- | ---: | ---: |
| Source ingestion | 62.870 | 61.628 |
| Pure decode of all raw frames | 16.517 | 17.614 |
| Raw projection with analytics | 93.117 | 91.559 |
| Normalized projection with analytics | 36.666 | 37.354 |
| Analytics snapshot | 0.556 | 0.551 |
| Runtime DTO | 0.600 | 0.586 |
| Frame JSON encode | 0.659 | 0.649 |
| Delivery wire encode | 10.720 | 9.922 |
| Delivery wire decode | 46.623 | 38.818 |
| First projection state hash (cold hash cache) | 37.589 | 35.341 |
| Reducer checkpoint encode | 7.990 | 7.509 |
| Reducer-state decode | 23.961 | 20.344 |

Cold hash time barely moved, pure decode and normalized projection regressed,
and presentation changed little. A separate untimed hash-allocation pass after
priming measured **479,280→20,910 bytes** of peak temporary Python allocation;
this is a warm hash, not the cold-hash timing above.

A separate repeated-hash probe primed `state_hash` at delivery 190, then stepped
through deliveries 191–206 and timed each subsequent `state_hash` individually.
All **17 hashes** (prime plus 16 changed cuts) agreed between A and B.
The median of the 16 timed calls per process, then median across processes,
was **36.392→8.716 ms**; process-median ranges were **36.028–36.466→8.539–9.472 ms**.
This tests changing projection cuts, not repeatedly hashing an unchanged object.

A cache counterexample used the **same verified, qualified schema-2 steady
disk recording** on both engines. First end seek:
**164.914 [155.549–166.042]→18.356 [18.256–19.202] ms**.
After clearing **only decoded normalized batches (`_batch_cache`) and normalized
Parquet row groups (`_group_cache`)**, not checkpoint-group rows, the second end
seek was **683.985 [678.753–716.321]→481.644 [481.514–486.998] ms**.
Book, projection state and clock agreed at both cuts. This is application-cache
eviction, **not cold OS/disk**; the smaller evicted-cache gain does not support
extrapolating the warm-seek ratio to cold reads.

### In-process runtime navigation

A real `TestClient` exercised a fresh offline runtime over the 180-second,
6,970-delivery synthetic demo in separate fresh processes per side/repetition.
It created Coinbase BTC-USD, sought **D5000→D1200→D5000**, then selected
Coinbase ETH-USD and returned to BTC-USD. Six replay observers were attached;
`VisualHistory` owned analytics, and no paper run was active. All cursor,
selection, source and book fingerprints agreed across sides. Timings include
the in-process application request path, **not network transport or paint**.

| Operation | A median ms [range] | B median ms [range] |
| --- | ---: | ---: |
| Synthetic source ready | 2,064.859 [2,057.896–2,105.746] | 2,123.843 [2,014.512–2,242.546] |
| Create Coinbase BTC-USD | 143.653 [141.415–160.448] | 142.681 [140.883–151.521] |
| First seek D5000 | 2,261.494 [2,215.636–2,300.505] | 2,228.699 [2,015.778–2,644.381] |
| Seek D1200 | 515.477 [499.065–533.375] | 512.471 [454.388–619.960] |
| Return to D5000 | 2,196.958 [2,190.938–2,218.068] | 1,951.424 [1,935.561–2,737.170] |
| Select Coinbase ETH-USD | 2,188.906 [2,151.977–2,688.363] | 1,899.411 [1,888.741–2,183.529] |
| Select Coinbase BTC-USD | 2,222.048 [2,216.317–2,568.542] | 2,197.962 [1,882.775–2,388.462] |

There is **no credible large first-D5000 win**: ranges overlap substantially.
Later operations remain variable and seconds-long; neither small component
timings nor checkpoint-only seeks predict complete runtime navigation.

### Evidence scope

All **36/36 engine invocations completed**. Each side per phase retained
7,840 raw frames, 8,100 deliveries and 3,331 logical checkpoints. Exact
input/evidence, limits and timing-scope metadata were compared. Both replay
modes followed end→zero→middle→continuation→end against linear replay:
**360 cut/continuation outcomes**, including length-framed lexical suffix
evidence. Startup specifically used **168→0→83→continuation→168**.
The linear oracle shares production reduction/wire semantics; independent
storage assurance is described in the
[roadmap](ARCHITECTURE_ROADMAP.md#phase-ii--engine-acceleration).

These path-free SHA-256 values identify the ordered input and complete logical
CP+auxiliary evidence, using an eight-byte length prefix per encoded record.
Steady/burst ordered evidence is identical; schedule metadata is intentionally
different.

| Workload | Ordered input SHA-256 | Logical CP+auxiliary SHA-256 |
| --- | --- | --- |
| startup | `211b4f7c2a485caceba8bb84daf6260a7a35364f332d85b547f06aa1dd554376` | `91cedd7f045eabe6150ca75e0e3ce98d11b28a65e89daa96db133f10b4de10d4` |
| forced | `baef4d20ee3dee8c38a84460a47273f113b585858803f2ccf4a8a91468002bca` | `f6b3c961331eead43a95e9d5aad8ab3976a69902e075be3aee9d00e11ae34077` |
| burst / steady | `88dac215866601fb8d2d97938ffa9c42f89a084583da3c97ea84a8f8051e8c8d` | `b7d8f286a846c596007fb2751303a24d90169331e1445dbad2a88ed8d799fafa` |
| sustained | `c7840421679108aef696c5b0693d9b83b96545ad243ae01cf90f800d741105b7` | `f67164fc235ffc93f9de09905fe02d68ff06a8fc988165db0151da3a69cd5455` |
| deep | `7423291e19963780df2d84d5e7ab2aef762993800f05a4db12500d67743e20e4` | `1be26ff3d500f5b3cfba95bf1815d0932919d18e5de0f8a930643358db6d6eb0` |

These bounded synthetic comparisons do not replace full qualification, a live
soak, representative provider workloads or browser acceptance.

### Pre-publication review

Three independent fresh-process repetitions per side compared the same archived
`c635e64ca0654d689b2f3e10947735610ed7121e` engine (A) with the **review-corrected
candidate (B), before the Paper defect correction**, not the earlier B above.
“Corrected” here refers only to that pre-publication review; these timings and
the eight supplemental dispatch probes below remain historical. The locked environment was
unchanged: CPython 3.13.5, macOS 13.7.8, Intel CPU with two physical/four logical
cores, 8 GiB RAM and `PYTHONHASHSEED=1`. Phase order was **A/B/B/A/A/B**;
within each phase the order was **startup, forced, steady, burst, sustained,
deep** (steady precedes burst, unlike the historical runs). Every invocation
used `--memory`, with the same separate untimed tracing pass; process caches
were fresh and OS caches were not evicted. Reproduce using the existing recipe
with that workload-loop order and omit the separate `benchmark_replay`
invocation. The historical component and runtime-navigation probes were not
rerun in this comparison.

A's workstation SHA-256 remains
`8f144bed08fd139b9635b023b7f8a9681beed45ebf341103a961a90694eb551c`;
reviewed B is
`c2d91a3da26bfc33f583cf264d321ef031fdc10bc1c9f1f11da47e95ff2fe65c`.
Both sides used the reviewed engine driver
`0d50cb963729a4ba4b4f4a87d75cc2db5e84e214f7c4a8dba2779dc9c2824bc4`.
The workload generator and recording helper retain their historical hashes above.

Entries are paired A→B **medians of three runs per side**; wall brackets are
observed min–max, not confidence intervals. `wall_s` retains the earlier scope:
recorder initialization through first verified normalized replay, including
between-step lexical checks, excluding input generation, later replay/seek
checks and tracing. `warm_seek_end_ms` is the first strict normalized end seek
after both linear replays, not a cold read. Verification `peak_B` is Python
allocation in the separate tracing pass, not RSS or native Arrow memory.
Event dispatch p99 is the median run nearest-rank accepted→worker-entry
quantile, including the pre-dispatch disk check, not receive latency or exact
queue residence.

| Workload | A `wall_s` [min–max] | B `wall_s` [min–max] | `warm_seek_end_ms`, A→B | Verification `peak_B`, A→B | Event dispatch p99_ms, A→B |
| --- | ---: | ---: | ---: | ---: | ---: |
| startup | 2.641 [2.571–3.264] | 2.010 [1.906–2.155] | 61.774→40.617 | 298,665,794→3,395,481 | 546.127→334.138 |
| forced | 2.890 [2.847–3.968] | 2.265 [2.225–2.337] | 50.304→10.971 | 298,438,266→4,803,809 | 777.385→613.349 |
| steady | 5.820 [5.538–6.432] | 5.059 [5.032–5.232] | 182.418→19.112 | 296,232,953→11,700,785 | 8.687→8.665 |
| burst | 3.499 [3.191–3.572] | 2.980 [2.802–2.996] | 156.221→19.088 | 296,231,602→11,702,371 | 470.048→497.369 |
| sustained | 13.664 [13.540–14.824] | 12.072 [11.964–12.074] | 535.449→65.231 | 322,060,044→37,600,588 | 100.626→266.145 |
| deep | 4.072 [3.871–4.240] | 3.494 [3.316–3.533] | 805.783→668.215 | 314,689,459→29,654,685 | 950.952→772.318 |

All **36 invocations in that historical comparison** completed with **360 exact cut/continuation
outcomes**. An independent standard-library comparison of all **18 A/B pairs**
confirmed the published ordered-input and expanded logical CP+auxiliary
digests, counts and physical storage figures above. Six real schema-2
recordings were also read by reviewed B in both replay modes at
end→zero→middle→end and remained byte-identical afterward. Checkpoint
compression still concentrates on repeated bodies: startup
1,981,186→279,592 bytes, forced 1,946,394→428,331 and deep
725,803→420,232; steady/burst remain 29,823 each and sustained 112,643
on both sides. Auxiliary bytes are unchanged. Lower verification peaks do
not imply equal retained-memory reductions: verified-retained allocations
still rose slightly for steady, burst and sustained; sustained was
36,593,277→36,694,096 bytes.

Tails remain material despite lower wall medians. Startup normalized-step
p95 was **0.345→0.455 ms**. Burst median queue highwater was
**2,896→2,901 items**, **5,244,442→5,254,942 bytes**, with dispatch p99
worsening as shown. Sustained dispatch p95 was **28.382→106.664 ms**
(run ranges **28.130–377.651→29.501–157.718 ms**), and p99
**100.626→266.145 ms** (**96.857–477.920→97.462–329.013 ms**).
Those primary sustained quantiles use the deterministic **2,000-sample
reservoir**, not all 4,620 events or a pooled population. Median sustained
queue highwater rose **191→408 items**. Recorder limits remained
**4,096 items / 128 MiB**, with the same input bounds, 180-second producer
deadline and 1,000-delivery checkpoint cadence. Three repetitions and these
finite queues do not establish sustained headroom.

A **separate supplemental writer-only full-population diagnostic** retained
four runs per side, balanced **A1/B1/B2/A2/B3/A3/A4/B4 (ABBABAAB)**.
It used fresh processes, the same admitted sustained input including its
suffix, selected engines, locked generator and unchanged 700/s producer and
recorder settings. It called `benchmark_engine.record` only, raising the
in-process instrumentation `SAMPLE_CAPACITY` to **10,000** to retain **all
4,620 event-dispatch observations per run**. Nearest-rank quantiles therefore
have no reservoir subsampling, but observer overhead differs from the primary
experiment. Each run's 60 file SHA-256 values and manifest fields, except two
wall times, matched its side's full experiment.

Full-population dispatch p99 values, in repetition order per side, were
A **97.934, 107.156, 96.145, 259.130 ms** and
B **105.369, 111.396, 4,802.876, 99.033 ms**. **B3 is a retained outlier**:
dispatch p95 **4,602.798 ms**, maximum **4,834.449 ms**, queue highwater
**1,274 items**. In that same run, `worker_raw` maximum was
**4,718.224 ms**, while checkpoint-group maximum was **15.027 ms** and
producer schedule-lateness maximum **23.485 ms**. These co-observations
assign no root cause; neither B3 nor the slower A4 was discarded.
Worker-lifetime elapsed ranges (including input waits and finalization) were
**6.769–6.774 s for A** and **6.768–10.950 s for B**; B3 drain/seal alone
was **4.358 s**. This diagnostic is not a replacement primary benchmark,
live-pipeline assurance, browser acceptance or proof of capacity/headroom.

### Paper baseline correction

The Paper defect correction supersedes the review B identity
`c2d91a3da26bfc33f583cf264d321ef031fdc10bc1c9f1f11da47e95ff2fe65c`
with
`workstation-source-sha256:c76e3178543d79b1c5081843c2a55862b447f42bab5775555a72846e7554413a`.
Production changes are confined to `src/workstation/paper.py` and the Paper
observer branch of `src/workstation/replay.py`. The earlier comparison
tables, hashes and negative tails remain tied to their original identities;
neither the 36-invocation comparison nor the eight dispatch probes was rerun
as a new matched speed measurement.

Under the new identity, the six unchanged real-disk workload invocations
were each re-exercised once with `--memory`: **8,100 deliveries**, **3,331
logical checkpoints**, exact lexical evidence and **60/60 strict raw and
normalized cut/continuation outcomes** against the prior qualified A and
pre-fix B. SHA-256 values for all **760 manifest-listed files** match the
corresponding prior B files; the remaining manifest content is equal except
for the revision and two timestamps.

These controls provide fresh recording/replay path and output-parity evidence
under the changed source identity, not an automatic transfer of historical
timings or a new matched speed measurement. No active Paper observer was
present. They establish no active-Paper setup, SQLite, funding or restore
latency, and no live-capacity conclusion.

## Phase II.1 writer-tail latency

This is a new **synthetic, offline writer comparison**, not a rerun of the historical A/B above.
A is qualified Paper-corrected `2874dcc8be698c1b64906d3882f35df9333ec0eb`; B is writer change `c362e6b3bb`.
Their workstation SHA-256 identities are respectively `c76e3178543d79b1c5081843c2a55862b447f42bab5775555a72846e7554413a`
and `209912fc71de6ccb70c661f720459078e2047723447729327d367e5039c78db0`.
See the [writer decision](ARCHITECTURE_ROADMAP.md#phase-ii1-writer-tail-latency) and
[writer bounds/checkpoint ownership](RECORDING.md#writer-bounds-and-checkpoint-ownership); earlier results and limits remain historical.

### Protocol and distributions

Same locked CPython 3.13.5, macOS 13.7.8, Intel two-physical/four-logical-core CPU, 8 GiB RAM and `PYTHONHASHSEED=1`.
Each observation used a fresh process; OS caches were not evicted. Input construction/admission and suffix hashing preceded
`e.record` only: no replay, independent audit or tracing in these timing populations. The unchanged sustained fixture has
4,620 raw frames / 4,620 one-event deliveries, 12 streams and the 256-level-per-side Coinbase book described above.
Eight processes per side at 700/s ran **ABBABAABBAABABBA**; four per side at 2,000/s ran **ABBABAAB**.
Two per side of the 1,452-delivery steady (500/s) and unpaced burst controls ran **ABBA** and **BAAB**. Schedules are synthetic.
Limits remained 4,096 queue items / 128 MiB, 1,000-delivery checkpoint cadence, 100,000 admitted items/events/checkpoints,
128 MiB accounted input and a 180-second producer deadline.

`SAMPLE_CAPACITY=10000` retains every event-dispatch observation (4,620 or 1,452 per run).
Dispatch is accepted timestamp→worker entry, including the pre-dispatch disk check, not receive latency or exact queue residence.
Entries are **medians of per-run nearest-rank quantiles**, with observed min–max, not pooled quantiles or confidence intervals.
“Worst” is the largest individual observation.

| Workload / side | Dispatch p50 ms | p95 ms [range] | p99 ms [range] | Worst ms | Queue HWM median [range] |
| --- | ---: | ---: | ---: | ---: | ---: |
| 700/s A | 0.266 | 20.969 [18.360–81.594] | 96.080 [92.470–257.013] | 320.610 | 184.5 [180–355] |
| 700/s B | 0.254 | 8.741 [8.030–136.404] | 24.673 [23.921–181.611] | 265.813 | 57 [55–282] |
| 2,000/s A | 105.373 | 178.446 [168.647–287.791] | 190.300 [181.773–304.115] | 307.594 | 772.5 [740–1,232] |
| 2,000/s B | 22.176 | 80.973 [78.592–97.356] | 96.675 [91.669–111.826] | 115.709 | 409 [386–464] |
| 500/s A | 0.276 | 0.401 [0.388–0.413] | 0.855 [0.780–0.929] | 13.840 | 15.5 [14–17] |
| 500/s B | 0.265 | 0.401 [0.399–0.404] | 8.985 [7.379–10.592] | 29.375 | 28 [25–31] |
| Burst A | 266.608 | 451.341 [450.372–452.310] | 466.064 [465.122–467.006] | 470.592 | 2,899.5 [2,898–2,901] |
| Burst B | 263.176 | 447.698 [437.804–457.593] | 483.162 [473.667–492.658] | 496.603 | 2,899 [2,898–2,900] |

Seven of eight adjacent primary pairs improved for each of p95, p99 and queue HWM; the adverse B run retains its **136.404 ms p95**.
Primary median queue byte HWM was 342,233.5→247,045; pressure was 1,429,283.5→756,662.5 bytes.
The short-history regression is real: 500/s p99 rose **0.85→8.99 ms**, and burst p99 worsened.
Both short workloads wrote **12→16 Parquet files**, with declared session bytes **1,721,500→1,768,168**.
Sustained/pressure retained 48 Parquet files but bytes rose **5,538,462→5,542,091**. Grouping is not free.

### Inclusive cost and offered versus achieved load

All entries are per-run medians. Setup is recorder construction, before producer timing;
producer includes schedule sleeps, validation/accounting and offers; drain includes sealing.
Achieved delivery rates divide the complete delivery count by producer+drain, or by
setup+producer+drain in the final column. They exclude input admission and later verification.

| Offered load | Setup ms A→B | Producer ms A→B | Drain/seal ms A→B | Through-seal ms A→B | Achieved/s A→B | Including setup/s A→B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 700/s | 675.741→743.439 | 6,599.098→6,599.076 | 176.827→94.774 | 6,775.845→6,694.031 | 681.834→690.167 | 618.741→620.869 |
| 2,000/s | 671.682→718.071 | 2,309.868→2,309.763 | 291.972→159.248 | 2,601.855→2,469.012 | 1,775.657→1,871.195 | 1,407.267→1,450.674 |
| 500/s | 664.261→732.767 | 2,902.523→2,902.671 | 125.198→81.087 | 3,027.721→2,983.758 | 479.569→486.635 | 393.285→390.713 |
| Unpaced | 702.989→770.130 | 76.271→77.382 | 597.305→561.955 | 673.577→639.337 | 2,155.658→2,271.583 | 1,054.825→1,031.728 |

Primary setup-inclusive median wall was **7.467→7.441 s**, ranges 7.436–7.701→7.417–8.002 s; B drain reached 662.337 ms.
Pressure's scheduled span was 2.3095 s, but complete setup-inclusive wall was **3.283→3.185 s**.
No required input was rejected or omitted. This finite 2,000/s offer is **not sustainable throughput or live capacity**.
Schedule-lateness p99 medians were 2.451→1.400 ms at 700/s and 7.879→3.771 ms under pressure;
worst late offers were 26.928→106.674 ms and 30.646→21.004 ms. Smaller typical queues do not eliminate producer stalls.

| Load | Worker CPU s A→B | Worker lifetime wall s A→B | Process CPU s A→B | Lifetime peak RSS MiB A→B |
| --- | ---: | ---: | ---: | ---: |
| 700/s | 3.335→3.198 | 6.770→6.687 | 5.009→4.933 | 134.088→136.486 |
| 2,000/s | 2.144→2.017 | 2.598→2.462 | 3.402→3.316 | 134.238→136.660 |
| 500/s | 1.114→1.087 | 3.023→2.977 | 2.202→2.238 | 117.963→117.232 |
| Burst | 0.578→0.549 | 0.662→0.636 | 1.438→1.481 | 117.951→117.400 |

Worker lifetime includes waiting and finalization, not just service; process CPU covers
`e.record`, including setup and both threads. RSS is the process-lifetime highwater,
including prebuilt input, not recorder allocation. The separate **one-pass startup control**
also regressed: setup 779.702→1,136.233 ms, drain 517.662→828.830 ms,
setup-through-seal 1,307.720→1,973.289 ms, dispatch p99 336.313→583.229 ms.
One process per side is a control observation, not a startup distribution.

### Attribution and unresolved stalls

A separate instrumented timeline ran **B then A**, outside the primary population.
A→B worker lifetime wall/CPU was **6.795/3.958→6.693/3.785 s**;
setup 721.702→730.655 ms and drain 201.532→98.220 ms are separate.
Within worker dispatch (excluding final teardown), flush/commit calls fell **36→9**; flush wall/CPU totals were
**417.450/341.793→310.281/258.057 ms**, commit **110.167/62.907→48.474/28.984 ms**.
A had three 12-consecutive-delivery flush clusters at D1525–1536, D3061–3072 and D4597–4608;
B had nine grouped calls, including D2962, D3006 and D3050 around the unchanged D3000 checkpoint.
Periodic CP-save inclusive worker totals were **100.29→99.116 ms**, excluding final D4620.
Raw-service wall/CPU was 1,315.437/1,265.092→1,189.299/1,149.681 ms;
event-service was 2,245.117/2,138.344→2,153.225/2,073.958 ms. Nested timings overlap.
During dispatch, each side made 44 file and 44 directory fsyncs: wall totals were respectively
**6.894→6.902 ms** and **0.307→0.328 ms**, excluding internal SQLite sync.
Raw tell calls fell **9,239→0**; wall totals were raw gzip **331.063→334.312 ms**,
raw lexical **286.063→288.395 ms**, normalized lexical **554.590→558.541 ms** and worker GC pauses **2.956→1.870 ms**.
Wall-minus-CPU gaps can include waits, GIL contention and scheduling; the timeline perturbs timing and proves neither attribution nor a trend.
The first A worker Parquet import cost 40.412 ms; B moved a 31.939 ms import into pre-lease setup: relocation, not elimination.

An earlier, heavier main-engine probe recorded **six raw file writes over 1 ms**, maximum **72.863 ms wall / approximately 0.08 ms CPU**;
these six stalls in one trace are not a trend.
Every such write aligned with a file-buffer rollover in an independent same-layout replay.
An isolated buffer test observed **660→39 underlying file-position advances** before close with 4 KiB→64 KiB buffering,
excluding forced disk-accounting refresh. These observations support reducing flush bursts and buffered-write exposure,
not identifying the OS/filesystem cause of every wall stall. The historical **4,834.449 ms** outlier is **not reproduced or solved**:
B3 had one 2,596,654-byte raw file, below 16 MiB rotation; total worker CPU 3.013 s was below its 4.718 s raw-service maximum.
This rules out pure worker CPU and raw rotation for that stall, not which blocking call caused it.

Separate recorder-only tracing began **after admission**, included setup and stopped after `e.record`;
A/B peaks were **43,267,317 / 43,193,675 bytes**: Python allocations excluding preexisting input/native allocations, **not RSS**.
Tracing perturbed both dispatch maxima above two seconds (**2,036.51 / 2,084.07 ms**); these are not pooled latency evidence.

### Exact evidence and reproduction

Independent read-only auditing imported **no `src` or `tools` code**. SQLite/gzip/pyarrow inspection checked all normalized columns,
ordered rows, raw indexes, direct raw/checkpoint/auxiliary bytes, and independently expanded ordered logical CP+auxiliary digests.
All **48 stores / 41 comparisons** agreed within schedule cohorts; normalized grouping and derived index/catalog bytes could differ.
Totals: 156,656 raw / 157,176 deliveries and events / 8,534 logical CP. Twelve full controls (six workloads per engine:
startup/forced/steady/burst/sustained/deep) retained **8,100 deliveries / 3,331 logical CP per side** and
**120 strict raw/normalized end→zero→middle→continuation→end outcomes**. Cross-reading in **both directions**
gave 120 more outcomes with every store byte unchanged. Production replay is not an independent reducer oracle.
Ordered-input and logical CP+auxiliary SHA-256 values in [Evidence scope](#evidence-scope) remain exact, including sustained input
`c7840421679108aef696c5b0693d9b83b96545ad243ae01cf90f800d741105b7` (9,240 framed records / 11,229,027 encoded bytes).
Independently decoded sustained all-column normalized rows: `063ee4b4d4a8a9a4f71d0da316e9092eb8410cceb711bb7229afe130176deb29`.

Run from B's checkout with its locked `.venv`; fresh roots use the unchanged reviewed driver/generator/helper hashes above.
CWD selects the engine before candidate-side tools; stdin avoids script-directory precedence.
Admission hashes the complete prefix; `Digest` adds the exact continuation suffix. For pressure, **only rate,
configuration `offered_rate_per_second`, and provenance `offered at 700/s.`→`offered at 2000/s.` change**; inputs stay identical.

```bash
set -eo pipefail
umask 077
candidate=$PWD; python="$candidate/.venv/bin/python"; experiment=$(mktemp -d)
mkdir "$experiment/A"
git archive 2874dcc8be698c1b64906d3882f35df9333ec0eb \
  src tests/fixtures/workstation/demo-v3.json tools/benchmark_recording.py |
  tar -x -C "$experiment/A"
writer_run() {
  local side=$1 label=$2 workload=$3 rate=$4
  local engine="$candidate"
  if [ "$side" = A ]; then engine="$experiment/A"; fi
  (cd "$engine"; PYTHONHASHSEED=1 PYTHONPATH="$candidate" "$python" - \
    "$experiment/$label" "$workload" "$rate" <<'PY'
import json, resource, sys, time
from dataclasses import replace
from itertools import islice
from pathlib import Path
from tools import benchmark_engine as e
assert Path(e.demo.__file__).resolve().is_relative_to(Path.cwd().resolve() / "src")
e.SAMPLE_CAPACITY = 10000
root = e._create_output_root(Path(sys.argv[1]))
revision = e.demo.source_tree_revision()
value = e.workload(sys.argv[2])
if sys.argv[3] != "default":
    rate = sys.argv[3]
    assert sys.argv[2] == "sustained"
    value = replace(value, rate=int(rate),
        config=tuple((k, rate if k == "offered_rate_per_second" else v)
                     for k, v in value.config),
        provenance=value.provenance.replace("offered at 700/s.", f"offered at {rate}/s."))
source, proof = e.admit(value)
suffix = e.Digest()
for batch in islice(source.batches, (proof["batch_count"] - 1) // 2, None):
    suffix.add((batch.delivery_index, batch.events))
proof["continuation_normalized"] = suffix.report()
report = {"engine_revision": revision, "input_proof": proof, "recording": {}}
started = time.process_time()
e.record(value, root, proof, revision, report["recording"])
report["process_cpu_s"] = time.process_time() - started
report["maxrss"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
(root / "report.json").write_text(json.dumps(report, indent=2))
PY
  )
}
for spec in primary:ABBABAABBAABABBA:sustained:default \
  pressure:ABBABAAB:sustained:2000 steady:ABBA:steady:default burst:BAAB:burst:default; do
  IFS=: read -r label order workload rate <<< "$spec"
  for ((i=0; i<${#order}; i++)); do
    writer_run "${order:i:1}" "$label-$i-${order:i:1}" "$workload" "$rate"
  done
done
```

For the **separate full controls**, use the same CWD/environment selection and fresh roots:
`"$python" -c 'from tools import benchmark_engine as e; e.SAMPLE_CAPACITY=10000; raise SystemExit(e.main())' --workload "$workload" --output-root "$output"`.
This raises the full-control cap too; plain `-m tools.benchmark_engine` retains its 2,000-sample default.
Full replay/audit and tracing are not part of `e.record`. Local qualification: **513 selected pytest passes**, Ruff, focused mypy and clean LSP.
No local full suite, hosted qualification, UI, provider, active Paper, PR10.1 or formal-assurance result is claimed.
