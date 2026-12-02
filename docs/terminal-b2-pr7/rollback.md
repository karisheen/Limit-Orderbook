# PR7 · operator-safe code rollback

**Scope: local owner review only.** This is a procedure, not a rollback receipt or authorization to alter an active owner. Candidate identities, actual gate outcomes, lifecycle observations and limitations belong in [verification](verification.md). The [acceptance decision](acceptance.md) is separate from implementation, qualification and publication.

## Exact qualified baseline

The qualified integration baseline supplied for this candidate is:

- Commit: `fa0adf9d5355c8a4f4ba61d5e0b339b22409273c`
- Tree: `248ade978a9f43afa5f20ef17dc9a339f65dd188`
- Local PR7 presentation commit: `88b40c4179bf8abeb33831c257dd1d3c9230a71a`, directly on that base. At a separately authorized safe boundary this is the code change to revert, not a database restoration point. The documentation/qualification-tools commit need not be reverted to restore the application.

Use that immutable identity, not a moving branch name or an earlier PR6 implementation commit. The candidate and served JavaScript/CSS identities must be bound separately in [verification](verification.md). Earlier baseline qualification does not prove that a later candidate or rebuilt rollback bundle is qualified. A different base, head or asset requires its own receipts.

## Preconditions: establish an operator-safe boundary

1. **Stop issuing new operations.** Do not use reconnect, replay reset, reselection, capture Stop or a financial command as a rollback preparation shortcut. Changing code does not resolve an outstanding request.
2. **Identify each document's own native owner.** Record source, selected instrument, generation/admission and replay cursor in private evidence, with the relevant native clock and receipt identity. Keep independently opened documents separate. Do not attribute one document's success or teardown to another.
3. **Resolve uncertain outcomes before replacing the client.** A displayed target cursor does not acknowledge a mutation. Inspect the original owner and relevant generation through existing supported inspection, preserving the original request-start and response evidence. Do not retry, extend deadlines, reconnect or create a replacement owner to turn ambiguity into a pass.
4. **Establish the capture boundary independently.** If a managed capture is active or Stop is uncertain, inspect that exact recording's native terminal status and writer release. An absent owner or empty session registry alone is insufficient. Any deliberate Stop remains a separate operator decision with its own consequences and receipt; this procedure does not authorize it.
5. **Keep financial authority intact.** Identify the run source, accounting prefix, revision and freeze state without issuing a live paper query from read-only System. The native live query can advance accounting time, settle funding or freeze the run. Use only the owning workflow's existing deliberate semantics; do not manufacture a financial read merely to prepare rollback.
6. **Retain the evidence before touching code.** Preserve original and adverse receipts, recording manifests and the identity of the affected ledger/archive privately. Do not copy raw runtime IDs, local paths, logs or videos into this packet. Follow the [retention precedent](../terminal-b2-pr6/retention.md).

If an owner cannot be identified, a mutation remains ambiguous, or a capture's terminal state/release cannot be established, stop the rollback transition at that boundary. Preserve the unresolved state and report what is known in verification. Do not force teardown or claim cleanup based on server shutdown.

## Restore code only

At the established safe boundary, use an explicitly reviewed code-only change that removes this milestone's presentation and supporting qualification changes relative to the exact baseline above. Preserve unrelated work. Do not apply a blanket checkout/reset, clean, history rewrite or automatic rollback script to a shared worktree.

- Change only the approved source/tool/document scope. Do not change native schemas, dependencies, queue capacities, policy, mutation deadlines or request behavior to obtain a cleaner result.
- Do not edit, remove, replace or rewind runtime files: recordings, managed capture directories, manifests, ledgers, commands, archives, preferences or browser storage. Do not clear local storage, reset a profile or import a supposed known-good workspace.
- Preserve the user's layout, theme, source preferences and other saved settings. A code restoration is not permission to migrate or reset them. If the restored client cannot interpret existing state, stop and report the incompatibility rather than silently repairing it.
- Reloading a document, restarting a server or closing an owner is a separate lifecycle transition, not an incidental part of restoring source. Establish its safety first; do not promise that an active session survives it.
- Record the resulting code identity and served asset identities in verification. A source-level revert alone does not prove that the browser serves the intended bundle.

