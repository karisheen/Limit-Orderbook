# Reproduce the bounded workstation check

The operator-facing path is the [illustrated tour](walkthrough.html). These instructions reproduce the **test populations**, not exchange data or instructions for a personal paper account. All directories below are new, canonical, private and outside Git. Retain unsuccessful attempts; do not reuse a database or retry a mutation to get a cleaner recording.

## One recorded walk across six workspaces

Use the pinned CPython 3.13 environment, Node 22.22.0/npm 10, the locked frontend install and cached Playwright Chromium/encoder. Build with `npm --prefix frontend run build`. Use a loopback-only offline backend without `--network`, isolate outbound traffic, and never select venue/ticker history. Source candles from observed session trades or offline Auto only.

```sh
umask 077
: "${PRIVATE_PARENT:?existing private parent outside the checkout}"
: "${PYTHON:?absolute path to the locked Python 3.13 interpreter}"
Q=$(mktemp -d "$PRIVATE_PARENT/b2-review.XXXXXXXX")
"$PYTHON" tools/pr3_native_population.py "$Q/population"
CAPTURE="$Q/population/pr3-native-population-v1"
"$PYTHON" -m src.workstation.cli inspect "$CAPTURE" --limit 1 > "$Q/storage-before.json"
"$PYTHON" tools/pr5_research_population.py --capture "$CAPTURE" "$Q/studies"
"$PYTHON" -m src.workstation.cli serve --host 127.0.0.1 --port 8017 \
  --state-dir "$Q/studies/state" --capture "$CAPTURE" > "$Q/server.log" 2>&1 &
PID=$!
```

Wait for `/api/v1/sources` to contain the preferred ready demo and one registered, ready `pr3-native-population-v1` source with six streams. Confirm `/api/v1/sessions` is empty on **that server**. The CLI seed’s sibling lookup must refer to the **actual seed directory** and capture. A copied lookup with a different state path is not a valid substitute. Do not use a personal server with these scripts.

```sh
node tools/capture_pr7_journey.mjs --base http://127.0.0.1:8017 \
  --output "$Q/journey" --state-dir "$Q/studies/state" \
  --server-pid "$PID" --python "$PYTHON"
"$PYTHON" -m src.workstation.cli inspect "$CAPTURE" --limit 1 > "$Q/storage-after.json"
```

The [journey collector](../../tools/capture_pr7_journey.mjs) guards the state/PID/port and actual native responses. It opens its own independent documents, selects and seeks only the test source, inspects native chart/time/price evidence and a historical event, and stages before deliberately committing a seek. It explicitly prepares **one** synthetic 1000 USD spot run as a **native setup operation**, not a purported financial form confirmation. The walk submits no order. The Research report is precomputed by the offline CLI; Handoff selects no report and confers no funding. Inspect the per-stage native readbacks, exact report/ledger fingerprints and close-time registry, not just the film.

If a request is ambiguous, inspect the original native owner and generation. If a writer is involved, inspect the terminal state and release of that **exact recording**; do not infer it from an empty registry. Stop only your dedicated server at the observed safe boundary; retain state and original results. Never use a bulk session DELETE or a live Paper query to obtain inspection evidence.

## Separate experiments, separate claims

- [Responsive and resource procedure](performance.md): requires a dedicated server with **only** the default demo and fresh state. It deliberately rejects the recorded-source server above. `--mode measure` records external samples; `--mode matrix` records the actual six-task geometry and bounded hit tests. They are not the same workload.
- [Recorded recovery and controlled channels](../terminal-b2-pr6/operate.md#controlled-disposable-reproduction--not-a-production-action): use the existing system collector with a **different, empty** store and the generated recording; use the controlled raw-feed pair on another dedicated runtime. One establishes a native frozen accounting cut; the other exercises actual recorder/analytical independence. It does not count as a real live venue.
- [Canonical gate](../DEVELOPMENT.md#offline-checks-and-quality-scope): `./tools/check.sh --durations=20`, then `PLAYWRIGHT_BASE_URL=http://127.0.0.1:PORT npm --prefix frontend run test:e2e` against the ordinary Python-served build and a fresh isolated state with no network/capture flags. Keep the one-worker, zero-retry, existing timeout and live-only skip policy. Check the registry before and after on the same running process. Keep traces/logs outside the checkout.
- [Rollback](rollback.md): save preferences through real UI controls, close the owned document, observe empty membership, switch to the clean verified base **at the same origin**, and inspect restored preferences and new owner separately. A close/reload is never an operation on an active personal run or capture merely for display verification.

## Recheck the exact Research row

Use the seeded `known_fee` and `unknown_fee` attempts from the private lookup. In **Research**, deliberately select an attempt, enter **441** in **Go to trial number**, and submit. It is one-based row 441 (zero-based 440), the ninth item in the 12-row native page beginning at offset 432. Read the exact native row independently:

```sh
"$PYTHON" -m src.workstation.cli research show "$ATTEMPT_ID" \
  --state-dir "$Q/studies/state" --limit 12 --offset 432
```

Compare `report.trials[8].statistics.expected_net_payoff_bps`, selected samples and net samples to the visible row. Use Tab/Enter on **Exact native value** on the known-fee row; compare the entire decimal string rather than parsing formatted bps. Select the unknown-fee report independently: there is no numeric disclosure for its null payoff. The viewing document’s current BTC price, held-out sample support, and simulated account balance do not imply a funded strategy result.
