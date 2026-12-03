# Safe rollback and disable boundary

The rollback target is the designated qualified base **`b71b42f4636829d7932c4aa3d67ebd9cccbfe264`**. That designation is not a claim that PR9, this procedure or a new deployment has passed qualification. Roll back code/presentation through the existing owner-controlled deployment process; do not reset a working tree or restore personal state.

## 1. Establish an owner-safe boundary

Identify only the disposable server/document created for the controlled review. Resolve pending mutations through their existing owner and stop new actions. Do not retry an ambiguously completed seek, submit orders, reset accounting, discard capture work, or stop unrelated processes to make a boundary appear safe. In any non-disposable environment, native/capture/accounting owners must establish their own safe shutdown boundary first; this packet does not authorize their operations.

Preserve required private evidence under the [PR8 retention policy](../market-intelligence-pr8/retention.md). Record source/generation and admitted prefix, publication/cuts and relevant owner state privately before shutdown. Do not copy an active database or publish its receipts. A browser reload or server restart can dispose a document owner and is not proof of continuity.

## 2. Disable intelligence without inventing data

At that boundary, stop only your own foreground review server. Construct a new application without `LOB_INTELLIGENCE_ROOT`; changing a shell variable cannot hot-disable an existing app. For the disposable review, use a **new** isolated state directory under the private `RUN` created in the operator guide:

```sh
unset LOB_INTELLIGENCE_ROOT
DISABLED_STATE=$(mktemp -d "$RUN/disabled-state.XXXXXX")
uv run --locked --offline --no-sync python -m src.workstation.cli serve \
  --host 127.0.0.1 --port 8000 --state-dir "$DISABLED_STATE" \
  > "$RUN/disabled-server.log" 2>&1
```

The intelligence route should report typed `not_configured` unavailability, not empty/zero markets or synthetic market fallback. Keep the demo paused; do not enable network/history/Paper. This disable step does not itself roll back code and does not establish active-owner continuity across restart.

## 3. Restore the base code at a separate boundary

1. Stop the disposable disabled server before changing the served application.
2. Have the deployment owner select the retained, provenance-checked artifact for the exact base revision above. If unavailable, prepare it through the normal owner-controlled process in a **separate clean checkout** with locally provisioned locked dependencies. Do not overwrite the active worktree or mix a candidate frontend bundle with a base backend.
3. Launch the base through Python on numeric loopback with a fresh private state directory. Leave intelligence disabled initially. Do not reuse personal stores, browser preferences, capture shelves, grants or a candidate catalog as an implicit migration test.
4. The lead checks the base's ordinary read-only route and native ownership at the controlled boundary. Any catalog reopening requires independently confirmed schema compatibility, retained evidence and current authorization. A code rollback is not a catalog rollback.

No `git reset`, force checkout, history rewrite, destructive cleanup, database-pointer edit, journal deletion or personal-state restoration is part of this recipe. Do not erase the failed candidate or private evidence merely to obtain a clean result.

## 4. Treat publication and rights separately

If an authorized catalog publication itself must be rolled back, use its existing owner-reviewed administrative procedure in [PR8 rollback](../market-intelligence-pr8/rollback.md), not geometry state or a browser pin. Catalog rollback creates a **new publication** of retained authorized facts; it does not backdate knowledge, erase history, change native cursors or grant rights.

Revoked, expired or removed evidence stays unavailable, including through old pins and base code. Do not restore grants, deleted source bytes or personal state to reproduce a picture. An existing pinned reader and the new current publication may legitimately differ; re-resolve each against current rights.

Retain or remove disposable artifacts only under the responsible owner's explicit retention policy. No successful disable, rollback launch or controlled review grants merge, deployment, redistribution or trading approval.
