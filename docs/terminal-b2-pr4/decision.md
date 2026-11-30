# PR 4 — Capture, shared replay and contextual investigation

## Status and authority

This is the PR 4 product-direction contract against qualified baseline `3cc9977`. It specifies presentation and interaction boundaries, not implemented behavior, production acceptance or permission to expand runtime scope. PR 3's analytical contract remains in force. This assignment changes documentation only.

The LOCAL-ONLY B.2 `decision.md`, `evidence/capture.jpg` and `evidence/historical-docket.jpg` were inspected at pin `ce9e5a91f2`; their working-copy contents matched the pinned Git objects. They are historical synthetic design references, not production recordings or proof of current controls. No private checkout paths or runtime identities are reproduced here.

**Direction:** make Capture & Replay a compact recording library with explicit source admission; retain one shared replay transport; offer a contextual, optional event docket; return to existing analytical surfaces without silently loading, seeking or changing the user's lens. Do not add a permanent Market toolbar, event column or order ticket.

## What the references establish—and do not

| Reference | Product lesson | Boundary |
|---|---|---|
| B.2 decision | Separate opening Capture, admitting a recording and seeking to a delivery. Keep observation as-of distinct from the source frontier. | An inspected event or price is not a replay command. Neither theme adoption nor new financial capability follows from this document. |
| Capture raster | A short library places integrity and explicit Load next to each entry; transport is visually distinct. Metadata can describe an interrupted recording without making it replayable. | The authored complete/interrupted specimens, delivery totals and initial loaded prefix are not production defaults. Do not copy specimen rows or invent recording completeness. |
| Historical-docket raster | An open contextual docket sits beside the chart and can close. Historical selection and current admission remain visible; opening the capture catalog explicitly promises no delivery change. | The synthetic example selects an older observation while current admission remains later. Its event names and narrative are not native event detection, and its large open column is not a permanent grid requirement. |

The raster's generic healthy badge is not a model for production readiness. Connection, book observation, trade observation, metadata verification, channel continuity and financial eligibility remain separate. The image reader downscaled the references; these observations establish neither native-size geometry nor accessibility or timing results.

## Baseline owners to retain

- [`Terminal.tsx`](../../frontend/src/orderflow/components/Terminal.tsx) retains the Market session and precision providers, shared analytical grid, task page host, native tools and session band. Market and Microstructure share the analytical workspace; Capture does not get another provider or chart application. Task navigation focuses the destination before opening an existing control.
- [`commands.ts`](../../frontend/src/navigation/commands.ts) is explicitly navigation-only. Its Capture aliases find a destination; view commands enter an analytical destination when necessary. A query is not interpreted as an operational command, instrument identity or file path. There is no current docket command to portray as already delivered.
- [`NativeControls.tsx`](../../frontend/src/integration/NativeControls.tsx) owns the Capture page and shared session controls. The page currently describes the shared replay controls rather than owning another transport. [`ReplayControls`](../../frontend/src/integration/NativeWidgets.tsx) supplies Play, Pause, Step, Reset, Speed and exact Delivery seek.
- [`NativeRecording.tsx`](../../frontend/src/integration/NativeRecording.tsx) owns recording listing, capture scope, ownership, Start/Stop and the existing explicit Replay recording action. A listed entry is replayable through its corresponding ready catalog source, not because its label sounds complete. Source admission continues through `selectSource` in [`NativeContext.tsx`](../../frontend/src/integration/NativeContext.tsx).
- [`NativeCharts.tsx`](../../frontend/src/integration/NativeCharts.tsx) owns lens composition, chart/sidecar visibility, fenced selection and focus restoration. The existing [`NativeTools`](../../frontend/src/integration/NativeTools.tsx) workflow inspector is not an event docket or the PR 3 exact measurement inspector; none should silently replace another.

## 1. Compact library, explicit load

Capture & Replay is a task page, not a new permanent analytical header. Its primary content is a compact library with readable rows: recording label, native status/reasons, reported scope, and an unmistakable load action. Expand a row for instruments, channels and provenance rather than repeating long audit text in every row. Do not shrink financial type to fit more explanation. Show only native metadata actually supplied; unknown counts, times or completeness are unknown, not zero or fabricated summaries.

Keep three concepts visible and distinct:

1. **Library metadata:** what recordings are listed and what the catalog says is available.
2. **Active capture ownership:** whether this session owns a recording operation, including uncertainty.
3. **Admitted playback source:** what the terminal is actually using, with its current replay state when available.

