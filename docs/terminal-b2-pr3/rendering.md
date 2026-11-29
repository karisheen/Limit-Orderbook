# PR3 rendering: observed fields, paints and limits

## Scope and machine

Read-only analysis of the final native collection (225 captures, four documents), final sparse collection and retained platform/media receipts. No server, browser session, test, build, lint, formatter, gate or commit was run by this report owner. The baseline production build, failed/stale candidate attempts and latest candidate are distinct; see [baseline](baseline.md), [geometry](geometry.md), [gallery](gallery.md), [verification](verification.md) and the independent reviews. The scope is local offline synthetic qualification—not authorization to publish, merge, deploy, run live sources or extend financial/capture capabilities.

Actual platform receipt: **Intel Core i5-7360U @ 2.30GHz, 8 GiB (8,589,934,592 bytes), x86_64 Darwin 22.6.0, macOS 13.7.8 build 22H730**. Browser **145.0.7632.6**, Playwright **1.58.1**. These are browser viewport/device-scale settings, not physical monitor dimensions or physical-monitor readability evidence.

The retained Darwin platform-font query at 1536×900 actually reports **Menlo / Menlo-Bold** for a native touch number (one sampled glyph) and **.SF NS / .SFNS-Bold** for the command brand (15 sampled glyphs), both non-custom fonts. This is a limited glyph sample, not proof of every font or glyph. Historical Linux/Ubuntu CI qualifies its own revision and environment; no candidate Linux glyph, raster, geometry or performance equivalence is inferred from this macOS collection.

## Actual plot canvases, not enclosing cards

The native values below come from the visible `.m4-chart-plot` and its Canvas2D layers in retained native DOM. They **exclude the view header, control bars and footer**, but include the canvas's own axes/insets; they are not a claimed measurement of only colored market cells. Display Footprint is a separate canvas owner. Actual plot crops in the [gallery](gallery.md) are evidence of those renderers, not prototype artwork. All dimensions are CSS unless explicitly marked backing.

| Viewport / DPR | Renderer and state | Canvas y | CSS W×H | Backing W×H |
|---|---|---:|---|---|
| 1920×1080 / 1 | Resting, 5s | 149 | 1384.5×529 | 1384×529 |
| 1920×1080 / 1 | Executed profile, manual ceiling | 230 | 1384.5×448 | 1384×448 |
| 1920×1080 / 1 | Native footprint | 190 | 1384.5×488 | 1384×488 |
| 1920×1080 / 1 | Display Footprint | 157 | 1383×468 | 1383×468 |
| 1280×800 / 1 | Resting, 5s | 177 | 904.484375×305 | 904×305 |
| 1280×800 / 1 | Executed profile, manual ceiling | 258 | 904.484375×224 | 904×224 |
| 1280×800 / 1 | Native footprint | 218 | 904.484375×264 | 904×264 |
| 1280×800 / 1 | Display Footprint | 221 | 902×187 | 902×187 |
| 390×844 / 1 | Resting, scroll y=94 | 332.78125 | 380×396 | 380×396 |
| 390×844 / 1 | Executed profile, scroll y=94 | 415.578125 | 380×313.203125 | 380×313 |
| 390×844 / 1 | Native footprint, scroll y=94 | 354.78125 | 380×374 | 380×374 |
| 390×844 / 1 | Display Footprint, scroll y=94 | 359.78125 | 378×305 | 378×305 |
| 1920×1080 / 2 | Resting, 5s | 149 | 1384.5×529 | 2048×782 |
| 1920×1080 / 2 | Executed profile, manual ceiling | 230 | 1384.5×448 | 2048×662 |
| 1920×1080 / 2 | Native footprint | 190 | 1384.5×488 | 2048×722 |
| 1920×1080 / 2 | Display Footprint | 157 | 1383×468 | 2766×936 |

Native canvas x is 67 on desktop and 5 at 390px; Display Footprint x is 68/6. Fractional CSS sizes and integer backing rounding are retained rather than rounded into a false 1:1 identity. DPR2 native backing reaches **2048px width**, with effective horizontal scale **1.479234…**, not 2; Resting vertical scale is **782/529=1.478260…**. This is the observed capped backing, not a claim that every canvas shares that cap. Display Footprint is actually 2×. The first Lightweight Charts price canvas remains **1302×366 backing for 1302×366 CSS** in dense DPR2 and **942×236 for 942×236 CSS** in sparse DPR2. It must not be described as uniformly 2× or divided by DPR to manufacture smaller CSS geometry.

