# Architecture roadmap

## P0 — Shorten CI feedback without weakening acceptance

**Recommendation:** keep the full checks job and three isolated browser shards. Require all four to pass and their inventory to reconcile before reporting `offline` success. [Local commands and protection contract](DEVELOPMENT.md#github-ci-and-protected-main).
This is an offline, evidence-led roadmap, not permission to acquire data, publish, or begin PR10.1.
Baseline source revision: `11f84439975df93d70b5f5773575438e735b4955`.

**Final local qualification.** One complete run on the reviewed candidate passed `./tools/check.sh --durations=20` (3,270 Python, 572 frontend, lint, format, types and production build) and all three Chromium shards on that build. The verifier reconciled 207 unique cases against discovery: 71/65/68 passes and 0/2/1 live-only skips by shard, **204 passed, three skipped, zero retries**. The same cases as qualified main require live recording, operator-enabled network startup and streaming-only live metadata. All three session registries were empty before shutdown. Controlled switch/restore checks completed 20/20 cycles at each width; receive-to-paint-opportunity p95 was 42.5 ms at 1440 px (10 samples) and 29.0 ms at 390 px (5 samples), below the unchanged 100 ms limit. Local wall time was 38 min 22 s with sequential shards on the two-core Mac, not a hosted CI measurement.

**Earlier local evidence, not candidate acceptance.** The first review had 3,249 Python and 572 frontend passes. Its last browser split (18 focused scenarios plus 95 and 94) covered the 207 IDs once: 203 passes, three live-only skips and one failure. The Follow latest listener mistook a periodic pinned poll ending at 83,344,630,000 ns for the same-width follow response ending at 90,000,011,000 ns. The stricter session/generation/frontier matcher passed separately; that does **not** replace the failed partition. Accept only a fresh, complete partition on one build, with no retries, empty session registries and successful teardown. Local receipts do not replace the protected hosted check.

| Observed Ubuntu baseline | PR | Main |
| --- | ---: | ---: |
| Workflow wall, created → updated | 1,692 s | 1,594 s |
| Setup total / unchanged `tools/check.sh` | 84 / 408 s | 73 / 382 s |
| Browser install / serial browser action | 20 / 1,171 s | 21 / 1,108 s |

Sources: [PR run](https://github.com/karisheen/Limit-Orderbook/actions/runs/48904814537), [main run](https://github.com/karisheen/Limit-Orderbook/actions/runs/48908368302), verified tree-equivalent baselines.
Each baseline recorded 3,234 Python, 572 frontend and 204 Chromium cases, with the same three live skips; these are historical counts, not current acceptance.
The disjoint browser inventories contain 71/67/69 scenarios, each unique ID once, including skips.
**Model, not hosted result:** warm caches, four immediately available runners, unchanged case durations, no queue delay.
Warm wall formula (seconds): `setup + max(checks + 2, Vite + browser_install + residual + max(shard_case_sum)) + 10 + 40`.
PR/main inputs are setup 84/73, checks 408/382, Vite 3.40/3.24, browser install 20/21, residual 45.774/43.494 and longest shard 417.900/398.200.
Sum the Playwright list durations by the files assigned by `--list --shard=N/3`: PR 362.219/345.107/417.900 s, main 351.400/314.906/398.200 s. Charge the difference from the serial browser step (including setup and unreported skip time) to **each** shard. The extra 2 s discovery, 10 s per parallel job for startup/artifacts and 40 s aggregation are allowances, not measurements.
Modeled wall is 621.1/588.9 s; inflating case times 20% gives 704.7/668.6 s. The **8–12 minute warm feedback target** is not an achieved hosted result.
Estimated runner work instead **rises** to 2,159/2,024 runner-seconds versus 1,689/1,590 seconds of observed serial job time (job start → completion, not workflow wall or rounded billing minutes).
Two shards leave little headroom (longest case sums 573/543 s); four approach the checks floor at higher cost. Prefer three unless hosted evidence disagrees.
Cache hits still left `npm ci` at 43/38 s; credit no modeled saving to `prefer-offline` or `--only-shell`.

**Acceptance gate:** owner-authorized cold/warm PR and main observations must report queue, wall, runner cost, exact inventory and unchanged skip reasons.
Keep dependency truth-table, aggregate refusal/cancellation, negative compact-verifier vectors and real server-lifecycle checks independently reviewable.
Readiness must include the demo source, not merely `/health/live`; use a fresh network-free demo and explicit UV environment.
Preserve lifecycle tests' real 30/15-second ambiguity waits, isolated owners and publication/rollback/private-fault boundaries; no retries or deadline cuts.
The `checks` install retains npm's informational advisories. Cache only locked dependency downloads. Keep the session-scoped immutable Python demo and worker-owned read-only PR9 corpus; sharing the mutable PR8 rollback catalog or PR10 fault server would contaminate cases.

**Adverse local result:** the first full partition was rejected (203 passes, one failure, three live skips). The 8× pacing scenario failed on its setup GET before navigation, not during replay. The prior case took 5.0 s, matching Uvicorn's idle timeout. A separate loopback control forced a pause across that boundary before pool checkout: two Playwright request contexts reused one socket and reproduced `ECONNRESET`. The trace alone cannot prove which socket was used. [Driver fixtures](../frontend/e2e/fixture-http.ts) close their HTTP connections and dispose catalog responses; no browser header override, new retry or server timeout change.

Review [workflow](../.github/workflows/offline.yml), [setup](../.github/actions/setup-offline/action.yml), [runner](../tools/chromium.sh) and [receipt verifier](../tools/chromium-report.mjs) separately from application changes. If the warm path exceeds 12 minutes, measure queue delay and shard skew before adding runners; a fourth browser job cannot speed up `tools/check.sh`.

### P0 local — Faster feedback on the current two-core, 8 GiB Mac

Measure edit → first useful result and full qualification wall time separately. Three sequential shards still do all the work. One local `check.sh` took ~11 minutes, with 584 seconds in pytest alone. Start with affected tests and direct callers, run the strict timing cases early and alone, and reuse results only for unchanged inputs. A frontend-only repair should not restart Python. Reserve the full gate for acceptance; never combine different builds into a green receipt.

First experiment: time fixture construction separately from assertions in the four catalog capture-replacement cases (about 35 seconds combined locally). Avoid building a replacement when no replacement is installed. Compare unchanged outcomes under the same hardware load before considering more parallelism; reject any change that shares mutable owners, raises memory pressure or destabilizes the 100 ms paint gate.

## P1 — Make exactness the gate for every optimization

**Decision:** retain Python ownership and exact native economics. Optimize demonstrated redundant work, not a speculative rewrite.
The [stability review](STABILITY_REVIEW.md) records observed backlog and prior failure modes; a static risk is not an observed incident.
Require a separate reviewer to follow the independent expected-value path, not merely compare two implementations sharing the same helper.

| Risk or prior regression | Review path and objective gate |
| --- | --- |
| Book candidate mutation, deletion, truncation or rollback | [Core tests](../tests/test_workstation_core.py): independent integer tick/lot histories plus full-sort reference; compare every transaction, lexical evidence and rejected-update state. |
| Exact fill rounding, lot limits and economic conservation | [Cost tests](../tests/test_workstation_costs.py): independent lot-by-lot `Fraction` walk for base-unit spot and quote fees; preserve exact consumed levels, quantities and cash. Derivatives and rounded ratios use separate examples. |
| Delivery reordering, partial transactions or checkpoint drift | [Replay tests](../tests/test_replay.py): recorded order, raw/normalized parity and seek at every tested cut. The digest comparison shares native state extraction and wire encoding; it is not a second wire implementation. |
| Cursor eviction, empty pages or mutable frozen views | [Retention tests](../tests/test_workstation_trade_retention.py) and [session tests](../tests/test_workstation_unified_session.py): independent linear batch-range oracle; page walks compare to the owner’s admission map, not a separate trade-admission implementation. Check event cursor, floor and generation fence. |
| Frozen read escaping owner isolation | [Runtime tests](../tests/test_workstation_api_runtime.py): concurrent owner changes must neither block behind projection nor leak into the frozen result. |
| Clock regression, reset or cross-stream causality | [Clock model](../tests/test_replay_clock_model.py): production `ReplayClock` versus a declarative model at every prefix of all 13^4 length-four traces. |
| Endpoint-validation shortcut admitting a different request | [Public boundary](../tests/test_workstation_public_boundary.py) and [Bybit tests](../tests/test_workstation_asian.py): transport, endpoint, request shape and malformed payload remain independently rejected. |

The clock domain is two clocks, monotonic values 0/4/7, event/command readings and reset: **bounded coverage, not universal proof**.
Keep validity changes independent of value changes; a quiet book or identical price does not imply fresh, complete evidence.
Do not sort deliveries by provider timestamps. Preserve per-clock frontiers, source identity, whole-transaction boundaries and failed-prefix fencing.
No weaker assertions, mutable public caches, shared mutable test owners or silent recovery of financial state.

## P2 — Test checkpoint amplification before changing storage

**Next performance experiment:** separate startup/source-change/gap checkpoint amplification from steady-state recording work.
One startup-heavy **synthetic** one-second capture had 38 streams, 106 raw frames (16,063 payload B), 168 deliveries and 1,764 logical checkpoints.
Its 3,296,161 declared bytes included 1,981,186 checkpoint, 201,047 auxiliary, 647,168 index, 414,479 normalized and 52,281 raw bytes.
Verification plus logical hashing took 2.717 s; raw/normalized replay 0.313/0.201 s; strict seek 0.256 s. These are single-workload diagnostics.
Source-change and gap boundaries force checkpoints independently of the 1,000-delivery cadence; increasing that cadence alone is not a demonstrated remedy.
At 1x/2x/unpaced offered load, writer queue highs were 151/154/222; group times 0.658/0.672/0.745 s versus projection 0.020/0.019/0.020 s.
Group timings are nested, not additive exclusive costs; finalization and parity here do not establish sustained capacity.

**Experiment gate:** compare identical bounded synthetic histories with separately labeled startup, stable and forced-boundary segments.
Report checkpoint count and bytes by reason, write/group cost, queue high-water, verification cost, strict-seek cost and retained allocation.
Require exact raw/normalized book, state, clock and regenerated-checkpoint parity, including cuts 168, 0, 83 + continuation, 168 for the supplied disk control.
Keep failure recovery and whole-transaction verification intact. Adopt a storage change only if repeated end-to-end savings survive these gates; no blind Parquet conversion.
**Shortest credible follow-on:** this bounded synthetic checkpoint experiment, not a storage rewrite or live acquisition. Independently review `src/workstation/recording.py`, `src/workstation/replay.py`, `src/workstation/wire.py` and `tools/benchmark_recording.py` against `tests/test_recording.py`, `tests/test_replay.py` and `tests/test_workstation_wire.py`.

Reproduce with the locked Python environment and fresh private storage:

```sh
umask 077
tmp=$(mktemp -d)
python -m src.workstation.cli demo --duration 1 --root "$tmp/synthetic"
python tools/benchmark_recording.py --source "$tmp/synthetic/synthetic-demo-v3-1s" \
  --output-root "$tmp/recording" --samples 500 --max-source-records 3000 \
  --max-source-bytes 20971520 --max-load-seconds 30
```

The supplied disk control's source-state SHA-256 is `d75f803d8a0368bdb688640482ebc2335927335689f5c08511e10283dafd96f4`; this synthetic state identity is distinct from the baseline source revision.

## P3 — Keep measured wins proportional to the work measured

**Rejected experiment — not a retained optimization:** direct internal `state_hash` over native `_state` measured 37.28 → 6.48 ms, with separate-pass traced temporary Python allocation 479,974 → 320,774 B. At epoch `10**127` both hashes agree; at `10**128` main raises `ValueError('integer wire value must be decimal text')`, while the shortcut returns a digest, bypassing the original 128-character integer-wire constraint. **No change to `projection.py` is retained.** This is an internal hash-contract counterexample, not evidence of exposed persisted-reader corruption. Fixture equality cannot qualify the shortcut.

**Retained changes, measured again without the shortcut:** binary-search the immutable ordered delivery tuple, not the mutable deque or replay reader. Memoize successful syntax checks for at most 128 plain GET endpoint strings at construction, never requests, headers or bodies. Actual I/O still validates the endpoint afresh. The following are medians of three process medians per side.
Environment: Intel macOS x86_64, 2 physical/4 logical CPUs, 8 GiB, CPython 3.13.5; Node 22.22.0/npm 10.9.4, Chromium 145.0.7632.6/Playwright 1.58.1.
The order was base, local, local, base, base, local with `PYTHONHASHSEED=1`, unchanged fixture and identical benchmark tools.

| Work measured | Base → local | Interpretation |
| --- | --- | --- |
| Raw replay step with analytics and production byte validation | 91.413 → 89.988 ms | No clear replay gain. Separate raw lookup and decode loop 17.764 → 16.178 ms. |
| Retained caught-up tail: range / freeze + query | 112.066 → 1.476 µs / 286.541 → 161.382 µs | 75.9× inner range, 1.78× combined; no HTTP or browser included. |
| Retained near-tail / early full-page combined | 992.364 → 856.330 µs / 4,463.168 → 4,430.590 µs | 16 trades / 100 trades. One early-page baseline ran at 9,277 µs; no full-page gain claimed. |
| Small caught-up / early full-page combined | 75.877 → 73.616 µs / 4,282.517 → 4,263.635 µs | Little benefit on short histories. |
| Controlled Bybit delta decode | 116.825 → 70.625 µs | 1.65× fixture decode, not provider throughput; GET construction 34.655 → 1.354 µs and snapshot request 39.916 → 3.013 µs are inner costs. |

The replay fixture has 144 raw transactions, 206 deliveries/events and 38 streams/reducers; it is a two-second in-memory demo.
Candidate medians in ms: generate/ingest 57.97, normalized step with analytics 36.13, lexical wire encode/decode 10.43/46.12 for 306,484 bytes. One selected analytics snapshot/DTO/JSON encode took 0.55/0.60/0.65 ms. Hashing still took 36.55 ms. These stages overlap; do not sum them.
Cursor workloads use two alternating trade streams and no books. The retained case constructs only the suffix at delivery indexes 513..4608: 4,096 retained batches, floor `(512, 0)`, final index 4,608; it does **not** deliver all 4,608 batches or measure eviction of that prefix. The small case constructs 128 batches.
A separate 2,000-level/side, 64-delta core snapshot measured 55.79/55.26 ms and delta p95 0.766/0.579 ms at 500/1,000 offered events/s: no drops there, no latency guarantee.
Synthetic cProfile observations are **nested cumulative** costs, including fixtures and main-thread event-loop work but missing worker-thread work; they are not additive, exclusive or per-event latency:
- Exact-number/decode path: `precision.decimal` 163,234 calls / 1,273 ms; `BybitAdapter.decode` 2,048 calls / 1,294 ms, including 671 ms in `snapshot_request`.
- Six-lane sidecar: `archive_view._scan` 311 ms within one 735 ms `render_view` covering all six lanes.
- Paper/analytics checkpoint path: `paper._encode` eight calls / 673 ms including two checkpoints; no isolated analytics-only cost was established.
- Research: `research.on_batch` 18 calls / 62 ms.

The Node baseline (`cd frontend && node --import tsx ../tools/measure_price_series.mjs --warmup=2 --samples=7 --batch=1`) took 8.98/13.0/10.82 ms for 1,500 renewed/corrected/new bars. In fresh Midnight profiles, seek the offline Coinbase BTC-USD demo to delivery 5,000. Scroll Price into view and select 1m session trades. Chromium used 12 alternating left/right inspection gestures per viewport after End, with a displayed UTC change checked each time.
At 1440×900 and 390×844, the exploratory probe reported wall-to-second-rAF lower medians of 42.10/42.36 ms (maxima 49.81/44.75 ms); one seek per viewport took ~2.70/2.64 s. The archived screenshots do not establish timings; the per-gesture samples were not archived with them.
These observations include the driver and only a paint opportunity; invalid single-bucket/offscreen attempts were excluded. No sustained rendering or live-market claim follows.

**Desktop paint experiment:** after the socket fix, the 8× replay case passed but the controlled desktop paint gates failed at 135.7 and 116.3 ms p95 (limit 100 ms). In a separate six-document probe, canvas CPU was only 0.8–6.3 ms; queueing a draw on an extra animation frame and reading closed Inspector geometry were avoidable. [MarketCharts](../frontend/src/MarketCharts.tsx) now draws in the committed effect and still waits for **two visible frames after that draw** before ACK. [The overlapping-pane test](../frontend/e2e/workspace.spec.ts) checks frame distance from actual base-canvas draws to ACK submission.

To sample, use the [controlled server](live-market-reliability-pr10/qualification.md) on loopback with the original and rebuilt production assets, Chromium 1440×1000, a fresh context per document, and no outside requests. Open the synthetic primary, wait for book eligibility, switch Price → Liquidity & flow, and record the first drawn/painted ID match per pane using the native receive-to-paint value. Three ABBA blocks (six documents per build, 12 first paints each) measured median **94.65 → 47.95 ms**, maximum **141.2 → 84.5 ms**. This is a scheduling comparison, not pixel-identical input: bootstrap views count too, and six versus four views had an eligible column. It cannot replace the unchanged deadline tests or prove a tail bound.

That measurement predates the final retained-view correction. Drawing *every* change immediately broke the delayed-draw test: frozen mode changes must retain the old cursor and pixels until the scheduled redraw. Only newly received views take the immediate path. A separate 20-cycle desktop run recorded a 40 ms median but an **893.4 ms** maximum that failed p95. Controlled scenarios now own a fresh Chromium process, still using one context across all 20 reloads, and retain per-view and per-document frame-gap diagnostics. Isolation is not proof of the cause. Another run saw a real session disconnect while multiple local HTTP reads stalled for seconds. Keep the five-second watchdog, the ownership ledger and all outliers; do not substitute a successful focused check for full qualification.
The earlier focused group passed both controlled 20-cycle scenarios: desktop 39.9 ms p95 (8 view samples), narrow 34.4 ms (6). At these sample sizes nearest-rank p95 is the maximum. The [delayed-draw case](../frontend/e2e/pane-evidence.spec.ts) now also supersedes a native view between callbacks: a replacement must not inherit its predecessor’s receive-to-paint value or acknowledge the interrupted draw.

Independent performance review groups: cursor (`src/workstation/market_presentation.py`, unchanged `projection.py`, `tools/benchmark_market_cursor.py`, retention/unified-session/API-runtime tests); endpoint (`src/workstation/adapters/base.py`, `bybit.py`, public-boundary/Asian tests); hash contract (unchanged `src/workstation/projection.py`, `wire.py`, replay/wire tests). Keep each review independent of the benchmark's own output hashes.

### Reproduce the paired synthetic measurements

From the candidate repository root, use the identical locked interpreter and new measurement tools on both source trees. No provider input or second checkout is needed.

```sh
set -eu
umask 077
LOCAL="$PWD"
PYTHON="$LOCAL/.venv/bin/python"
OUT=$(mktemp -d)
BASE="$OUT/base"
mkdir "$BASE"
git archive 11f84439975df93d70b5f5773575438e735b4955 src tests/fixtures/workstation/demo-v3.json | tar xf - -C "$BASE"
export PYTHONHASHSEED=1 PYTHONPATH="$LOCAL"
n=0
for tree in "$BASE" "$LOCAL" "$LOCAL" "$BASE" "$BASE" "$LOCAL"; do
  n=$((n + 1))
  (cd "$tree" && "$PYTHON" -m tools.benchmark_replay --samples 3) > "$OUT/replay-$n.json"
  (cd "$tree" && "$PYTHON" -m tools.benchmark_market_cursor --repeat 21) > "$OUT/cursor-$n.json"
done
```

Replay discards one warm-up; cursor reports repeated medians. Compare evidence fields exactly before timing medians; never compare timing JSON byte-for-byte. The range timer consumes the full inclusive suffix, whereas the actual query can stop at the page limit.
For the controlled endpoint case, run the snippet below with `"$PYTHON" -` on stdin from each `$tree` in the same order with those exports (7 repeats × 200 calls). `tests.test_workstation_asian` comes from the candidate on both sides; `src` must come from the selected working directory, not the snippet’s location.

```python
from dataclasses import replace
from hashlib import sha256
from statistics import median
import json, timeit
from tests.test_workstation_asian import BybitAdapter, setup, frame, bybook
from src.workstation.adapters.base import TransportRequest
a = BybitAdapter(); inst, key = setup(a)
f = frame(a, inst, key, bybook(kind="delta", asks=[])); r = a.snapshot_request(inst, key)
inputs = [f, replace(f, transport="rest"), replace(f, endpoint_id=r.endpoint_id),
          replace(f, endpoint_id="wss://other.example/data"), replace(f, payload=b"{}", payload_sha256="")]
answers = [a.decode(x, inst, key) for x in inputs]
assert len(answers[0].events) == 1 and all(x.error is not None for x in answers[1:])
assert a.decode(f, inst, key) == answers[0]
us = {}
for name, call in [("get", lambda: TransportRequest("GET", r.endpoint_id)),
                   ("snapshot_request", lambda: a.snapshot_request(inst, key)),
                   ("decode", lambda: a.decode(f, inst, key))]:
    call(); us[name] = median(timeit.repeat(call, repeat=7, number=200)) * 1e6 / 200
print(json.dumps({"input": f.payload_sha256, "output": sha256(repr(answers).encode()).hexdigest(), "us": us}))
```

**Exact-output evidence:** all six retained runs matched fixture, book/state/clock/analytics/delivery and Bybit digests, plus six cursor response hashes, counts and final cursors. The rejected experiment also matched these finite controls; the boundary test is why they are not an equivalence proof.

| Synthetic output | SHA-256 / exact value |
| --- | --- |
| Demo fixture | `097e8104612d450ee491e470d235a9cef1e7456be13449384efd80f730d6d8f2` |
| Replay projection state | `7aae541a6e41f17a6935dbffbe471573b279cc8ac85201d8740b7832b02f4d46` |
| Replay clock | `b0d366dcbf7ec7e2a3118d64e62b2ec055498d9be94b4893f83c69f43cab66eb` |
| Retained caught-up response | `0fd46aaaead85b444feb5bc8c5f73256ccdad1ef803f76f19cda94b168020601`; 0 events, cursor `(4608, 0)`, 2,800 encoded B |
| Retained early full page | `311e37bc5625885cda84f5b13e1c52e886f35fb25204b9d2a67b04654b852172`; 100 events, cursor `(612, 0)`, 75,897 encoded B |

## P4 — Borrow contracts, not another architecture

- **Monte, pinned primary source:** [event ordering](https://github.com/monad-xyz/monte/blob/667f6ee92ad9e32428bfcad85d3eed5598f77d4b/crates/engine/src/event_loop.rs#L210-L268), [value/validity invalidation](https://github.com/monad-xyz/monte/blob/667f6ee92ad9e32428bfcad85d3eed5598f77d4b/crates/signals/src/lib.rs#L810-L868), [ordered side precondition](https://github.com/monad-xyz/monte/blob/667f6ee92ad9e32428bfcad85d3eed5598f77d4b/crates/feed/src/level_batch.rs#L35-L95). Take explicit replay boundaries, independent validity and simple-reference comparison; skip float prices, timestamp merging and a Rust rewrite.
- **LMAX primary [consumer dependency graph](https://lmax-exchange.github.io/disruptor/user-guide/index.html#_consumer_dependency_graph):** take gating by the slowest required consumer. Do not reuse storage while frozen readers, leases or in-flight work own it; skip lock-free rings, spinning on two CPUs and a new bus. Only presentation may coalesce.
- **Parquet primary [concepts](https://parquet.apache.org/docs/concepts/):** distinguish row groups from column chunks; consider projected metadata for analysis only. Skip replacing verified whole transactions or raw payload evidence with an analytical projection.
- Monte is revision-pinned above; the supplied LMAX/Parquet documentation URLs are mutable, not revision pins. Pin any adopted version before implementation; no upstream performance number is a local result.

## P5 — Real-market admission remains blocked, not the next benchmark

Follow the [live-admission decision](live-market-reliability-pr10/live-admission.md): no retention/replay grant, approved viable destination or aggregate pre-I/O enforcement was established. **No acquisition, no pilot, no PR10.1, no public publication.**
A future owner decision must establish rights for the exact product, retention/replay purpose, expiry and revocation; public reachability, manifests and verified bytes do not establish rights.
Require a canonical owner-only, backup-excluded destination with actual reserve; quarantine, partials, staging, recovery copies and summaries all consume the authorized budget.
The prior rejected scope was Kraken BTC/USD spot, pair-specific AssetPairs/Depth/OHLC and v2 book-25/trades; no alternate source or silent substitution is authorized.
Its ceilings were ≤6 REST, ≤2 simultaneous WS, ≤4 total attempts, ≤10 minutes collection/15 total, ≤64 MiB ingress, ≤64 MiB capture, ≤2 MiB summary, $0.
Reserve at **every actual pre-I/O edge**, including discovery, candles, fallback, retries and open-socket bytes; per-stream cooldowns and recorder queue limits are not aggregate grant enforcement.
Late recorder attach/detach can restart active leases and circuits can rearm. Count all clients, reconnects and recovery work with monotonic caps; stop on ambiguity rather than retrying around a ceiling.
Before admission, test final request URLs including injected client defaults, origin-equivalent spellings (host case and default ports), refusals and exhaustion across clients. Normalize origins for budgets only; retain the original endpoint in evidence.
Require explicit source/clock quality, checksum and unit evidence. Publication time is not exchange time; point-in-time eligibility and per-clock frontiers remain separate.
Backpressure must preserve the completed ordered prefix, expose gaps and fail closed on required-event overflow; never clip depth, drop analytical trades or silently thaw paper accounting.
Private recovery needs an isolated backend/fresh browser and no unrelated subscriptions; exercise cancellation, terminal loss, leases, pins and recovery ownership offline before any admission decision.
Expiry/revocation is not disposal: release pins and verify removal of permitted inputs, temporary/quarantined copies and backups within seven days or sooner on rights expiry; no raw export.
Stop for denied rights, unknown identity/clock, inadequate reserve or unenforceable bounds. Synthetic speed is not coverage, prediction, execution readiness or safety evidence.
