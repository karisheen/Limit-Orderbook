# Publication candidate hygiene

Apply the [PR 1 retention policy](../terminal-b2-pr1/retention.md) to the delta from qualified `8e88e5f937`. No private worktree, design object, archived PR 1 review, trace directory or local run was merged into this lineage. No remote publication occurred.

## Selected public material

The [selection manifest](evidence/captures.json) describes **23 images / 5,020,558 bytes**, not the complete raw manifest. Nineteen JPEGs are byte-identical originals: selected before/after frames, task/interaction views and a rejected narrow-rail frame. Two original 1280px PNGs preserve the separate, source-matched D169 paired-chart quality failure/correction. The remaining two are explicit lossless PNG derivatives described below. No screenshots of live accounts or actual venue data. All public docs link to actual retained files, or mark the wider private provenance **LOCAL-ONLY**.

- **Simulation** and **System:** the collector correctly withheld the original 1080p images as public candidates when identifier-bearing fields needed review. Curated derivatives were produced offline from those original JPEGs, not by altering the terminal. Opaque rectangles cover Paper's provenance/capability paragraphs and System's session-identifier field. They contain run-specific identifiers and hashes. No button, plotted field or operation result was simulated. Decoded RGB pixels outside the masks were compared to the originals and were identical. The original images and exact rectangles/hashes remain private. The unredacted narrow Simulation image was not selected.
- **Metadata:** decoded all selected images and inspected their metadata. Original browser JPEGs have JFIF density/version plus the same 456-byte Chromium **sRGB / Google Inc. 2016** ICC color profile. ICC SHA-256: `12afb4d9953adee0607d347daee5b78b18d6b3cab2d572b88970703f5edb37bc`. No EXIF, XMP, identifying comment or local filename. The two redacted PNGs have no inherited metadata. Retained failure/correction PNGs were inspected as images, not just scanned as raw bytes.
- **Ancestry:** inspect the contents of *all* new commits and newly reachable trees/blobs, including author/committer metadata, not merely the files at the tip. Inspect binary signatures and expand archive/compressed payloads if present. Source regexes for UUIDs, placeholders for local paths, and public Git object hashes are not raw session credentials. Use branch-scoped public noreply attribution and keep private author configuration unchanged elsewhere.

## Private originals

Full before/after matrices, raw native DTOs/manifests, gate/server logs, all failed attempts and Playwright traces, the original unmasked screens, the decoded walkthrough and the raw→curated mapping are **LOCAL-ONLY**. They live outside the worktree and public commit ancestry. The original B.2 archive was not modified. The public manifest contains only the minimal collection scope and image identities; it is not a log of private per-document identifiers.

This inspection bounds evidence disclosure in the proposed **new** ancestry; it is not a security audit of all historical public commits. Do not push this branch, private refs or archives without an exact-head owner decision. A subsequent commit requires a new exact-head inspection and approval.

**Inspection result:** the candidate file preflight found no private path/credential/session disclosure, unclassified binary or archive payload. All 23 selected image lengths and SHA-256 hashes were verified, and the relative review-packet links and changed-file inventory were checked. The exact outgoing commit/object audit and its per-object receipt are retained privately alongside the raw originals, not embedded as a self-referential final commit hash in this file.
