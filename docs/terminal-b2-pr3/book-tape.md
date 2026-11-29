# PR3 — book, tape and grid integration contract

## Scope and evidence

Architecture only; no runtime changes or executed checks. Production baseline: `718afbc4d06bca50dea1cde67e286b896935f315`. Design authority inspected at pinned revision `ce9e5a91f2`: `docs/terminal-redesign/b2/compatibility.md` (PR3, exact strings, ownership, preferences) and `b2/HANDOFF.md` (native book and prints beside the analytical field; design approval is not production authorization). No prototype code, renderer, fixture, economics or data is proposed for reuse.

Production sources inspected:

- `frontend/src/integration/NativeCharts.tsx`, `NativeWidgets.tsx`, `NativeContext.tsx`.
- `frontend/src/DepthLadder.tsx`, `depth-ladder-model.ts`, `useMarketView.ts`.
- `frontend/src/grid/GridWorkspace.tsx`, `grid/layout.ts`, `grid/grid.css`.
- `frontend/src/orderflow/components/Terminal.tsx`, `OrderBook.tsx`, `TimeAndSales.tsx`, `DepthOfMarket.tsx`.
- `frontend/src/orderflow/lib/session/NativeMarketBridge.ts` and its unit-test case inventory.
- Relevant rules in `styles.css`, `workstation.css`, `orderflow/orderflow.css`, `navigation/analytical.css`.
- `depth-ladder-model.test.ts`, `workspace.test.ts`; relevant cases/selectors in `e2e/workspace.spec.ts`, `pane-accessibility.spec.ts`, `task-navigation.spec.ts`, `primary-book-coverage.spec.ts`; case inventory in `pane-evidence.spec.ts`, `native-workspace.test.ts`, `freshness.test.ts`, `format.test.ts`.

TypeScript language-server navigation was attempted; no `.tsx` language server is installed. Findings are source inspection, not a running-browser, accessibility, layout or performance certification. Source paths below are relative to `frontend/src/` unless prefixed with `e2e/`.

## 1. Current composition: exact is not projected

`NativeProvider` owns `useTerminal` and workspace preferences. `Terminal` mounts one `MarketSessionProvider`; `SessionTerminal` invokes the existing market bridge and keeps the analytical grid mounted with `hidden` while visiting other destinations. Market and Microstructure share this grid. Navigation is not a source/selection/replay mutation.

`GridWorkspace.renderPanel('chart')` currently mounts `NativeChartArea`. That component owns the shared native cursor, explicit DOM pin, interaction pane, narrow selection, maximization, clock-scope revision and the DOM `useMarketView` query. Its exact `DepthLadder` and `Tape` instances remain mounted while switching chart views, narrow tabs or destinations. Their `active` props gate work; a hidden DOM still retains its query state. Removing the **chart cell**, however, unmounts this entire ownership subtree. Retaining `domFrozen`/`tapeFrozen` preferences alone does not retain the evidence they froze.

| Surface | Actual input/authority | Current placement and limits |
|---|---|---|
| Exact native DOM, `DepthLadder` | `GroupedLadder` returned by `terminal.ladder`; native decimal price, base quantity, quote notional, cumulative strings, native summary and `asof` | `#market-panel-dom` under the chart cell's Native book & tape view. Grouping is independent of chart quantum. Unknown coverage is not zero; aggregated L2 is not individual orders. |
| Exact native tape, `NativeWidgets.Tape` | `frame.analytics.tape`; exact native price and base quantity, receive/exchange provenance | `#market-panel-tape`, beside DOM vertically in native inspection. Bounded newest-first slice of 25/50/100, not the display bridge's trade history. |
| Projected side book, `OrderBookPanel` | `useSessionStore` primary/aggregate numeric projections, `useBookPresentation` | Grid `orderBook`. At most 24 grouped levels/side; raw or footprint-tick multiples; compact formatting and numeric derived spread/microprice/wall thresholds. **Not** the exact grouped DOM. |
| Projected side tape, `TimeAndSales` | Session `recentTrades`, session average, display cohort | Grid `timeSales`. At most 120 rows; average-size filter and last-200 aggressor split. Numeric formatted prices/sizes; retains native reference but is **not** the native print inspector/frozen snapshot. |
| Projected cumulative depth, `DepthOfMarket` | The same `useBookPresentation` scope | Grid `depthOfMarket`; numeric Canvas depth, up to 100 levels/side, observed ±10/25 bp readouts. **Not** another exact DOM instance. |

