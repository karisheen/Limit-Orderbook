# PR6 — scoped System evidence workbench

## Boundary and rationale

Qualified starting point: `999eb89b10a780a7d30c11f588dd3946dce4a3fa`. This slice implements the [R8 direction](../terminal-b2-pr1/decision.md#eight-owner-refinements-retained-for-later-approval): diagnostics use native facts with explicit populations, clocks and unavailable states. The earlier PR1 milestone table remains a historical authorization boundary, not evidence that later work was already approved then.

System is one workbench with **Overview**, **Channels** and **Timing**, not an exchange-health dashboard. Overview puts incident triage and workflow frontiers together; Channels separates shared ingestion subscriptions from the selected market; Timing explains the latest local measurements rather than manufacturing a performance score. Desktop can use adjacent evidence sections; mobile presents the same named views and evidence in a stacked reading order. This is the intended responsive composition, not a claim of completed viewport, keyboard or assistive-technology qualification.

**Read workflow evidence** is deliberate and bounded. Its permitted reads do not change the ledger: Paper inspection is restricted to **demo/replay**. Native live `/paper/query` can advance accounting time, settle funding or freeze the run; it is not a generally side-effect-free read. System therefore refuses live Paper queries even on this explicit action, explains that current live-ledger evidence is unavailable here, and routes inspection to **Simulation** without querying on the operator's behalf. There is no ledger workaround or new backend DTO.

The action does not start background financial/capture polling or mount a second Paper or recording owner. Native frames continue through the existing terminal owner. The [field and lifetime reference](contracts.md) distinguishes ongoing frame evidence from an explicitly requested workflow snapshot. Opening System, switching views or inspecting a disclosure does not admit historical replay, configure Paper, submit orders, start/stop capture or write a journal entry.

## Authority, not a second architecture

There are **no architecture or backend changes** in this slice. The existing NativeProvider/useTerminal document session, shared native subscription registry, replay owner, chart owners, capture writer and Python accounting remain authoritative. No new provider, native instrumentation, API, queue capacity, timeout, preference store, polling loop, recovery policy or chart query on System is introduced. Existing layer eligibility and session/generation/source/instrument/clock fences remain in force.

A source descriptor, selected book, trade observation, shared subscription, client analytical queue, frame ACK and accounting snapshot describe different populations. They must not become one green status. Native numbers may be zero; absent observations remain unavailable. Counters are not rates, latest durations are not averages, and a retained sample is not a current-state guarantee. Provider availability is explicitly provider-wide, not selected-channel failure. A recording source flag describes playback provenance, not an active recorder.

Named inspection/navigation actions expose existing controls; they do not change the ledger. **Reconnect** is different: it is an explicit terminal lifecycle action that creates an independent session, not accounting recovery or restoration of an earlier cursor. Source reselection establishes new observed history; it cannot fill a gap. Any deliberate replay reconstruction, run configuration/resume or capture mutation stays in its existing workflow with its existing authority and ambiguity handling.

## Financial continuity carried forward

The [PR5 continuity case](../terminal-b2-pr5/accounting.md) admitted market **D882** while accounting stayed at **D874**, with `observation_gap` and `paper_frozen`. It used the original 1,744-delivery PR3 recording and entered at D582. It is not the separate D1672/1744 visual seek case. Market progress and recovered book transport did not settle the missing interval or thaw accounting. System must preserve both frontiers and native reasons, not merge them into a recovery verdict.

In that recorded population, Hyperliquid book/trade loss is at D875/D876; D882 is the first later **book snapshot**, not both channels recovered. The first later trade is D884. Separately, Coinbase loss is D583/D584, with the later book snapshot at D590 and first later trade at D592. Channel-specific evidence must not be collapsed into a venue-wide recovery label.

The retained accounting source clock belongs to that prefix. PR5's corrected oracle derived its wall clock only from an already admitted matching-clock anchor; System does not repeat that calculation, substitute browser time or reconcile money. A later explicit native reconstruction/new run is a separate observation, not permission to relabel the frozen receipt.

## Limitations and disposition

- Demo/replay frames do not carry live ingestion observations. Empty ingestion cannot certify zero loss or healthy live channels.
- Latest native processing fields are not distributions, CPU/GPU utilization, throughput, FPS or exchange-to-screen latency. There is no added performance history or inferred capacity headroom.
- Hidden chart panes retain their existing pane-owned evidence and stop chart work; System does not query or repaint a chart to manufacture freshness. Timing additionally exposes at most one passive LAST paint receipt per existing heatmap/flow pane, retained in the existing provider even across a scope change but explicitly historical, never current chart authority. Provider/document disposal drops these receipts.
- Workflow reads are snapshots, not an atomic cross-workflow transaction or continuous monitor. Declared capture channels do not prove delivered per-channel coverage. Bounded financial windows do not prove complete ledger history.
- [Earlier adverse observations](negative-outcomes.md) retain their original uncertainty. No repeated broad failure hunt, retrospective diagnosis, retry workaround or deadline extension is part of this slice.

This document records implementation intent and operator boundaries, not an executed gate, browser capture, independent review, owner acceptance, performance improvement or release decision. No tests, gates, formatters, runtime starts, live contact or external network access were performed to author these documents. Publication, live access and release remain separate decisions. A presentation rollback cannot undo durable accounting/capture effects, delete history, restore old money or safely repeat an ambiguous mutation.