The representative Resting request is bounded to **128 rows / max_columns 37 / 5-second buckets**; partial/truncated history remains visible. Native footprint uses its separate row window and grouping, not the display study's rounded row-10/1m population. The manual Executed capture explicitly holds a **0.01 BTC profile quantity ceiling**, so values at/above it saturate. Resting contrast is separately held near **0.20 BTC** (`10^-0.7`); explicit **Fit quantity** changes the profile ceiling, not native amounts or Resting contrast. The first Executed-entry scene, adjusted scene and explicit-refit scene are different states—not interchangeable default-performance evidence.

### Theme, repaint and overlapping labels

The final sparse matrix records all six IDs (`dark`, `light`, `forest`, `futuristic`, `dark-dull`, `light-dull`) at 1440×900; dense Graphite/Paper cover four viewport/DPR documents. This is not a complete theme×viewport×renderer cross product.

OBI is checked with actual opaque background pixels, backing dimensions and transform—not an invented paint counter. **129** final captures have an intersecting OBI canvas and completed visible theme paint; **96** retain an offscreen canvas and do not claim visible completion. In the narrow Paper Price scene the offscreen OBI initially still has the prior background; that is not proof of an onscreen dark Paper failure. The later explicitly scrolled Paper book/tape/OBI scenes observe the correct background, including return/re-entry. Narrow OBI is **366×118 CSS/backing**; desktop DPR2 is **444×53 CSS, 888×106 backing**, with matching transform and background. Offscreen stale pixels are disclosed, not counted as a new theme paint.

Do not treat a contact sheet as an exact-label oracle. The inspected final display Footprint places LAST/VAH/VWAP/POC/VAL in the right-hand axis key; the dense body and selected-time pill can still be crowded or clipped. Resting bucket B/A/T annotations can be tightly adjacent to price-axis labels, and a compact native footer truncates long measurement text. Exact measurement/readout and inspector evidence are separate from those labels. Native Resting/profile/footprint, display Footprint and the authored B.2 study have different populations, time windows, bins and geometry; apparent overlapping marks are not by themselves a financial disagreement, nor are exact DOM values proof of collision-free pixels. Independent visual disposition remains in [visual review](review-visual.md).

## Paint identity and timing: bounded observations

The final collector reports `collected`, four native creates and no collection failures. It does **not** report that all screenshots are atomic paint proofs: **207/225** have unchanged boundary tokens and **18/225** have changed tokens. Readiness sampling, screenshot capture, DOM timing and ACK are separate observations. Changed boundaries are retained, not silently retried or promoted to stable pixel identity.

For native timing only, join successful HTTP-200 visualization ACKs to their document-local painted/drawn/current view identity. There are **45** capture samples with this identity join. **Eight are excluded from the timing-matched table below** because a later DOM repaint's receive-to-paint value differs from that view's ACK. Example: one adjusted Executed scene reports DOM **5418.6ms**, while the successful earlier ACK reports **101.9ms**, upper bound **118.629ms**. Those are different paint observations; they cannot form a single latency tuple. The table keeps **37 samples** whose DOM receive-to-paint matches the ACK to 0.001ms. These are correlated sampled states, not independent trials or a benchmark; screenshot-boundary caveats still apply.

In that example the renderer is repainting an **already held DTO**: the sampled synchronous draw is only **0.6ms**. The 5418.6ms receive→later-paint interval is not 5418.6ms of drawing, nor the first same-identity acknowledged presentation. A repaint of retained evidence must remain separate from its earlier successful ACK.

Each cell is **minimum / median / maximum**, in ms, rounded only for this report:

| Document | Matched samples | Native `draw_ms` | Browser receive→paint | Server publish→ACK upper bound |
|---|---:|---|---|---|
| 1920×1080 DPR1 | 14 | 0.300 / 0.550 / 34.800 | 46.400 / 153.150 / 607.600 | 80.675 / 258.973 / 782.983 |
| 1280×800 DPR1 | 8 | 0.300 / 0.450 / 5.800 | 35.100 / 49.900 / 98.300 | 39.997 / 147.670 / 395.573 |
| 390×844 DPR1 | 8 | 0.300 / 0.600 / 6.800 | 36.900 / 54.550 / 189.900 | 47.107 / 137.653 / 929.806 |
| 1920×1080 DPR2 | 7 | 0.300 / 0.400 / 5.800 | 55.700 / 144.800 / 214.600 | 63.712 / 219.384 / 1025.410 |

