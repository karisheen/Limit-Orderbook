# PR5 owner walkthrough and offline reproduction

## What this packet establishes

The final production App JavaScript SHA-256 is `a25bf85df7b9a391ca856226d18af0c701cdf2f33797f6dd0b857372c0c7bb9d`, based on qualified main `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc`. Start with the [gallery](gallery.md), [image manifest](evidence/captures.json) and [verification record](verification.md). The owner-local `walkthrough.html` plays the five private WebM chapters. Public photographs illustrate the workflow; they do not replace native records.

The corrected-workbench collectors produced 67 financial and 65 Research frames. Separate matched controls cover blank configuration and the same persisted report. The final width-only correction has its own active-account regression and 1440px/390px photographs of the unchanged original archive. Neither the broad collections nor their films are misattributed to that later rebuild.

Everything below is offline, explicitly synthetic and local. There is no claim about OS-wide isolation, live venue behavior, real funds, portfolio performance, strategy edge or release readiness. See the [decision](decision.md), [handoff](handoff.md), and [financial contracts](../CONTRACTS.md#paper-funds-fees-time-and-consumed-liquidity).

## Owner route through the actual worksheets

### 1. Blank configuration → exact review → separate submission

Open a fresh dedicated demo session, select the verified Binance ETH/USDT **spot** product in Watchlist, then **Simulation → Paper**. Confirm the exact primary, source and supported native capability. No run exists merely because the panel opened. The selected-ID helper supplies identifiers only: funds, fees, provenance, dates and all three latencies still require explicit input.

For the retained synthetic journey, starting funds were `1000` USDT at the selected venue, fee `10` basis points in USDT, and feed/decision/order delays each explicitly `0`. The fee date came from the native source wall clock, not today's browser date. Both balance and fee provenance identified invented qualification assumptions, not an account allocation or verified exchange tier. Check **I explicitly intend a new run / fork…**, then **Create new paper run**. Editing configuration invalidates its confirmation. Creating a fork preserves the parent but does not copy its funds/exposure.

Enter buy quantity `0.01` ETH and **Market IOC**. **Review simulated order** opens exact identity, quantity, native units, fee assumptions, source/accounting evidence and timing without submitting an order. Read the review, then deliberately activate **Submit simulated order**. Review is not a fill quote: native book quality, source time, collateral and consumed liquidity decide execution at arrival. Changed intent/ownership needs a new review. Enter is not financial confirmation; explicit buttons support pointer activation or keyboard Space. Ambiguous acknowledgements require native-state inspection, never automatic retry.

### 2. Spot marketable limit, partial IOC and pending cancellation

The retained native receipts show:

| Deliberate action | Observed outcome |
|---|---|
| Buy `0.01` ETH, market IOC | Filled `0.01`, remaining `0`. |
| Buy `0.01` ETH, marketable limit IOC, using the exact current native best ask | Filled `0.01`, remaining `0`; separate review and submission. Never use a rounded chart label as the limit. |
| Buy `1` ETH, market IOC against the remaining synthetic funds/depth | Partial `0.312`, remainder `0.688`; `insufficient_cash`, `known_depth_exhausted`, `ioc_remainder_cancelled`. Not a resting order. |
| Explicit fork with order delay `10000000000` ns, then buy `0.01` | Pending; **Cancel pending order** opens review only. Check **I confirm cancellation of this pending order**, then **Confirm cancellation**. Native outcome: cancelled, filled `0`, remaining `0.01`, `user_cancelled_before_arrival`. |

Select the native order in **Order blotter**, then its fill in **Fill blotter**. Inspect **Selected order receipt** and **Consumed native book levels**, including source book/time, quantities, price, fee and unit labels. Do not infer reusable depth from an unchanged displayed quote. Read bounded-window and omitted-level notices; the UI is not a complete-history exporter.

### 3. Hyperliquid BTC: isolated risk, dated funding, protection and freeze

Use a separate fresh synthetic session for each case; select the verified Hyperliquid BTC perpetual. Confirm native quantity, USDT quote and the distinct native USDC settlement asset from metadata—never substitute USD/USDT cash or assume FX parity. The retained cases used `10000` of that exact settlement asset, fee `10` bps in settlement, leverage `2`, maintenance fraction `0.01`, penalty fraction `0.005`, and explicit model provenance/as-of source wall ns. These are user assumptions, not venue tiers. Each case opened a reviewed/submitted `0.001` long.

- **Funding credit:** choose exact dated events, boundary one second after the native configuration wall clock, signed rate `-0.0001`. Deliberately advance the replay transport across the boundary and **Refresh native state**. The retained payment was `-0.0059999` in native settlement units. An observed funding rate elsewhere does not configure this event or prove payment. **Prepare full reduce-only close** stages a sell; it still requires review and separate submission. The retained close returned quantity to `0` without flipping exposure.
- **Adverse protective liquidation:** in another fresh case, a deliberately extreme synthetic dated funding fraction `0.9` produced a settlement debit `53.9991`, protective liquidation, zero residual quantity, penalty `0.299995` and retained debt `24.360594`, all in native settlement units. This is a stress assumption, not a forecast. Inspect **Funding payments**, **Protective liquidations**, collateral, gross P&L, fees and debt separately; do not sum incompatible assets or treat a book-proxy mark as guaranteed proceeds.
- **Frozen accounting:** another case used explicit periodic fraction `0.000000001`, interval `1` ns and first boundary one second after native configuration time, intentionally exceeding bounded catch-up. The receipt reports `paper_frozen` / `funding_catchup_limit`. Accounting held at delivery `184` while market delivery reached `283` and then advanced again. Positions and funding records remained held; order review was disabled. A moving chart, refreshed query or healthy transport does not thaw the ledger. Inspect the archive rather than inventing recovery.

The collector uses explicit seeks relative to the decoded source stream count; those delivery numbers describe this retained synthetic population, not a portable live-clock recipe.

### 4. Ledger, manually authored Journal and archive

Read **Native accounting prefix** separately from the market envelope. The active ledger is distinct from **Open read-only archived audit**. The retained five archive queries cover spot, cancellation fork, settled perpetual, adverse liquidation and frozen accounting; their returned record families matched the corresponding native transitions. Opening/closing an archive did not adopt it as active collateral or alter active accounting.

In **Journal**, deliberately enter rationale and authored context; optionally link the visible active run and a visible order for this exact instrument, then **Persist new journal note**. The recorded note was manually written and linked to the spot market order, not generated from a signal or imported from an archive. Edits retain original provenance and links. Other-source/future-to-cursor notes remain labeled authorship, never replay facts. An archived row is not a source of active Journal link choices.

A browser refresh is not restart evidence. The separately retained corrected reconciliation includes two real server processes using the same state directory and port: old owners vanished, durable rows survived, archives and Journal origins/links remained unchanged, eligible runs resumed only at their exact prefixes, and incomplete frozen-prefix resume was refused atomically. The reproduction below performs that actual stop/start boundary. Earlier clock discrepancies remain part of verification.md; they are not erased by the later receipt.

### 5. Read-only Research: failed scan, trial 441 and A/B

The Research page reads attempts persisted by the native CLI in the server's actual state directory; it does not launch experiments. Inspect the real **failed** scan first: an existing empty source directory was rejected after an attempt began, so failure remains inspectable with no fabricated report.

Choose the known-fee immutable report, inspect its source/configuration/observation/label provenance, chronological splits, exclusions and applicability. Type `441` in **Go to trial number**, then explicitly choose **Go to trial**. This requests the native 12-row page at offset `432`; typing alone does not query, filter or rank. **Inspect trial 441**, then **Pin trial 441 as trial A**. This is event OFI, threshold `0`, horizon `1000000000` ns, base scenario, test split, all group.

Choose the unknown-fee report, jump to the same row and pin B. The retained known-fee row has 60 eligible/selected, 59 labeled/net/non-overlapping samples; unknown fees retain 59 labels but zero net samples and unavailable net payoff, with 59 `unknown_fees` and `unavailable_effective_price` exclusions. Both retain one end-of-source exclusion. Unavailable is not zero. Read original exact values and matched directional/no-trade baselines; the UI computes no payoff delta.

For the stress comparison, pin **trial 453** from the known-fee report as A and the stress report as B (native page offset `444`). Both are the fee/slippage scenario at the same hypothesis/horizon/split/group, but assumptions differ: `2`/`2` versus `8`/`8` extra fee/slippage bps; the stress configuration also changes its separate latency scenario from one to two seconds. The comparison says **Not like-for-like**. Previous/next pages retain the pinned native records rather than recomputing them. These are independent unfunded markouts: synthetic outcomes cannot establish edge, and portfolio turnover/drawdown remain unavailable.

Use **Inspect comparison** to bring both exact results and their support into the same viewport. **Return to trial list** returns to the original rows. **Clear comparison** clears only the two pins; it is not a replay reset, report deletion or experiment run.

### 6. Deliberate analytical handoffs and retained routes

From Market, Microstructure or Capture & Replay, activate **Handoff**, inspect **Analytical handoff**, then explicitly **Continue to Simulation** or **Continue to Research**. Inspect **Handoff source context** on arrival. This route carries only transient bounded analytical context; it does not seek, change the primary, select a report, create a run, prefill an order, save a note or thaw accounting. Dismiss or change scope to discard it. Returning to analytics preserves the independent source/cursor and presentation choice, not historical receipt-to-pixel equivalence.

Keep Costs/comparison, proposed Risk, Core, Alerts and Context reachable in the shared workflow drawer. A proposed-risk worksheet is native analysis, not permission to execute. Use the current verification record for exercised handoff/lifecycle cases; this route description is not a claim that every combination was captured.

## Reproduce in a fresh private qualification root

These are operator instructions, not commands executed to author this document. Use the repository's cached locked toolchain: CPython 3.13.5, Node 22.22.0, npm 10.x, and the locked Playwright browser/ffmpeg. If an offline dependency is unavailable, stop; do not silently install from the network. Run from the repository root in a dedicated shell. Choose an existing canonical, nonsymlink private parent **outside the checkout**, never personal application state. `Q` below is a newly allocated directory, not the retained review location.

```sh
set -eu
umask 077
: "${PRIVATE_PARENT:?set to an existing canonical private directory outside checkout}"
Q=$(mktemp -d "$PRIVATE_PARENT/pr5.XXXXXX")
chmod 700 "$Q"
export PATH="$PWD/.tools/node/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv-b2"
uv sync --locked --offline --python 3.13.5 --group dev
npm --prefix frontend ci --offline --no-audit --no-fund
PY="$UV_PROJECT_ENVIRONMENT/bin/python"
npm --prefix frontend run build
```

`set -e` makes lock sync, dependency installation and build prerequisites: do not continue after failure. This serves the built React application through Python, not Vite. Preserve lockfiles and record the produced asset hash privately for comparison with verification.md.

Use an existing complete, verified TEST ONLY `pr3-native-population-v1` recording for `CAPTURE`; do not substitute a personal recording. Alternatively generate once into a new directory:

```sh
mkdir -m 700 "$Q/population"
"$PY" tools/pr3_native_population.py "$Q/population"
CAPTURE="$Q/population/pr3-native-population-v1"
"$PY" -m src.workstation.cli inspect "$CAPTURE" --limit 6 > "$Q/capture-inspect.json"
```

The generator creates invented source-schema events and native recording artifacts, not renderer fixtures or money outputs. Never overwrite a prior capture/receipt. Keep capture separate from each evidence/state root below. All servers bind loopback and omit `--network`. Configure outbound blocking separately; these flags/collectors are not an OS-isolation attestation. Use **Observed flow / Session trades** or offline Auto, never Venue/Ticker historical candles, which can perform external HTTP independently of live-feed opt-in.

### Private public-control collectors

The finance collector creates and records genuine paper/Journal state. Give it a dedicated pristine server and no other open sessions. Do not first perform a manual journey on that server. Use another fresh state directory for manual exploration.

```sh
mkdir -m 700 "$Q/finance-state"
"$PY" -m src.workstation.cli serve --host 127.0.0.1 --port 8016 \
  --state-dir "$Q/finance-state" > "$Q/finance-server.log" 2>&1 &
FINANCE_PID=$!
```

After its startup-ready line, confirm the owned listener and origin, then collect. Retain the variables in this shell; do not replace the PID with a guessed process or kill a borrowed server.

```sh
lsof -nP -a -p "$FINANCE_PID" -iTCP:8016 -sTCP:LISTEN
curl --fail --noproxy '*' http://127.0.0.1:8016/api/v1/sources > "$Q/finance-sources.json"
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8016 \
  node tools/capture_pr5_finance.mjs "$Q/finance-capture"
```

The explicit `PLAYWRIGHT_BASE_URL` must name this real dedicated server, not a development server, another port or a mocked endpoint. The collector requires an external new output directory, offline demo preference, empty initial session registry and cached recording encoder. It records actual request/response bodies and owned-session cleanup; it cannot prove economic reconciliation or restart durability by itself.

Create research state **before** starting its separate server:

```sh
"$PY" tools/pr5_research_population.py --capture "$CAPTURE" "$Q/studies"
"$PY" -m src.workstation.cli serve --host 127.0.0.1 --port 8017 \
  --state-dir "$Q/studies/state" --capture "$CAPTURE" > "$Q/research-server.log" 2>&1 &
RESEARCH_PID=$!
```

After readiness, use the lookup and paged CLI records generated in that same private run:

```sh
lsof -nP -a -p "$RESEARCH_PID" -iTCP:8017 -sTCP:LISTEN
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8017 \
  node tools/capture_pr5_research.mjs "$Q/studies/private-attempt-lookup.json" "$Q/research-capture"
```

The population tool invokes native `research run --capture CAPTURE --config CONFIG --state-dir STATE --limit 500`, saves every `research show ATTEMPT --limit 500 --offset OFFSET` page, and retains the failed scan. It does not edit databases. For direct inspection, select the private attempt ID from its lookup and use the actual state:

```sh
ATTEMPT=$(jq -r '.roles.known_fee.attempt_id' "$Q/studies/private-attempt-lookup.json")
"$PY" -m src.workstation.cli research list --state-dir "$Q/studies/state" > "$Q/research-list.json"
"$PY" -m src.workstation.cli research show "$ATTEMPT" \
  --state-dir "$Q/studies/state" --limit 12 --offset 432 > "$Q/trial-441-page.json"
```

Do not publish those IDs, lookup files, raw URLs, databases, original screenshots or videos. The research collector permits native demo owner creation/retirement and read queries only; it does not write research, paper, Journal or replay state.

### Actual two-process reconciliation, same durable state

This is a **third**, initially empty qualification store. `prepare` requires empty paper/Journal stores and no sessions; do not run either UI collector against it. The tool validates current ownership/mode `0700`, explicit state path in the process command, listener PID/port, verified capture and absence of `--network`. The tool does not start/stop servers, remove foreign owners or retry ambiguous mutations.

```sh
mkdir -m 700 "$Q/oracle" "$Q/oracle/state"
"$PY" -m src.workstation.cli serve --host 127.0.0.1 --port 8015 \
  --state-dir "$Q/oracle/state" --capture "$CAPTURE" > "$Q/oracle/server-prepare.log" 2>&1 &
PID1=$!
```

After startup readiness, confirm the real listener, then prepare:

```sh
lsof -nP -a -p "$PID1" -iTCP:8015 -sTCP:LISTEN
"$PY" tools/pr5_reconcile.py prepare --base-url http://127.0.0.1:8015 \
  --evidence-dir "$Q/oracle" --server-pid "$PID1" --capture "$CAPTURE" --offline-server \
  > "$Q/oracle/prepare-stdout.json"
```

A successful preparation deliberately leaves an owned session as a restart probe. At the operator-safe boundary—preparation complete, no in-flight mutations—stop **only this tracked dedicated process**, wait for it to exit, and start a different process with exactly the same state and capture. Never delete/reinitialize the store between phases.

```sh
kill -TERM "$PID1"
wait "$PID1" || true  # Termination status is not a qualification result.
"$PY" -m src.workstation.cli serve --host 127.0.0.1 --port 8015 \
  --state-dir "$Q/oracle/state" --capture "$CAPTURE" > "$Q/oracle/server-restart.log" 2>&1 &
PID2=$!
```

After the second startup-ready line:

```sh
lsof -nP -a -p "$PID2" -iTCP:8015 -sTCP:LISTEN
"$PY" tools/pr5_reconcile.py restart --base-url http://127.0.0.1:8015 \
  --evidence-dir "$Q/oracle" --server-pid "$PID2" --capture "$CAPTURE" --offline-server \
  > "$Q/oracle/restart-stdout.json"
```

The restart phase checks a different process lifetime, stopped original process, vanished old owners, identical durable row digests before mutations, unchanged archives/Journal links, exact-prefix resume or atomic frozen-prefix refusal, then unchanged durable rows. Recreating a browser owner in the original server does not satisfy this test. Preserve failed phase receipts; correcting a harness assumption requires a new fresh run, not editing the failure into success. Only the explicitly sanitized public reports are publication candidates, subject to review.

### Gate isolation

For the **full browser suite**, use a separate pristine server with no seeded studies, paper runs, registered captures or owner walkthrough sessions. The observed runs are in [verification.md](verification.md). To reproduce, start the ordinary server:

```sh
mkdir -m 700 "$Q/full-suite-state"
"$PY" -m src.workstation.cli serve --host 127.0.0.1 --port 8018 \
  --state-dir "$Q/full-suite-state" > "$Q/full-suite-server.log" 2>&1 &
SUITE_PID=$!
```

After readiness and listener verification, the explicit command is:

```sh
lsof -nP -a -p "$SUITE_PID" -iTCP:8018 -sTCP:LISTEN
REGISTRY=http://127.0.0.1:8018/api/v1/sessions
curl -fsS "$REGISTRY" > "$Q/before-suite.json"
jq -e '.sessions == []' "$Q/before-suite.json"
status=0
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8018 \
  npm --prefix frontend run test:e2e -- --output "$Q/full-suite-results" \
  > "$Q/full-suite-output.log" 2>&1 || status=$?
curl -fsS "$REGISTRY" > "$Q/after-suite.json"   # Same process, before shutdown.
jq -e '.sessions == []' "$Q/after-suite.json"
test "$status" -eq 0
```

Do not retry a failure into a clean-looking record, borrow historical results, or call local evidence remote qualification. Preserve original failing outputs and scopes. Shutdown of each dedicated server is explicit and only after its owned work has settled.

## Safe rollback

First stop issuing mutations, pause deliberately where appropriate, and inspect native persisted state for any ambiguous order/configuration/cancellation/Journal/resume request. Preserve pending commands, frozen accounting, ledgers, consumed-liquidity evidence, reports, notes and captures. Closing a document can dispose owned resources; it is not a substitute for resolving ambiguity.

At that operator-safe boundary, stop the dedicated server normally. Restore only PR5-owned presentation/navigation through a reviewed revert, or use a separate clean checkout of qualified base `12e4b3a7058e6d98e1dc50c66afb7f2f525b17fc` and the locked production build procedure. Choose the intended state directory explicitly. Do not reset preferences, delete state, downgrade schemas, restore an earlier financial snapshot, replay an uncertain write, cancel by code revert, or overwrite unrelated work. A UI rollback does not reverse money history, thaw accounting or authorize PR6, publishing, deployment or live access.
