# Phase III — Formal correctness inventory

[Architecture roadmap](ARCHITECTURE_ROADMAP.md) · [Coverage matrix](#phase-iii-coverage-matrix) · [Inventory](#invariant-inventory) · [Methods](#method-selection) · [Observer reuse](REPLAY.md#conditions-for-future-observer-state-reuse)

This living inventory is not a correctness certificate. Recorded runs below are bounded evidence, not a universal passing claim.
A proof establishes a theorem under assumptions; finite graph exhaustion establishes only that model's properties.
Keep assumptions, implementation correspondence and execution results separate; replay parity and shared hashes are weaker evidence.
The first milestone changed no production code. Subsequent corrections are identified below.
Fast tests extend existing CI coverage without changing workflows or dependencies.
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

Each acceptance defines an independently mergeable milestone. Evidence is specific to its domain.

### Native book transactions and sequence invalidation

**Implementation:** [book](../src/workstation/book.py), [events](../src/workstation/events.py), [projection](../src/workstation/projection.py).
**Contract:** absolute replacement, incremental addition, deletion and truncation obey atomic multi-event transaction order.
Bad sequence/checksum/quantity evidence revokes eligibility without partially committing levels.
**Evidence:** [core tests](../tests/test_workstation_core.py) include independent full-sort histories, lexical updates and rollback.
**Bounded model:** the [integer/token oracle](../tools/native_book_model.py) full-sorts a single synthetic stream
with integer prices, lot 0.001 and advisory or enforced depth two. The [adapter](../tests/test_workstation_native_model.py)
checks every transaction's published and retained spellings, revisions, sequence and delivery cursors, as-of, quality,
eligibility and recovery, including fresh-owner restore, continuation, a distinguishing suffix and original-owner isolation.
Contiguous IDs and a synthetic lexical checksum are explicit protocol assumptions, not venue guarantees.
The alphabet covers snapshot, mixed absolute/incremental and repeated-price updates, lexical refresh, deletion,
duplicate, gap, late off-lot quantity, checksum and sequence failure, and heartbeat. After the initial snapshot,
`q` alone detects a split commit: bid 99 leaks quantity 7 instead of retaining `1.000`. Its empty deletion passes.
Separate mutants leak only the mutable bid map or return a stale healthy book despite correct internal invalidation.
No sparse large-book, cross-epoch, durability or concurrency claim.

Fast covers all words of length 0–2 over 11 actions, eight directed and eight seeded length-12 words per depth:
298 histories, 1,068 original transactions including roots, 298 restores, 666 continuations and 1,490 suffix actions.
Deep adds all triples and 32 seeded length-24 words per depth: 3,024 histories and 13,316 original transactions,
3,024 restores, 6,822 continuations and 15,120 suffix actions in total. Counts include repeated prefixes.

### Exact prices, quantities, fees and spot balances

**Implementation:** [precision](../src/workstation/precision.py), [costs](../src/workstation/costs.py), [Paper](../src/workstation/paper.py).
**Contract:** validate native tick/lot inputs without rounding; reconcile sizing, dated/currency-specific fees and balances
under the declared `decimal-v1-p80-half-even` derived-arithmetic policy.
**Evidence:** [cost tests](../tests/test_workstation_costs.py) independently walk Fraction spot lots with quote fees;
[Paper tests](../tests/test_workstation_paper.py) cover fee refusal/consumption, not all Decimal boundaries.
**Confirmed on `df295b8`:** with tick and lot `1e-38`, bid `1e-38 × 1`, asks `2e-38 × 1e-38` then `100 × 100`,
the first cost is `2e-76`. It is a product of valid native inputs, not an admissible native price by itself.
The next whole level costs 10000. Half-even p80 reports 10000 for the sum, correctly as a *derived result*,
but the old feasibility check let the last lot through at a hard 10000 cap. The exact second take is `100 − 1e-38`.
The sell dual, a one-level rounded product, native maximum and prefunded pair (10100 cash, 1% fee) expose the same error.
[Fraction certificates](../tests/test_workstation_lot_caps.py) require price priority, whole lots, exact affordability
and infeasibility of the next displayed lot, separately testing p80 outputs and adjacent representable caps.

[Paper cash controls](../tests/test_workstation_funded_caps.py) distinguish a passing 10000 control from overbuying
at 20000, with and without a 1% quote fee. On either side, buying or selling `1e-38` then requesting 3 against
sizes 2 and 1 also used to raise: the legitimate remaining `2 − 1e-38` exceeds 38 digits. Keep derived availability
separate from original validated native levels. Finite cap selection now uses exact products, sums and integer lot
division; p80 valuation, recurring inverse-base semantics and native input bounds remain separate. The cash check
starts from each order's reported balance, not an infinite-precision account across commands.
Both exact feasibility and the posted debit must fit. During review an exact six-level fit overshot cash by
`1e-59` under sequential p80 addition. A second adversarial case filled a pending limit after a tick-grid change.
The funded controls retain both cases: neither a negative balance nor a fill off the arrival grid is valid.

The [spot ledger](../tests/test_workstation_spot_ledger.py) enumerates rational prefixes of two three-level books,
whole/quarter-unit lots, buys, sells and unchanged refreshes. It compares fills, reservations, refusal categories,
cash and inventory after every action, including unknown, future and unsupported fees. `b` or `s` detects an
omitted quote fee; `b` with 10.09999 cash detects an extra 10.10 lot. These are test-only faults, not historical
incidents. No passive orders, FX, venue fee tiers or real fills.

Fast runs 88 five-action spot histories and eight seeded extreme books; deep runs 160 and 64 respectively,
besides the directed controls. On the two-core Intel Mac the four test modules passed **226 fast / 634 deep**
in **4.79 / 25.21 s** wall including interpreter startup, serial. The isolated historical selection below
failed **8** cases with **14** passing controls: four two-level, two single-level and two prefunding failures.
The initial wider historical probe also exposed a test harness error treating checkpoint bytes as a record;
only decoded evidence counts. From the locked environment (Bash, assertions enabled):

```sh
native=(tests/test_workstation_{native_model,spot_ledger,lot_caps,funded_caps}.py)
.venv/bin/python -m pytest -q "${native[@]}" --durations=5
PHASE3_DEEP=1 .venv/bin/python -m pytest -q "${native[@]}" --durations=5
# Historical negative, never run against an existing database:
py="$PWD/.venv/bin/python"; scratch="$(mktemp -d)"
git archive df295b8670d01c390cb2370d4f3181e049ce08ee src tests/test_workstation_{costs,paper}.py | tar -xf - -C "$scratch"
cp tests/test_workstation_{lot_caps,funded_caps}.py "$scratch/tests/"
(cd "$scratch" && unset PYTHONPATH && "$py" -m pytest -q tests/test_workstation_lot_caps.py -k 'two_e_minus_76 or single_level_product or prefunded')
```

### Funding, margin, liquidation and consumed reservations

**Implementation:** [Paper](../src/workstation/paper.py), [perpetual arithmetic](../src/workstation/perpetual.py).
**Contract:** funding follows the run's clock anchor once per boundary; margin includes fee reserve; protective liquidation
cannot invent executable liquidity, erase residual exposure/debt or replenish reservations on unchanged/lost evidence.
**Evidence:** [perpetual tests](../tests/test_workstation_paper_perpetual.py) exercise funding ordering, checkpoint idempotency,
partial liquidation and delayed depth; [spot histories](../tests/test_workstation_paper_histories.py) exercise recovery/consumption.
**Reference ledgers:** synthetic isolated one-way settlement, not venue tiers, executable exchange marks or cross-margin.
The rational profiles choose terminating reciprocals and shares. At every checked cut require
`free + isolated − debt = initial free + gross realized − trading fees − protective fees − signed funding`.
Separately require nonnegative free collateral: a negative balance offset by excess margin can satisfy conservation.

- [Opening and entry](../tests/test_workstation_margin_model.py): long and short linear and inverse,
  adjacent `1e-6` collateral offsets, two-level priority, arithmetic versus harmonic entry, proportional exits,
  checkpoint continuation and a separate recurring p80 calculation. A one-order fee-reserve mutation wrongly
  opens with only the margin funded; an empty prefix and a fully funded opening are distinct controls.
- [Funding](../tests/test_workstation_funding_model.py): 24 fast / 144 deep eight-delivery schedules with dated
  and periodic rates, signed exposure, mark changes before/at/after boundaries, wall skew, partial close, flat
  interval and reopen. Check positions, payments, equity and fees on original, reset, fresh-engine command reload
  and final-revision D3 restore plus suffix. A double posting at the first tied book turns 2.50 into 5.00.
- [Insolvency](../tests/test_workstation_liquidation_model.py): 16 fast / 64 deep long-only profiles, both
  settlements and funding signs, leverage two. Check the user and protective shares of depth, fee and penalty,
  unchanged/declining/increased depth, frozen loss prefix versus terminal debt, risk refusal after flattening,
  and checkpoint continuation with and without reopening SQLite. One unchanged refresh detects forgotten
  consumption; corrupting a flat debt is detected even when native exposure agrees.

**Confirmed on `9e8a9a9`:** [cap witnesses](../tests/test_workstation_derivative_caps.py) distinguish rational
admission from the exact order of p80 postings. At leverage three, price 32, 1% fees and 32.96 cash, the old
linear cap lost a funded third unit. At price 96, face 100 and 6.25 free, 18 inverse contracts fit rationally
but left `−3e-79` free after p80 posting. A 1% fee case at 103 left `−2e-79`. Keep the declared valuation order;
the maximal safe sizes are 17 and 20 respectively. Use exact cross-products for the mathematical constraint and
a bounded integer search only when the posted debit would exceed the balance. The derivative native quote cap
also lost `2e-76` at 20000. No assertion of exact real-valued conservation for recurring Decimal histories.

**Price priority matters even for inverse collateral.** With face 100, leverage one, free 0.75 and no fee,
the old engine skipped the unaffordable ask at 100, filled a worse ask at 200 and immediately liquidated.
A price-priority IOC must stop at the first unaffordable lot. Free 1.50 funds both in order.

Historical cap selection below: **9 failed / 15 passed**. Current four-module profiles on the Intel Mac:
**196 fast / 1,804 deep** in **5.63 / 33.94 s** wall including startup. An initial test expected public marks
at a rewound cut with future commands. The corrected oracle checks both the required public mask and the
owner's economic marks at that cut; attempting to advance the fenced owner must fail without mutation.

```sh
derivatives=(tests/test_workstation_{margin_model,funding_model,liquidation_model,derivative_caps}.py)
.venv/bin/python -m pytest -q "${derivatives[@]}" --durations=5
PHASE3_DEEP=1 .venv/bin/python -m pytest -q "${derivatives[@]}" --durations=5
# Negative control: isolated historical production and fixtures, current cap assertions.
py="$PWD/.venv/bin/python"; scratch="$(mktemp -d)"
git archive 9e8a9a9b00b4231d0f6df4c37476e35651663482 src tests/test_workstation_paper{,_perpetual}.py | tar -xf - -C "$scratch"
cp tests/test_workstation_derivative_caps.py "$scratch/tests/"
(cd "$scratch" && unset PYTHONPATH && "$py" -m pytest -q tests/test_workstation_derivative_caps.py --tb=line)
```

### Replay, checkpoints and future exclusion

**Implementation:** [replay](../src/workstation/replay.py), [projection](../src/workstation/projection.py), [wire](../src/workstation/wire.py).
**Contract:** delivered transactions and commands define causality; D0 is empty, restores preserve ownership and lexical state,
and later metadata, cached positions or callbacks cannot seed an earlier prefix. Invalid restores leave continuation untouched.
**Evidence:** [projection model](../tests/test_replay_projection_model.py), [clock model](../tests/test_replay_clock_model.py),
[navigation](../tests/test_replay_navigation.py) and [sharing faults](../tests/test_recording_sharing.py) supply distinct oracle layers.
**Phase III evidence:** three independent views of the same obligations, predating terminal acceleration.

- [Alias ledger](../tests/test_recording_alias_model.py): two streams, nine authored normalized deliveries, 16 logical rows.
  Predict each latest full origin and digest, lexical depth, revision, epoch, quality and the current auxiliary group.
  Roomy, two-entry eviction and byte-refusal profiles each drive ten fresh-owner cuts with a separate retained owner
  (30 cuts / 135 suffix deliveries total; deep 150 / 675). A D5 body and its genuine auxiliary state substituted at D4
  survive resealing, reader verification and native restore, but strict seek must reject prefix membership. A genuine
  earlier body succeeds. Fallback reconstructs the D4 ledger. This does not authenticate legacy in-prefix substitutions.
- [Clock proof](../tests/test_replay_warm_model.py): single clock, repeated ordinals, regressions, ties and large integers.
  Compare first / earliest maximum / last witness selection, cursor and suffix against authored times. Eight phases
  vary verification, warming, eviction and trust revocation; 336 lifecycle cuts in both modes combined, 4,208 deep.
  Hiding a changed D2 index dependency behind correct endpoint witnesses is unsafe. A mutable SQLite test connection
  makes that substitution visible; this is not a claim about live modification of an immutable reader. Endpoint-only
  clock reconstruction passes D2 but yields 1 instead of 9 elapsed at D3 for `(0,9,1)`.
- [Observer ledger](../tests/test_replay_command_model.py): six deliveries, eight durable commands, seven orders,
  free spot buys, 10 ns order latency, D0 creation and 16 nonmonotone seeks per mode (72 deep), each continued to D6.
  Check exact lexical callbacks, applied command order, FIFO depletion and balances against integers, not another replay.
  Swapping D1 commands or arriving before D3 book publication changes allocation. Future command cuts must fail
  without mutating the Paper owner; a failed session rebuild instead fences publication until successful reconstruction.
  Deep expands navigation, not the command alphabet. No live cohort replay or arbitrary checkpoint accounting proof.

[Observer reuse preconditions](REPLAY.md#conditions-for-future-observer-state-reuse) are necessary, not sufficient.
Canonical hashes, clock witnesses and a matching market delivery cannot stand in for the ordered history of each observer.

### Terminal observer cuts

The [terminal-only reuse boundary](REPLAY.md#terminal-navigation-cuts) is narrower
than the public replay protocol. Run
`python -m pytest -q tests/test_replay_{command_model,observer_cuts,observer_authority,warm_model,navigation}.py`.
The [authored disk ledger](../tests/test_replay_observer_cuts.py) predicts eight
cuts with tied clocks, missing ordinals, lexical scale changes, invalidation and
fresh recovery. It checks depth, eligibility, Paper observations, clocks,
eviction, owner mutation, incompatible version rejection and distinguishing suffixes.
The [integer command ledger](../tests/test_replay_command_model.py) now also drives
actual terminal seeks, D0 and delayed creation, reload, reservations, frozen-in-time
archives and put/remove alert history. These are **ordered fallback** obligations,
not evidence that configured accounting can be cached.

[Authority cases](../tests/test_replay_observer_authority.py) vary file dependencies,
decoded-row substitution and eviction, scope, projection capacity, byte refusal,
selection and query epochs. A changed row can be decoded during an ordinary
step and its file restored before navigation. Rechecking only current hashes
would miss that counterexample. These tests distinguish immutable authority
from after-the-fact equality. The longer demo comparison against full replay
is shared-code parity, not an independent model or a concurrency proof.

### Source, metadata authority, delay and recovery

**Implementation:** [ingestion](../src/workstation/ingestion.py), [instruments](../src/workstation/instruments.py), [quality](../src/workstation/quality.py).
**Contract:** stream/segment and metadata authority are point-in-time facts; retained values do not imply current validity.
Loss revokes dependent execution before due work; genuine new evidence, not a heartbeat, drives recovery and feed-delay maturity.
**Evidence:** [recovery regressions](../tests/test_workstation_recovery_regressions.py), [public boundary](../tests/test_workstation_public_boundary.py)
and [Paper histories](../tests/test_workstation_paper_histories.py) cover source failures, authority boundaries and delayed observations.
**Bounded evidence:** the [source model](../tests/test_workstation_source_model.py) covers scoped gaps, source and
segment replacement, peer versus dependent loss, pending arrivals, retained heartbeats and genuine recovery.
Fast crosses 72 histories with delays 0/3 ns and offsets −1/0/+1; deep covers 240 histories with delays 0/1/3/7
and offsets −2…+2. In both profiles 36 descriptor/fee cases straddle maturity with verified, missing and
streaming-only terms. Reconstructing an earlier cut cannot import a later command's descriptor. Availability
follows applied evidence, not a guessed metadata-date rule. An always-accept heartbeat and an always-refuse native
replacement both diverge on source identity after loss. This is a synthetic Paper boundary, not a provider protocol.

On the same Intel Mac the four modules below passed **129 fast / 332 deep** in **11.88 / 45.30 s** wall
including startup, serial. The deeper profile varies cache-access orders, clock words, seek cuts and time offsets.
No production change was required by these histories.

```sh
replay=(tests/test_recording_alias_model.py tests/test_replay_{command,warm}_model.py tests/test_workstation_source_model.py)
.venv/bin/python -m pytest -q "${replay[@]}" --durations=5
PHASE3_DEEP=1 .venv/bin/python -m pytest -q "${replay[@]}" --durations=5
```

### Storage publication, ownership, interruption and corruption

**Implementation:** [recording](../src/workstation/recording.py), [ownership](../src/workstation/ownership.py), [capture service](../src/workstation/capture_service.py).
**Contract:** committed publication is distinct from complete-looking files; active readers/writers fence retention;
interruption cannot publish a failed prefix, resurrect deletion or trust corrupt/forward/cross-stream checkpoint references.
**Evidence:** [recording tests](../tests/test_recording.py), [sharing faults](../tests/test_recording_sharing.py) and
[capture lifecycle](../tests/test_workstation_capture_lifecycle.py) exercise corruption, recovery, retention and owner boundaries.
**Confirmed on `81b172e`:** [real lock schedules](../tests/test_recording_recovery_race.py) paused public recovery
after the reader closed. The original marker descriptor was open but **unlocked**; no root lock or outstanding
write transaction prevented a new Recorder from committing `deleting`. Failure before the first unlink let
the stale upsert turn `deleting` back into `complete`, still present after two recovery passes. Successful removal
instead left a ghost row until the next pass. Independent SQLite connections distinguish these failures.
Transient shared-lock contention could also quarantine healthy bytes. A stale intent snapshot deleted a verified
same-name successor. After marker unlink a second remover could enter, letting the first later remove a replacement
even while a reader held it. Those schedules use separate synthetic roots, not an operator's archive.

Recovery now reacquires the original marker exclusively, rechecks identity and current intent, and commits under
ownership. A busy reader is not corruption. Guarded catalog mutations and a session-directory deletion lease
cover removal even after marker loss. This assumes cooperative local POSIX owners and generation-distinguishing
catalog creation times, not distributed coordination, hostile path replacement or a new power-loss guarantee.

**Method:** a [Python explicit-state specification](../tools/publication_model.py) and
[shortest witness tests](../tests/test_recording_publication_model.py) separate ownership, manifest seal, catalog
commit, `C`, owner exit, reader closure, stale candidate, intent, marker unlink, removal and catalog drop.
BFS checks safety without fairness. Two fault-free recovery passes check convergence only after owners finish and
interruptions cease. This directly shares a refinement interface with pytest; TLC would add a second encoding
and runtime without increasing this finite domain. Graph exhaustion does not prove Python or filesystem behavior.
[Real publication traces](../tests/test_recording_publication_faults.py) constrain ordered observations including
marker, file, catalog, directory and writer-lock state; hidden steps and stuttering are allowed, reordering is not.
Check abrupt subprocess loss at four cuts, injected I/O errors before publication, all four reader modes,
truthful incomplete publication, repeated recovery and a verified positive capture. Overlapping removers are
concrete race tests, not an unbounded property of the single-remover graph.

For **each** complete/incomplete profile the fast graph closes 132 states / 469 labelled edges, including
16 quiescent states. Deep permits one post-delete name reuse: 451 / 1,627 with 48 quiescent states.
Seed 81 adds 8 × 24 or 64 × 96 scheduled steps respectively, including refused/stuttering actions.
The shortest bad-admission trace is `manifest → crash → admit` (3 edges); stale upsert violates the durable
intent in 11 edges. These are model traces, not counts of concrete executions. Acquisition before a marker
exists and quarantine rename versus replacement are additional concrete tests, not modeled atomic guarantees.

On the same Mac **56 fast / 70 deep** cases passed in **13.51 / 21.01 s** wall. The standalone historical
module exposed **12 failures / 2 passes**; those include missing lock/refusal controls as well as actual
resurrection, quarantine and replacement loss. A former harness timeout was replaced by propagation of
the actual failed directory-lock assertion; no timeout counts as a mutation kill.

```sh
pub=(tests/test_recording_{publication_model,publication_faults,recovery_race}.py)
.venv/bin/python -m tools.publication_model
.venv/bin/python -m tools.publication_model --deep --seed 81
.venv/bin/python -m pytest -q "${pub[@]}" --durations=5
PHASE3_DEEP=1 .venv/bin/python -m pytest -q "${pub[@]}" --durations=5
# Historical negative: fresh captures in pytest's private temporary paths.
py="$PWD/.venv/bin/python"; scratch="$(mktemp -d)"
git archive 81b172ee9a460940324eee97353b99a94aa72ab5 src | tar -xf - -C "$scratch"
mkdir "$scratch/tests"; cp tests/test_recording_recovery_race.py "$scratch/tests/"
(cd "$scratch" && unset PYTHONPATH && "$py" -m pytest -q tests/test_recording_recovery_race.py --tb=short)
```

### Resource behavior and failure fencing

**Implementation:** [recording](../src/workstation/recording.py), [ingestion](../src/workstation/ingestion.py), [runtime](../src/workstation/runtime.py).
**Contract:** queue count/bytes include in-flight work; row/decompression/cache limits remain enforced; shutdown joins owned work;
refusal, cancellation and I/O failure do not leak owners, publish partial transactions or silently drop accepted evidence.
**Evidence:** [recording partitions](../tests/test_recording_partitions.py), [ingestion tests](../tests/test_workstation_ingestion.py),
[replay shutdown](../tests/test_replay_shutdown.py) and [runtime tests](../tests/test_workstation_api_runtime.py).
**Different owners have different bounds.** Recorder and analytical delivery reservations cover queued **plus**
in-flight work. The feed supervisor allows its bounded queued payloads **and one** processing frame. Queue charges
are policy units, not process memory. Rejection cannot confer authority; a cancelled waiter does not cancel the
work it owns. Hard failure may leave a lost suffix, which must be explicit, never silently reported as success.

- [Recorder admission](../tests/test_recording_admission_model.py): two streams, two to four events per callback,
  28 fast / 52 deep schedules. Check FIFO dispatch, offered/accepted/completed sets, charge, high-water, terminal
  fence and verified delivery prefixes. Measured real charges establish adjacent limits, not an independent size
  implementation; a separate fixed-weight seam checks the accounting. One in-flight offer plus one more at
  capacity one catches omission of either count or bytes. Removing either offer or increasing capacity passes.
- [Sink interruption](../tests/test_recording_sink_model.py): paired control and I/O fault at dispatch, raw write,
  normalized write, partition seal, raw close and index cleanup; 12 / 36 schedules plus a fresh owner each time.
  Cancel and rejoin finalization, reconcile worker attempts with durable SQLite rows and reader evidence, distinguish
  truthful incompleteness from explicit failure/quarantine, and check actual worker exit and lock release.
- [Reader bounds](../tests/test_recording_resource_limits.py): 80 / 272 raw-cache histories; three payload sizes
  through 2,048 bytes, count/byte pressure, verification and six-cache cleanup. Undercount, FIFO and leaked-charge
  mutations diverge at `1`, `121`, `1v`. Also distinguish stored length, LF-inclusive rows, checkpoint groups,
  Parquet and auxiliary limits, including a corrupt final gzip member after valid content.
- [Ingress](../tests/test_workstation_ingress_model.py): 24 / 48 schedules, one to three or six queued frames.
  Test count and byte overflow, raw refusal, drain, cancellation, lost ordinals, owner join and a fresh epoch.
  Charging the processing frame incorrectly rejects a legal two-frame history.
- [Analytical lifecycle](../tests/test_workstation_lifecycle_model.py): 8 / 32 synthetic live-session schedules,
  batches of 1–5 deliveries, detached lock wait, queued followers, worker failure, repeated cancellation, stop
  or close, explicit recovery. Shielding without joining is detected by early waiter completion at the second
  cancellation. Event barriers order these cuts; elapsed time and throughput are not assertions.

**Confirmed on `2421f09`:** [admission cuts](../tests/test_recording_admission_cuts.py) found two independent
failures and two passing controls. With a one-byte queue a refused descriptor appeared in the manifest and
its retry falsely succeeded. Separately, finalization could see an admitted `capture_lost` delivery before its
incomplete reason, publish `complete`, and fail verification. Publish new descriptors only after admission
and record loss in the same admission cut as delivery. Preserve idempotence of an already accepted descriptor,
nonterminal loss, and subsequent evidence. No queue expansion or writer scheduling change.

The six modules passed **114 fast / 250 deep** in **12.35 / 26.49 s** wall including interpreter startup on
the same Mac. The schedules do not exhaust asyncio interleavings, all source protocols, allocator failures,
device behavior, disk-full combinations or arbitrary process crashes.

```sh
resources=(tests/test_recording_{admission_model,admission_cuts,sink_model,resource_limits}.py tests/test_workstation_{ingress,lifecycle}_model.py)
.venv/bin/python -m pytest -q "${resources[@]}" --durations=5
PHASE3_DEEP=1 .venv/bin/python -m pytest -q "${resources[@]}" --durations=5
# Historical two-failure negative control
py="$PWD/.venv/bin/python"; scratch="$(mktemp -d)"
git archive 2421f0953d5f0ed608ecd67a0bc5e65d1b5a7ab4 src tests/test_recording.py | tar -xf - -C "$scratch"
cp tests/test_recording_admission_cuts.py "$scratch/tests/"
(cd "$scratch" && unset PYTHONPATH && "$py" -m pytest -q tests/test_recording_admission_cuts.py --tb=short)
```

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

## Phase III coverage matrix

Each row links to the model, profiles, assumptions and reproduction commands. Run the fast gates through
ordinary offline pytest. The deeper profiles are opt-in, not required to reproduce the minimized negatives.
Do not add cases across profiles: the deeper workloads overlap the CI workloads.

| Obligation | Independent expected evidence | Concrete discriminator | Boundary not established |
| --- | --- | --- | --- |
| [Paper creation](#first-milestone-replay-the-pr-40-creation-authority-counterexample) | Integer liquidity/cash machine, 1,479 states and 10,353 labelled edges | Empty creation plus `b` historically filled after reset; five mutation classes | General Paper equivalence or crash durability |
| [Native transactions](#native-book-transactions-and-sequence-invalidation) | Full-sort integer/lexical ledger and restored suffix | Late `q`, `c`, `n`; partially committed map or stale returned book | All venue sequence/checksum protocols |
| [Lot caps and spot](#exact-prices-quantities-fees-and-spot-balances) | Exact prefix/next-lot certificates and rational balances; separate posted p80 debit | `2e-76` lost under a 10000 cap, wrong fee, reservation truncation, changed arrival grid | Infinite-precision money across commands |
| [Replay](#replay-checkpoints-and-future-exclusion) | Last physical origin, current auxiliary, numeric clock and ordered IOC ledger | Resealed D5 at D4; missing interior maximum; swapped same-cut commands | Legacy authorship or equivalence of arbitrary observer capsules |
| [Source authority](#source-metadata-authority-delay-and-recovery) | Scoped loss/dependency, descriptor and delayed-maturity timeline | Retained heartbeat healing a gap, future terms, unconditional refusal | Provider behavior or exchange-time causality |
| [Derivatives](#funding-margin-liquidation-and-consumed-reservations) | Signed settlement ledgers and fee-inclusive lot certificates | Negative free collateral, wrong price priority, double funding, repeated liquidation, erased debt | Exchange risk tiers, cross-margin or universal p80 conservation |
| [Publication](#storage-publication-ownership-interruption-and-corruption) | Explicit state graph plus real ordered owner/file observations | Admit pending marker, resurrect deletion, remove a reused name | Power loss, noncooperative or distributed filesystems |
| [Resources](#resource-behavior-and-failure-fencing) | Admitted-work, byte-limit and ownership ledgers | Refused stream in a manifest, premature completion or release of owned work | Throughput, latency, total RSS or arbitrary failure combinations |

**Observer decision:** keep full ordered reconstruction. [The reuse contract](REPLAY.md#conditions-for-future-observer-state-reuse)
requires per-owner authority, commands and exact cut state plus independent suffix evidence. Neither a projection
hash nor a warm clock witness is a substitute. Phase III adds no observer cache or acceleration.

### Qualification cost

Observed GitHub Actions elapsed seconds (created → updated) and summed job seconds (start → end, not billing
minutes), inclusive of unchanged checks, three Chromium jobs and reconciliation. Each pair is a distinct PR and
merged-main run. These measurements are not incremental model costs; local serial model times are reported above.

| Milestone | PR wall / job s | Main wall / job s |
| --- | ---: | ---: |
| [#42 Paper](https://github.com/karisheen/Limit-Orderbook/pull/42) | [519 / 1841](https://github.com/karisheen/Limit-Orderbook/actions/runs/49058857771) | [470 / 1652](https://github.com/karisheen/Limit-Orderbook/actions/runs/49059667383) |
| [#43 Native](https://github.com/karisheen/Limit-Orderbook/pull/43) | [503 / 1724](https://github.com/karisheen/Limit-Orderbook/actions/runs/49062674377) | [507 / 1735](https://github.com/karisheen/Limit-Orderbook/actions/runs/49063453569) |
| [#44 Replay](https://github.com/karisheen/Limit-Orderbook/pull/44) | [475 / 1603](https://github.com/karisheen/Limit-Orderbook/actions/runs/49065151602) | [504 / 1756](https://github.com/karisheen/Limit-Orderbook/actions/runs/49065860581) |
| [#45 Derivatives](https://github.com/karisheen/Limit-Orderbook/pull/45) | [486 / 1595](https://github.com/karisheen/Limit-Orderbook/actions/runs/49067768056) | [473 / 1638](https://github.com/karisheen/Limit-Orderbook/actions/runs/49068479186) |
| [#46 Publication](https://github.com/karisheen/Limit-Orderbook/pull/46) | [484 / 1528](https://github.com/karisheen/Limit-Orderbook/actions/runs/49071280713) | [495 / 1772](https://github.com/karisheen/Limit-Orderbook/actions/runs/49072020838) |

The [resource milestone](https://github.com/karisheen/Limit-Orderbook/pulls?q=is%3Apr+head%3Averification%2Fresource-correctness)
contains this matrix. Its hosted evidence necessarily follows this revision. To calculate the same costs on
any completed run, inspect `gh run view RUN_ID --json createdAt,updatedAt,jobs,headSha,attempt,conclusion`.
A completed timing is not a passing receipt. Require the protected aggregate, the exact original 207 browser
identities, 204 passes, three existing live-only exclusions, zero retries and clean teardown on the merged tree.
