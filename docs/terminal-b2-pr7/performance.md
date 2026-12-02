# Does changing desks cost more?

**No speedup or sustained-memory claim.** On the same machine, 12 instrumented destination arrivals had a median of **98.6 ms on qualified main and 100.5 ms on the final presentation**. The four transferred production chunks grew by 11,549 bytes. The stronger result is behavioral: leaving analytics for System did not keep the analytical panes querying in the observed window. The ordinary market-data bridge continued working.

## Matched protocol

[Collector](../../tools/measure_pr7_workstation.mjs) SHA-256 `bbc552f08e0e8a795edfd7578f8cdbbbda3cafd7a2db29f68d609a9695a34abd`. One run against each independently served build, sequentially, before the final gate and media workloads. Intel macOS 13.7.8, Playwright 1.58.1 / Chromium 145.0.7632.6; fresh isolated 1440×1000 DPR1 Graphite document, cache disabled by identical routing. Same ready synthetic demo, paused admission, instrument and selection; separate decoded owners. The checkout, served assets and [verification](verification.md) identify the comparison. Neither server had other native sessions.

Two circuits in the same document: Market → Microstructure → Capture & Replay → Simulation → Research → System. Outer timing starts **before the real navigation click** and ends after the matching destination becomes visible and two animation-frame callbacks execute. It includes the automation/browser scheduling and actionability wait. The second measurement adds a deliberate 120 ms settle opportunity and another frame pair. Neither is chart-data readiness, GPU completion, exchange latency nor the interactivity of a human-operated live desk.

| Observation | Qualified main | Final candidate |
|---|---:|---:|
| Click → two-frame opportunity, min / median / max, ms (12) | 81.7 / 98.6 / 180.7 | 82.7 / 100.5 / 128.9 |
| Including settle opportunity, median, ms (12) | 237.8 | 238.2 |
| Four JS/CSS chunks, CDP encoded transfer bytes | 1,250,445 | 1,261,994 |
| CDP JS heap used, before → after second circuit, bytes¹ | 14,354,196 → 20,308,144 | 14,431,072 → 18,471,212 |
| CDP Nodes, before → after second circuit¹ | 4,143 → 5,539 | 4,150 → 4,548 |
| CDP event listeners, before → after second circuit¹ | 2,083 → 4,177 | 2,083 → 1,923 |

¹ Start of the first circuit to end of the second; no forced GC. Nodes/listeners include browser and instrumentation populations, not a census of current mounted React controls. One pair of short, non-randomized runs cannot establish a leak, its absence, a significant performance change or capacity headroom. No queue caps, render tick rates or timeout settings were altered. Encoded transfer bytes are CDP network observations, not Vite's theoretical gzip sizes.

## Resource ownership, not an idle-CPU estimate

Both builds recorded the same request counts in the following bounded windows. Counts are **browser request starts**, not server completions. Windows target 1,500 ms; actual visible-Market windows were 1,522/1,543 ms, System 1,504/1,504 ms, active navigation 1,503/1,501 ms (main/candidate).

| Population | Observed on each build |
|---|---|
| Paused Market, visible | 9 market-data POSTs, 2 ladder POSTs. Paused replay does not mean zero observations. |
| System, document visible, analytical panes hidden | 9 market-data POSTs, one sources GET, one instruments GET; **0 visualization/ACK/ladder/candles**. No System workflow read initiated. |
| Real Market → Microstructure navigation | 9 market-data, 2 visualization, 2 visualization ACK, 2 ladder POSTs. The new pane has its own work; a navigation sample is not an idle sample. |
| Actual background document | Unmeasured. Bringing another headless tab forward did not make `document.visibilityState` hidden on either run. The ordinary Chromium suite separately exercises the application’s visibility handler. |
| Owner disposal | Each populated document closed. The same running registry was empty after closure on both builds; the measurement tool issued no cleanup DELETE. This is not writer-release, restart or OS memory reclamation evidence. |

**Reproduce:** serve the separately built qualified base and candidate on distinct numeric-loopback ports with fresh private state and no `--network` or capture. Run `node tools/measure_pr7_workstation.mjs --base "$BASE" --output "$NEW_PRIVATE_DIR" --mode measure` once per build; use a new output directory for every attempt. Compare only like browser/protocol/selection/paused-cursor records. Use `--mode matrix` separately for the responsive tour. Do not compare the screenshot workload to the quiet timing run or infer venue/capture throughput from either.
