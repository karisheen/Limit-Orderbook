# Private capture and owner media admission

**Default: private, not approved for publication.** A screenshot demonstrates presentation, not market coverage, native delivery correctness, trading usefulness or release readiness. This procedure accepts only real local captures of **controlled engineering data**. Controlled screenshots must remain visibly identified as controlled; never relabel them market evidence. Actual receipt code, raw receipts, recordings, restricted market/account data and private source packets are never redistributed by this procedure. No tool here grants release authority.

## Keep the private boundary

Keep originals, intermediate crops/masks, capture logs, browser/DOM exports, OCR transcripts, identifier lists and the selection file outside Git and outside the eventual owner packet. Do not copy a capture directory wholesale. Do not put private names, usernames, hostnames, paths, wallet identifiers, receipts or DOM text in public filenames, captions, logs or manifests. Original and candidate hashes in the register are content fingerprints: review their disclosure too.

The owner selects each candidate explicitly. Capture using the existing real-browser procedure; this tool neither renders nor fabricates evidence. Check the original and candidate at native pixels. Preserve all analytical values, units, provenance, evidence labels, axes, warnings, omitted/gap states, and qualifications. If a private identifier overlaps analytical content, **recapture safely**; do not mask, repaint, blur, rescale, reconstruct or substitute the data. Crop only peripheral, nonanalytical content. Masks are opaque black rectangles over nonanalytical private chrome, never over analytical evidence. The owner must declare every analytical region and attest that this register is complete; software cannot infer semantic content from pixels.

The bounded tool is standalone stdlib Python, with no application/runtime imports, shell execution, network, Pillow or added dependency. It accepts only noninterlaced, opaque, 8-bit RGB/RGBA PNGs. It checks signature, structural order, CRCs, contiguous IDAT, exact end, bounded zlib expansion and image budgets. Its chunk whitelist is IHDR/IDAT/IEND plus validated sRGB/gAMA/cHRM/pHYs before IDAT. Text, EXIF, profiles, animation, unknown chunks, transparent pixels and compressed/file trailers fail closed. A capture with unsupported encoding or metadata is not admitted; obtain a supported browser capture rather than weakening admission.

Limits: 12 selected images; 32 MiB/input; 8192 pixels/axis and 8 million pixels/image; 24 million original-plus-candidate pixels and 96 MiB combined input/output PNG bytes/packet; 128 masks and 128 analytical rectangles/image. Private JSON/text files are each at most 1 MiB. No input filename may contain directories, shell syntax or arbitrary output names. Symlink inputs and nonregular files are rejected. Output paths come only from the owner's explicit CLI argument; packet filenames are generated, never supplied by the selection.

## Private selection contract

Use a new private directory with simple ASCII basenames. An unchanged screenshot may serve as both original and candidate. For a crop/mask, prepare the candidate locally **without resizing**. Coordinates below are integer `[x, y, width, height]`, top-left origin, half-open, in **original image native pixels**, not browser CSS pixels. All analytical regions and masks must fit inside the crop; masks cannot overlap each other or analytical regions. The candidate dimensions must equal the crop and its channel format must match the original. Every decoded sample outside masks must equal the corresponding original; every mask sample must be opaque black. The emitted PNG is decoded again and compared exactly with the candidate. Only pixel data is re-encoded; all optional chunks are dropped. This proves sample equality, not identical color-managed appearance across different viewers: the owner must review the emitted image as well.

Example private `selection.json` (replace the hash placeholders with the exact lowercase SHA256 values; these placeholders intentionally will not pass):

```json
{
  "schema": "pr8-media-selection.v1",
  "evidence": "controlled",
  "owner_review": {
    "real_capture": true,
    "controlled_only": true,
    "no_receipt_code": true,
    "privacy_reviewed": true,
    "analytical_regions_complete": true
  },
  "images": [
    {
      "original": "original.png",
      "original_sha256": "REPLACE_WITH_64_HEX_ORIGINAL_HASH",
      "candidate": "candidate.png",
      "candidate_sha256": "REPLACE_WITH_64_HEX_CANDIDATE_HASH",
      "ocr": "ocr.json",
      "crop": [0, 0, 1440, 1000],
      "masks": [[0, 0, 1440, 40]],
      "analytical_regions": [[0, 40, 1440, 960]]
    }
  ]
}
```

Do not copy these geometry values without inspecting the actual capture. No free-form public captions or owner names are accepted. Unknown selection fields are rejected. All review values must be explicit `true`, based on a real review, not defaults to bypass.

Create private `identifiers.txt`: one sensitive identifier or distinctive prefix per line, including names, usernames, hostnames, local path prefixes, account/address/receipt prefixes and other capture-specific secrets. No comments; every nonblank line is a literal comparison term. There must be 1–4096 terms, each 3–256 normalized characters. Shorter identifiers require visual review and longer context terms. The tool checks case-folded Unicode-normalized text, both whitespace-collapsed and whitespace-removed, using substring matching so prefixes match suffix-bearing identifiers. This cannot detect every OCR miss, homoglyph, symbol, graphic or unlisted secret.

