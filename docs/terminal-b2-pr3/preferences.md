# PR3 preference precedence, directory and session contract

## Scope and decision

This document records the source audit and PR3 persistence/directory implementation contract. Audit baseline: `718afbc4d06bca50dea1cde67e286b896935f315`. The approved [PR3 decision](decision.md) authorizes Price-first Market and Resting-first Microstructure only where no restored or explicit analytical choice exists. Design authority also includes the read-only `docs/terminal-redesign/roadmap.md` PR3 and `b2/compatibility.md` at `ce9e5a91f2`; these describe presentation, not reusable renderer, fixture, economics or persistence code.

**Contract:** compose PR3 inside the existing native chart/display owners. Restore existing values before deriving presentation. Keep workspace payload v2, UI-store envelope v3 and four-slot migration unchanged. The existing optional `nativeView` stays omitted until there is a valid restored or explicit choice; it is not a new provenance field. New presentation-only disclosure/focus/lens state that has no exact existing preference meaning stays component-local. Do not add a key, version, store, schema field, persistent provenance flag, reset or cleanup migration. Keep the four established chart views; `PresentationView` adds safe Resting, Executed and Native footprint requests without expanding the persisted enum.

No builds, tests, lint, formatters, gates, services, browser sessions or network feeds were run. The test references below are inspected assertions, not passing receipts. TypeScript language-server navigation was attempted but no configured server executable was available; the audit followed the actual import paths and source instead.

## Inspected ownership boundaries

- `frontend/src/workspace.ts`: defaults, validation, restoration, source precedence, anonymous slots, named layouts, debounced/pagehide writes.
- `frontend/src/integration/NativeContext.tsx`: sole native owner, preference bridge, exact metadata selection and source/session/selection reset effects.
- `frontend/src/integration/nativeWorkspace.ts`: metadata scope/evidence, pane/view mapping, recording ownership helpers; no persistence.
- `frontend/src/navigation/commands.ts`, `FunctionDirectory.tsx`, `frontend/src/orderflow/components/Terminal.tsx`: safe directory catalog, component-local destination/request state, control dispatch, manual UI hydration.
- `frontend/src/orderflow/lib/store/uiStore.ts`: v3 partialization, additive migration and partial validation. Installed `frontend/node_modules/zustand/middleware.js` was inspected solely to distinguish hydration writes and failure behavior; it is not a new dependency or a production source modification.
- `frontend/src/grid/layout.ts`, `GridWorkspace.tsx`: geometry validation, legacy visibility import, five preset actions and explicit named-layout controls.
- `frontend/src/integration/NativeCharts.tsx`, `NativeControls.tsx`, `NativePanels.tsx`, `frontend/src/orderflow/components/TopBar.tsx`: pane/view actions and control consumers.
- `frontend/src/App.tsx`, `useTerminal.ts`, `frontend/src/orderflow/lib/session/SessionContext.tsx`: provider lifetime and native lifecycle. The display provider is not a second native session owner.
- Tests cited below, including the relevant portions of `workspace.spec.ts`, `shell-frame.spec.ts`, `unified-shell.spec.ts` and `task-navigation.spec.ts`.

Renderer-specific receive/exchange-clock and delivered-prefix admission implementations are outside this audit. The provider's identity fence must not be advertised as a replacement for those independent checks.

## Exact persistence inventory

### Workspace: `limit-orderbook.workspace.v1`, payload `version: 2`

`validatePreferences` accepts input versions 1 and 2 and emits v2. The key's `v1` suffix is not the payload version. The following are all declared serialized workspace fields; extra input fields are dropped by validation.