`NativeMarketBridge` admits cursor pages into numeric display studies; `plot`/`plotBook` use `Number` for coordinates while keeping native references. It is neither a second transport nor financial authority. Do not feed these projections back into `DepthLadder`, `Tape`, prices for paper/costs, or exact inspectors.

Today `GridWorkspace` suppresses `orderBook` and `timeSales` when a chart cell exists and `nativeView === 'book'`: non-edit mode returns no side panel; edit mode retains the cell/tools with an explanatory placeholder. It does **not** suppress `depthOfMarket`. This preserves saved cells but currently unmounts the projected book's local grouping and projected tape's local size filter on entering inspection. Do not claim those local values already survive this transition.

## 2. Control-by-control owners and required retention

### Exact book

| Control/readout | Current owner and action | Integration contract |
|---|---|---|
| Freeze/Resume (`Freeze DOM` / `Unfreeze DOM`, `dom-freeze`) | `NativeChartArea` changes `p.domFrozen`; `useMarketView` retains its grouped response | Independent of primary/secondary chart freeze, tape freeze and replay transport. `viewPaused` is explicitly `false` here; chart pause must not become DOM pause. |
| Group (`DOM price grouping`) | `p.domPriceStep`; options from native `step_options`/tick | Keep exact strings. A changed group deliberately requests a new native grouped view even while frozen. Never mirror chart grouping. |
| Rows (`Ladder rows`) | `p.domRows`, options 10/15/25/50/100 plus supported saved value | Changes native query scope; does not change native retained depth. Like grouping, may refresh a frozen view. |
| Size (`DOM quantity units`) | `p.domUnit` base/quote | Select already-native `base_quantity`/`quote_notional` and cumulative fields; never multiply price in the browser. No ladder request required by this control. |
| Cumulative (`Cumulative depth`) | `p.domCumulative` | Show native cumulative strings, with units; no re-summing projected rows. |
| Follow midpoint / Recenter DOM | `DepthLadder` local `following`, refs and scroll container | Wheel/touch/manual scroll/navigation keys suspend follow. Resize centers only while following; recenter explicitly resumes. Preserve local state and scroll position across placement. This is not chart follow or a price pin. |
| Bar cap / Rescale depth | `DepthLadder` held denominator and `scaleRevision` | Shared bid/ask maximum held until explicit rescale or identity/config change; saturate bars, never values. Disable on diagnostic/empty data. |
| Size-change outlines | `DepthLadder` + `depthChanges`, 650 ms | Compare only observed same-side/same-price quantities. Suppress on inactive/frozen/error/identity transitions. Missing/new rows do not prove trade/cancellation. |
| Hover/focus exact price | `NativeChartArea` fenced shared/local DOM cursor | Transient; never persist as an explicit pin. Linked time is the native DOM `asof.receive_mono_ns`. |
| `Pin DOM price <exact string>` | `NativeChartArea.domPin` with native session fence | Toggle explicitly; remains distinct from hover and manual scroll. Clear on source/generation/clock-scope reset or clear-cursor/Escape. |
| Cursor / Max / Restore | `PaneActions` invokes `p.links.dom`, native maximization/focus owner | Preserve opted-in linking and restore focus. Maximization must not create a second ladder. |
| Settings; Scope & provenance; exact evidence | `DepthLadder` native disclosures | Outside-pointer/focus dismissal and nested Escape remain. Eligible/Partial/Unavailable/Stale/Frozen and reasons remain visible/reachable; no health inferred from transport alone. |
| Book freshness | `NativeChartArea` passes retained grouped `asof` to `Freshness` | Frozen age must continue to describe old evidence against current source, not a newly placed component's mount time. |

