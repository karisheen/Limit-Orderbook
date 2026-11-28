# Task access is not session ownership

**Decision.** Build PR 2 on qualified post-merge main. Keep `App → NativeProvider → Terminal → MarketSessionProvider` above a single document-local task selection. There is no router-driven session lifetime, task-specific grid, command interpreter or new preference key. The six destinations are places to work, not macros. Navigation is not source selection, a cursor seek, incident acknowledgement, or order confirmation.

The B.2 design reference is **LOCAL-ONLY**: `ce9e5a91f2:docs/terminal-redesign/b2/`. Its neutral material hierarchy, slim command line, expandable rail, dense instrument context, simultaneous book/tape and optional inspection informed this shell. Its authored dense candles, book, flow, synthetic receipts, financial arithmetic and controller are not production inputs. All public comparative images must come from a built production frontend with the real Python backend.

## Who owns what

- **Document:** `NativeContext/useTerminal` owns the session, confirmed metadata, mutation busy/ambiguity fences, teardown and native calls. `MarketSessionProvider` and its bridge own the display store. Changing tasks does not mount either of them again.
- **Presentation:** a shell-local destination, rail width state and directory query are disposable. Existing analytical views, panel identities, active market and grid are not derived from the destination name. Market and Microstructure retain one user's grid; Microstructure adds access to existing native measurements rather than inventing a new lens.
- **Inspection:** use the existing native workflows contextually or as task content. A drawer is not a second Paper/Research client. Retain component identity when changing place; visibility drives query/paint eligibility. Exact price measurement and an event docket are not included.
- **Execution:** the palette accepts only registered destinations, presentation choices and reveal/focus commands. The registry cannot express a request endpoint, capture operation, order, journal write, seek, recovery or executable text. Finding a preset, named layout, or instrument is not applying/loading/selecting it.
- **Financial authority:** shown timestamps, decimal strings, ordinals, prefix, source provenance and units retain native meaning. Display book/tape support simultaneous inspection on the grid; they are not the exact native execution surface. Exact grouping/quantity and native prints remain available in **Native book & tape**. Browser time is not a replay clock.

## Persistence and precedence

1. Restore the existing `limit-orderbook.workspace.v1` version 2 and `limit-orderbook.orderflow.ui-preferences` version 3 independently, including existing v1 workspace and four legacy slot migrations; failed storage remains an in-memory workspace with a notice.
2. No saved choice: existing balanced Order flow / Footprint, Graphite for an unsaved theme. There is no new-user Market Price / Microstructure Resting remap in this milestone.
3. Entering a destination **does not issue a layout command**. Explicit analytical selection changes the existing `nativeView` presentation field. The five grid actions are `balanced`, `price`, `liquidity`, `volatility`, `execution`; these are not the historical `balanced`/`analysis`/`ladder` preference enum.
4. Explicit presets replace the established grid/view fields. Named layouts use only `layoutSettings`/`applyLayoutSettings`; source, instrument/cohort, candle data source, replay cursor, current follow/range and freeze, theme/indicator store and local filters are outside restoration. Named layouts contain no session identifier. Never silently broaden this scope.
5. A change of financial identity or generation continues to fence old snapshots; navigation must not impersonate a real cutover. Neither returning to a page nor a redraw retries a mutation. A 15-second ambiguous outcome still means inspect the authoritative native state, not try it again.

## Handoff boundary

PR 3 can consume the shared analytical stage, registry's bounded view commands, existing grid allocation and optional contextual region. It still needs separately authorized analytical mapping for new-user Price/Resting, exact native book/tape treatment (R1), exact-price footprint content (R2), configurable display precision (R3), supported native spread (R4), non-obscuring marks (R5) and compatible price overlays (R6). Do not infer price/clock compatibility from the active destination. Event-investigation and capture catalog/transport redesign belong to PR 4; populated Paper/Research to PR 5 (R7); correctly scoped operational telemetry to PR 6 (R8). No release or live-market evidence here.