| Fields | Valid form / baseline fallback |
|---|---|
| `version` | `2` |
| `source`, `sourceExplicit`, `instrument` | `null` or `{mode: demo|replay|live, id: string}`; ID nonempty and at most 512 characters; instrument string at most 512, default empty. Explicit defaults false; legacy non-demo with omitted explicit flag becomes explicit. |
| `priceChart` | `{source: auto|session_trades|venue_ohlcv, scale: linear|log, autoScale: boolean, rightOffset: number, positioning: boolean}`. Defaults `auto`, `linear`, `true`, `5`, `false`; finite offset clamps to 0–50. |
| `grid` | `{cells: [{id,x,y,w,h}]}`; schema and fallback below. |
| `layouts` | Array of `{name, settings}`; exact settings whitelist below, default empty. |
| `desktopView`, `nativeView`, `candleInterval` | `price|orderflow` (default `price`); optional `footprint|price|orderflow|book` (absent when unchosen); interval default `1h`. Valid restored native views, including historically auto-serialized `footprint`, win. Otherwise legacy `desktopView: orderflow` is explicit; default-valued `price` alone is not. Accepted intervals: `1m`, `3m`, `5m`, `15m`, `30m`, `1h`, `2h`, `4h`, `6h`, `8h`, `12h`, `1d`, `3d`, `1w`, `1M`. |
| `preset` | Legacy `balanced|analysis|ladder`, default `balanced`. This is **not** the five-current-grid-preset identifier. |
| `leftWidth`, `rightWidth`, `rightWidthMode`, `bottomHeight` | Rounded finite bounds 180–360 / 250–500 / 170–460; defaults 222 / 360 / 248. Mode `auto|manual`, default `auto`; finite legacy right width without an explicit mode becomes `manual`. |
| `leftOpen`, `rightOpen`, `bottomOpen` | Booleans, defaults false / true / false. |
| `mode` | `heatmap|candles|footprint|profile|cvd|ofi`, default `heatmap`. |
| `contrast` | Finite clamp 1e-12–1e12, default 1; preserve fixed saturation, not viewport normalization. |
| `showTrades`, `showQuotes`, `footprintOverview`, `timeZone` | true / true / false / `UTC` defaults; zone accepts `UTC|local`. |
| `priceStep`, `bucket`, `rangeSeconds` | Step defaults empty (automatic), otherwise a positive decimal/exponent string at most 128 characters, exponent at most four digits. Native buckets `1000000000|5000000000|10000000000` ns, default `1000000000`. Range seconds `6|30|60|180|300|600`, primary default 180. |
| `range`, `follow`, `followSpanNs`, `paused` | Default null / true / null / false. Range `{start_ns,end_ns}` contains 1–24 decimal digits per coordinate, canonicalized with BigInt, increasing and at most 1,800,000,000,000 ns wide. Invalid/missing range forces follow true. Follow span is a positive exact duration no greater than that limit and is retained only while following. Paused is pane freeze, not replay pause. |
| `domFrozen`, `domRows`, `priceOffset` | false / 15 / 0 defaults; rows rounded/clamped 1–100, offset rounded/clamped −10000–10000. |
| `domPriceStep`, `domUnit`, `domCumulative` | Same step grammar, empty default; `base|quote`, default `base`; cumulative false. Independent of chart grouping. |
| `secondary` | Exact nested chart fields listed below. |
| `chartSplit`, `tapeSplit` | Rounded finite bounds 30–70 / 30–75; defaults 52 / 60. |
| `links` | Exactly `{heatmap,flow,dom,tape}`, each boolean, all true by default. Cursor links are not time links. |
| `rangeLinked` | Boolean, default false. |
| `tapeRows`, `tapeSide`, `tapeFrozen` | `25|50|100`, default 50; `all|buy|sell|unknown`, default `all`; false. |

`secondary` contains exactly `mode`, `contrast`, `showTrades`, `showQuotes`, `footprintOverview`, `timeZone`, `priceStep`, `bucket`, `rangeSeconds`, `range`, `follow`, `followSpanNs`, `paused`, `priceOffset`. Defaults are `footprint`, 1, false, false, false, `UTC`, empty, `1000000000`, 6, null, true, null, false, 0. Validation forces secondary mode to `footprint` unless it is `footprint` or `candles`; it does not admit all six primary modes.

Grid cell IDs are exactly `chart`, `orderBook`, `obi`, `timeSales`, `cvd`, `volumeZ`, `volatility`, `depthOfMarket`. At most one of each survives. Validation examines at most 64 submitted cells, clamps to 12 columns and 48 rows, honors per-panel minimum sizes, relocates collisions to the first vacancy, and sorts spatial reading order. Invalid grid shape falls back to `gridPreset('balanced')`; a valid `{cells: []}` remains empty. No synthetic chart is inserted into an intentionally empty grid.

Fresh `loadPreferences()` is not identical to calling `validatePreferences(null)` directly: absent raw `grid` invokes `migrateShellGrid`, including width/height-derived proportions even with no legacy panels. At the default bottom height 248, its lower dock rows round to four; the raw balanced preset defines those lower cells with height three. Do not casually replace the loader with the validator when defining “fresh.”