### Exact tape

| Control/readout | Current owner and action | Integration contract |
|---|---|---|
| `Freeze tape` / `Resume tape` | `Tape.snapshot` + `p.tapeFrozen` | Capture `frame.analytics.tape` on freeze; if initially frozen with no snapshot, capture only when active/available. A hidden frozen pane retains its snapshot; placement must not recapture. |
| Rows (`Tape rows`) | `p.tapeRows` | Filter retained tape, slice last N, reverse newest-first; do not alter history retention or other pane freezes. |
| Side (`Tape side`) | `p.tapeSide`: all/buy/sell/unknown | Unknown is not sell. Apply to the same live/frozen tape; no guessed aggressor. |
| Cursor / price focus/hover | `p.links.tape`, shared `onCrosshair` or `Tape.localCursor` | Native exact price and receive-monotonic time. Link toggle clears transient shared/local cursor; price focus is not trade selection. |
| Inspect trade time (`Inspect trade <id>`) | `Tape.inspected` holds print, source and trigger | Separate immutable pinned print from tape freeze. Keep source label, history/synthetic/unknown provenance and exact timestamps. |
| Close trade inspector / Escape | `Tape` local dialog/disclosure handling | Restore original trigger when connected, otherwise header action; placement must additionally avoid restoring focus to a connected-but-hidden trigger. |
| More (`Tape settings`) | `Tape` disclosure, fixed-position menu, observers/listeners | Clamp to `visualViewport`, reposition on resize/scroll/maximize; dismiss outside/Escape. Do not clip beneath a grid tile. |
| Max / Restore | Native maximization owner | Preserve snapshot and inspector; don't remount tape when opening a large view. |
| Trades freshness / empty state | `Freshness` uses newest visible filtered print's `asof`; availability gates tape | Distinguish no observed trades from unavailable stream. Never fill a blank tape with authored prints. |

Tape rows are keyed by `[stream_id, trade.dedup_key]`. Price buttons display `trade.price` directly and quantity uses `exact(base_quantity)`. Receive UTC is the visible native tape clock; receive wall ns and exchange event wall ns remain separately disclosed. Exchange timestamps cannot replace receive-monotonic cursor coordinates or delivered-prefix order.

### Grid, projected controls and layout

| Control | Current owner | Must remain available |
|---|---|---|
| Native view tabs; narrow Price/Liquidity/Flow/Book/Tape tabs | `NativeChartArea` | Existing roving tab index, arrow/Home/End navigation and `aria-controls`; selection/maximize does not rewrite grid cells or replay cursor. |
| DOM and tape split | `ResizeHandle`, `p.tapeSplit` 30–75, proportional vertical | Only while two native panes share a stack; retain saved value while parked/narrow/maximized. Arrow/Home/End and pointer capture remain. Do not repurpose it as grid-column width. |
| Chart split | Same handle, `p.chartSplit` 30–70 | Independent native chart split; not a book resize control. |
| Edit/Finish; Add; Remove; Move/Resize handles; narrow direction buttons | `GridWorkspace` local editor and `changeGrid` | Same eight panel IDs, one cell each, collision rules, 12 columns/max 48 rows. Chart minimum 6×8; book/tape 3×4. Preserve pointer cancellation and keyboard increments. |
| Chart and side panels separator | `gridColumnSeam`/`resizeGridColumn` | One atomic seam transaction; absent for unsupported geometry, narrow layout and native inspection. No competing native splitter over it. |
| Five presets | `GRID_PRESETS` and `updatePreferences` | `balanced`, `price`, `liquidity`, `volatility`, `execution`; existing cells/view choices unchanged. These are not legacy `p.preset`. |
| Saved layout select/name/save/load/rename/delete | Existing workspace owner | Layout scope is source/session-independent; bounded names/count, storage errors and live feedback preserved. No new persistence field/version/store. |
| Projected Book source (Single/Consolidated/Compact) | Session `orderBookMode` | Do not reinterpret as DOM grouping or silently select Single when showing exact native evidence. |
| Projected Price grouping (Raw/1/5/25 tick multiples) | `OrderBookPanel.group` | Distinct from `domPriceStep`; keep reachable in display projection, not copied into native query. |
| Projected tape Minimum size vs average (All/≥2×/≥5×/≥10×) | `TimeAndSales.filter` | Distinct from native side filter. Keep original control accessible; do not claim the native tape implements it. |
| Coverage / source reasons and projected empty state | `BookCoverage`, shared by book/depth | Preserve selected primary identity, bounded/omitted depth and indicative cross-quote warnings. Single never substitutes peer depth. |

