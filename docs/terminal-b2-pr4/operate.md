# Run the investigation locally

From the repository root, with the already cached locked tools (CPython 3.13.5, uv 0.8.4, Node 22.22.0, npm 10.9.4, cached Playwright Chromium and its ffmpeg). Use an explicit new private output location **outside** the checkout; never reuse or replace a previous recording, state directory or receipt.

```sh
umask 077
export PATH="$PWD/.tools/node/bin:$PATH"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv-b2"
uv sync --locked --offline --python 3.13.5 --group dev
npm --prefix frontend ci --offline --no-audit --no-fund
npm --prefix frontend run build
: "${PRIVATE_PARENT:?existing private directory outside this checkout}"
RUN=$(mktemp -d "$PRIVATE_PARENT/pr4.XXXXXX")
PY="$UV_PROJECT_ENVIRONMENT/bin/python"
```

Use an existing verified test-only `pr3-native-population-v1` for `CAPTURE` if available. Otherwise **generate once** in a new directory, never into the repository:

```sh
mkdir "$RUN/population"
"$PY" tools/pr3_native_population.py "$RUN/population"
CAPTURE="$RUN/population/pr3-native-population-v1"
```

Inspect and launch. Omit `--network`. No credentials, remote market data or live venue access are needed. No browser request accepts a file path. Deliberately use **Observed flow / Session trades** or offline Auto, not Venue/Ticker history (can issue external HTTP independently of live feed opt-in).

```sh
"$PY" -m src.workstation.cli inspect "$CAPTURE" --limit 6 > "$RUN/storage.json"
"$PY" -m src.workstation.cli serve --port 8000 --state-dir "$RUN/state" --capture "$CAPTURE"
```

1. Open `http://127.0.0.1:8000/`. Enter **Capture & Replay**: reaching the library does not change the paused demo. **Search recordings** for the population label. Inspect the **Registered source** row; it is not a managed capture. An empty managed list on a fresh state directory is expected. Only **Replay recording** loads the selected catalog source. The resulting source/primary and paused bootstrap come from the decoded replacement native owner, not a hardcoded UUID or D0 assumption.
2. Read **Delivery transport**. Drag or use arrow keys on **Preview delivery**, or edit **Seek delivery** exactly. No reconstruction occurs on slider release. Explicitly submit **Seek** to D592 and confirm the admitted/total readout. Replay **Pause**, **Stop recording**, and chart/DOM/tape **Freeze** are three separate operations. If a mutation times out, inspect the existing owner; do not retry automatically, reconnect to make it look successful, or infer rejection from missing HTTP acknowledgement.
3. For Coinbase BTC-USD, open **Event docket**, enter D583–D592 and choose **Read event window**. Select a Gap at D584 or one of the three D592 trades. Filter the **returned sample**, open **Exact event envelope**, inspect separate native and terminal identities. Per-event eligibility is not a field in this response. **Inspect Resting** or **Inspect Executed** opens the current lens, not a historical chart mark. The analytical docket can close; on supported desktop widths use its keyboard/pointer separator.
4. Stage D584 from the selected historical Gap. The admitted cursor should still say D592. Only submitting the shared **Seek** commits a reconstruction. Confirm the new generation and that D592 evidence is no longer available. A limit-one D592 singleton after explicitly seeking back to D592 is truncated; do not treat its final visible event as a pagination cursor.
5. On a separate deliberate native instrument selection, inspect Hyperliquid BTC perpetual: D875/876 book/trade gaps, D881–884 epoch changes and first recovered book/trades. Price is USDT-denominated; settlement is not USD or USDT. Compare [validated cuts and limits](quantitative.md). Use the directory to reveal the recording library, source selection, transport or docket; it executes none of them.

With the same offline server still running and variables set in another shell, store new evidence privately. The dense collector uses the real UI, not application-state injection. Its managed-detail path can inspect already present rows; if none exist, it reports that, rather than creating a success for a picture. Do not substitute personal captures. Native managed scope, loss and ownership can be exercised offline with `tests/test_workstation_unified_session.py` and `tests/test_workstation_capture_lifecycle.py`, which use controlled adapters rather than real venue traffic.

```sh
"$PY" tools/pr4_validate_history.py --offline-server --base-url http://127.0.0.1:8000 \
  --capture "$CAPTURE" --report "$RUN/history.json"
"$PY" tools/pr3_validate_population.py --offline-server --base-url http://127.0.0.1:8000 \
  --capture "$CAPTURE" --display-prefix 1672 --report "$RUN/financial-context.json"
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8000 node tools/capture_pr4_investigation.mjs "$RUN/investigation"
```

## Safe rollback

Settle pending native operations and inspect the exact owner before closing or switching sources; document disposal can finalize an owned recording. Stop the dedicated server normally. To operate the previously qualified UI without undoing another person's work, switch a clean production checkout to qualified baseline `3cc9977c4202ddec061214e3fd5662a7dba50629`, rebuild with the locked launch steps above and choose the intended state directory explicitly. Alternatively revert the PR 4 implementation commit on a separate repair branch after approval. Do not clear preferences, delete recordings or ledgers, reset private refs, downgrade storage, restore an old cursor/account, or replay an uncertain write. Code rollback is not historical-state rollback. No push, release or later milestone follows from this procedure.

Tested implementation commit to revert if separately authorized: `8c2779f8c91f4d41dcd5b7c52d4e2f1ab9c831df`. Reverting preparation or the review packet is not necessary to restore production behavior.