### UI: `limit-orderbook.orderflow.ui-preferences`, envelope `{state, version: 3}`

Only these five top-level state fields are partialized:

| Field | Declared fields / baseline defaults |
|---|---|
| `panels` | `{volumeProfile: true, heatmap: false}`; current shell/grid panel visibility is not stored here. |
| `theme` | Default `dark-dull` (Graphite). Retain registered `dark`, `light`, `forest`, `futuristic`, `dark-dull`, `light-dull`. Design-only `graphite`/`paper` are not stored IDs. |
| `heatmap` | `{tradedVolume: false}`; this is executed/traded-volume shading, not resting depth. |
| `footprintMode` | `bidask|delta|volume`, default `bidask`. |
| `indicators` | Exact declared fields/defaults below. |

```text
vwap=true                 vwapBands=false          vwapColor=null
sessionPoc=true           valueArea=true           valueAreaPct=0.7
sessionHighLow=false      pocColor=null            imbalances=true
imbalanceRatio=3          stackedImbalances=true   stackedLevels=3
candlePoc=true            ohlcStrip=true           summaryRows=true
lastPrice=true            restingLiquidity=false  restingOpacity=0.3
restingCeiling=10          largePrints=false        largePrintMinimum=1
```

This inventory is the **declared supported shape, not a claim of complete sanitization**. UI `merge` preserves non-nullish theme/mode and spreads saved heatmap/indicator objects. Unlike workspace validation, it does not enumerate-check theme/mode, type-check all booleans, bound all numbers or remove unknown nested heatmap/indicator properties; those properties can be serialized again. Only `restingOpacity` (finite, clamped 0.05–1), `restingCeiling` (finite positive) and `largePrintMinimum` (finite nonnegative) are explicitly sanitized here. Current `panels` is reconstructed with only the two known keys. Migration accepts the persisted object additively; it is not an independent full validator.

`setPanelVisible('heatmap', value)` and `setHeatmapVisible` synchronize the two heatmap flags on interaction. Hydration merges them independently, so disagreeing saved flags must not be interpreted as proof of a fresh choice or silently normalized by a PR3 mount effect.

### Retired slots: `limit-orderbook.workspace.slots.v1`

Read-only migration input, not a new write destination. Read limit 32,768 characters; exactly the first four array positions are considered. Each v1/v2 object is validated, then source/sourceExplicit/instrument are cleared. Slots become `Workspace 1` through `Workspace 4` according to their original occupied positions. `migrateWorkspaceSlots` reconstructs grid geometry from slot width/height via `migrateShellGrid(undefined, ...)`, rather than restoring the slot's grid verbatim. The old key is not deleted.

### Exact named-layout whitelist and exclusions

`LayoutSettings` saves:

```text
grid nativeView desktopView candleInterval priceChart preset
leftWidth rightWidth rightWidthMode bottomHeight leftOpen rightOpen bottomOpen
mode contrast showTrades showQuotes footprintOverview timeZone
priceStep bucket rangeSeconds followSpanNs priceOffset
domRows domPriceStep domUnit domCumulative secondary
chartSplit tapeSplit links rangeLinked tapeRows tapeSide
```

The saved `secondary` has `range: null`, `follow: true`, `paused: false`. Primary `range`, `follow`, `paused`, `domFrozen`, `tapeFrozen` are not in the layout whitelist. Layouts also exclude source/sourceExplicit/instrument, session/cohort/cursor identity, UI-store theme/indicators/layers, and local filters/disclosures.

On load, `applyLayoutSettings` validates the whitelist and preserves current primary and secondary range/follow/paused, current DOM/tape freezes, and current `priceChart.source`, even though the snapshot contains a price-source field. Source/instrument and any live session fields remain untouched. Saved `followSpanNs`, grouping, offsets, time zone and link settings **do apply**: preserving current follow mode does not mean preserving every time-related setting. A loaded layout is therefore presentation-only but not “geometry only.”

Named snapshots pin their historical resolved view: missing/invalid `nativeView` resolves to legacy `orderflow` when selected, otherwise `footprint`, not the current destination recommendation. This applies to restored named layouts, anonymous-slot imports and direct layout application. A save command may supply `view?: ChartView` to snapshot the effective view when the current workspace has no `nativeView`; an existing explicit view wins. Saving does not turn the top-level absent choice into an explicit one. Loading a named layout does. The optional command argument adds no persisted field or layout scope.