Selecting or expanding a library row does not load it. An explicit **Load recording** action means the existing source-selection operation; it does not mean Play, Reset, seek to an event, or start recording. The baseline label is Replay recording; any clearer presentation label must retain that operation and its readiness/busy guards. Show pending/error truthfully and report success from the native session, not from a highlighted row. Opening Capture or refreshing its library never auto-selects the first available recording or substitutes the demo.

Non-ready entries remain inspectable metadata with their native reasons and no enabled load action. Preserve distinct loading, empty, listing-failure and stale/unconfirmed ownership states. A catalog failure must not imply an empty library or erase a retained session. Do not add import, upload, file discovery, delete or repair operations under the name “library.”

Retain capture Start/Stop and scope controls without letting them compete with the library. Recording requires the existing connected public-live conditions. Stop targets only this session's confirmed ownership; an uncertain Stop is not automatically retried. Task navigation does not stop capture or change its captured keys. Playback provenance is not active capture ownership. Ordinary listing remains gated to visible Capture; the existing ambiguous-Stop settlement exception is not removed for visual tidiness.

## 2. One shared transport

Keep one operative transport in the existing shared session-band ownership. The Capture page may show a concise source/cursor summary and direct the user to that transport; it must not mount a second independently editable seek form, playback state machine or controller. A compact arrangement may improve the existing band, but may not stack another persistent transport toolbar above Market.

Preserve Play, Pause, one-delivery Step, Reset, the existing speed choices and explicit exact-delivery submission. Busy, disconnected, seeking and unavailable replay states retain their existing guards. A live source is plainly live with replay unavailable; unavailable replay state is not a zero-delivery success. Typing a delivery target is not seeking until submitted. Cursor and total displays come from the native frame, not from optimistic browser progress.

Never copy the specimen's load-at-first-delivery behavior as a production rule. Native source admission and replay responses determine the resulting prefix. An actual backward seek removes later admissible evidence through the existing native fences; presenting a previous chart observation does not. Replay pause, pane freeze, follow, fit and recenter remain different operations.

## 3. Optional contextual docket

The docket is an investigation surface opened deliberately from an existing contextual analytical control or navigation affordance. It is closed by default, closable without changing the source or cursor, and consumes no permanent column or new grid slot. When open, it must coexist with readable analytical evidence; at constrained widths use a deliberate contextual presentation rather than silently displacing the native touch or shrinking numeric type. Preserve access to the current lens and exact measurement detail.

A docket row may summarize only existing native evidence with a defensible reference: its scope, observation time/clock, available delivery association, coverage and missing/unknown status. Do not invent an event feed, a durable annotation store, inferred participant intent or synthetic burst detectors to populate it. Distinguish “no matching evidence” from unavailable/unsupported evidence. Unsupported event references must not become decorative enabled actions.

Keep these actions separate:

- **Inspect observation:** select supported historical evidence in the appropriate existing analytical surface. Keep the current source frontier visible. This does not seek replay or imply the current book/tape is historical.
- **Open Capture & Replay:** navigate to the library without loading a recording, changing admission or stopping a capture.
- **Seek to delivery:** an explicit replay operation only when the current native source and exact delivery mapping support it. If no supported mapping exists, explain that and retain the ordinary shared exact-delivery transport; do not guess a delivery from a timestamp, candle index or nearest visible mark.

Keep docket selection/open state transient and fenced to its evidence. A source, session, generation, identity or incompatible clock change must not leave a previous event presented as current. Opening, resizing, closing or focusing the docket is never an acknowledgment of an incident, permission to thaw a pane, or a financial action.

## 4. Honest analytical handoff

Navigation back to Market or Microstructure is presentation-only. Preserve the existing lens choice, layout, side-evidence choice and eligible frozen observations. New-user Price/Resting defaults apply only where no restored or explicit choice exists; returning from Capture must not reapply them. Do not automatically fit, recenter, change candle interval, enable an overlay or restore a removed chart slot.

An explicit **load** is different: it goes through the existing provider's source-change and reset rules. Do not promise to retain old-source ranges, measurements or frozen pixels as eligible across a new source fence. The resulting analytical surface must show the native result, including empty, loading or unavailable evidence, without carrying a prior recording's event into the new session.

For an inspection handoff, distinguish selected observation as-of, successfully presented chart evidence, current delivered frontier and independently frozen sidecar provenance. Native book/tape remain exact selected-primary evidence, never an aggregate display cohort. The display Footprint, native footprint and other native lenses remain separately identified. Source-compatible timestamps alone do not establish clock or prefix compatibility; exchange-time public candles must not masquerade as delivered replay history.