Representative unchanged-boundary Graphite 1920/DPR1 Resting: **34.8ms draw, 165.1ms browser receive→paint, 444.314ms publish→ACK upper bound**, CSS 1384.5×529/backing 1384×529. Native footprint: **0.3ms / 221.2ms / 268.337ms**, CSS 1384.5×488/backing 1384×488. These include different renderer work and scheduler circumstances; they are not a throughput ranking. No native-grid ACK timing is invented for Lightweight Charts Price or the separate display Footprint renderer.

`draw_ms` is synchronous renderer work, not display scanout. Browser receive→paint includes browser scheduling from receipt to its reported paint boundary, not GPU completion or one-way network latency. Server publish→ACK is explicitly an **upper bound**, including delivery, browser work/scheduling and acknowledgement return. Do not subtract unrelated clocks or relabel source-clock freshness/resident age as these timings.

## Actual idle and hidden-owner requests

Five bounded activity intervals come from the **1920×1080/DPR1** document. Counts are request starts observed during each interval, not requests/second benchmarks. Background directories/market polling remain active. “Hidden” means an inactive analytical pane/destination in a visible browser document, not a minimized/occluded physical window.

| State | Duration ms | Total | Market-data | Ladder | Candles | Visualization | ACK | Sources / instruments |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Price visible idle | 6240 | 50 | 37 | 8 | 1 | 0 | 0 | 2 / 2 |
| Resting hidden/frozen; native footprint visible | 6240 | 62 | 38 | 8 | 0 | 6 | 6 | 2 / 2 |
| Resting visible idle | 6241 | 58 | 36 | 8 | 0 | 5 | 5 | 2 / 2 |
| Microstructure Resting visible; Price hidden | 6248 | 61 | 37 | 9 | 0 | 5 | 6 | 2 / 2 |
| Analytical panes hidden on System | 6220 | 42 | 38 | 0 | 0 | 0 | 0 | 2 / 2 |

The extra ACK relative to visualization request starts in the Microstructure window is retained: an interval can include an earlier request's later ACK; counts need not pair at the boundary. The hidden/frozen Resting pane does not explain away the **six real visible-footprint requests**. System's zero analytical requests does not mean zero application traffic.

At the start/end of Price idle the first price canvas is **1302×366**; native footprint is **1384.5×488 CSS / 1384×488 backing**; both Resting intervals are **1384.5×529 CSS / 1384×529 backing**. System has no visible canvases. Sampled visible native draw times at interval boundaries are footprint **0.5→0.4ms**, Resting **0.7→0.7ms**, Microstructure Resting **1.0→0.8ms**. These are two samples, not every draw during the interval.

Successful ACK receive→paint min/median/max: footprint **52.1/100.15/139.3ms** (6 ACKs), Resting **51.9/93.1/152.0ms** (5), Microstructure **65.5/105.45/221.0ms** (6). Corresponding publish→ACK upper bounds: **62.547/119.570/153.092ms**, **75.242/117.161/169.172ms**, **112.032/129.922/235.963ms**. Price/System intervals have no visualization ACK, so no such latency is inferred.

## Media and publication boundary

The private raw native walkthrough is **154.12s**. Its local unredacted copy-trim is **54.88s**, **1920×1080 VP8, 25-frame/s media rate**. Retained sampled frames were decoded using Playwright's ffmpeg. Container/encoder rate is not measured application FPS, sustained repaint rate, throughput or dropped-frame evidence. Neither the raw walkthrough nor the unredacted trim is a public gallery asset; only separately curated derivatives belong in the [gallery](gallery.md).

No result here establishes sustained FPS, full-source-history coverage, live/exchange behavior, one-way latency, GPU completion, physical-monitor readability, Linux parity or broad accessibility acceptance. Final gates and authorization belong to [verification](verification.md), not to a timing sample or a successfully decoded video.