Names are trimmed, 1–40 characters, reject ASCII controls and DEL, and are case-insensitively unique; at most 12 layouts. Validation considers only the first 12 input entries before filtering. Save rejects a duplicate rather than overwriting it. Load/rename/delete require the selected existing name. No operation restores a native session or executes replay transport.

## Restoration, writes and precedence

### Existing startup order

1. `App` mounts one `NativeProvider`. `useWorkspacePreferences` initializes synchronously with `loadPreferences`; `useTerminal` receives that initial source-selection snapshot.
2. The main raw workspace string is read with a 131,072-character parse limit. Invalid JSON is caught independently, then workspace fields are validated.
3. If the **raw parsed object lacks `grid`**, the loader reads legacy UI `state.panels` (32,768-character limit) and imports shell visibility. If it lacks `layouts`, it imports four slots. Checks are property-presence checks, not “validated value is empty” checks. Explicit empty grid/layouts suppress remigration. Even an unsupported-version object containing these properties suppresses those imports after its values default; do not describe all corrupt forms as equivalent.
4. `Terminal` manually calls UI `persist.rehydrate()` after mount. This order lets workspace restoration consume retired shell-visibility fields before v3 UI merging drops them. Preserve it.
5. Workspace writes validate and serialize the whole current preferences after 200 ms and on `pagehide`. The effect runs on initial mount too. An unchosen `nativeView` remains omitted through each write and subsequent load; recommending Price or Resting in memory must not materialize it. No runtime storage marker is added.
6. UI setters write the entire partialized v3 state through Zustand. A version-mismatch hydration invokes `migrate`, merges and writes v3 automatically; same-version or absent-key hydration alone does not write in the inspected middleware. A later setter materializes default-filled fields. Thus a stored default value is not evidence of deliberate selection.

A legacy key is effectively imported once only after a successful workspace save containing `grid`/`layouts`. If saving is denied, import can occur again on a later document. Do not remove the old keys to manufacture one-time behavior.

### Source precedence is separate from presentation precedence

`startupSource` chooses: explicit URL `source` (including an invalid/empty supplied value) → saved explicit source → server `preferred_source_id` → saved automatic source ID → first demo ID. It resolves that ID against the actual catalog; failure is an error, not substitution with demo. The saved instrument is forwarded only when the chosen source ID matches the saved source ID.

Legacy absent `sourceExplicit` becomes true only for valid non-demo sources; a saved demo without the flag remains automatic. `selectSource` marks the choice explicit and updates an existing URL source parameter before calling the native owner. Frame synchronization stores source/instrument but does not mark an automatic source explicit. Navigation, theme, lenses and named-layout operations must never invoke this source pathway.

### Defensible fresh / restored / transient policy

| Situation | Required PR3 behavior |
|---|---|
| Confirmed absent keys, before initial writes/hydration | Recommend Price in Market and Resting in Microstructure without writing a native view. Retain Graphite, migrated balanced geometry and existing profile/overlay/indicator defaults and hydration. |
| Valid current or legacy saved field | Preserve it even when equal to an old default, false, zero where valid, an empty grid, or an empty layout list. A valid saved `nativeView: footprint` wins even if an old initial write produced it. Explicit control actions may change their own existing fields. |
| Missing native view in a valid old object | Legacy nondefault `desktopView: orderflow` becomes explicit orderflow; `desktopView: price` alone leaves the native view unchosen. Other fields retain their existing independent validator/merge fallbacks. |
| Legacy default-looking value | Do not infer consent generally. `nativeView` presence is authoritative when valid; legacy default-valued `desktopView: price` is specifically not an analytical choice. Preserve other historical compatibility rules. |
| Main JSON malformed, oversized or invalid version | Keep the existing bounded fallback and independently eligible legacy imports. The native view remains unchosen for reversible in-memory recommendations. Do not clear UI preferences, slots or unrelated keys, or claim corruption proves a first visit. |
| Read access denied | Existing workspace loader returns defaults and skips remaining restoration on the outer failure. Leave the native view absent and recommendations reversible in memory; do not manufacture a durable choice or overwrite inaccessible values through a new write path. |
| Write access denied | Workspace remains in memory and reports `Workspace preferences cannot be saved in this browser. This session remains usable.` Keep this incident reachable. No automatic retry, migration loop, storage cleanup or new write path. |
| New PR3 inspector/docket/disclosure/focus selection without a matching field | Component-local, reset with its owning lifetime, not serialized via a spare workspace/UI property. |