A historical inspection is not evidence of what was available at a real earlier replay prefix. Current native touch may legitimately be later than the selected observation. A genuine seek must invalidate later evidence consistently. Missing depth is not zero depth; unknown aggressors remain unknown; decimal prices, quantities and delivery ordinals stay exact at their existing request and inspection boundaries. No browser-derived paper input or trading recommendation follows from a selected event.

## Preservation contract

- **Providers and lifetime:** keep the existing Native provider/useTerminal authority, Market session bridge and one document-owned session. Do not remount them for destinations or create another replay/recording owner. Hidden analytical work retains existing visibility/query/paint gates.
- **Grid:** retain all eight panel identities: `chart`, `orderBook`, `obi`, `timeSales`, `cvd`, `volumeZ`, `volatility`, `depthOfMarket`. Retain the five grid presets: Order flow, Price focus, Liquidity, Volatility and Execution. The docket is not a ninth slot. Source: [`grid/layout.ts`](../../frontend/src/grid/layout.ts).
- **Appearance:** retain all six theme identities, `dark`, `light`, `forest`, `futuristic`, `dark-dull`, `light-dull`, and their existing mappings. No seventh theme or new default/theme migration. Source: [`theme.ts`](../../frontend/src/orderflow/lib/theme.ts).
- **PR 3:** retain Price, Resting, Executed, display Footprint, native footprint, Liquidity & flow and Native book & tape access; exact measurement and inspector; native spread eligibility; independently frozen sidecars; display-only precision; compatible-overlay and clock rules. Docket summaries cannot replace exact measurement or reinterpret observed native quantities. See the [PR 3 decision](../terminal-b2-pr3/decision.md).
- **Preferences:** retain workspace schema v2, UI-preferences v3, their existing keys, legacy slots, migration/error behavior and named-layout boundaries. No replay cursor, capture ownership, docket state or library selection is added to persisted layouts. Restored choices win; explicit existing actions retain their established scope. Sources: [`workspace.ts`](../../frontend/src/workspace.ts), [`uiStore.ts`](../../frontend/src/orderflow/lib/store/uiStore.ts), [`AnalyticalPrecision.tsx`](../../frontend/src/integration/AnalyticalPrecision.tsx).
- **Focus:** retain destination-stage focus before control dispatch, visible keyboard focus and existing chart focus/maximize behavior. Opening a contextual surface must provide reachable labelled controls; closing returns to a still-visible invoker or the appropriate stage fallback. Never focus hidden analytical content from Capture or steal focus on library refresh. Focus restoration is not replay or selection restoration.

## Scope and rejection rules

PR 4 covers Capture/library presentation, explicit load affordance, shared transport presentation, contextual investigation and truthful analytical handoff on existing native capabilities. It does not authorize a backend/API/schema change, new data collection, static-study controller import, new capture format, automatic repair, new event engine, paper/ledger economics, Research redesign or System telemetry redesign.

Reject a proposal or later implementation that:

- makes destination navigation, directory search, row inspection or chart selection silently load, play, reset, seek, record or stop;
- duplicates transport/provider ownership or turns the docket into a permanent Market column/header;
- treats a listed recording as admitted data, a playback source as an owned capture, or a recovered connection as restored history;
- hides native reasons to show an attractive “ready” state, invents a source/event/delivery mapping, or copies synthetic specimens into production;
- resets user layouts/preferences or PR 3 choices to make the new page appear correct;
- removes exact measurement, unknown/missing evidence, independent freezes, keyboard access or source/prefix boundaries;
- claims financial, operational or production acceptance from these design references.

If existing evidence cannot support a particular docket action, retain an honest unavailable explanation and the supported inspection/navigation path. A new native event capability requires explicit separate scope; it is not silently supplied by presentation code or represented as completed.

## Evidence limit

This record is grounded in static source, the retained PR 3 contract and the three pinned LOCAL-ONLY references. No application runtime, browser interaction, network request, user-data gathering, test, build, lint, formatter, gate, commit or approval action was performed. Future implementation review must establish explicit-operation boundaries, native fences, readable composition and focus behavior on the actual application; this document reports no such pass.

## Integration decision

Keep native ownership above navigation. The implementation relocates the single transport's DOM on Capture while retaining its state owner. It moves one event docket between the Capture investigation bench and the optional analytical region; it does not allocate another chart/grid slot. Width, open state, row selection, filters and preview are transient. The native market-data bridge exposes a small accepted-admission observation to its existing store, not another polling pipeline or preference field. A bounded set of singleton reads was chosen over a bulk interval precisely because the native bulk result drops per-event delivery. No event index, backend API, durable schema or financial engine was added.