Each private `ocr.json` must be exactly:

```json
{"candidate_sha256":"REPLACE_WITH_64_HEX_CANDIDATE_HASH","text":"actual complete offline OCR text of that candidate"}
```

Do not invent, prune or sanitize the OCR transcript to make a comparison pass. OCR must cover the entire final candidate. A transcript for a different candidate, an empty transcript, missing review or detected identifier rejects the whole selection. Hash binding is a consistency check, **not independent attestation that OCR or capture was performed**. Visual inspection and the lead's real execution remain required.

### Optional macOS Vision OCR, entirely local

If the installed macOS Swift toolchain and Vision framework are already available, the owner can use the following offline procedure. Do not install tools, use cloud OCR, grant new cloud access or upload an image. If the toolchain/recognizer is unavailable, stop and use an independently approved offline OCR method. Set `PRIVATE` to the existing private directory; keep the transcript there. The script reads only the explicitly named candidate and prints its hash-bound OCR JSON. Vision performs on-device recognition; recognition quality is not a privacy guarantee.

```sh
swift - "$PRIVATE/candidate.png" > "$PRIVATE/ocr.json" <<'SWIFT'
import Foundation
import Vision
import CryptoKit
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let data = try Data(contentsOf: url)
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
request.recognitionLanguages = ["en-US"]
try VNImageRequestHandler(data: data).perform([request])
let text = (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n")
let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
let result = try JSONSerialization.data(withJSONObject: ["candidate_sha256": hash, "text": text], options: [.sortedKeys])
FileHandle.standardOutput.write(result)
SWIFT
```

Review language coverage if the image contains non-English text. Read the entire candidate visually, including browser chrome, menus, tooltips, status bars and background windows. OCR does not establish absence of personal information.

## Exact admission CLI

From the production checkout, with `PRIVATE` and `PACKET` set by the owner to separate local paths:

```sh
python tools/pr8_admit_media.py \
  --private-root "$PRIVATE" \
  --selection selection.json \
  --identifiers identifiers.txt \
  --output "$PACKET"
```

`PACKET` must not already exist, must be outside `PRIVATE`, and its parent must already exist. No globbing or directory discovery occurs. The tool validates **every** selected image before creating output. It emits only `media-001.png`, subsequent selected PNGs, and `manifest.json` with hashes, dimensions, native-pixel crop/mask/analytical-region register, controlled classification and non-release status. No originals, OCR text, private filenames/paths, DOM, source code or identifier list is copied. The manifest is written last: interrupted output without a complete manifest is not an admitted packet. Ordinary write failures remove only this invocation's generated output. Existing packets are never overwritten. CLI failure messages intentionally omit private paths and text.

A successful exit means the mechanical pixel/identifier checks completed against owner-supplied inputs. It does **not** assert complete de-identification, correct OCR, complete analytical declarations, lawful redistribution, market evidence, or publication approval. Inspect the actual emitted PNGs and manifest before considering any publication. No real candidate has passed merely because this source or its controlled unit tests exist; the lead must execute and record the actual bounded admission.

## Before any publication

The responsible owner must approve the exact packet and destination separately, including rights, controlled labeling, crop/mask register, final visual/OCR review and retention period. Rejected captures and actual receipt code stay private. Delete only specifically owner-authorized private artifacts at the end of their retention period; preserve required audit/legal records privately. Removing a working-tree file does not remove a committed blob or a remote copy. A leak requires stop/revoke/incident review, not just another mask.

Audit **all newly reachable Git objects** for the proposed ref update, not merely the working-tree diff or tip commit: every newly reachable commit/tree/blob/tag, filenames and symlink targets, parent history, author/committer identities, commit/tag messages, trailers, embedded signatures, notes and other refs being published. Include large-file pointers and their separately hosted contents where used. Use the owner's approved **noreply identity** for both author and committer before creating publishable commits; inspect the actual metadata afterward. Do not rewrite another person's history or assume a local configuration repairs existing commits. Remove/rebuild a contaminated candidate privately under owner authority before publication. Also inspect the complete owner packet/archive for extra files, private paths, copied logs or DOM, metadata and any actual receipt code. Review images by decoding them, not just by grepping binary blobs.

**Source and financial-privacy limits:** this is a bounded engineering safeguard, not a confidentiality guarantee or permission to redistribute source data. OCR plus a private prefix list cannot establish that every identifier, account detail, restricted value or source-rights limitation has been found. Keep consent, source permissions, retention and final visual review independent of the mechanical checks. The tool, fixtures, worker and lead's technical checks confer **no release authority**; publication remains an explicit owner decision after the complete newly-reachable-object and packet review.