Two compatibility rules remain intentionally distinct: absent/invalid `nativeView` plus legacy `desktopView: price` is unchosen, while `desktopView: orderflow` maps to explicit orderflow. Named snapshots resolve missing views to their historical fallback instead of adopting destination recommendations. Conversely any finite legacy `rightWidth`, even an old default width, conservatively becomes manual unless mode explicitly says auto. Do not generalize these rules into equality-based migrations.

The approved absence distinction is represented entirely by the already-optional native view. No new raw-storage classification, persistent marker or hydration-time “fresh user” heuristic is needed. Recommendations remain local until an explicit lens/preset/layout action chooses presentation; navigation alone must not turn them into stored choices.

### Corrupt and denied UI storage limits

Workspace recovery is substantially stronger than UI-store recovery. UI has no `storageError` or `onRehydrateStorage` error surface of its own. In the inspected middleware, parse/read/migration failures are caught during hydration, but ordinary setter `setItem` failures are not caught by `uiStore.ts`; a state change can happen before its write throws. If acquiring `localStorage` itself fails, middleware takes an early non-persist branch, while `Terminal` calls `.persist.rehydrate()` unconditionally. These are static failure paths, **not observed browser outcomes**. Consequently this audit does not certify complete denied-storage resilience for the UI store or claim malformed UI settings are fully sanitized.

Do not repair this through a PR3-specific shadow store, swallowing errors, a forced reset or a new persistence layer. Preserve the existing boundaries and report these pre-existing limits to the implementation owner. Focused denied-get/denied-set/corrupt-UI acceptance is required before claiming that behavior verified; this assignment does not authorize runtime hardening changes.

## Source, pane and owner transitions

| Transition | Existing owner behavior to preserve |
|---|---|
| Market ↔ Microstructure ↔ other task destination | `Terminal.selection` is component-local. Native provider and display-session provider remain mounted. Analytical workspace is hidden, not a replacement native session. Requests are cleared; no source selection or replay call is emitted. |
| Explicit native view / narrow pane | `NativeChartArea.selectView`/`selectPane` writes existing `nativeView`, and writes `desktopView` only for price/orderflow. Maximize, interaction pane and narrow pane are local. Persisted views remain `footprint`, `price`, `orderflow`, `book`; Resting, Executed and Native footprint requests compose existing owners without new enum values. |
| Pane visibility | Native chart panes receive `active`; hidden panes suspend query/paint without turning pane freeze into replay pause. Footprint is conditionally mounted when its view is selected. A view switch is not permission to recreate the document owner. |
| Book inspection | `GridWorkspace` suppresses duplicate grid order-book/time-sales presentation while a chart cell exists and `nativeView === 'book'`; the saved grid cells are not deleted. |
| Explicit source or instrument selection | `resetViews` clears cursor, primary/DOM grouping steps, primary range/follow span/offset/freeze, DOM/tape freezes and corresponding secondary step/range/span/offset/freeze. Source selection also remembers explicit source and calls the existing native source owner; instrument selection calls the existing subscription owner. |
| First frame attachment | Saved ranges/freezes survive initial attachment unless a saved initial source exists and differs by ID or mode. This check is not a general proof that restored coordinates match a new instrument/clock. No stored session is restored. |
| Replacement session, generation or selected instrument | Context fence is `session_id:generation:source.id:instrument_id`. It clears cursors, both chart ranges/spans/freeze flags, DOM/tape freezes and returns both charts to follow. This replacement effect does **not** reset grouping steps or offsets like explicit `resetViews` does. |
| Native chart clock-scope change | `resetClockScope` clears cursors, increments local revision and clears both chart ranges/follow spans, returning to follow. It is not replay transport. |
| Metadata refresh | `nativeMetadataScope` includes session, generation, source mode/ID, selected instrument and metadata status/version. Failed refresh can retain confirmed evidence only in exactly that scope; authoritative empty discovery cannot resurrect stale metadata. Financial selection uses pinned selected metadata, not newer discovery precision. |
| Reload / pagehide / reconnect | The native owner lifecycle closes/releases the old session and a replacement creates a new independent session. Reload is not a harmless preference operation and may have owned-capture consequences. Do not use reload/reconnect to apply a lens or “restore” preferences. |