## 3. Recommended interface: stable ownership, replace placement only

**Recommendation:** separate native ownership from the removable chart tile before adding an exact side presentation. Keep one native controller and one mounted instance of each exact pane within `SessionTerminal`/the existing providers; let `GridWorkspace` supply empty presentation slots. Do not mount another `NativeChartArea` in `renderPanel('orderBook')` or `renderPanel('timeSales')`.

A UI-local interface sufficient for this cutover (proposed, not an implemented API):

```ts
type NativeSurface = 'chart' | 'dom' | 'tape';
type NativeSlot = 'chart-cell' | 'book-cell' | 'tape-cell' | 'parking';

interface NativePlacement {
  slot: NativeSlot;
  visible: boolean;
  interactionActive: boolean;
}

interface NativePlacementProps {
  active: boolean; // analytical destination, not connection or replay state
  placement: Readonly<Record<NativeSurface, NativePlacement>>;
  registerSlot: (slot: NativeSlot, element: HTMLElement | null) => void;
  onInteraction: (pane: MarketPane) => void;
}
```

Responsibilities, not a second store:

1. `SessionTerminal` derives placement from existing grid cell presence, selected view, native narrow/maximize state and an explicit **transient** side-inspection choice. Existing `viewRequest` and acknowledgement stay identity-based and are consumed once. Do not persist hosts or placement.
2. The native owner retains existing `DepthLadderProps`, `Tape` inputs, preferences callbacks, `useMarketView`, cursor/pin and `clockScopeRevision`. Placement adds visibility/host information only: it takes no market DTO, replay callback or alternate data provider.
3. The grid renders slot anchors inside its existing keyed `.grid-panel-content`. Its editor, geometry, toolbar portal and saved-layout logic remain owners of layout. Chart-native focus/tab wrappers and pane IDs are retained inside the native surface, not duplicated by the slot.
4. A native surface is either in exactly one visible destination or parked `hidden`/inert with `active=false`. DOM query enablement is derived from actual DOM placement, not merely `nativeView === 'book'`. Preserve the existing `p.rightOpen`, document visibility, availability, abort and generation guards; a grid mount alone does not authorize polling.
5. Side native inspection must be explicit and reversible, with an accessible return to **Display book** / **Display tape**. Preserve projected controls and cohort projection; do not relabel them exact. Defaulting existing grid cells to their existing projected contents preserves saved-layout meaning and baseline tests. If a later approved default makes exact sides automatic, that is an explicit presentation/test migration, not an invisible refactor.
6. Exact side inspection is labelled **native primary**, even next to a cohort chart. If selected display scope excludes the primary, remains unresolved or is multi-instrument, retain the projected display by default; the explicit native view still opens the selected primary and describes the scope mismatch. Do not force venue/cohort/book-mode changes to make the UI fit.

### Placement mechanisms and their costs

