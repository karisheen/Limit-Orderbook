# Read the auction, then open the next question

A price-first auction desk: price and compatible studies get the main field;
book and tape stay close. Discovery and comparison are tools you open deliberately,
not permanent dashboards competing with the auction.

**[Open the offline step-through](walkthrough.html)** — four questions, keyboard
controls and practical production-UI actions. Download/open the HTML locally;
it needs no server, vendor assets, account or market connection. It is a guide,
not a simulated terminal or a report of successful checks.

The owner accepted the trader-first architecture and analytical changes. The
[original comparison, independent reviews and qualification](qualification.md)
remain the record for that build. The Midnight presentation is for final local
review. At the same 1m practice cut (D1518), the standard 1440×900 comparison
drawer now shows mark, oracle and mid together with the missing-FX reason.

## Four questions at the desk

| Question | Action in the ordinary terminal | Read before drawing a conclusion |
| --- | --- | --- |
| **Which market?** | Open **Browse markets** or **Watchlist**, choose **Pinned markets** or **Discover all**, inspect the exact row, then select it deliberately. **Pin / Unpin** saves a shortcut; **Inspect market** is passive. | Native venue, product, base/quote and independent book/trade readiness. An unavailable saved identity is refused, never replaced with a perpetual or another venue. Browsing/pinning is not subscribing. Do not run venue discovery in this offline exercise. |
| **What moved?** | Open **Price**; choose **Session trades** for replay, or **Auto source** for the mode's normal source. Use **Fit**, **Latest**, **15m focus** and the retained horizon controls. Focus **Price action chart** to inspect with Left/Right, zoom with +/−, Fit with Home and Latest with End. | **Venue history** is exchange-clock OHLCV; session candles are partial retained trades on projected receive time. A closed bar is not proof of completeness. Longer price context does not extend tape/depth retention. |
| **Who traded?** | Choose the control named **Inspect retained print**, then the **Retained actual print** selector. The control named **Inspect 2D resting + prints** opens native time/price inspection. These are the accessible names of the compact shortcuts. | This answers attributed execution side, not a person's identity or intent. Unknown side remains unknown; resting size is not executed volume. A vanished level does not identify a fill, cancellation or spoof. |
| **Can these legs be compared?** | Open **Compare markets**. Read the spot mid and each perpetual reference in its native quote. **Pair provenance & native basis inputs** retains exact values, clocks and reasons. **Refresh context** reads the existing scope; it does not subscribe. | **Basis withheld** means the comparison did not qualify, not that the basis was zero. Match supplier, product, unit, clock and conversion. Even an eligible reference basis is not an executable spread. |

**Add comparison / Remove comparison** and **Add context / Remove context** are
separate explicit scope actions, not effects of opening **Compare markets**.
The **Full context tables, funding, basis, provenance & market selection**
disclosure retains detailed evidence and explicit **Select {symbol}** actions.

**Coverage** explains the clock behind the primary print. A synthetic or
recorded timestamp is not a live latency measurement. Even on a live feed,
the signed difference between the venue and collector clocks includes
unknown skew. Read book and tape freshness independently.

Source selection uses the **Data source** control. **Capture & Replay** exposes
**Play**, **Pause**, **Step**, **Replay speed**, **Seek delivery** and **Seek**.
Typing a delivery or moving **Preview delivery** only stages a draft; **Seek** is
the explicit reconstruction action. Inspection never seeks replay. Use **System**
for raw native timing, identity, generation and reason codes.

### Studies without invented flow

Price and genuinely clock-compatible studies share one Lightweight Charts time
axis, with separate value scales. Independently clocked evidence remains separate.
Enable **Trade delta** for optional per-bar flow on **Session trades**, never venue OHLCV:
buy, sell and unknown are exact base volumes. Delta is buy minus sell only when
unknown mass is zero; otherwise it is unavailable. An absent attribution field
is no evidence, not zero. Native/maker/inferred/unknown side follows the existing
canonical policy, not a candle-color guess. Even fully attributed retained volume
is not complete-market flow. Gaps and resets cannot be bridged into a continuous CVD.
Hover price or use Left/Right on **Price action chart** to select the shared bucket.
**Trade delta at the inspected time** shows **Trade delta**, **Buy**, **Sell** and
**Unknown** in the base asset. **Unknown-side mass · delta unavailable** and native
decimal-precision withholding are meaningful results, not empty values to replace.

**OI & funding** remains opt-in, receive-clock compatible and labeled with its
actual supplying instrument and units. It does not subscribe to a related market
by itself. Missing data must not leave a fake zero or an empty decorative pane.

## Why this composition

