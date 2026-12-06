# PR10 qualification

**Evidence class: controlled software qualification, not current market coverage.** The reference identity is `kraken:spot-v2:spot:BTC/USD` (spot USD, native v2 book depth 25, top-ten CRC, separate native taker-side tape). [Live admission](live-admission.md) failed before collection. No availability percentage here describes Kraken. The input assessment covered 10,537 distinct native IDs: 10,450 inventory records and 87 bundled-only candidates. None of those metadata rows is a session probe.

## Method and interpretation

- Base: verified advertised `origin/main` and local tracking ref `d1b418f594aa0aacfd2fbec8894700e1f5d51f31`; local production worktree on `feat/live-market-reliability`. Intel MacBookPro14,1, two physical cores / four logical, 8 GiB. Production Vite assets served by the Python API, not a development server. The offline runner's process sandbox admitted a numeric-loopback connection and rejected non-loopback IP connect locally with `EPERM`. Controlled inputs are authored, not a retained dump of Kraken.
- The controlled socket exercises the production decoder, CRC reducer, supervisor, registry, document queue, capture writer and replay. Subscription history and heartbeats cannot start the live tape. A quiet channel's age is not zero volume. A fresh CRC-valid epoch proves current native depth, never recovery of a lost prefix. Independently supplied price candles cannot repair tape, Paper or stored evidence.
- Availability uses scheduled one-second bins, including setup and incidents, not elapsed time since first success. A successful poll establishes a sampled cut, not continuous observation within the second. The prespecified full one-minute joint window and its partial tail are separate. The injected fault profile is not a nominal four-hour or rotation test.
- Keep clocks separate: local receive → native validation, sampled analytical queue wait, browser receive → second-animation-frame paint opportunity, and selection → *poll observing* a valid book measure different populations. No exchange-to-screen or GPU-completion inference. Raw highwaters count queued frames; document analytical accounting includes in-flight deliveries. Capture size includes indexes and checkpoints. Self-process RSS is separate from Chromium's post-GC JS heap.

## Independent review and adverse evidence

Independent source reviews covered replay semantics, quantitative readiness, acquisition scope, native owner/cancellation ordering, recording reconciliation and trader workflows. Initial holds led to explicit regressions: a duplicate print after inactivity; a peer failure leaking into primary-only studies; overclaiming the horizon of a forming candle; a hot peer join missing its first update; Paper using departed or failed peer depth; a recorder restart outrunning a provider refusal; and a provisional recording row incorrectly confirming Start. A later review distinguished exact in-flight release boundaries, a denial followed by a sibling timeout, and attributing two recoveries to the same observation. The tests exercise those boundaries rather than treating shared reducer parity as an independent oracle.

The Binance control is deliberately independent of the Kraken exercise. An authored clean/loss pair goes through both bridge orderings, invalid withholding, raw and normalized replay, seek and served replay. It asserts synchronized *new* prices and sequence **and** the history bit, not just agreement between two readers. Affected legacy derived checkpoints reject or recompute from immutable inputs; old recording bytes are not rewritten. Explicitly starting a new capture is not carrying the old capture's loss forward.

The first instrumented 70-second run **failed**. It returned 36/70 eligible book bins, 40/70 trade bins and 33/70 joint bins; the collector wrongly missed setup bins and treated a poll straddling a bin edge as proof against otherwise observed cuts. The sandbox refused its `ps` child process, so that run has no per-cycle current-RSS result. Its percentages are retained as adverse instrumentation evidence, not estimates of effectiveness. The first controlled Chromium pass completed 20 exact attempts at each width but failed its independent workflow at desktop Diagnostics and narrow Tape. Neither run is counted as a passing qualification.

## Native fault exercise — passing controlled run

**20/20 lifecycle cases; zero unexpected refusals, substitutions or timeouts.** Each opened the exact primary, selected or deliberately refused the requested candidate, checked an unsupported interval and closed its owner. All 20 primaries produced a two-sided CRC-valid book; eight candidate selections succeeded (verified or explicitly streaming-only), twelve were correctly refused. Eight restores were required and all eight succeeded. The other twelve did not need restoring. Verified metadata is not required to *attempt* a permitted candidate or sufficient to trade it.

The separate **70 scheduled seconds** included cold admission, explicitly adding one authored ETH comparator, capture boundaries, book silence, wrong CRC, transport close, peer failure and required-frame loss. Every second had at least one attributable cut. Book: **53/70 (75.7%)**; genuine tape: **65/70 (92.9%)**; joint: **53/70 (75.7%)**. **0/1** prespecified full one-minute joint intervals qualified; the last ten seconds were not a second interval. The fault exercise passed its withholding/recovery contract; this workload **did not** pass a 90% matched-minute flow gate. It is not the 99% nominal four-hour/day profile.

The setup OHLC request and the independent request during book staleness each returned the requested **20 authored one-minute bars** for the exact BTC/USD instrument: 19 time-closed, one forming, base volume, exchange UTC. Both pages reported **limited, recent-only, partial** coverage; neither implies complete venue history or signed trade flow. No archive objects or 1,440-row day were commissioned under Plan B.

