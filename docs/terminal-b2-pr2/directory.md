# Function directory and task navigation

[Registry and matching](../../frontend/src/navigation/commands.ts) · [modal and focus ownership](../../frontend/src/navigation/FunctionDirectory.tsx) · [shell handoff](../../frontend/src/orderflow/components/Terminal.tsx).

| Result category | Entries | Selecting a result |
|---|---|---|
| Destination | Market, Microstructure, Capture & Replay, Simulation, Research, System | Focus the destination in the existing document. Market/Microstructure share the editable grid; Microstructure initially opens Core analytics. The other tasks reuse native controls, not simulated destination screens. |
| Chart view | Footprint, Price action, Liquidity & flow, Native book & tape | **Changes presentation** using the existing chart-view control path. If necessary, opens the analytical stage. Not offered if the user's grid has no chart. Does not add a chart, choose a source, apply a preset, seek or thaw a pane. |
| Control | Instrument search | Open the existing Watchlist and focus the search field. A separate explicit operator selection is required to change the native instrument; venue, quote and market filters remain with the Watchlist. |
| Grid preset / control | Layout presets; Order flow, Price focus, Liquidity, Volatility, Execution | Focus the real preset selector. The directory does not apply any of these five layouts. Explicit selection in that control changes the grid/view. Execution is an inspection layout. |
| Control | Saved layouts | Open the named-layout controls. No implicit Load/Save/Rename/Delete and no widened restoration scope. |
| Control | Display settings | Focus the existing theme/display controls; do not change the theme or any indicator. |
| Help | Keyboard shortcuts and help | Read interaction and action boundaries within the dialog; Back returns to search. |

Visible **Find a function** opens the directory. Ctrl+K / Cmd+K is scoped away from text entry, composition, chart interaction and open floating menus/dialogs. Search matches registered labels/categories/aliases, not command text or instrument IDs. Arrows change the active result; Enter chooses an eligible result. With no matches, Enter has nothing to execute. Tab stays inside the modal. Escape dismisses and restores the invoker; an explicit selection transfers focus to the task or requested control after closing the modal.

The registry has no terminal controller, source selector, recording/replay callback, financial endpoint or unrestricted dispatcher. Adding an operational action to `ShellCommand` is **not** an extension point. Add a discoverable route to its existing explicit controls instead, retaining prerequisites, native busy/ambiguity state and confirmation semantics. No command history, saved task or overlay state is written to a new preference key.