Required evidence rule for every new composed readout: retain full native monetary strings, exact instrument/venue/quantity/quote/settlement identity, and independent receive/exchange-clock and delivered-prefix fences. Do not derive evidence eligibility from a saved view, theme, selected historical chart coordinate or the provider fence alone. A historical crosshair is not a seek command; a fresh transport frame is not proof of fresh market evidence.

## Presets and safe directory action ownership

The five current grid presets are `balanced` (Order flow → footprint), `price` (Price focus → price), `liquidity` (Liquidity → orderflow), `volatility` (Volatility → price) and `execution` (Execution → book). Only the actual selector change applies `grid`, `nativeView`, and applicable `desktopView`. It does not apply source, instrument, replay transport, indicators, all chart settings, or the legacy `preset` field. Execution is inspection, not routing.

| Directory result | Dispatch and authoritative consumer | Allowed effect / forbidden shortcut |
|---|---|---|
| Destination | `ShellCommand.destination` → `Terminal.onCommand` → task selection | Navigate/focus existing destination. Never start capture, load replay, submit paper, reconnect or select source. |
| Existing chart view | `ShellCommand.view` → one-shot `viewRequest` → `NativeChartArea.selectView` | Existing preference view action. Available only if a chart grid cell exists; must not silently add a missing chart or apply a preset. |
| Resting / Executed / Native footprint | `ShellCommand.view: PresentationView` → the same acknowledged chart request owner | Select the corresponding existing native presentation, without adding a chart or applying a preset. These are not persisted enum values, operational commands, or direct indicator-store mutations. |
| Layout presets, including any named preset search result | `ControlRequest.presets` → `GridWorkspace` | Focus the existing preset selector. The directory result itself applies no preset. |
| Saved layouts / save / load / rename / delete search words | `ControlRequest.layouts` → `GridWorkspace` | Open/focus named-layout controls. Only explicit existing operation buttons call `workspace.changeLayout`. |
| Instrument search | `ControlRequest.instrument` → `NativeControls` | Opens watchlist, sets existing `leftOpen: true`, focuses search. No exact identity is inferred from directory text; only an explicit eligible instrument button selects. Thus “navigation-only” means no native operation, not necessarily zero preference writes. |
| Display settings | `ControlRequest.display` → `DisplayControls` | Focus existing Theme selector; chart-layer/theme changes remain explicit store setters. No theme or overlay reset from opening the control. |
| Help | Local `FunctionDirectory` help page | No shell/native action. |

`Terminal.onCommand` moves from a non-analytical destination to Market only for a chart view or preset/layout control. Instrument/display requests need no destination switch. Destination focus commits before control requests are delivered. Native view requests are identity-consumed locally and acknowledged back to the shell; an old acknowledgement must not clear a newer request.

Directory matching is catalog-only, case-insensitive whole-word prefix matching with a restricted input character set. Keep keyboard/IME/editable-field/overlay shortcut ownership and modal focus semantics. Resting, Executed and Native footprint are discoverable through flow/studies/inspection/overlay vocabulary, but dispatch only one-shot presentation requests to the existing owner. Never interpret the query as code, a native instrument ID, an API request or a direct operation; no-chart gating applies to all seven view results.

## Concrete PR3 wiring recommendation

