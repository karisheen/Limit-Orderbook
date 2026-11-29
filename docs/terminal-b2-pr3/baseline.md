# PR3 baseline: measured scope, not final acceptance

This record reads the retained pre-change receipts; it does not run a new session,
check or capture. Baseline production revision:
`718afbc4d06bca50dea1cde67e286b896935f315`, fetched merged main before the local
PR3 work. The [PR2 qualification](https://github.com/karisheen/Limit-Orderbook/pull/28#issuecomment-7252766224),
[required PR job](https://github.com/karisheen/Limit-Orderbook/actions/runs/46238888660/job/141270972675)
and [post-merge main job](https://github.com/karisheen/Limit-Orderbook/actions/runs/46240143316/job/141274864670)
are distinct receipts. The retained main-job log records **2,221 Python / 287
frontend / 122 Chromium passed**, with **3 existing live-only skips** out of 125
browser cases. This qualifies that main revision, not the PR3 candidate. The
historical [PR2 local record](../terminal-b2-pr2/verification.md) retains its
original platform boundary; the subsequent main CI receipt does not rewrite it.

## Three different comparison objects

| Evidence | Actual scope | What it does not establish |
|---|---|---|
| Sparse matched baseline | 15 Price-action scenes, eight viewport/DPR documents; Graphite/Paper at seven DPR1 sizes plus Graphite 1440×900/DPR2 | A dense population, all six themes, all views, or a completed PR3 before/after comparison |
| Separate populated baseline | One 1920×1080 Graphite market image on the same pre-change bundle; generated native recording at D1672/1744 | A dense eight-viewport matrix or geometry measured from that image |
| Native/numerical qualification | Exact-prefix, sampled native DTOs and independent stored-input arithmetic | Correct pixels, exact DOM labels, interaction usability, presentation acknowledgement or live-market readiness |

The sparse matrix uses the real offline **synthetic-demo-v3-180s**, not the B.2
prototype population: Coinbase Advanced Trade BTC-USD spot, primary scope,
USD prices/BTC quantity, **1m Session trades**, balanced six-cell layout,
Price action, paused **generation 2, D3485/6970, event 0, speed 1**. The two
native candles have flat OHLC **60000**, volumes **0.41 / 0.48 BTC**, first
closed and last forming. Sparse is an observed source property, not missing
paint. The approved B.2 design's authored dense path and native-looking sidecar
are design references, not interchangeable financial evidence; see the
[merged geometry caveat](../terminal-b2-pr2/geometry.md#look-at-the-corresponding-pixels).

The separate populated image instead uses **pr3-native-population-v1**, Coinbase
BTC-USD primary, **generation 2, paused D1672/1744, event 0**, 1m Session trades.
It shows actual candles, volume, book/tape and lower display studies. Its native
history contains **16 candles, 15 closed**, with **936 retained trades / 1,426,536
bytes**, below limits of 10,000 trades / 8,388,608 bytes; candle retention reports
`truncated=false`. The first OHLCV is **59961 / 59977 / 59939 / 59947 / 0.117**;
the forming last is **60019 / 60034 / 60019 / 60034 / 0.072**. Receive-UTC,
UTC-epoch-floor buckets remain **partial**: closed means a time boundary, not
complete coverage; session discontinuities and source-epoch changes remain
reported. The recorded coverage is **1793545764086001000–1793546659086001000 ns**.

The separate input qualification records best bid/ask **60031 / 60035**,
midpoint **60033**, spread **4 USD / 400 ticks**. Its grid quality retains
`initial_partial_bucket`, `history_retention_truncated` and
`trailing_partial_history`, with **35 eligible candles / 36 eligible OFI**.
Those grid flags are not contradicted by the candle-retention flag: they cover
different bounded histories. In the dense screenshot, the header still says
**Touch unavailable** despite the populated book. Do not substitute the native
DTO values for that observed display or call the image a successful exact-touch
comparison. Display CVD/POC/value-area/session statistics also require their own
bounded-population comparisons; a populated plot alone is not numerical proof.
See [population boundaries](populations.md).

## First candle field, separately from the chart panel

These are the raw manifest's **CSS** `(x, y, width, height)` rectangles. The first
candle field is the first Lightweight Charts data-pane canvas, not its price
axis, volume pane, time axis, plot frame or complete chart panel. Graphite and
Paper have identical rectangles at each paired DPR1 size.

| CSS viewport | DPR | Chart panel `(x, y, W, H)` | First candle canvas `(x, y, W, H)` |
|---|---:|---|---|
| 1280×800 | 1 | `(67, 107, 904.484375, 400)` | `(68, 172, 822, 163)` |
| 1440×900 | 1 | `(67, 107, 1024.5, 466.625)` | `(68, 172, 942, 236)` |
| 1536×900 | 1 | `(67, 107, 1096.5, 466.625)` | `(68, 172, 1014, 236)` |
| 1920×1080 | 1 | `(67, 79, 1384.5, 624)` | `(68, 144, 1302, 366)` |
| 2560×1440 | 1 | `(67, 79, 1864.484375, 864)` | `(68, 144, 1782, 566)` |
| 3840×2160 | 1 | `(67, 79, 2824.5, 1344)` | `(68, 144, 2742, 966)` |
| 390×844 | 1 | `(5, 259.796875, 380, 620)` | `(6, 360.796875, 298, 251)` |
| 1440×900 | 2 | `(67, 107, 1024.5, 466.625)` | `(68, 172, 942, 236)` |

All fifteen sparse captures record scroll `(0,0)`, zero horizontal document
overflow, matching native candle readiness and meaningful sampled paint. The
390px page extends below the viewport; these are viewport images, not proof that
every panel/row is simultaneously visible or reachable. Do not subtract narrow
y coordinates from an older differently scrolled capture.

**DPR2 caveat:** the declared document DPR is 2, but the first candle canvas
records a **942×236 backing bitmap for 942×236 CSS pixels**, backing scales **1/1**,
not an assumed 1884×472 bitmap. The same document's lower study canvases do
record 2× backing scales (900×232 for 450×116 CSS and 1130×232 for 565×116 CSS).
Thus this is a high-DPR document sample, not proof of uniformly high-resolution
canvas backing. Do not divide the recorded first-canvas dimensions by two or
claim crispness, physical-display acuity or the cause of the mismatch from this
receipt. Paint sampling is bounded evidence, not exhaustive pixel inspection.

## Actual outcomes and preserved failures

The sparse collector ran **2026-11-29 08:36:13.540–08:37:12.799 UTC** and reports
`passed`, **15 captures, eight native creates**: one create request and one
successful native create response in each isolated document. It records **22
`net::ERR_ABORTED` failures**: 11 source-directory and 11 instrument-directory
requests. Each of the six desktop DPR1 documents records two; 390px records four;
1440/DPR2 records six. There are **zero response-body read errors, zero HTTP
errors, zero page errors, zero unexpected/non-loopback requests** in this matrix.
Cancelled requests are not successful responses; no teardown, navigation or
application-defect causality is established by their counts. Native readiness and
sampled paints were separately observed.

Outside the collector, our preliminary **GET `/health` returned HTTP 404** and
curl exited **22**. The documented **GET `/health/live`** then returned
`{"live":true}`. Preserve that failed probe; the collector's zero-HTTP-error
count does not include it. A responding liveness route does not establish source
freshness, numerical correctness or rendered usability.

The original [PR1 ambiguity](../terminal-b2-pr1/verification.md#fresh-local-results)
also remains historical evidence: the 390px setup seek had no HTTP
acknowledgement (`status -1`, `net::ERR_ABORTED`), the UI reported its 15-second
ambiguous mutation timeout while showing D5000/6970, and the test hit its
45-second limit. The separate passing control did not make the failed full gate
green or prove a backend rejection, non-commit, root cause or fix. Neither this
baseline nor a later successful main job supplies that missing causality.

## Reproducibility and receipt boundary

Actual baseline platform: **Darwin 22.6.0 x64 / macOS 13.7.8**, Python **3.13.5**,
Node **22.22.0**, npm **10.9.4**, Playwright **1.58.1**, Chromium
**145.0.7632.6**; locked uv prerequisite **0.8.4**. The sparse collector SHA-256
was `4c9bb913e0e4c5a0f4e836adc8130b4a2f7d3b9cc45ffc456db96ccf564dc041`.

The recorded launch below is descriptive, **not a new execution**. Run only from
the pinned baseline tree with the locked dependencies/browser already cached;
`RUN_ROOT` denotes a newly allocated private temporary receipt root. It must not
name an existing personal state directory. No `--network` was supplied.

```sh
export UV_PROJECT_ENVIRONMENT="$PWD/.venv-b2"
export PATH="$PWD/.tools/node/bin:$PATH"
uv sync --locked --offline --python 3.13.5 --group dev
npm --prefix frontend ci --offline --no-audit --no-fund
npm --prefix frontend run build
.venv-b2/bin/python -m src.workstation.cli serve \
  --port 8053 --state-dir "$RUN_ROOT/state-baseline"
# With that server running, in another shell using the same receipt root:
PLAYWRIGHT_BASE_URL=http://127.0.0.1:8053 \
  node tools/capture_shell_frame.mjs before "$RUN_ROOT/baseline"
```

The populated baseline used the **same built bundle**, a separate server on
**8055**, its own disposable state and `--capture` pointing to the generated
native recording. Select its runtime catalog entry through public controls,
Coinbase BTC-USD primary, 1m Session trades and the exact D1672 cut; do not reuse
an opaque session/source identifier. The sparse matrix used fresh browser
contexts without seeded preferences, visible public controls, and no API
mutation injection, response interception or prototype state. See the
[operator route](operate.md) for generated-population provenance and isolation.

The inspected source receipts are `baseline/before-manifest.json`,
`input-qualification.json`, `baseline-dense-market.jpg`, its native history/DTO
companions, and the qualified main-job log. Raw originals, private identities,
logs and state remain private; none is copied into this document. Independent
native numerical comparisons at declared cuts remain sampled arithmetic evidence,
not a rendering verdict. **PR3 after measurements, pair matching and visual
acceptance are reserved for integration**; this baseline supplies no guessed
geometry, inferred after result, performance claim or PR3 Ubuntu qualification.
