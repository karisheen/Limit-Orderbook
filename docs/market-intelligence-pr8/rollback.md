# Rollback and feature disable

Rollback restores a retained fact selection **as a new local publication**. It does not backdate knowledge, erase the rejected publication, reverse external effects, or reset native state. Rights withdrawal takes precedence over historical reproducibility.

## Credential-free controlled rehearsal

From the repository, using its configured Python environment:

```sh
umask 077
RUN=$(mktemp -d "${TMPDIR:-/tmp}/pr8-rollback.XXXXXX")
RUN=$(cd "$RUN" && pwd -P)
python -m tools.pr8_population --root "$RUN/population" > "$RUN/population-receipt.json"
python -m tools.pr8_rollback \
  --population-root "$RUN/population" \
  --state-dir "$RUN/native-state"
```

The seed is explicitly **TEST ONLY**, not market evidence. An existing output of `tools.pr8_population` can replace the population path; always supply an absent native-state directory under an existing private, owned parent. Never supply a personal catalog, database, capture, or server address. Existing native-state directories, symlinks, hard-linked files, and roots inside the checkout are refused. The tool copies the seed into its own disposable directory; administrative operations never target the original seed. It leaves the newly created native state available for private inspection, not reuse as shipping state.

A successful run exits zero and emits one bounded `pr8-rollback.v1` JSON object with boolean checks, bounds, and limitations. It emits no raw paths, bundle/session identifiers, financial records, or exception payloads. Failure exits nonzero; do not interpret partial execution as a pass. Bounds are 120 seconds, 256 entries and 64 MiB per inventoried root, and 2 MiB per HTTP response. No market acquisition, credentials, external HTTP server, or personal state is needed.

The rehearsal uses the real catalog and the actual workstation HTTP routes over local ASGI transport, not stub responses:

- Start an isolated native runtime normally; create and pause one ordinary synthetic demo owner through the public API.
- Observe its native source, generation, selection, replay cursor, book and analytics; record read-only logical SQLite digests and file inventories after setup.
- Hold a reader pin while `Catalog.rollback` publishes the first controlled revision anew. Verify monotonic publication time, retained target, unchanged pinned bytes, and stable historical selection.
- Query the public intelligence view for the old explicit target, new current publication and historical cut. The restored exact lanes must agree with the old target at the same knowledge cut.
- Revoke the controlled target on the disposable copy. Verify selected-byte reads and current/explicit/historical public views suppress the revoked evidence. Shared facts can make other historical publications unavailable too; this is intentional, not rollback failure.
- Reobserve the paused owner, SQLite contents and native files. They must match the pre-rollback observations. Close only the tool's own owner and verify the session/capture registries are empty before its runtime shuts down.
- Unset `LOB_INTELLIGENCE_ROOT` while constructing a **separate** local app. Its public view must return typed `not_configured` unavailability without changing its native files or creating a session. The caller's environment is restored afterward.

No `/paper/query`, order submission, native ingestion, replay advancement, shipping reset, arbitrary server stop, or direct financial-row insertion occurs. The ordinary owner creates real accounting stores, but the rehearsal does **not** establish preservation of funded activity: no funded run or orders are authored. Nor does it prove that active owners survive a server restart. Those remain separate native-owner qualifications.

## Operator recipe and boundaries

1. **Disable access first when necessary.** Remove `LOB_INTELLIGENCE_ROOT` from the environment used to construct the workstation app. For an already running server, changing a shell variable does not hot-disable it. Arrange an owner-approved safe shutdown/relaunch through the existing launcher with that variable unset; do not stop an arbitrary process or claim active-owner continuity across restart. The route then reports `not_configured`; it does not create a catalog or fake empty market data.
2. **Select a retained, authorized target.** Under the existing operator's catalog ownership, inspect publication history and confirm the target's manifest, facts and current rights. The administrative primitive is `Catalog(root).rollback(target_id, reason=...)`, with a bounded writer timeout. It records a distinct later publication and audit attempt. Do not edit SQLite pointers, copy manifests over current files, delete journals, expire the target, or reset native stores. The rehearsal CLI is deliberately not a production administration command.
3. **Verify at both cuts.** New current reads must select the restored facts with a new publication timestamp. An existing reader retains its original pin; a historical knowledge cut remains unchanged while its evidence is still authorized and retained. Existing explicit browser pins do not magically change to the new current publication.
4. **Handle rights withdrawal separately.** Revoke when required rather than promising indefinite reproducibility. Revoked bytes remain inaccessible even through an older retained publication; rollback cannot resurrect them. Any deletion/retention decision needs its existing rights owner, not this rehearsal.
5. **Leave native ownership alone.** No change to source, selection, subscriptions, cursor, capture, transport leases, paper orders or accounting is part of sidecar rollback. Live/funded owner qualification and safe deployment timing require their existing owners. The controlled rehearsal is not authorization to touch personal state or to enable market acquisition.

The parent qualification run owns execution and evidence collection. This recipe by itself is not a claim that the rehearsal has passed.