Across the fault profile and its lifecycle cycles, the harness counted **90 in-memory socket attempts, two authored candle requests, 1,652 authored input frames and 338,159 B** (including controls and forced offers). These counts describe test inputs; **none reached Kraken**. They are not charged against, or evidence of enforcement for, a live acquisition grant.

| Local population (milliseconds; nearest rank) | n | p50 | p95 | p99 | Max |
|---|---:|---:|---:|---:|---:|
| Exact BTC/USD selection → first poll with valid native book | 20 | 271.82 | 292.86 | 295.60 | 295.60 |
| Accepted candidate → first valid-book poll | 8 | 269.72 | 283.76 | 283.76 | 283.76 |
| Restore → first valid-book poll | 8 | 271.45 | 310.30 | 310.30 | 310.30 |
| BTC/USD native receive → CRC validation | 240 | 1.16 | 4.29 | 9.42 | 20.97 |
| Analytical queue wait, sampled changing last-value gauge | 664 | 0.24 | 4.65 | 12.76 | 68.44 |

No counted recovery shares another fault's restoration window. A new qualifying observation after restoration took **0.270 s** for held BTC depth, **0.327 s** after checksum rejection, **0.265 s** after BTC disconnect, **0.598 s** after the optional ETH outage and **0.349 s** after the required BTC drop. These require same-clock post-restoration native depth and an actual print. The later valid book after loss still says capture incomplete.

| Queue | Nominal highwater count / bound | Nominal highwater bytes / bound | At clean finalization |
|---|---:|---:|---|
| BTC book raw input | 1 / 512 | 1,384 / 67,108,864 | No required loss |
| Document analytical, including in flight | 6 / 256 | 84,507 / 134,217,728 | Same peaks; zero overflow |
| Independent recording writer | 6 / 4,096 | 24,805 / 134,217,728 | Same peaks; finalized |

The **deliberate** 513-offer burst instead reached 512 raw queue slots; the affected recording sealed **incomplete**, with no replay source. The earlier structurally complete recording had **371 raw frames, 384 deliveries/events, 25 checkpoints, 36 declared files**. Raw and normalized state hashes agreed; checkpoint seek and copied-envelope restore agreed. Structural integrity does not erase disclosed source discontinuities.

For the complete capture, **632,896 B** in the session, **653,800 B** including its full envelope, over **52.86 s**: **44.52 MB/hour at this authored rate only**. Seal: **0.504 s**; offline replay verification: **1.453 s**. Backend, authored source and in-process driver together: **24.58% of one core** mean, **176,885,760 B** peak RSS. Current RSS after the 20 closed cycles ranged **173,342,720–173,830,144 B**, with nine decreases; not proof of leak freedom. Final owners, keys, sockets, orphan leases and live writers: zero. Synthetic connection attempts over repeated cycles are **not** provider connections.

Two intermediate runs each left startup second 2 unobserved and failed rather than backfilling it. A cold-prefix trace measured a frame GET waiting **1.729 s** to perform **0.001 s** of encoding while independent recorder creation occupied the catalog worker for **1.817 s**. Capture preparation/readback and demo preparation no longer monopolize that worker. A held-disk test requires actual frame HTTP and catalog responses before releasing the disk hold. A slow response can be attributed to an earlier bin only when its native evaluation time is independently recoverable on the registry clock, within its own request interval.

## Browser and trader workflow — controlled

Production Chromium completed **20/20** scripted switch/refusal/restore cycles at **each** width. Per width: four eligible changes, four restores, two explicitly unverified selections, and two each for denied, unsupported product, unsupported interval, suspended and outage cases. There were no timeouts, unexpected substitutions or sampled stale prior-book/bar flashes. Opening the watchlist, pinning and inspecting left the original two book/trade subscriptions at two. The ETH comparison first had to qualify both channels; breaking it did not change the BTC owner or its generation.

| One-document observation | Desktop 1,440×1,000 | Narrow 390×1,000 |
|---|---:|---:|
| Eligible UI selection → observed native readiness, p50 / p95 / p99 / max (ms; n=4 each) | 1,218 / 1,321 / 1,321 / 1,321 | 1,387 / 1,484 / 1,484 / 1,484 |
| All 20 case-and-restore durations, p50 / p95 / p99 / max (ms) | 1,298 / 3,196 / 3,462 / 3,462 | 1,233 / 2,899 / 5,092 / 5,092 |
| Native book age at first visibly stale, ineligible paint (ms; limit 6,000) | 5,179 | 5,108 |
| Restore → observed fresh epoch after checksum / disconnect / required drop (ms; one each) | 756 / 1,072 / 898 | 652 / 604 / 1,059 |
| Receive → paint opportunity, p50 / p95 / p99 / max (ms) | 54.1 / 76.2 / 76.2 / 76.2 (n=8) | 40.0 / 48.8 / 48.8 / 48.8 (n=5) |
| Post-GC JS heap over 20 reloads, min–max (decimal MB) | 9.25–10.63 | 9.13–10.49 |