No commands in this packet perform a rollback, restart, mutation or state migration.

## Consequences that code restoration cannot undo

| Boundary | What must remain distinct | What rollback cannot promise |
|---|---|---|
| Source, cursor and owner | Source provenance, admitted selection, replay cursor, native generation and independent browser owner | A reconnect creates a new owner and resets replay. Restoring code cannot acknowledge the old request, restore its ownership or recover lost observations. A cursor is not a financial prefix. |
| Financial state | Retained native balances/exposure, accounting clock and revision, freeze reasons, mark-dependent valuation and immutable command/archive history | A recovered book or later trade does not thaw or revalue frozen accounting. A code revert cannot cancel a command, undo settlement, settle skipped funding or restore an earlier accounting prefix. Unavailable valuation remains unavailable, not zero. |
| Capture state | The exact recording, declared scope, terminal status, writer ownership and writer release | Reconnection/owner teardown can finalize a capture separately. Code rollback cannot undo Stop, resume the same writer, guarantee complete finalization or fill market gaps. A complete recording may still contain genuine continuity loss. |
| Presentation and analysis | Native market receipt, analytical admission, retained observation bounds and pane presentation | Restored UI code cannot recreate the missing period. Reselection starts fresh observed history; it is not repair. Measured zero and absent evidence must stay distinct. |

Never subtract unrelated clocks or reinterpret delivery differences as elapsed time, lost-message counts or money. The financial and capture boundaries remain native even when the presentation changes.

## Unresolved lifecycle observations stay unresolved

The [PR6 handoff](../terminal-b2-pr6/handoff.md) and [historical adverse observations](../terminal-b2-pr6/negative-outcomes.md) retain their original populations and limits. A later successful owner creation, replay journey or controlled cleanup does not diagnose an earlier missing acknowledgement, unidentified owner or interrupted collection.

For any unresolved case:

- Preserve the original request start, decoded owner if available, generation, response/body outcome and affected recording identity privately. Record missing evidence explicitly; do not invent an owner association.
- Keep subsequent attempts and their receipts separate. Do not repeat an ambiguous operation to obtain a screenshot, increase a timeout, clear state or use a second document's success as proof of the first document's outcome.
- Establish teardown on the same running native process before its shutdown when that observation is available. Owner absence and capture terminal/release evidence are separate checks. If either cannot be established, record the limitation rather than claiming a clean lifecycle.
- Ask the owner to decide the safe next operation where native evidence cannot establish a resolved boundary. A presentation rollback is not a recovery mechanism.

## Local-only gate and decision boundary

The lead owns qualification; this procedure reports no executed gate. Before treating a restored build as usable, record actual results against its exact code and served assets in [verification](verification.md): scope/owner fencing, non-mutating navigation, accounting freeze and exact economic units, capture lifecycle, preserved preferences, keyboard/focus behavior, phone/wide layouts and all six theme identities. Missing, failed, skipped and historical observations must not be relabeled as passes. Consult the [visual review](review-visual.md) and [technical review, including quantitative recovery](review-technical.md).

Use only the authorized local, isolated qualification population. No venue connection, external download, personal ledger mutation or real-money operation is authorized. A missing receipt is a limit on the decision, not permission to broaden access or change native policy.

**Prohibited without separate explicit authority:** publication preparation beyond the approved local packet, push, PR creation, remote changes, history rewriting/force operations, merge, deployment, release and publication of raw private media. Local acceptance does not authorize any of these milestones. Any separately authorized publication still requires inspection of the complete newly reachable object range and admitted image provenance under the [retention policy](../terminal-b2-pr6/retention.md); deleting a private blob at the tip does not remove it from ancestry.