| Direction | Useful for | Decision and cost |
| --- | --- | --- |
| Always-open scanner | Finding the next exact market; comparing local readiness | Keep on demand. A permanent table consumes the chart's most useful width and makes catalog rows look like live observations. |
| **Price / auction desk — selected** | Reading the move alongside book, tape and eligible studies | Give price the dominant field; tuck secondary controls and deep evidence behind explicit controls. Less simultaneous detail is the cost; exact inspection and keyboard access must remain. |
| Linked pair ledger | Comparing two explicitly admitted native legs | Keep as a focused comparison, not the home screen. An exact ledger can explain incompatibility; overlapping lines cannot resolve it. |

The design basis is [B.2's task navigation and exact inspector](../terminal-b2-pr2/README.md)
and [PR9.1's measurement-first desk](../analytical-workstation-pr91/design.md).
Retain all six themes, the five presets (**Order flow, Price focus, Liquidity,
Volatility, Execution**) and existing named layouts. A fresh profile opens in
**Midnight**; an existing theme choice, including Graphite, stays selected. **Layout preset**,
**Saved layouts** and **Edit layout** change presentation only. They do not retarget
primary, source, cohort, replay or a financial owner. Narrow screens prioritize a
usable plot and explicit **Book / Tape** access rather than miniaturizing everything.
Hidden/offscreen evidence retains its fences; returning to a pane is not renewed
source eligibility.

## Start controlled inputs, not providers

Use the already provisioned locked Python 3.13.5 / uv 0.8.4 and Node 22.22.0 /
npm 10.9.4 environment. No installs or dependency changes. Commands below are
operator instructions, **not results of this design review**. Stop if prerequisites
or strict inspection fail. Keep generated inputs, state and logs outside every
checkout; never reuse another owner's state or stop their server.

**This publication checkout uses `.venv`, its existing `frontend/node_modules`,
and the provisioned Node toolchain read-only from the neighboring B.2 checkout.**
From this repository root, set the tools once in the terminal you will use below.
Override `UV_PROJECT_ENVIRONMENT` or `NODE_BIN` with absolute provisioned paths if
needed; do not install dependencies or write/build in the other checkout.

```sh
set -e
ROOT="$(pwd -P)"
export UV_PROJECT_ENVIRONMENT="${UV_PROJECT_ENVIRONMENT:-$ROOT/.venv}"
export NODE_BIN="${NODE_BIN:-$ROOT/../limit-orderbook-b2-pr1/.tools/node/bin}"
export PATH="$NODE_BIN:$PATH"
PYTHON="$UV_PROJECT_ENVIRONMENT/bin/python"
test -x "$PYTHON" && test -x "$NODE_BIN/node" && test -x "$NODE_BIN/npm" \
  && test -d "$ROOT/frontend/node_modules" || exit 1
```

### PR10: synthetic live-shaped auction

**Normal route: run this block after the tool setup above, then open port 8019.**
It builds this checkout's production UI and starts the existing PR10 runner with
private state and a cleared environment; no separate data generation is needed.

```sh
set -e
umask 077
PRIVATE="$(mktemp -d "${TMPDIR:-/tmp}/auction-pr10.XXXXXX")"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
mkdir "$PRIVATE/home" "$PRIVATE/tmp"
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$PRIVATE/home" TMPDIR="$PRIVATE/tmp" \
  npm --prefix "$ROOT/frontend" run build >"$PRIVATE/build.log" 2>&1
env -i PATH="$NODE_BIN:/usr/bin:/bin" HOME="$PRIVATE/home" TMPDIR="$PRIVATE/tmp" \
  PYTHONDONTWRITEBYTECODE=1 "$PYTHON" -m tools.pr10_controlled \
  --port 8019 --state-dir "$PRIVATE/controlled" >"$PRIVATE/controlled.log" 2>&1
```

The runner authors its fixtures at startup; no provider download or separate
capture generator is needed. Open `http://127.0.0.1:8019/?source=live` and require **SYNTHETIC LIVE**
and the exact Kraken BTC/USD identity. “Live” here describes the controlled session
mode, **not exchange observations**. The test-only backend rejects non-loopback
networking. Read the book and trades separately even when price is current.
Ctrl-C stops your server. Never deploy this runner.

### PR9.1: generated native replay

For a repeatable paused native scene, use the same terminal/tool setup above.
Stop only your own previous server if its port is needed:

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
RUN="$(mktemp -d "${TMPDIR:-/tmp}/auction-replay.XXXXXX")"
RUN="$(cd "$RUN" && pwd -P)"
NATIVE="$RUN/native-population"
uv run --locked --offline --no-sync python tools/pr91_native_population.py \
  "$NATIVE" >"$RUN/native-population.log" 2>&1
CAPTURE="$NATIVE/pr91-native-depth-v1"
uv run --locked --offline --no-sync python -m src.workstation.cli inspect \
  "$CAPTURE" --limit 10 >"$RUN/inspect.json" 2>"$RUN/inspect.log"
npm --prefix frontend run build >"$RUN/build.log" 2>&1
uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$RUN/state" \
  --capture "$CAPTURE" >"$RUN/server.log" 2>&1
```

The generator requires an **absent absolute leaf** under a private existing parent;
do not create `native-population` first. Never add `--allow-incomplete`. Strict
inspection establishes stored structure/hashes, not upstream completeness.
Open `http://127.0.0.1:8000/` in a fresh isolated browser profile. In **Data source**,
explicitly choose the registered `pr91-native-depth-v1` recording, check its
synthetic identity against the private `population.json`, select native **BTC-USD**,
and keep playback paused. To inspect the declared scene, open **Capture & Replay**,
enter **1672** in **Seek delivery**, press **Seek** once and read back **Admitted**.
Return to **Market → Price → Session trades**. A refused or ambiguous action is
not permission to retry blindly. The corpus deliberately includes continuity
losses; fresh depth after them does not repair historical flow.

For the private matched default comparison use **D1518 / end-tick-251**, Coinbase
BTC-USD, **1m**, from the same once-generated recording on both sides with separate
native session owners. This earlier cut is not the D1672 gap demonstration and
does not erase later losses. Its authored tape includes unknown-side prints:
withheld delta is a useful result, not a reason to promise a filled plot.

For the separate local research catalog, generate once with
`uv run --locked --offline --no-sync python -m tools.pr91_population --root "$RUN/population"`
and supply `LOB_INTELLIGENCE_ROOT="$RUN/population"` to the server. The
[PR9.1 guide](../analytical-workstation-pr91/README.md#1--prepare-rich-controlled-inputs)
explains its independent publication clocks and exact selection. This catalog
is not needed for native price/book/tape, and must not be time-joined to replay.

All generated scenes are **TEST ONLY · CONTROLLED · SYNTHETIC**, including native
exchange-shaped recordings. Do not select public live data, run `--network`, fetch
provider history, acquire new data or operate Paper for this review. Omitting
`--network` is not a general network sandbox; retain an existing outbound
restriction when strict offline enforcement is required. Python serves the built
UI and API together; do not substitute a static mockup or inject production controls.

### Optional practice: signed flow and honest withholding

The separate **TEST ONLY · CONTROLLED · SYNTHETIC** generator
`python tools/trader_desk_population.py "$PRIVATE/practice"` authors both signed
and ambiguous flow buckets. At the matched PR9.1 cut, each minute contains
some unknown-side volume alongside attributed prints, so no exact delta is plotted.
Practice does not replace that control. Stop only your own server before reusing port 8000:

```sh
set -e
umask 077
unset LOB_INTELLIGENCE_ROOT
PRIVATE="$(mktemp -d "${TMPDIR:-/tmp}/auction-practice.XXXXXX")"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
uv run --locked --offline --no-sync python tools/trader_desk_population.py \
  "$PRIVATE/practice" >"$PRIVATE/generate.log" 2>&1
CAPTURE="$PRIVATE/practice/trader-desk-practice-v1"
uv run --locked --offline --no-sync python -m src.workstation.cli inspect \
  "$CAPTURE" --limit 10 >"$PRIVATE/inspect.json" 2>"$PRIVATE/inspect.log"
uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$PRIVATE/state" \
  --capture "$CAPTURE" >"$PRIVATE/server.log" 2>&1
```

The generator leaf must be absolute and absent beneath an owned **0700** parent
outside every checkout. In **Data source**, explicitly select
`trader-desk-practice-v1`, verify its private receipt, select Coinbase **BTC-USD**
and **1m**, then use **Seek delivery → 1518 → Seek** while paused. Read back
**Admitted**, return to **Market → Price → Session trades → Trade delta**, and
inspect known-side and unknown-side buckets. This candidate-only practice is
invented, not calibrated market economics or new qualification evidence.
Its Coinbase BTC-USD and Hyperliquid **USDT quote / USDC settlement** remain
distinct native legs: no FX conversion, executable spread or comparable-economic-leg
claim. Later deliberate losses and their recovery boundaries remain in the recording.


## Private before / after reading

Use the **same HTML** in an owner-only directory outside the checkout. Open
`walkthrough.html?captures=1` to explicitly enable its local gallery. Without that
query it loads no images. It only accepts these fixed relative filenames:

- `before-desktop.png` / `after-desktop.png`: matched auction composition.
- `before-directory.png` / `after-directory.png`: matched discovery view.
- `before-replay.png` / `after-replay.png`: matched default synthetic replay at
  D1518 / end-tick-251, Coinbase BTC-USD, 1m, with independent session owners.
- `after-flow.png`: candidate-only **Trade delta**, a **new optional study**;
  **not matched defaults** and not a performance comparison.
- `after-comparison.png`: candidate-only read-only comparison with recorded
  Hyperliquid context, not a matched pair or newly acquired feed.
- Optional `practice-flow.png`: candidate-only signed/ambiguous practice study
  from `trader-desk-practice-v1`, **not the PR9.1 matched source or defaults**.
- Optional `before-narrow.png` / `after-narrow.png`: matched narrow composition.

Only successfully loaded local images appear; there are no repository placeholder
screens or vendor screenshots. Keep images private. Capture the ordinary production
UI, preserving synthetic labels and visible refusal/gap states. Match viewport,
source identity, native selection, interval, replay cut, theme, preset and study
settings before calling two scenes matched. Use the same generated recording on
both sides, independent server state/browser profiles, and privately retained
baseline bytes; do not regenerate inputs or reset preferences to manufacture a win.
Retain source/build provenance privately. A gallery is not publication approval.

## References: transfer the workflow, not its market claims

These primary pages were read for this design. No vendor application session,
provider endpoint or performance claim was independently verified; no vendor
media/data is included.

| Source | Useful transfer | Boundary |
| --- | --- | --- |
| Velo [chart overview](https://docs.velo.xyz/features/chart/overview/) and [table](https://docs.velo.xyz/features/chart/table/) | Chart/pane continuity and a compact sortable discovery table with watchlists. | **Reject its automatic Binance USDT perpetual / Bybit perpetual selection fallback.** Preserve the user's exact native identity; do not inherit aggregated coin totals, update-rate claims or cross-device state. |
| [Bookmap main chart](https://bookmap.com/knowledgebase/docs/KB-SettingUpAndOperating-HeatmapMainChart) + [Quantower Time Statistics](https://help.quantower.com/quantower/analytics-panels/chart/volume-analysis-tools/time-statistics) | Distinguish resting field, BBO and prints; inspect per-bar flow beside price. | Sampled depth is not continuous liquidity; unknown/filtered/missing flow is not zero. No spoof, absorption or intent claim from disappearing size. |
| [TradingView Lightweight Charts panes](https://tradingview.github.io/lightweight-charts/examples/panes/multiple-panes) + [MMT platform workflow](https://mmt.gg/features/platform-workflow/) | One compatible time axis, separate study scales, clear workspaces and explicit discovery-to-chart actions. | Retain the pinned renderer and native owner semantics. No dependency upgrade, imported workspace sharing, auto-linked subscriptions, bar-derived tape or vendor replay/data claims. |
| [Sierra Chart: Chart Settings → Linking](https://www.sierrachart.com/index.php?page=doc/ChartSettings.html#Tab_Linking) | Explicit link scope and per-setting intent; symbol, bar period and scroll are distinct choices. | Sierra's nonzero Link Number is scoped to its Chartbook. This is a design reference, not a shipped Sierra-style link-group feature; no implicit cross-document ownership or clock synchronization. |
| [CoinGlass model heatmap](https://docs.coinglass.com/reference/liquidation-aggregate-heatmap) + [HyperTracker position heatmap](https://docs.hypertracker.io/endpoints/position-heatmap.md) | Price/time/model distinctions and categorical cohort inspection. | Model intensity is not liquidation dollars; inventory cohorts are not people or exchange-wide OI. No provider access, coverage, forecast or cross-model totals transferred. |
| [zadescoxp / order-flow-screener](https://github.com/zadescoxp/order-flow-screener) | Existing adapted dense order-flow workspace, book/tape and study vocabulary. | Credit **zadescoxp and contributors**, not a newly invented origin. Existing Apache-2.0 adaptation is pinned to v2.1.0 revision `2b451b5e3d9c3220b06fa6497b13996b3841b583`; retain [notices](../../frontend/public/THIRD_PARTY_NOTICES.txt). This guide imports no newer upstream code, assets, analytics, feed or signal claims. |

## Operational and portfolio reading

The [PR10 qualification record](../live-market-reliability-pr10/qualification.md)
documents the inherited **Binance replay bootstrap synchronization versus
historical completeness** distinction. PR10 fixed the loss disclosure: a newly
synchronized book after bootstrap or recovery does not establish a complete prior
path. This is a carried-forward repair, not an unresolved defect claimed by this
guide. Raw/normalized replay agreement and a successful seek cannot erase disclosed
loss. Partial coverage, deliberate incomplete capture and the failed complete-minute
flow gate retain their original scope; attractive candles cannot repair them.

The portfolio story is an inspectable native auction workflow with exact evidence,
causal replay and explicit incompatibility—not an exchange execution system,
funded portfolio backtest or demonstrated alpha. No live readiness, soak,
latency improvement or accessibility certification is claimed here. Existing
B.2/PR9.1 reviews and immutable evidence retain their original scope.
[Live admission remains separate](../live-market-reliability-pr10/live-admission.md).