The browser samples are sparse, not frame-rate guarantees or total Chromium RSS. Both widths exercised the operator's five tasks: pin/select the exact product; identify lane suppliers; see independently updated ticker candles while depth becomes stale; inspect a retained print and sampled native resting liquidity; and identify the last eligible **rolling receive-time flow window**, or why no complete interval is established. Raw scoped diagnostics opened in one action. These are automated, attended-workflow proxies, **not** the owner's five unaided answers or a trading-return test.

In the separate **one-tab + primary-only recorder** case, one Start and one owned Stop kept exactly two physical channels; the writer held independent leases. Over 2.13 s recording (7.50 s workflow), raw book/tape watermarks were 1 frame each / 1,384 and 182 B, analytical 4 deliveries / 48,809 B, writer 6 / 24,805 B. Zero required or analytical loss. Peak backend RSS 155,312,128 B, mean CPU 52.41% of one core; the separate, unforced-GC browser JS heap sample was 22,999,992 B. The 121,957 B capture contained 16 raw frames and 20 deliveries/events; raw, normalized and copied-restore state hashes matched. The surviving document observed a fresh native epoch, and all session, socket, lease and writer counts ended at zero. This short run does not commission an unattended recorder.

## Local regression and reproduction

**Final locked offline gate:** `./tools/check.sh -q --tb=short --durations=10`, Python 3.13.5, Node 22.22.0 and npm 10.9.4. **3,230 non-network Python tests and 556 frontend tests passed.** Ruff lint/format (168 files), mypy (72 sources), ESLint, TypeScript and the Vite production build passed. One Starlette/httpx deprecation warning and the existing bundler advisories remain. Baseline: 2,965 Python, 519 frontend and 185 passing Chromium scenarios with three live-only skips.

**Complete final Chromium gate:** 202 collected, **199 passed, 0 failed, 3 existing live-only skips**, one worker, zero retries, 25.3 minutes. The skipped cases require actual live recording, explicitly enabled network startup, and provider streaming-only selection. None was reclassified as a controlled pass. The ordinary backend's session registry was empty before shutdown.

Earlier full Chromium runs were **154 passed / 39 failed / 3 skipped** and **193 / 6 / 3**. They exposed real startup/recovery and presentation problems as well as outdated test assumptions (e.g. filling an entire depth bucket after one sample), timing witnesses and cold socket replacement. The initial all-process macOS sandbox also intermittently denied **loopback** connects. Final isolation kept upstream-capable Python processes kernel-sandboxed; the Node driver rejected non-loopback TCP before DNS, and Chromium sent non-loopback URLs only to a local rejecting listener with external DNS disabled. A reserved nonlocal hostname returned that listener's 403; this was not a provider proxy. An intermediate native run also missed a trusted local TLS receipt; all three trust/hostname cases passed immediately in isolation without changing TLS or the deadline.

Final application source SHA-256: `228b19e252e5e22628df5d9a157da7785918b4553a6638de38b1476c4909f4b6`. This is **not a Git commit**: hash the sorted repo-relative paths (UTF-8, NUL, then raw SHA-256 of each file) for the 219 `.py/.ts/.tsx/.css/.json` files under `src/workstation`, `src/market_intelligence` and `frontend/src`, excluding `*.test.ts`. All four served JS/CSS files matched the on-disk build. Final production application chunk `App--yeDLuyb.js`: `e53308f30b2d04bd72507c8ac9b073c82f5764287d4ee486db8b82740d401667`.

The independent technical and quantitative reviewers cleared the previously held lifecycle, provider-policy, capture-identity and recovery-attribution cases after correction. The 16 real RecorderBinding attach/detach interleavings used **authored** native responses, not exchange refusals. No reviewer promoted Kraken to live-ready or certified trading returns.

An operator-surface inspection opened the actual controlled BTC/USD desk at **1,440×900** and **390×844**. Document widths matched both viewports; the price plots measured **1,022.5×210.6** and **378×300** CSS pixels, respectively. The desktop showed ticker, book and tape together; the narrow layout uses explicit Book/Tape tabs and locally scrollable horizon readouts. The bounded book now says why it is partial instead of suggesting that an unrelated operation is unconfirmed. No screenshots or capture payloads are published.

To reproduce the **headless controlled profile** after [local setup](README.md), use a fresh absent private leaf:

```sh
"$PYTHON" -m tools.pr10_controlled --measure --state-dir "$PRIVATE/measurement" \
  >"$PRIVATE/measurement-output.json"
```

It refuses non-loopback connections. The CLI preserves `measurement.json`, including unsuccessful attempts, under its own private state directory. For the controlled Chromium cases, set `UV_PROJECT_ENVIRONMENT` to the existing locked environment and run `npm --prefix frontend run test:e2e -- live-reliability.spec.ts` against the built production assets. Leave `PLAYWRIGHT_RECORDING_SOURCE_ID` unset. Neither is authorization to start an ordinary network backend.
