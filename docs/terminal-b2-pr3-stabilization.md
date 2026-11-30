# PR 3 stabilization: a restored selector is not a native session

**Local correction for owner review.** [PR 29](https://github.com/karisheen/Limit-Orderbook/pull/29) merged as `b7e04c9a9a5d9c6877e0146d6327ef5a6e62fcd5`, with the approved feature tree `76168972edb172d4325f266c3266240e6fe5b91f`. The [required PR job](https://github.com/karisheen/Limit-Orderbook/actions/runs/46315793985/job/141512250810) passed. The [separate main job](https://github.com/karisheen/Limit-Orderbook/actions/runs/46317428078/job/141517424223) passed the offline/build checks but failed one of 142 Chromium scenarios (138 passed, three live-only skips). All 17 analytical additions passed. The failing `price-action.spec.ts` had the same blob `51e609b2c3cb4819c72aed90b85aa85205c277b6` as on qualified PR 2. That does **not** date the race or rule out an effect of changed presentation timing.

## What the original failure establishes

The failed test's runner trace, browser actions, network records, attached response resources and backend access log were inspected separately. A and B below denote document owners, not published runtime IDs.

1. A's create returned 201. Its body was attached and read; the backend accepted A's WebSocket. The seek to D5000/6970 and subsequent play returned 200 in generation 2. Interval, candle and advancing-book assertions ran; the operator selected `4h`, then reloaded.
2. Navigation initiated a DELETE for A. Chromium recorded an aborted request; the backend recorded **200 for A**. The new document loaded its catalog and started its session POST about 461 ms after reload began. The new chart was visible and its persisted selector read `4h`; both `4h` assertions completed. Neither required a frame from the new document.
3. About 607 ms after reload began, `afterEach` started. The old `Promise.all` enumerated only body promises already appended by the response listener. The browser trace records `page.close()` starting **about 1.3 ms before** the listener's second body read. The second POST had 201 headers, but no attached body; `response.json()` rejected with `Target page, context or browser has been closed`. The late promise was outside the teardown snapshot. Page close completed, the fixture explicitly deleted A again (200), and the browser context closed later. The trace's hook-timeout annotation is not evidence that a 45-second wait caused the body error. These are client step timings; the backend access lines have order but no comparable timestamps.
4. In the next backend access line after the second create, the same HTTP connection logged a 200 DELETE for a **different ID**; the fixture DELETE for A followed on another connection. No accepted WebSocket for that different ID, second response body or registry inventory binds it directly to B. The ordering and the application's late-create/pagehide cleanup strongly suggest disposal of B, but the exact response ID and removal are not independently proved. A Playwright body-read failure does not prove the application could not read the body. DELETE is idempotent.

## Reproduction and ownership

On Intel macOS, one run of the **unchanged** original scenario passed on the real offline backend. A registry read after the test process exited found one paused owner. Its ID differed from the original ID in the run's WebSocket and DELETE records. It was absent at the next retained observation approximately 71 s later, with the same backend still running. No per-owner refresh, blanket DELETE or shutdown was used to settle it.

In a separate controlled experiment, an event gate held the reload's real create request until the old final UI assertions had passed. Chromium throttled only that create's response to 16 KiB/s; no payload was replaced. The old snapshot held one create, transport showed Connecting and no interval had been presented. Closing on the second 201 headers reproduced **the same body-read error text**. The unclaimed owner was still registered after explicit cleanup of A; it disappeared about 66 s later on the running server. With identical shaping but a body/stream/presentation barrier, two distinct owners were observed; B alone remained active at D169 with one native `4h` bar. After close, both were absent. This demonstrates the ordering hazard, not identical event timing or an explanation of Ubuntu scheduling.

`useTerminal` learns the ID only from a decoded create; an inactive scope with a late decoded ID sends a keepalive DELETE. Attached WebSocket cleanup joins removal. An idle, unattached owner may temporarily consume capacity: the default reaper uses a 60 s grace, nominal 10 s sweeps and active-work/lock checks, not a wall-clock disposal guarantee. The collection GET inspects membership without renewing activity; per-ID GET touches the owner. No permanent production leak or candle discrepancy was demonstrated.

## Local correction and scope

Only the price browser fixture changes. It tracks creates at **request start**, observes read failures immediately, drains the reads while the page is available, releases every identified owner and reports all failures. Only IDs learned from this page's native create responses are DELETE targets; registry differences are not ownership. The reload regression now requires a distinct decoded create, a matching WebSocket frame, a native `4h` request/response for that owner and cohort, and the exact applied bucket and close. It checks that A is absent while B is present and that neither remains after teardown. Original financial and interval assertions remain.

The other six analogous price/presentation fixture files were inspected, not rewritten. Shell reloads consume the replacement frame; named-grid reload waits for Connected. Analytical lenses, task navigation, price pagination and unified shell do not perform this reload. Their response-promise patterns are not a general guarantee against teardown errors. No production code, timeout, retry, preference, test identity or CI workflow changes.

**Separate historical observations:** PR 1 showed the committed D5000/6970 seek without its HTTP acknowledgement; dense-4's original owner reported generation 2 paused at D1672/1744 after its acknowledgement deadline. Neither retried the mutation or substituted an owner. The delays remain unexplained. Preserve the 15 s policy. The PR 4 handoff is to distinguish headers, decoded bodies, authoritative frames and actual owner disposal—not to implement new replay semantics here.

## Qualification and disposition

Local macOS x64, Python 3.13.5, Node 22.22.0, Playwright 1.58.1; one continuous offline backend, no between-test resets. The deliberately failing transport control is separate from the gates.

| Check | Result |
|---|---|
| Price fixture and directly related lifecycle cases | All five price cases and four lifecycle cases passed; zero registered owners before and after. |
| Actual corrected scenario, gated/throttled reload | Passed. Two 201 bodies, two distinct stream owners, only their IDs in successful DELETEs; both absent at completion. |
| Intentional page close at second 201 headers | **Failed as required:** the body failure surfaced in teardown's `AggregateError` alongside the test failure. Known A was cleaned up; the unidentified, unattached registration disappeared between +65.3 and +66.3 s after the immediate post-run read. |
| `./tools/check.sh --fast`; strict compile of changed fixture | Passed: fast native smoke, eight frontend checks, lint/format and direct fixture typing. |
| `./tools/check.sh --durations=20` | **2,222 Python and 315 frontend tests passed**, with the project's static checks and production build. All 49 rebuilt distribution files matched the accepted bundle. |
| Complete actual-backend Chromium | **142 collected in 19 files; 139 passed, 0 failed, 3 existing live-only skips**. One worker, zero retries; original scenario and skip identities unchanged, all 17 PR 3 additions passed. Registry empty immediately before and after, **before** server shutdown. |

**Independent technical disposition:** accepted for bounded local owner review after inspecting the corrected fixture, controlled positive and negative receipts, scope of DELETEs, and complete gate. A separate trace review distinguished the backend-only candidate ID from proved registration/disposal. The original CI failure artifact was verified against GitHub's SHA-256. Raw traces, backend logs, adverse runs, per-request evidence and exact input hashes remain private; none are packaged here.

The local candidate changes [the price browser fixture](../frontend/e2e/price-action.spec.ts) and this record only. No remote rerun or Ubuntu qualification of the correction. The owner decision is whether to publish this change for a **new protected check**, not whether to retry or relabel the red historical run.