- **Fixed React tree + CSS placement:** preferred where all native slots can remain within one stable layout subtree. Hide/reflow the existing nodes; state, refs and focus identities survive. Merely changing CSS `order` cannot move a descendant into an unrelated grid-cell wrapper. Do not use absolute overlays that bypass saved grid geometry or reading order.
- **Stable portal container per native surface:** appropriate for the current separated grid wrappers. Allocate one host element for each surface for its mounted lifetime and always portal to that same container with a stable key; a small placement adapter reparents the container between registered, otherwise-empty anchors and a mounted hidden parking anchor. The adapter owns the container node; React owns its children. Unregister removed slots and park before they become unusable; clean up once on owner disposal. Handle ref-null/ref-replacement and effect replay without allocating a second host or leaving an orphan.
- **Changing the `createPortal` target directly is not preservation:** a new target recreates portal content. The existing grid toolbar portal is not proof that switching targets will preserve tape snapshots or DOM scroll. Similarly, conditional JSX in two grid branches remounts even if both use `key="dom"`.
- **Hoist all pane state, remount views:** technically possible but not recommended. It must lift tape snapshot/inspector/cursor, DOM follow/scale/scroll/disclosures/focus/highlight history and query state, not only freeze booleans. It is a larger refactor with unnecessary state duplication risk.

The stable-container option has mandatory integration work: wrappers moved outside `.native-chart-area` no longer inherit its hidden rules, scoped CSS or DOM-based focus lookup. Move/share the relevant native-surface classes, bind capture handlers to the actual surfaces (portal event ancestry and DOM ancestry differ), and register pane elements for focus lookup. `shell.querySelector(...)` cannot find DOM-portalled panes outside that shell. Keep pane action keyboard ownership centralized; do not add another window listener per placement.

## 4. Transition and fence matrix

| Transition | Required outcome |
|---|---|
| Chart view ↔ native full inspection ↔ exact side | Move the same native pane hosts; keep DOM grouped tuple, tape snapshot, inspector print/source, pin, follow state, scroll and cap. Shared cursor may clear only according to existing explicit link/clear actions, not because a host moved. Suppress duplicate projected/native occupancy per cell. |
| Market ↔ Microstructure ↔ non-analytical destination | Same owners remain mounted. Non-analytical panes become inactive and nonfocusable, DOM query timers/requests stop; replay transport continues unchanged. Return exposes the same frozen evidence. |
| Wide ↔ ≤965 px | Use existing one-visible-native-pane tab contract; no two copies for responsive layouts. Keep desktop cells and split values; grid stack uses `gridReadingOrder`. Drag disabled, direction buttons/arrow handles edit saved desktop geometry. Return focus to a visible selected pane when tabs disappear. |
| Maximize / Restore | Same host/state, no query authority change except visibility. Close focused disclosure/inspector before restoring maximize; restore triggering control or a visible pane header. Side exact maximize must work even with the chart cell removed, using that side cell's native presentation rather than adding a chart cell. |
| Remove only `orderBook` or `timeSales` | Remove placement, not native controller or the other pane. Park the affected exact side; retain frozen evidence until a real fence. Full native inspection remains available if chart exists. Restore focus to grid editor/add controls, never a removed row. |
| Remove chart, side cells remain | Chart surface parks; exact book/tape may remain in their own present side cells. Native view commands retain existing unavailable-chart behavior; don't silently recreate chart. Re-adding chart reuses existing owner. |
| Remove all relevant cells | No hidden polling/paint or reachable hidden controls. Park native instances; existing empty-grid/add/preset workflow remains. No session teardown. |
| Preset or named-layout load | Apply existing geometry/settings semantics, then derive hosts. Do not overwrite unrelated freezes or native identity in the placement layer; named-layout application already owns its reset rules. |
| Disconnect/seeking/loading/error | Respect `usable`/tape availability: don't expose stale evidence as current or replace with peer/demo data. Same-identity query failures may show retained grouped snapshot with Stale/error wording. |
| Session/generation/source/primary change, including replay reset/rewind | Existing evidence fences win over placement retention; invalidate old snapshots, pins and cursors even when parked. Never resurrect an old container's data on reappearance. |
| Native clock-scope revision | Existing `resetClockScope` clears shared cursor/pin, advances revision and resets chart ranges/follow. `DepthLadder` and `Tape` keys include revision and must still invalidate; placement must not invent or suppress clock changes. |

Actual fences differ and must remain independent:

