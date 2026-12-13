# Phase III — Formal correctness inventory

[Architecture roadmap](ARCHITECTURE_ROADMAP.md) · [Inventory](#invariant-inventory) · [Methods](#method-selection) · [Milestones](#prioritized-mergeable-milestones)

This living inventory is not a correctness certificate. Recorded runs below are bounded evidence, not a universal passing claim.
A proof establishes a theorem under assumptions; finite graph exhaustion establishes only that model's properties.
Keep assumptions, implementation correspondence and execution results separate; replay parity and shared hashes are weaker evidence.
Production, workflows and dependencies are unchanged; new fast tests extend existing CI coverage.
All inputs are synthetic. A conforming Paper fill says nothing about real execution or predictive skill.

## First milestone: replay the PR #40 creation-authority counterexample

The [PR #40](https://github.com/karisheen/Limit-Orderbook/pull/40) [correction](ARCHITECTURE_ROADMAP.md#phase-ii--engine-acceleration)
motivates this machine: D1 is healthy; D2 is a trade-channel gap affecting its book stream while projection retains the Book.
At D2, omitted books and explicit `books=()` must not authorize retained D1; explicit D1 may authorize it.
Original execution and reconstruction historically disagreed; comparing only rebuilt runs is insufficient.
Existing [creation histories](../tests/test_workstation_paper_histories.py) precede this independent liquidity/accounting oracle.

- Fix one verified synthetic BTC/USD, tick/lot 1, depth 1, bid 99×2, 40,602 USD cents, zero BTC,
  a known 1% quote fee dated 1, and zero decision/order delay; D1 has ask 100×2. No precreation orders.
- Compare implicit, empty and explicit creation inputs with feed delays 0/2 ns. D1 delay starts at creation,
  later evidence at delivery; delivery, ordinal, monotonic and wall time coincide on one synthetic clock.
- Alphabet `12xgtbB`: `1`/`2` are new 100×1/2 snapshots, `x` is 101×2, `g` is scoped loss,
  `t` is a trade heartbeat carrying retained projection. These five advance time/delivery by one.
  `b`/`B` buy 1/2 lots by immediate market IOC without advancing time. Every word is legal; no expiry occurs.
- Loss clears visible and queued evidence before maturity, not consumption reservations; heartbeat cannot reseed authority.
  Clip reservations down to displayed quantity; neither unchanged refresh nor loss replenishes consumed depth.
  Observing 101 covers absent 100 and releases its reservation; observing 100 hides 101 beyond depth and retains it.
- Charge exactly `101 × price` cents per filled lot. Compare cash, units, visible executable depth, IOC status,
  requested/filled quantity, fee, refusal, book origin/revision and delivery—not just final balances or state hashes.
- Exhaust the abstract graph by multi-source BFS per delay, retaining shortest witnesses and checking every labelled edge.
  Omit absolute time, IDs and history only from graph identity, not trace comparison.
- Compare every original prefix; selected histories also compare reset, fresh-engine same-store run-ID reload and checkpoint
  continuation at complete delivery/command cuts, preserving command order. Rebuild selection and counts are below.
- Sensitivity controls admitting stale authority, replenishing consumption or altering accounting must fail for the intended phase/field.

**Excluded:** arbitrary precision/prices, sells, resting orders, multiple levels/instruments/clocks, expiry, metadata replacement,
derivatives/funding/liquidation, provider protocols, disk durability and concurrency. SQLite-memory reload is not crash recovery.
Graph closure does not prove abstraction fidelity for every concrete history; implementation conformance remains bounded.

### Reproduce and interpret the bounded evidence

The [integer model](../tools/paper_model.py), [native adapter](../tools/paper_conformance.py) and
[runner/reducer](../tools/verify_paper.py) separate expected transitions from actual execution.
The adapter drives Paper directly, not a full `ReplaySession`; SQLite is in memory and archives are disabled.
White-box access observes private actual liquidity/reservations only; expected values come from the independent model.
The [sensitivity tests](../tests/test_workstation_paper_model.py) detect five test-only mutations: retained-authority reseeding,
reservation loss on invalidation, delayed evidence surviving loss, reservation loss on restore and omitted partial-cash refusal.

From a checkout with its locked environment already installed (assertions enabled):
```sh
uv run --locked --offline --no-sync python -m tools.verify_paper
uv run --locked --offline --no-sync python -m tools.verify_paper --deep --seed 40
uv run --locked --offline --no-sync python -m tools.verify_paper --baseline empty --delay 0 --trace bb
uv run --locked --offline --no-sync python -m pytest -q tests/test_workstation_paper_model.py
```

Local measurements of these tools against the unchanged engine from `9a63bdffa7f992c030f90ddbaea1990673c8de19`: Python 3.13.5, two physical Intel cores,
Mac with 8 GiB RAM, serial execution. Both CLI runs passed; `/usr/bin/time -l <python> -m tools.verify_paper`
(with `--deep --seed 40` for deep) measured wall time and maximum RSS, including interpreter startup:

| Run | Original histories / action tokens | Original IOC outcomes | Wall / max RSS |
| --- | --- | --- | --- |
| Fast | 348 / 1,104 | 282 orders | 3.42 s / 40,357,888 bytes |
| Deep, seed 40 | 20,657 / 355,046 | 108,228: 35,725 full, 7,860 partial, 64,643 cancelled | 183.42 s / 90,509,312 bytes |

Fast enumerates 294 length-2 words (six starts × 7²), plus 54 witness histories.
Deep uses 2,058 length-3 histories (6,174 tokens), the same 54 witnesses (516 tokens), 10,353 directed histories
(65,506 access tokens + 10,353 target edges + 10,353 trailing `B` probes), and 8,192 seeded length-32 words
(262,144 tokens; 237,657 distinct prefixes and 9,080 abstract edges). Totals count original actions with repeats,
not unique states or rebuild work. Both runs close the abstract graphs: delay 0 has 87 states/609 labelled edges;
delay 2 has 1,392/9,744. Delay belongs to identity; creation-mode roots overlap, so their closures are not additive.
Deep targets every distinct abstract labelled edge in a concrete execution; this is not exhaustive concrete-history coverage.
All enumerated short words and witnesses rebuild, as does every 32nd generated word; directed histories do not.
Each rebuild checks one midpoint checkpoint and its continuation at the final command revision.
Deep records 13,117 reset, 13,117 reload and 8,365 restore delivery-cut comparisons—not additional histories.
Existing CI calls fast `run()` through pytest: its measured call was 2.36 s within 142 focused passing tests.
No local whole-suite run is claimed; these observed costs are not runtime or memory promises.

For the historical negative control, use a fresh scratch directory, historical `src` and the same current tools;
reuse only the installed environment, never a prior database or a working source tree:
```sh
python="$PWD/.venv/bin/python"
scratch="$(mktemp -d)"
git archive c635e64ca0654d689b2f3e10947735610ed7121e src | tar -xf - -C "$scratch"
mkdir "$scratch/tools"
cp tools/paper_model.py tools/paper_conformance.py tools/verify_paper.py "$scratch/tools/"
(cd "$scratch" && unset PYTHONPATH && "$python" -m tools.verify_paper --baseline empty --delay 0 --trace bb)
```
A nonzero exit is expected: `bb` failed at reset/orders and reduced to `b`; separately running `--trace b`
confirmed an original cancellation becoming a rebuilt one-lot fill (expected zero).
Historical `--trace bttt --baseline empty` instead failed earlier at original/liquidity on `bt`, reducing to `t`;
`--baseline implicit` failed at configuration (empty word), while `--baseline explicit` passed.
On the current engine, `b`, `bb` and `bttt` passed in all three modes at delay 0:
implicit/empty cancel, explicit fills. These are actual historical failures, distinct from the five injected mutations.

[S3 ShardStore §3](https://pm.inf.ethz.ch/publications/BornholtJoshiAstrauskas2021.pdf#page=5) separates sequential
equivalence from crash and concurrency obligations. This milestone checks bounded sequential conformance and logical
reconstruction; neither memory-store reload nor graph closure supplies crash safety or concurrent-execution evidence.

## Invariant inventory

Each acceptance below defines a subsequent independently mergeable milestone, not work silently included in the first.

### Native book transactions and sequence invalidation

**Implementation:** [book](../src/workstation/book.py), [events](../src/workstation/events.py), [projection](../src/workstation/projection.py).
**Contract:** absolute replacement, incremental addition, deletion and truncation obey atomic multi-event transaction order.
Bad sequence/checksum/quantity evidence revokes eligibility without partially committing levels.
**Evidence:** [core tests](../tests/test_workstation_core.py) include independent full-sort histories, lexical updates and rollback.
**Gap → acceptance:** extend bounded mixed transactions, gaps, duplicates and recovery; compare levels/revision/cursor/quality
after every transaction/restore. Reject a mutant committing an earlier valid update when a later update invalidates the transaction.

### Exact prices, quantities, fees and spot balances

**Implementation:** [precision](../src/workstation/precision.py), [costs](../src/workstation/costs.py), [Paper](../src/workstation/paper.py).
**Contract:** validate native tick/lot inputs without rounding; reconcile sizing, dated/currency-specific fees and balances
under the declared `decimal-v1-p80-half-even` derived-arithmetic policy.
**Evidence:** [cost tests](../tests/test_workstation_costs.py) independently walk Fraction spot lots with quote fees;
[Paper tests](../tests/test_workstation_paper.py) cover fee refusal/consumption, not all Decimal boundaries.
**Gap → acceptance:** separate exact feasibility from rounded outputs; compare rational lot caps and fee-inclusive balances
at adjacent boundaries. Detect an extra unaffordable lot or omitted fee.
**Investigative probe, not confirmed bug:** does p80 summation lose the first `2e-76` lot-cost contribution before a `10000`
gross cap? Establish admissible inputs; compare exact rational versus declared-context accumulation and next-lot feasibility.
Decide whether a discrepancy violates the contract before proposing a fix.

### Funding, margin, liquidation and consumed reservations

**Implementation:** [Paper](../src/workstation/paper.py), [perpetual arithmetic](../src/workstation/perpetual.py).
**Contract:** funding follows the run's clock anchor once per boundary; margin includes fee reserve; protective liquidation
cannot invent executable liquidity, erase residual exposure/debt or replenish reservations on unchanged/lost evidence.
**Evidence:** [perpetual tests](../tests/test_workstation_paper_perpetual.py) exercise funding ordering, checkpoint idempotency,
partial liquidation and delayed depth; [spot histories](../tests/test_workstation_paper_histories.py) exercise recovery/consumption.
**Gap → acceptance:** independently ledger one derivative's dated funding, equity, margin, liquidation and residual debt
at every boundary/rebuild. Detect double funding, fee-free margin and repeated partial-liquidation consumption; spot results do not transfer.

### Replay, checkpoints and future exclusion

**Implementation:** [replay](../src/workstation/replay.py), [projection](../src/workstation/projection.py), [wire](../src/workstation/wire.py).
**Contract:** delivered transactions and commands define causality; D0 is empty, restores preserve ownership and lexical state,
and later metadata, cached positions or callbacks cannot seed an earlier prefix. Invalid restores leave continuation untouched.
**Evidence:** [projection model](../tests/test_replay_projection_model.py), [clock model](../tests/test_replay_clock_model.py),
[navigation](../tests/test_replay_navigation.py) and [sharing faults](../tests/test_recording_sharing.py) supply distinct oracle layers.
**Gap → acceptance:** extend cut/continuation to alias invalidation, eviction and observer commands with independent state/suffixes.
Reject future-row substitution despite valid outer hashes; shared codecs cannot prove provenance for legacy unmarked checkpoints.

### Source, metadata authority, delay and recovery

**Implementation:** [ingestion](../src/workstation/ingestion.py), [instruments](../src/workstation/instruments.py), [quality](../src/workstation/quality.py).
**Contract:** stream/segment and metadata authority are point-in-time facts; retained values do not imply current validity.
Loss revokes dependent execution before due work; genuine new evidence, not a heartbeat, drives recovery and feed-delay maturity.
**Evidence:** [recovery regressions](../tests/test_workstation_recovery_regressions.py), [public boundary](../tests/test_workstation_public_boundary.py)
and [Paper histories](../tests/test_workstation_paper_histories.py) cover source failures, authority boundaries and delayed observations.
**Gap → acceptance:** vary scoped loss, source replacement, unknown/future metadata and arrival/maturity ties; compare eligibility/refusal.
Future fees and unaffected-stream heartbeats cannot repair authority; genuine recovery must work, rejecting an always-refuse mutant.

### Storage publication, ownership, interruption and corruption

**Implementation:** [recording](../src/workstation/recording.py), [ownership](../src/workstation/ownership.py), [capture service](../src/workstation/capture_service.py).
**Contract:** committed publication is distinct from complete-looking files; active readers/writers fence retention;
interruption cannot publish a failed prefix, resurrect deletion or trust corrupt/forward/cross-stream checkpoint references.
**Evidence:** [recording tests](../tests/test_recording.py), [sharing faults](../tests/test_recording_sharing.py) and
[capture lifecycle](../tests/test_workstation_capture_lifecycle.py) exercise corruption, recovery, retention and owner boundaries.
**Gap → acceptance:** inject interruption at feasible lock/marker/catalog/file boundaries; require verified committed data
or explicit rejection/quarantine, never stale catalog resurrection.
**Investigative probe, not confirmed bug:** recovery reader close → retention deleting commit → stale recovery catalog upsert.
First establish feasibility under actual root/session locks and owner lifetimes; impossible schedules are not bugs.
If feasible, retain a deterministic regression comparing catalog/files through repeated recovery.

### Resource behavior and failure fencing

**Implementation:** [recording](../src/workstation/recording.py), [ingestion](../src/workstation/ingestion.py), [runtime](../src/workstation/runtime.py).
**Contract:** queue count/bytes include in-flight work; row/decompression/cache limits remain enforced; shutdown joins owned work;
refusal, cancellation and I/O failure do not leak owners, publish partial transactions or silently drop accepted evidence.
**Evidence:** [recording partitions](../tests/test_recording_partitions.py), [ingestion tests](../tests/test_workstation_ingestion.py),
[replay shutdown](../tests/test_replay_shutdown.py) and [runtime tests](../tests/test_workstation_api_runtime.py).
**Gap → acceptance:** inject bounded row/failure/cancellation cases at admission, dispatch, seal and close; compare work ledgers,
ownership and limits. Detect missing in-flight reservations/unjoined workers, without latency/capacity claims or writer optimization.

## Method selection

- **Python finite exploration first:** immutable integer state, BFS witnesses and prefix comparison fit this tiny alphabet.
  Independence of arithmetic/transitions matters more than language choice; abstract completeness is not concrete completeness.
- **Hypothesis stateful for growing domains:** [official guidance](https://hypothesis.readthedocs.io/en/latest/stateful.html)
  offers sequences, bundles, preconditions and per-step invariants. Use independent oracles for precision/metadata/multi-stream variation.
  Generation/shrinking is not exhaustive; do not filter legal refusal actions or replace an enumerable machine with random sampling.
- **Z3 for fixed-coefficient lot-cap feasibility:** [official arithmetic](https://microsoft.github.io/z3guide/docs/theories/Arithmetic/)
  is mathematical, not Decimal. Clear fixed rational price/fee denominators; ask whether one more integer lot fits depth/cash/gross caps.
  Include price priority; arbitrary allocation is not a market walk. `unsat` covers the encoding, not Decimal execution.
  Validate witnesses independently, model p80 rounding separately, and do not label variable×variable products linear.
- **Optional TLA+/TLC for bounded ownership/crash recovery:** [semantics](https://lamport.azurewebsites.net/tla/high-level-view.html)
  and [tools](https://lamport.azurewebsites.net/tla/tools.html) distinguish models, explicit-state checking and proof checking.
  Bound owners/sessions/crashes; separate locks, file sync, publication and catalog commits. PlusCal translates procedural
  interleavings to TLA+, not certified Python. Map concrete marker/catalog/file/lock states by refinement, allowing stuttering,
  not invented atomicity. Safety needs no fairness; eventual recovery needs explicit scheduling, eventual I/O success and
  cessation-of-crash assumptions. TLC's finite bounds do not establish an unbounded theorem or filesystem implementation fidelity.
- **Conformance, not trace repair:** [MongoDB's report](https://www.mongodb.com/company/blog/engineering/conformance-checking-at-mongodb-testing-our-code-matches-our-tla-specs)
  describes failed checking when two-stage leadership change was modeled atomically. Preserve intermediate ownership states.
  [Jane Street](https://www.janestreet.com/tech-talks/building-an-exchange/) motivates ordered replay of state-changing inputs,
  including timer effects—not performance claims here. Never post-process an illegal transition away.
- **Discriminate and reduce:** [SQLite §7.6](https://sqlite.org/testing.html#mutation_testing) distinguishes branch execution from
  detecting behavioral mutations (allowing equivalent optimizations); [§3](https://sqlite.org/testing.html#anomaly_testing) distinguishes
  OOM/I/O/crash/compound faults. Use targeted mutants/faults, not coverage percentages. [Zeller/Hildebrandt (2002)](https://www.st.cs.uni-saarland.de/publications/files/zeller-tse-2002.pdf)
  motivates reduction: fixed-point single-token deletion preserving phase/field is deletion-1-minimal, not globally shortest.

## Prioritized mergeable milestones

1. **Paper creation authority and observable IOC accounting:** complete the finite machine/conformance obligation above first.
2. **Native transactions/arithmetic:** separate ledger extension from the p80 probe; resolve exact/context semantics before changing code.
3. **Replay/source authority:** extend independent restore/continuation and metadata/source-loss models, keeping observers explicit.
4. **Derivative accounting:** fund/margin/liquidation ledger with its own assumptions, separate from the spot milestone.
5. **Publication/ownership:** establish feasible recovery/retention schedules, then bounded model and interruption conformance.
6. **Resource faults:** account for accepted work and owner cleanup under bounded pressure; retain existing performance decisions.

Each milestone must state its domain, evidence independence, remaining exclusions and a fault its acceptance rejects.
None authorizes claiming universal correctness, retrospective archive authenticity or new throughput/durability guarantees.