1. Keep `NativeProvider → Terminal → MarketSessionProvider` lifetime unchanged. Use `useNativeTerminal` and the existing display bridge; never mount `useTerminal` in a destination, lens or new readout.
2. Inside the established `NativeChartArea` entry point, derive initial visible presentation from restored `nativeView`, existing native chart fields and the UI store **after its existing hydration pathway**. When `nativeView` remains absent, recommend Price for Market and Resting for Microstructure locally. Do not run a mount or destination effect that persists the recommendation, resets indicators or applies a proposed “clean” analytical preset.
3. Price selects the existing price view; Footprint selects the existing display-session footprint view. Resting, Executed and Native footprint are presentation requests, not new persisted `nativeView` enum values. Within an existing chart owner, expose the corresponding native evidence and controls without claiming resting depth and executed aggregates are interchangeable. A new sub-lens selection without an exact equivalent remains local; a direct user action on an existing overlay calls its existing setter.
4. Keep full native DOM/tape owners and duplicate suppression. New inspector/docket open state, selected historical inspection, focus and compact readout composition remain local. Existing saved DOM/tape rows, units, side filters and freezes keep their original meanings. Do not reuse `rightOpen`, `bottomOpen`, `preset` or a spare indicator to persist unrelated PR3 state.
5. Apply named layouts only through `workspace.changeLayout`; keep their precise whitelist/preservation semantics. Let actual preset selector actions remain partial presentation patches. Do not auto-apply either on task navigation or a directory result.
6. Existing owner interfaces remain authoritative: `NativeContext` provides terminal/preferences/updatePreferences/workspace/metadata/fence/usable; `NativeChartArea` accepts active, footprint and acknowledged view requests; `GridWorkspace` accepts renderPanel/toolbarHost/request; `NativeControls` accepts destination/navigate/pageHost/request; `DisplayControls` accepts request. `ShellCommand.view` accepts `PresentationView = ChartView | 'resting' | 'executed' | 'native-footprint'`; control variants remain unchanged. Named saves accept an optional effective `ChartView`. No API, DTO, session schema, persisted field or new store is required.

## Existing tests and acceptance implications

### Fresh defaults that would be affected

- Baseline `frontend/e2e/shell-frame.spec.ts:103`, **fresh Graphite keeps the existing Order flow layout and Footprint default view**, asserted the old Footprint initial recommendation. PR3 intentionally changes only the absent-choice recommendation to Market Price / Microstructure Resting; Graphite, all six default grid panel regions and legacy `preset: balanced` remain.
- `frontend/e2e/unified-shell.spec.ts:49`, **reference study modes and native charts share one session without exchange sockets**: its setup explicitly selects Footprint, so it does not prove a fresh native-view default. It nevertheless implicitly depends on the fresh balanced grid containing CVD and Volume Z-score before applying a preset. Changing the fresh grid breaks this journey.
- `frontend/e2e/task-navigation.spec.ts:70–86`: shared setup expects the fresh destination Market. New persisted last-destination state would change that contract.
- `frontend/src/workspace.test.ts` legacy/fallback assertions retain hourly `desktopView: price`, secondary footprint, default cursor links, detailed footprint overview false, and the default price-chart object. New cases distinguish absent native choice from valid restored footprint, legacy orderflow, explicit presets, and named-layout historical fallback.
- `frontend/e2e/workspace.spec.ts:786,819`: corrupt/fallback cases assert heatmap, 1-second bucket, follow enabled, cleared invalid freezes and serialized v2 balanced fallback. Its `openDemo` explicitly chooses Liquidity & flow; do not mistake it for an assertion that this is the fresh native view.

### Restored, migration and ownership protection

- `shell-frame.spec.ts:127,193`: all six saved themes restore independently of workspace/v3 chart preferences; historical v2 Midnight/Volume/layers/indicators survive, retired order-book visibility migrates before v3 drops it, and reload creates a new owner rather than restoring an old one.
- `workspace.test.ts:246,264`: old-default-looking numeric widths remain manual and analysis width survives.
- `workspace.test.ts:581,597,635,658`: four-slot names/scope, exact named-layout exclusions/load preservation, name/count constraints, and corrupt-main JSON migration without resurrecting explicit empty grid/layouts.
- `source-selection.test.ts`: URL vs explicit saved vs server automatic precedence, instrument isolation and no silent unavailable-source fallback.
- `command-directory.test.ts`: all four established chart views plus three safe presentation requests; discoverable aliases; no-chart gating; five preset results merely open a selector; saved-layout/instrument/display results merely open controls; operational commands and guessed identities are not actions.
- `task-navigation.spec.ts`: six-task one-owner/frozen-evidence/draft retention, no-operation keyboard directory, explicit control handoff and narrow-screen reachability.

Main-agent verification should target `workspace.test.ts`, `command-directory.test.ts` and changed PR3 callers, not the full suite. Added unit cases cover absent versus restored native views, repeated serialization/reload, legacy orderflow, malformed/denied reads, pinned named snapshots and save/load scope, aliases and no-chart/operation restrictions. Browser acceptance must additionally exercise actual initial/debounced/pagehide writes, denied writes and the existing save-error notice, same-value explicit choices, UI hydration ordering, missing-chart gating, and source/generation/clock transitions while panes are hidden. These checks were not run by the persistence/directory worker.