- `NativeContext.fence` is session/generation/source ID/primary instrument. Replacement clears freezes/ranges and dispatches clear-cursor; a same-source initial attachment has intentionally different restore behavior.
- DOM query identity additionally includes source mode and clock-scope revision. `useMarketView` rejects data from a different identity, aborts hidden/reconfigured requests, holds `domRef` during freeze, and intentionally refreshes on row/group configuration change.
- Exact native DOM/tape component keys are `fence:clockScopeRevision`; DOM interaction identity also includes grouped generation/instrument/source modes/step/units/row count. Do not replace these with a layout key.
- Display bridge prefix uses exact `(delivery,event)` ordering, native retention/stream floors, boundaries and stream source identities (session/segment/clock/connection epoch). Rewinds, peer retirement and source resets are not handled by a generic pane-visible flag.
- Receive-monotonic linked inspection, receive-wall UTC readout, exchange-event provenance and delivered-prefix membership are distinct domains. A DOM/tape placement must never synthesize a universal timestamp from an exchange candle or use wall labels to seek/select an event. Exchange historical price availability does not imply current primary DOM or tape availability.

## 5. Narrow layout, precision and display fallback

The baseline native book preserves exact strings in React content, but `styles.css` currently applies `overflow:hidden; text-overflow:ellipsis` to `.dom-aligned .number` and fixed table layout. That is a **presentation gap** against the full-native-monetary-string requirement; a title tooltip alone is not the remedy. The PR3 implementation must let exact DOM and tape tables scroll internally at their intrinsic readable width, while keeping header controls and freshness reachable and the page itself within the viewport. Preserve native decimal/exponent strings and units, not rounded/compact replacements. Invisible decimal padding is alignment only.

Relevant style ownership: `orderflow/orderflow.css:587–617,652–656` governs integrated native layout/maximize/narrow behavior; `grid/grid.css` governs cell clipping/stacking; `styles.css:79–140` governs DOM/tape table details; tape menu positioning lives in `NativeWidgets` and legacy native-surface rules in `workstation.css`. Existing `.native-book-tape { contain:size }`, side-cell `overflow:hidden`, fixed menu placement and ancestor selectors all need explicit treatment if hosts move. Do not remove containment or overflow wholesale to solve one clipped control.

Fallback means preserving a truthful surface, not substituting evidence:

- If a stable slot is not mounted or width/height cannot support an exact side presentation, park it and keep the existing native full-view/narrow-tab entry reachable where chart exists; when chart is absent, the present side cell must still expose a readable internally scrolling native presentation. Never add/reflow saved cells implicitly.
- Multi-instrument display keeps existing projected book/tape and their controls reachable. Native primary inspection is explicitly distinct; no FX conversion or USD/USDT/USDC parity is introduced.
- Missing/ineligible primary stays unavailable in Single/native mode. Consolidated/Compact may show eligible peers only with existing cohort/contributor and bounded-depth warnings. `DepthOfMarket` shares that rule.
- Unprojectable depth ratios omit the bar while retaining exact text. Empty/unknown coverage remains labelled; zero is reserved for observed zero. A vanished limit row is not a trade.

## 6. Existing regression contracts and selectors

Preserve semantic controls, not merely screenshots. Baseline projected cells retain region names `Order Book`, `Time & Sales`, `Market Depth`; native DOM uses panel title `Order book`, native tape `Time & sales`. Avoid ambiguous global selectors when both families are visible.

Stable selectors/control contracts:

