# Architecture roadmap

## Phase IV — Institutional UI/UX and observer acceleration

**IV.1 observer decision:** retain three bounded, privately authored terminal
cuts, not a general observer restore API. Keep all commands, accounting runs,
unverified or large recordings and incompatible configurations on ordered replay.
[Reuse contract](REPLAY.md#terminal-navigation-cuts) · [Independent histories](FORMAL_CORRECTNESS.md#terminal-observer-cuts) · [Measurements and limits](CORE_PERFORMANCE.md#phase-iv1--terminal-observer-navigation)

Against `b8106040`, median synthetic TestClient D5000 revisit **2298 → 84 ms**,
return to BTC-USD **2340 → 85 ms**, adjacent seek **2338 → 211 ms**. The
eight-request path improved **2.34×**, not 27×. D1200 and peak memory regressed.
The separate PR9.1 disk D1518 revisit fell **3307 → 88 ms**, but first seek,
catalog verification and initial selection remain expensive. These are offline
operator paths, not browser-paint, live trading or market-quality measurements.

**IV.2–IV.5 decision:** retain the measured reductions in paused work, direct
workflow navigation and the Midnight auction desk. See the [integrated
qualification](trader-first-terminal/qualification.md#phase-iv-integrated-qualification)
for the controlled populations, failed gates, sample counts, reproduction and
limits. [Observer](https://github.com/karisheen/Limit-Orderbook/pull/48) →
[frontend](https://github.com/karisheen/Limit-Orderbook/pull/49) →
[research workflows](https://github.com/karisheen/Limit-Orderbook/pull/50) →
[visual refinement](https://github.com/karisheen/Limit-Orderbook/pull/51) →
[recovery qualification](https://github.com/karisheen/Limit-Orderbook/pull/52).
Qualified application and test base: `3d1201d6d6aa9e673667fbe6f2c41b80c4862c40`.

- **Synthetic replay in Chromium:** 45 matched browser cuts. Median first return to D1518
  3,620 → 257 ms; five seeks together 16.59 → 6.60 s. Cold D1518 and D700
  did not improve. Do not extend reuse to command-bearing histories.
- **Ready-server demo:** 91/108 warm transitions under 50 ms, not every
  transition. In the 30-cycle document, 65% fewer API requests, 53% less
  renderer script time and 33% lower sampled peak JS heap. Backend peak RSS
  increased. Controlled advancing paint p95 worsened to 63.4 ms.
- **Operator:** use Find → Desk guide, inspect an observed bar, then compare
  the native legs. Seven directed searches reached and focused the correct
  tabs at both widths. Scripted completion does not establish novice usability.

**Stopping point:** preserve the two visible paint opportunities and exact
session, clock and financial fences. If performance work resumes, measure the
first cold source verification and the warm return to Market separately; require
a matched advancing-tail improvement before changing presentation scheduling.
For usability, time a first-time operator without prompting them through the
guide. No provider acquisition, PR10.1, Phase V research or execution authority.

### IV.6 — Bounded display-only product integration

Retain the existing price-first terminal, native precision and one document-owned
session. The [display-only guide](live-display/README.md),
[API contract](API.md#display-only-profile) and
[operator controls](TERMINAL.md#display-only-desk) describe the separate volatile
launch profile. Quote monitoring is independent of canonical analytical
book/trade/context leases: browsing does not subscribe, watching does not select
a primary, and a current quote does not qualify depth, tape or financial use.
Native source/generation/metadata/clock fences and independent lane aging remain
authoritative; `frame.monitor` and the separate `frame.budget` are not an
alternative accounting or replay model.

Keep the [research decisions](live-display/research.md) distinct from the
[admission refusal](live-display/admission.md). Authored loopback operation and
operator-attestation controls do not establish provider consent or access.
The earlier PR10/PR10.1 capture, rights and storage blocks remain intact;
a bounded volatile transport does not qualify aggregate acquisition across
unrelated processes. No Phase V, orders, real-data publication or provider
performance claim follows. Authorized software publication alone is in scope.

The IV.1–IV.5 and Phase III receipts above/below remain historical evidence for
their named revisions, not IV.6 qualification. Preserve their ownership,
eligibility and two-visible-frame timing boundaries. Current test inventory,
browser evidence, CI and performance claims require actual candidate receipts;
do not extrapolate counts or speedups from the earlier blocks.

## Phase III — Advanced formal correctness

[Coverage matrix and reproductions](FORMAL_CORRECTNESS.md#phase-iii-coverage-matrix) · [Observer-state reuse conditions](REPLAY.md#conditions-for-future-observer-state-reuse)

Retain ordered, owner-isolated reconstruction. Exact lot feasibility and p80 accounting must both hold;
a verified capture or a warm cursor cannot establish an observer's accounting prefix. The bounded models
cover transactions, replay authority, isolated derivatives, publication and resource ownership. Their
counterexamples justify targeted corrections, not a new performance, power-loss or live-data claim.
The Phase II.1 writer decision and the acquisition restrictions below remain in force.

## Phase II.1 writer-tail latency

**Retained decision:** keep the bounded, single-owner Python writer and exact ordered evidence; retain `c362e6b3bb` over qualified baseline `2874dcc8be698c1b64906d3882f35df9333ec0eb`. Measured workstation source SHA-256 is `209912fc71de6ccb70c661f720459078e2047723447729327d367e5039c78db0`. Phase II.1 adds explicit raw byte offsets, settled **64 KiB** buffered writes and pre-admission Parquet module preparation. Spread only near-full first groups over the final 1/16 of the count cap in four-stream cohorts, and co-seal at most three one-row-short peers with a count-triggered stream; later groups use the normal cap. Weak checkpoint identity anchors, identity-based auxiliary reuse and Arrow empty-table conversion already existed; they are not Phase II.1 optimizations. The new changes reduce redundant work and synchronized seals, not required evidence. [Measurements, protocol and full distributions](CORE_PERFORMANCE.md#phase-ii1-writer-tail-latency) and [writer bounds and checkpoint ownership](RECORDING.md#writer-bounds-and-checkpoint-ownership) own the details.

**Historical interpretation, not a solved outlier:** B5/B6/B7 are the three reviewed B repetitions, not eight runs. Their tails varied by stage: B5 raw maximum **206.08 ms**, projection maximum **121.92 ms**; B6 projection save **271.57 ms**, including checkpoint group **258.70 ms**; B7 dispatch p99 **97.46 ms**. Only dispatch quantiles were sampled, not maxima. These results do not establish a stable causal regression. The separate historical **4,834.449 ms** dispatch maximum was not reproduced or solved. Its B3 archive had one **2,596,654 B** raw file, below the **16 MiB** rotation limit, and total worker CPU **3.013 s** was below the **4.718 s** maximum raw-service wall time. This rules out raw rotation and pure worker CPU as explanations for that raw stall, but does not identify the blocking call. All earlier results and limits below remain historical.

**New bounded evidence:** on the same hardware and locked Python protocol, eight fresh processes per side at **700 offered deliveries/s**, ordered `ABBABAABBAABABBA`, each measured all **4,620 normalized dispatches**. Medians of per-run accepted-to-worker-dispatch p95/p99 fell **20.969 → 8.741 ms / 96.080 → 24.673 ms**, and queue high-water **184.5 → 57 items**; each improved in **7/8 adjacent pairs**. Worst dispatch across runs fell **320.610 → 265.813 ms**, but candidate per-run p95 reached **136.404 ms**: no tail guarantee. Four processes per side at **2,000/s** (`ABBABAAB`) are pressure evidence, not sustainable or live capacity. Separate steady/burst controls used two per side (`ABBA` / `BAAB`).

**Negatives remain part of the decision:** short-history **500/s** p99 worsened **0.85 → 8.99 ms**, with **four extra Parquet files**; burst p99 worsened **466.06 → 483.16 ms**. Primary median setup rose **675.74 → 743.44 ms** and lifetime RSS **134.09 → 136.49 MiB**; through-seal savings mostly disappeared when setup was included. Moving work before admission is not deleting it. These trade-offs are accepted for the repeated sustained-tail improvement, not a universal speedup.

**Guardrails:** keep queue count/byte limits, in-flight accounting, atomic transaction order, full lexical raw/normalized evidence, checkpoint cadence and source boundaries, one-hop reference validation, worker-owned projection, synchronization/journaling, failure fencing and pending-publication rejection unchanged. Physical Parquet partitions may differ; logical correspondence and strict raw/normalized replay controls remain required. Recorded verification is **513 selected pytest passes**, Ruff, focused mypy and clean LSP diagnostics—not a local full suite or hosted qualification. No UI, provider, Paper audit, PR10.1 or formal-proof claim is added.

**Rejected isolated pilots—not primary samples:**
- Eager import alone left **three clusters of 12 individual count seals over consecutive deliveries**; coflushing every near-full stream still produced roughly **66 ms** pauses. Uniform first-quarter staggering made **21 versus 12** short-history files.
- A narrower first spread dividing by cohort count avoided the four extra files, but sustained p99 was **34.52 and 31.98 ms** in two pilots; it was not preferred to the retained spread.
- A **1 ms** GIL-switch pilot had p99 **132.30 ms**. Different zlib memory settings over **768 small rows** cost roughly **31–35 µs**, and lower settings changed compressed output. No GIL or zlib tuning was retained.
- Skip asynchronous fanout, weaker sync/journaling and queue expansion: none removes demonstrated work while preserving the current ownership and failure contract.

**Remaining bottleneck and next offline stopping point:** synchronous seals/commits, checkpoint materialization and exact wire/projection work still occupy the sole worker; completed worker wall/thread-CPU timing leaves intermittent wall stalls unattributed. Escalate only to a bounded, low-overhead system I/O/scheduling trace time-correlated with new long stalls on synthetic-only input. If the stalls are not repeatable, stop and retain this decision with their cause unresolved. Do not grow queues, broaden to live acquisition or substitute another median win for tail evidence.

## Phase II — Engine acceleration

**Reviewed decision:** retain Phase II's Python ownership, exact economics and complete ordered evidence, but supersede the pre-Paper-fix acceptance with a durable Paper creation baseline and strict reconstruction authority. Recording still writes storage schema 3 and reads intact schema 2, with the legacy provenance limits below. Baseline **A** is `c635e64ca0654d689b2f3e10947735610ed7121e`; the original pre-review B and the later reviewed, **pre-Paper-fix B** are historical candidates, not the current correction. These synthetic offline experiments are not acceptance, predictive performance or live capacity. No frontend or acceptance-gate changes are part of this review. Earlier P0–P3 evidence remains historical; P2's proposed checkpoint experiment is superseded by this phase.

**Paper baseline correction.** The blocked pre-fix B has workstation source SHA-256 `c2d91a3da26bfc33f583cf264d321ef031fdc10bc1c9f1f11da47e95ff2fe65c`. The correction is `workstation-source-sha256:c76e3178543d79b1c5081843c2a55862b447f42bab5775555a72846e7554413a`. Production changes are limited to `paper.py` and the Paper observer handoff in `replay.py`. See [performance evidence and limits](CORE_PERFORMANCE.md#paper-baseline-correction).

**Full local qualification failed.** The correction passed 324 focused tests and `./tools/check.sh --durations=20` (3,631 Python, 572 frontend, lint, format, types and production build). The three Chromium shards used the same five assets, byte-identical to the prior build. All 207 discovery IDs ran once: **202 passed, two failed, three unchanged live-only skips, zero retries**. Shards 1/2/3 passed 71/65/66 cases respectively. The unchanged verifier rejected shard 3; its failed Playwright receipt is not a passing shard report.

Both failures were controlled 390 px scenarios in `live-reliability.spec.ts`: the probe did not observe stale, ineligible book disclosure within 6,000 ms after `hold_book`, and receive-to-paint-opportunity p95 was **113 ms** (samples 82, 113, 29.2, 31.5 ms) against the unchanged 100 ms limit. At 1,440 px it was 86.2 ms (16 samples). Both widths completed 20/20 switch/restore cycles without stale flashes. All servers shut down; the controlled owners reported zero remaining sessions, but the failed shard did not reach the runner's final registry check.

**Focused 390 px comparison, not a replacement qualification.** One serial pass per source in the order below, just these two scenarios, one worker, zero retries, identical production assets, locked dependencies and authored loopback feeds. Each passed with 20/20 cycles and clean owner teardown. Stale age is the displayed age of the last observation, not the time since the fault request.

| Source | First stale age (ms) | Switch/restore paint p95 (ms) | Paint samples |
| --- | ---: | ---: | ---: |
| Qualified main `c635e64` | 5,071.0 | 34.8 | 5 |
| Pre-Paper-fix `c2d91a3` | 5,110.2 | 31.8 | 7 |
| Paper correction `c76e317` | 5,017.1 | 50.2 | 5 |

Nearest-rank p95 is the maximum in each small sample. The failed run's median per-document maximum animation-frame gap was 100 ms versus 66.7 ms on the same source in isolation. This is consistent with scheduling pressure, not proof: the fixture disables tracing, and document-wide gaps cannot localize the delay to cycle 6 or the stale transition. The paint clock still starts at response-body receipt before decoding and requires the same drawn view through two visible frames. No repeatable defect was isolated; no production, fixture or threshold change was made for these failures.

**Release decision:** permit PR publication after focused verification while retaining the failed local receipt. Fresh complete hosted qualification on the final candidate is authoritative for merge, not the focused pass or any earlier green build. Require the protected `offline` check, exact discovery and shard reconciliation, zero retries, the same three live-only exclusions and successful teardown; verify the merged tree again on `main`.

- **Reproduced cause, not a baseline excuse:** on real main `c635e64` and pre-Paper-fix B, D1 supplied a healthy ask at 100; D2 was a trade gap affecting the idle book. An implicit configuration followed by a 0.5 BTC IOC filled both originally and after reset/reopen on main's retained stale book; B cancelled originally but filled on replay. Explicit `books=()` changed cancelled → filled on **both** revisions; explicit `(book,)` filled consistently. The missing durable baseline predates Phase II, but Phase II loss enforcement plus callback reseeding introduced the exact implicit divergence. The correction preserves cancellation for implicit/empty inputs and eligible fills for explicit `(book,)` across all three cases. All six actual version-2 Paper stores from both revisions retained their audit rows; unprovable resume was refused, not repaired from retained books.
- **Exact accepted inputs and historical limits:** preserve ordered active keys, pinned metadata and lexical Books, including an empty tuple; omitted books capture Paper's accepted observations, not retained projection state. Creation-cut authority, feed delay, consumed depth, ordered commands and funding remain exact across reset/reopen. Later callbacks, stale heartbeats and future metadata cannot supply missing authority. Dependent losses freeze first; genuine funding overflow remains atomic. Historical archives remain audit-only, and checkpoints do not replace creation evidence or certify arbitrary accounting. Targeted tests, independent review and bounded generated histories cover these boundaries, not universal correctness or retrospective certification of old runs.
- **Unchanged engine controls under the new identity:** the six real disk workload invocations were re-exercised once with `--memory`: **8,100 deliveries, 3,331 logical checkpoints**, exact lexical evidence and **60/60 strict raw/normalized cut outcomes** against prior qualified A and pre-Paper-fix B. SHA-256 matched all **760 manifest-listed files** to corresponding prior B files; remaining manifest fields matched except revision and two timestamps. No active Paper observer participated. These controls neither qualify Paper accounting nor refresh the historical 36-run comparison or eight dispatch probes; no new timing claim follows.

**Historical pre-Paper-fix local qualification — superseded, not current acceptance or hosted qualification.** On reviewed B (`c2d91a3da26bfc33f583cf264d321ef031fdc10bc1c9f1f11da47e95ff2fe65c`), `./tools/check.sh --durations=20` passed: 3,500 Python tests, 572 frontend tests, lint, formatting, types and production build. The three serial Chromium shards used the same build, byte-identical to the previously qualified assets. All 207 discovery IDs reconciled: **204 passed, only the three existing live-only skips, zero retries** (71/65/68 passes and 0/2/1 skips). Each server closed with zero active sessions. Controlled switch/restore completed 20/20 cycles per width without stale flashes. Receive-to-paint-opportunity p95 was **53.8 ms at 1,440 px** (16 samples) and **34.2 ms at 390 px** (7); both were sample maxima below the unchanged 100 ms gate. Local check start through reconciliation: 35 min 54 s.

**Historical pre-Paper-fix review measurements:** the [paired protocol, identities and results](CORE_PERFORMANCE.md#pre-publication-review) used the same reviewed driver on both sides. All **36 A/B workload runs**, **360 exact cut/continuation outcomes** and the independent stdlib comparison of **18 pairs** retained the published exact evidence. These measurements belong to reviewed B before the Paper correction.

- **Pre-Paper-fix wins:** median startup `reader.verify()` alone, excluding open, fell **1.094 → 0.606 s**; observer-free warm sustained end-seek fell **535.45 → 65.23 ms**. These are separate scopes, not a linear-replay or browser speedup.
- **Pre-Paper-fix regressions and tail risk:** medians of per-run startup normalized-step p95 rose **0.345 → 0.455 ms**, and sustained accepted-to-worker-dispatch p95 rose **28.38 → 106.66 ms**; sustained queue high-water medians rose **191 → 408 items**. A separate recording-only diagnostic retained a pre-Paper-fix reviewed-B dispatch maximum of **4,834.45 ms**. Its instrumentation differs from the paired run; neither that outlier nor faster medians establish a cause or capacity bound.

**Historical pre-review qualification — not final qualification of the corrected candidate.** On the uncorrected Phase II B, `./tools/check.sh --durations=20` passed (3,407 Python, 572 frontend, lint, formatting, types and production build). Three serial Chromium shards on that one build reconciled all 207 discovered IDs: 71/65/68 passed, 0/2/1 existing live-only skips, **zero retries**. All registries emptied before successful teardown. Both controlled 20-cycle runs passed the unchanged 100 ms receive-to-paint-opportunity gate: 45.1 ms p95 at 1,440 px (14 samples), 53.3 ms at 390 px (5); both p95s are sample maxima. Local wall through reconciliation: 36 min 40 s. This is not hosted qualification.

**Historical pre-review measurements, preserved with denominators.** The following numbers compare A with the uncorrected Phase II B, not the corrected candidate. Against `c635e64ca0654d689b2f3e10947735610ed7121e`, three fresh-process repetitions per side covered startup, forced boundaries, burst, steady, sustained and deep workloads in serial A/B/B/A/A/B order. All 36 workload runs completed; each side in each pass handled 7,840 raw frames, 8,100 deliveries and 3,331 logical checkpoints. See [Core Performance](CORE_PERFORMANCE.md#phase-ii-engine-measurements) for the historical protocol, full timings, tails, allocation scopes and reproduction.

- Startup's **1,764 logical checkpoints / 168 deliveries / 38 streams** remained intact: full bodies fell **1,764 → 91** (94.8%), and uncompressed checkpoint JSONL fell **11,314,853 → 799,025 B** (92.9%). Separately, gzip checkpoint bytes fell **1,981,186 → 279,592** (85.9%); total declared session archive bytes fell **3,296,161 → 1,512,647** (54.1%). Medians for **`reader.verify()` alone, excluding open,** were **1.178 → 0.553 s**.
- Forced boundaries retained **1,448 checkpoints / 392 deliveries**, with checkpoint bytes **1,946,394 → 428,331**. Deep retained **11 checkpoints / 16 deliveries**, with checkpoint bytes **725,803 → 420,232**. Burst/steady/sustained checkpoint bytes did **not** shrink.
- Observer-free, warm disk end-seek medians were **166.66 → 18.56 ms** for steady's 1,452 deliveries and **564.78 → 64.33 ms** for sustained's 4,620. Startup traced Python peak allocation for **verified-reader construction and verification** fell **298,666,332 → 3,408,744 B**, measured in a separate untimed pass—not RSS, total process memory or a timing under tracing.

**Historical limits, still applicable:** these pre-review results do not establish a 10–100× linear-replay speedup. Deep warm end-seek improved only **832.83 → 677.74 ms**; full observer navigation still rebuilds history. The separate in-process navigation probe showed essentially unchanged first seek and creation costs, and synthetic readiness increased **2,064.86 → 2,123.84 ms**. Queue and producer tails do not uniformly improve. Neither short synthetic pacing nor faster warm seeks establishes sustained ingestion, HTTP/browser responsiveness or a tail guarantee.

**Rollback is a storage boundary.** Real `c635e64` quarantined the original **399-file** archive clone. On the corrected clone, two real old-version writes plus retention left all **399 files** intact. This protection covers that revision's normal traversal/retention of fresh sessions using **`.active-v3` only**; historical `.active` v3 sessions remain exposed. It is not backward readability, access control or permission to share old managed roots: shared catalogs, deletion intents and arbitrary older writers remain risks. Stop/finalize with the current version, preserve the whole root, and give the older version a separate empty root. There is no manifest-relabel downgrade. [Recording](RECORDING.md#archive-compatibility-and-operator-rollback) owns compatibility, archive preservation and operator instructions.

### Strengthened correctness after adversarial review

- **Failed publication stays failed after real process death.** A complete-looking manifest/catalog cannot promote an unpublished capture: the stable marker must commit from `P` to exactly `C`. Current readers reject pending owner loss, including relaxed reader modes, and recovery quarantines it. Real process-death cases exercise this boundary; it is not an unconditional power-loss durability guarantee.
- **Storage identity and restore ownership:** reject duplicate wire/index keys and duplicate logical/physical checkpoint identities even when outer hashes are re-sealed or SQLite uniqueness is removed. References cannot cross an intervening same-stream delivery. Delivery zero (**D0**) is empty; future positions cannot seed an earlier prefix. New explicit-checkpoint provenance requires reconstruction of complete state, not hash equality alone. **Unmarked legacy v2/v3 explicit offers lack that provenance:** membership and restore checks do not retrospectively prove equality to linear reconstruction.
- **Warm proof, precision and Paper:** bind warm-prefix trust to verified index identity as well as contiguous cached deliveries and safe contributing paths; invalidate stale proof rather than reuse it. Preserve exact Decimal spelling, precision limits and complete wire validation. Paper/observer seek reconstructs ordered history, never a clock-witness shortcut. The run-relative funding incident was also present on baseline A, not introduced by Phase II; the corrected accounting uses the run's same-clock anchor, not later receive-wall skew. A market cursor beyond a frozen Paper prefix is not accounting parity.

### Retained mechanisms and exactness boundaries

- **One-hop immutable sharing:** only unchanged recorder-owned checkpoint objects may reference an earlier full row in the same stream/session. SHA-256 covers the entire original lexical wire row excluding LF; expansion substitutes only the current delivery. Every logical row keeps its own current auxiliary state. Explicit checkpoints remain full; first-row collision ownership, quality, epoch, provenance and Decimal spellings remain intact. Reject missing, forward, cross-stream, chained or cyclic origins; both physical and expanded rows must satisfy byte limits. Logical cadence and source boundaries are unchanged.
- **Exact warm-clock witness proof:** a verified complete single-clock disk prefix must have every contiguous delivery cached and every contributing file path rechecked, including non-witness files. First, earliest maximum-receive-monotonic, and last batches preserve clock origin, high-water elapsed time, last source reading and delivery cursor—even with ties/regressions and huge integers. This avoids repeated decode/clock transitions, not the prefix evidence scan. Cold, evicted, unverified or generic sources use the full scan; failed re-verification revokes trust. With any observer, seek replays the full ordered history: a clock witness is not an analytics, visual or Paper checkpoint.
- **Bounded ingestion and validated fragments:** gzip/manifest reads grow in bounded chunks rather than allocating the configured maximum up front, addressing [CPython 3.13.5's requested-size bytes allocation](https://github.com/python/cpython/blob/v3.13.5/Modules/_io/bufferedio.c#L1775-L1788); EOF, concatenated-member trailers, CRCs, LF-inclusive limits and exact indexed lengths remain checked. Decoded origin retention is one origin per stream within the existing checkpoint-cache budget. State hashing re-checkpoints each reducer, reuses fragments only for identical immutable native bytes, and validates the entire original wire payload before omitting diagnostic `last_event` from the canonical preimage. Fragments are capped at 256 entries / 1 MiB; ordered dedup remains included. This does not revive P3's rejected validation-bypassing native-state hash.

Do not reuse full observer capsules by canonical state hash: canonical Decimal formatting can conceal lexical distinctions, visual retention depends on object identity, and commands and Paper have their own ordered histories and ownership. The [Monte contract](#p4--borrow-contracts-not-another-architecture) transfers independent validity tracking, not reuse based on economic equality. No mutable public cache, future-state reuse or asynchronous read of another owner's reducer is authorized.

### Independent assurance and its limits

The historical pre-review paired experiment compared exact evidence, limits and timing-scope metadata. Both raw and normalized modes followed **end → zero → middle → continuation → end** against linear replay, including length-framed lexical suffix evidence: **360 cut/continuation outcomes**. Startup used cuts 168, 0, 83 + continuation, 168. An independent stdlib-only SQLite/gzip audit of all **18 pairs** matched raw gzip, Parquet and auxiliary file bytes, raw/batch index rows, complete logical checkpoint rows and framed checkpoint-plus-auxiliary digests. It expanded every alias from the original full-row SHA, substituting delivery only—not the production resolver. This verifies exact storage correspondence, not an independently implemented Parquet decoder or venue reducer.

The historical candidate also read all six genuine schema-2 synthetic archives produced by qualified code, matched end/zero/middle parity and left session hashes unchanged. The pre-Paper-fix reviewed B independently read those six real v2 recording archives in both raw and normalized modes through **end → zero → middle → end**, leaving the archive bytes identical afterward. The historical review's 18-pair stdlib comparison retained the same physical/logical byte parity as the published experiment. These recording archives are distinct from the six historical Paper stores in the baseline correction above. **Byte parity and local hashes establish correspondence, not authenticity**, independent venue truth or provenance of unmarked legacy explicit checkpoints. The existing recording benchmark completed on the historical one-second disk control at 1x/2x/unpaced with exact data, checkpoint, state and clock checks. None of these bounded controls is full qualification.

Review the separate oracle layers, not just two implementations sharing a hash:
- [Projection model](../tests/test_replay_projection_model.py): an authored ledger supplies membership, lexical levels, cursors, epochs and quality across all **16² two-action branches after a two-stream seed**, restoring every distinct prefix and applying a distinguishing suffix. Invalid/mixed restores must leave the live owner and continuation untouched; the canonical preimage serializer is independent, but its input still uses production checkpoint/decode paths.
- [Sharing faults](../tests/test_recording_sharing.py) and [replay](../tests/test_replay.py): fresh owners, invalid/legacy checkpoints, actual historical table layout, current auxiliary state, collisions and bounds; re-sealed corrupt references reach semantic checks rather than merely failing an outer file hash, including an out-of-domain SQLite reference quarantine counterexample. Warm-cache symlinks and corrupt gzip tails remain rejection cases.
- [Authored wire contracts](../tests/test_workstation_wire_contract.py): independent scalar/Decimal JSON expectations, strict nested shapes, rejection of dishonest mapping shape overrides, duplicate keys and complete legacy/new Paper forms. [Navigation](../tests/test_replay_navigation.py) supplies independent numeric clock expectations, exact delivery identity, every tested cut/continuation and ordered observer books; the existing [clock model](../tests/test_replay_clock_model.py) compares all 13^4 bounded traces.

These describe test coverage, not a newly asserted passing gate. The ledger is a finite two-stream/action model, not all adapters or arbitrary histories; shared codecs/reducers still limit replay equivalence claims. Next proof work should extend bounded model checking to restore/reference ownership, invalidation, eviction and failure interleavings, then formalize the refinement from physical aliases to logical rows and the single-clock witness invariant. Neither exhaustive finite cases nor hashes prove universal correctness.

### Informative rejected alternatives

These historical pre-review isolated prototypes are not corrected-candidate end-to-end results:
- Regrouping the same startup full schema-2 rows by stream, at most 64 rows with gzip level 3, gave **541,593 B versus 1,981,186 B**. Only startup was regrouped; no deep regrouping result was measured. DEFLATE's bounded window cannot generally eliminate deep repeats, and regrouping eliminates no repeated wire decode. A hashless-reference model reached **229,491 B**, but was rejected for weaker identity evidence.
- The first checkpoint-only in-memory SQLite `WITHOUT ROWID` layout, `(delivery DESC, stream)`, grew **434,176 → 643,072 B**. Replaying the original insert order with the adopted `(delivery, stream DESC)` used **352,256 B**. These are table-layout probes, not whole-archive sizes.
- Caching every decoded body raised pilot deep verified-open retained allocation **19.53 → 30.84 MiB**. The final design retains one origin per stream within a shared byte budget, not an unbounded archive of decoded objects.

### Prioritized opportunities and non-goals

1. **Keep the same full acceptance gates before publishing.** Preserve strict compatibility, recovery, corruption and ownership checks; neither historical qualification nor corrected synthetic parity can stand in for them.
2. **Prioritize observed queue/dispatch and producer-tail risks over further median wins.** Use bounded offline experiments with worker-owned timing and retained outliers; distinguish admission, worker stalls and finalization costs without speculative attribution. Do not inflate queues, shorten evidence, weaken deadlines or infer capacity from offered load.
3. **Target remaining demonstrated work:** deep native checkpoint/restore conversion and full observer rebuilds. Measure their separate costs and retained memory before changing representation; require exact observer/configuration and command-history contracts before any reuse.
4. **Extend independent proofs before broader concurrency or storage changes:** publication/failure interleavings, reference and explicit-state ownership, warm-index invalidation and precision/observer boundaries. Borrow immutable reuse and consistent-cut contracts from the [primary sources below](#p4--borrow-contracts-not-another-architecture), not another architecture's throughput claims.

Exact tick/lot arithmetic, fees, rounding and conservation remain native; publication/receive/exchange clocks and point-in-time eligibility remain distinct. Preserve delivered transaction order, per-clock frontiers, validity and failed-prefix fencing—never timestamp-sort across sources to manufacture causality. **No live acquisition or PR10.1:** rights, approved storage and aggregate pre-I/O enforcement remain unresolved under [P5](#p5--real-market-admission-remains-blocked-not-the-next-benchmark). Synthetic speed is not economic alpha, execution readiness or permission to trade.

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

## P2 — Test checkpoint amplification before changing storage (historical)

**Historical proposal and control evidence:** the [Phase II measurements](#phase-ii--engine-acceleration) above now supersede this proposed next experiment. The original question was to separate startup/source-change/gap checkpoint amplification from steady-state recording work.
One startup-heavy **synthetic** one-second capture had 38 streams, 106 raw frames (16,063 payload B), 168 deliveries and 1,764 logical checkpoints.
Its 3,296,161 declared bytes included 1,981,186 checkpoint, 201,047 auxiliary, 647,168 index, 414,479 normalized and 52,281 raw bytes.
Verification plus logical hashing took 2.717 s; raw/normalized replay 0.313/0.201 s; strict seek 0.256 s. These are single-workload diagnostics.
Source-change and gap boundaries force checkpoints independently of the 1,000-delivery cadence; increasing that cadence alone is not a demonstrated remedy.
At 1x/2x/unpaced offered load, writer queue highs were 151/154/222; group times 0.658/0.672/0.745 s versus projection 0.020/0.019/0.020 s.
Group timings are nested, not additive exclusive costs; finalization and parity here do not establish sustained capacity.

**Historical experiment gate:** compare identical bounded synthetic histories with separately labeled startup, stable and forced-boundary segments.
Report checkpoint count and bytes by reason, write/group cost, queue high-water, verification cost, strict-seek cost and retained allocation.
Require exact raw/normalized book, state, clock and regenerated-checkpoint parity, including cuts 168, 0, 83 + continuation, 168 for the supplied disk control.
Keep failure recovery and whole-transaction verification intact. Adopt a storage change only if repeated end-to-end savings survive these gates; no blind Parquet conversion.
**Then-proposed follow-on, now measured in Phase II:** this bounded synthetic checkpoint experiment, not a storage rewrite or live acquisition. Its independent review scope was `src/workstation/recording.py`, `src/workstation/replay.py`, `src/workstation/wire.py` and `tools/benchmark_recording.py` against `tests/test_recording.py`, `tests/test_replay.py` and `tests/test_workstation_wire.py`.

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

## P3 — Keep measured wins proportional to the work measured (historical)

These earlier measurements and decisions are preserved, not the Phase II baseline or current qualification.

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
- **Flink primary [incremental checkpointing](https://flink.apache.org/2018/01/30/managing-large-state-in-apache-flink-an-intro-to-incremental-checkpointing/#how-it-works):** borrow immutable-state reuse with explicit dependencies. Session-local one-hop checkpoint sharing is not RocksDB/SST integration or permission to omit logical evidence.
- **Carbone et al., [Lightweight Asynchronous Snapshots for Distributed Dataflows](https://arxiv.org/pdf/1506.08603), §§4.2–4.3:** consistent cuts rely on FIFO/barrier assumptions and handling of cyclic channels. This motivates explicit ownership and transaction cuts, not permission to race mutable reducer state or timestamp-merge deliveries.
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