- Native `#market-panel-dom`, `#market-panel-tape`, `[data-pane="dom"]`, `[data-pane="tape"]`, `[data-interaction-pane]`; exactly one instance of each ID, including parking.
- `data-testid="workspace"`, `data-maximized`; `dom-freeze`, `grouped-ladder`; rows `data-side`/`data-price`, `.dom-pinned`, `.crosshair-row`.
- Exact labels in the control tables, including `Pin DOM price <price>`, `Inspect trade <id>`, `Link trade price <price>`, `Trade inspector`, `Close trade inspector`, `DOM and tape split`.
- `.dom-settings`, `.dom-scope`, `.tape-settings`, `.tape-scroll`, `.tape-inspector`, `.freshness`; nested disclosure Escape/outside dismissal and visible focus restoration.
- `Chart workspace`, `Market panes`, `native-view-*`, `market-tab-*`, roving `tabindex`, `aria-selected`/`aria-controls`; chart paint identity selectors used by independent-freeze tests remain owned by chart renderers.
- `[data-grid-panel]`, `.grid-panel-content`, `Workspace layout`, `Layout preset`, `Add panel`, Move/Resize/Remove labels, `Chart and side panels`, `.grid-saved`, Saved layout/Layout name and live `role="status"` feedback. Current `.grid-feedback` is a status span, **not** a `<details>` disclosure; tests assuming its `open` attribute are stale, not an interface to recreate.
- Projected `Book source`, `Price grouping`, `Minimum size vs average`, `book-coverage`, `primary-book-missing`, `.ladder-bids/.ladder-asks .ladder-price`, and bounded source reasons.

Required existing cases (source reviewed, not run):

| Test source | Contracts to keep |
|---|---|
| `depth-ladder-model.test.ts` | Exact tiny/large decimals; shared saturation cap; same-side/price changes only; native quote notional; padding without rewriting strings. |
| `workspace.test.ts` | DOM grouping/unit independent of chart; independent tape/cursor migration; split bounds; five unique collision-free presets; exact grid/seam operations; narrow reading order; source-free named layouts and storage migration. |
| `e2e/workspace.spec.ts:304,419,442,481` | Exact grouped evidence/cumulative strings, explicit pin, no clamped out-of-range price substitution, independent chart/DOM freeze while delivered replay advances. |
| `e2e/workspace.spec.ts:956,1127,1215,1306,1318,1354` | Narrow settings and tape freeze survive tab changes, inactive/hidden queries stop while replay advances, settings dismiss before toolbar takeover, opted-in linking, maximize/Escape preserves native views. |
| `e2e/pane-accessibility.spec.ts:177,212,295` | Nested DOM Escape before maximize; 320/390 px tabs and 966 px transition; one visible native pane in narrow mode; unified chart view keyboard access. |
| `e2e/pane-evidence.spec.ts:261,533` | DOM/tape cannot leak focused chart shortcuts; hidden frozen chart tuple survives until real source-generation fence. |
| `e2e/task-navigation.spec.ts:169,376,562` | Six destinations retain one owner/scope/frozen evidence and unsubmitted draft; divider changes geometry, not ownership; narrow destinations remain reachable. |
| `e2e/primary-book-coverage.spec.ts` | Missing/ineligible primary never substitutes peers in Single, shared depth fallback, Consolidated/Compact contributor identity, bounded/omitted coverage, native selection unchanged. |
| `native-market-data.test.ts` | Boundary/clock retirement affects only the right stream; prefix retention/rewind/generation guards, exact quote eligibility, display reconfiguration without native-primary change, numeric display remains non-authoritative. |

Baseline tests asserting native panes are hidden on chart views and zero DOM requests while hidden remain valid for the unchanged default projected-side presentation. An explicit new exact-side mode needs additional positive placement tests; do not simply delete those negative assertions. Some older scenarios also refer to pre-PR2 configuration/disclosure surfaces; adapt navigation setup only, retaining the evidence assertion.

Implementation acceptance additions: freeze DOM and tape independently, pin a price and inspect a print, then cycle full/side/narrow/maximize/destination/removal/re-add without changing the retained tuples or one-owner count; repeat while replay advances, then rewind/source-change while parked and prove old evidence is gone. Cover chart removed with only book, only tape, both, and neither; grid edits/presets while a menu or row owns focus; multi-cohort/missing-primary fallback; long/scientific exact values with internal scrolling; pointer and keyboard focus after host relocation. Count requests/active observers and native surface instances to reject duplicate consumers. These are requirements for subsequent implementation verification, not claims of passing checks here.

No builds, tests, lint, gates, formatters, services, commits or pushes were run for this document. When authorized, the main agent should select the affected unit cases and bounded browser journeys above; no full suite or live feed is needed to validate the placement contract.
