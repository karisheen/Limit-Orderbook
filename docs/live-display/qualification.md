# Phase IV.6 display qualification

**Authored protocol evidence only. No public-feed smoke or live-market qualification.**
This record summarizes owner-held measurements and retained gate receipts, not raw inputs,
logs or screenshots. Software cannot substitute for provider approval. The
[admission review](admission.md) still admits no provider; use the [owner guide](README.md)
for the offline scope and [research](research.md) for design/source attribution.

## What was compared

- Host: two-core Intel Mac, 8 GiB; Python 3.13.5, Node 22.22.0, npm 10.9.4,
  Playwright 1.58.1 and installed Chromium 145.0.7632.6. Lockfiles were unchanged.
- **C — control-before:** PR10 `b1c4b9c91095ebb7aaab8334ea0cba9388bfe4a0`, prebuilt frontend,
  single synthetic Kraken injection. This is **not** the multi-venue workload.
- **P1/R1/R2/P2:** serial ABBA runs `plain-1`, `retained-1`, `retained-2`, `plain-2`,
  using the **same backend and measurement script** throughout, after the socket
  retirement fix and before the separate end-of-budget correction. See the
  [reproduction procedure](../DEVELOPMENT.md#reproducing-authored-display-measurements).
  Plain uses frontend `ea099a56059108955285160d2ac07cfad88e128a`, before the small ordinary
  Find/Escape correction—not the complete final D application. Retained uses corrected
  #57 UI plus opt-in per-frame reference packing on that same backend.
- Each measurement launches a fresh backend and headless browser context, one document,
  numeric-loopback-only guards, blocked service workers and disabled HTTP cache.
  Startup begins at backend spawn **after** Chromium provisioning and includes health/source checks.
- Native qualification independently checks WebSocket book and individual prints, exact
  DOM touch/readiness, then two animation-frame opportunities. These are different milestones,
  not proof of physical paint or exchange-to-screen latency. Switches are four Kraken ETH/BTC
  selections; ordinary revisits acquire fresh native ownership, even when quotes remain warm.

## Startup and switching

All values below are milliseconds, rounded; launch includes backend startup.

| Milestone | C | P1 | R1 | R2 | P2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Backend healthy | 1719 | 1772 | 1489 | 1271 | 1369 |
| Launch → visible native touch | 5199 | 3256 | 2780 | 2629 | 2631 |
| Launch → independent book | 5149 | 3216 | 2733 | 2546 | 2583 |
| Launch → independent book + individual prints | 5306 | 3408 | 2944 | 2736 | 2785 |
| Launch → native DOM + two frames | 5405 | 3524 | 3033 | 2834 | 2885 |
| Navigation → native DOM + two frames | 3559 | 1745 | 1539 | 1557 | 1508 |
| Switch DOM + two frames, ETH/BTC/ETH/BTC | 793/880/856/766 | 1071/877/901/866 | 845/832/831/885 | 822/833/869/816 | 865/836/844/900 |
| Switch independent book + prints, same order | 726/812/795/715 | 1000/805/828/798 | 783/769/778/821 | 751/783/814/776 | 803/775/791/829 |
| Previously unmonitored native selection, DOM + two frames | — | 757 | 790 | 902 | 850 |

Do not attribute startup differences solely to packing: backend health time varies, P2
beats R1 at startup, and retained unmonitored selection is not uniformly faster. The PR10
control has different transport/source and workload paths; it is a historical control, not
an equal-work speedup denominator. Two observations per ABBA condition are not a distribution.

## Idle, pressure and browser cost

MB below means decimal million bytes. WS means **decoded localhost receive payload**, not
encoded wire ingress; HTTP means CDP encoded bytes. API request counts exclude driver probes.
CPU seconds are sampled process CPU; backend includes Python and the actual synthetic socket
source, unlike PR10's injection. Chromium CPU covers surviving CDP processes only. RSS is a
point-in-time sum that may count shared pages; heap changes include garbage-collection effects.

| Idle observation | C | P1 | R1 | R2 | P2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Elapsed seconds | 3.574 | 3.590 | 3.566 | 3.588 | 3.572 |
| Browser API requests / received WS frames | 26/17 | 26/16 | 28/17 | 28/17 | 27/17 |
| WS MB / HTTP MB | 2.233/0.190 | 3.730/0.206 | 1.269/0.224 | 1.264/0.225 | 4.011/0.216 |
| Backend CPU seconds / one-core % | 0.36/10.07 | 0.50/13.93 | 0.48/13.46 | 0.49/13.66 | 0.52/14.56 |
| Chromium CPU seconds | 2.58 | 2.94 | 2.55 | 2.47 | 2.64 |
| Renderer script/task/layout seconds | .452/1.455/.067 | .380/1.830/.093 | .304/1.407/.083 | .333/1.389/.092 | .383/1.594/.095 |
| Backend / Chromium RSS MB, after | 96.43/420.35 | 72.05/416.85 | 65.83/413.32 | 65.80/412.49 | 74.38/451.26 |
| JS heap MB, after / change | 21.93/+12.40 | 29.94/+19.86 | 17.40/+6.50 | 18.64/+7.83 | 29.74/+19.82 |
| Maximum animation-frame gap, ms | 16.8 | 83.4 | 16.8 | 16.8 | 16.8 |

Only P1 idle had a gap over 33.4 ms (also over 50 ms); the other idle runs had none.
Idle API work persisted: 19–21 market-data polls, five ladder polls and one sources/instruments
request each. Packing did not eliminate polling or HTTP traffic; retained idle HTTP was higher.

| 48-watch pressure observation (not present in C) | P1 | R1 | R2 | P2 |
| --- | ---: | ---: | ---: | ---: |
| Admission / observed duration, ms | 404/1139 | 436/1071 | 392/1051 | 592/1134 |
| Received WS frames / WS MB / HTTP MB | 5/1.115/.061 | 5/.433/.060 | 5/.431/.060 | 5/1.151/.051 |
| Backend CPU seconds / one-core % | .18/15.81 | .17/15.87 | .15/14.27 | .18/15.87 |
| Chromium CPU seconds | .90 | .83 | .79 | .94 |
| Renderer script/task/layout seconds | .118/.597/.043 | .098/.516/.034 | .087/.481/.043 | .119/.661/.039 |
| Backend / Chromium RSS MB, after | 68.99/513.11 | 66.49/540.09 | 66.89/506.84 | 75.11/592.26 |
| JS heap MB, after / change | 45.83/−.43 | 32.99/+10.25 | 35.78/+10.15 | 49.08/−11.49 |
| Maximum animation-frame gap, ms | 33.3 | 16.8 | 16.8 | 16.8 |

Each pressure window had seven API requests and no gap over 33.4 ms. These ~one-second
windows and ~3.5-second idle windows establish neither sustainable throughput nor leak freedom.
Across the complete observations, browser WS totals were C **4.380 MB/41 frames**,
P1 **8.523/50**, R1 **3.072/49**, R2 **3.105/50**, P2 **8.723/52**; HTTP totals were
**2.472, 2.885, 2.902, 2.899, 2.907 MB**, with **74, 85, 87, 88, 88** API requests.
Pooled idle decoded WS payload was **234,590 → 74,498 bytes/frame** (−68.2%,
33 plain vs 34 packed frames). CPU/RSS and timing are not uniform improvements.
Per-frame reference packing preserves causal analytical evidence rather
than dropping provenance; it does not establish provider bandwidth savings or faster markets.

## Native coverage, ownership and recovery

Four authored families cover BTC, ETH and SOL: Kraken spot-v2 and Coinbase Advanced Trade
USD spot, Binance.US spot-v3 USDT spot and Hyperliquid USDT-quoted, USDC-settled
perpetuals. The integrated starter monitor has
12 quotes alongside the primary's two native analytical subscriptions (book and trades).
The catalog has **49 active instruments**; **48** is a pressure-only watch scope, not 48 depth
subscriptions or proof that every catalog product has full native history.

In each ABBA idle sample there were four quote connections, 12 quote subscriptions and two
native subscriptions: six physical connections total, with no new attempts/subscriptions during
idle. Pressure retained four quote readers/48 quote subscriptions and the same two native
subscriptions/six connections. Transport subscription counters reached 50 cumulatively; they
are not 50 concurrent native streams. Changing the watch union did require reader
replacement; **after** admission, pressure windows made no further connection attempts.
Charged source payload varied 27.7–39.7 kB. PR10 idle had two sockets/two subscriptions and no new dials.

A separate **two-owner** experiment on the final candidate held BTC while another
document alternated ETH → BTC three times. Cold ETH, although quote-warm, required
**two fresh dials** each time and reached DOM + two frames in **1177.34, 804.30,
943.18 ms** (eight physical connections, native refs one).
Returning to shared BTC took **685.30, 678.05, 629.97 ms**, **zero** new dials, six physical
connections and native refs two. Both observed lane stream identities matched the held BTC
streams; the holder stayed unchanged. Quotes kept four connections. **The warm and cold
conditions use different assets**, so this is ownership evidence, not an isolated latency effect.

Final recovery receipt: one interruption sample per named BTC scope, 20 ms inter-poll
delay. First observations required valid book integrity and non-history prints.
After interruption, recovery required new quote, book and trade epochs, independent
native readiness and a fresh trade timestamp.

| Family | First book / mid / individual print, ms | Quote / native invalidation, ms | Quote / native recovery, ms |
| --- | ---: | ---: | ---: |
| Kraken | 316.89/343.39/550.96 | 8.01/8.03 | 533.77/899.81 |
| Coinbase | 286.19/286.18/539.88 | 7.68/7.69 | 521.98/793.08 |
| Binance.US | 291.86/291.85/291.86 | 7.62/7.62 | 530.63/702.71 |
| Hyperliquid | 280.76/280.75/280.76 | 5.20/5.20 | 525.52/714.73 |

The synthetic quote reconnect delay was 0.25 s, unlike production's ≥5 s. These are local
reception timings, not provider recovery promises. Recovery ended closed with zero connections.
All five reported comparison runs retired owners and joined gracefully: cleanup **334, 310,
409, 286, 318 ms** in C/P1/R1/R2/P2 order; C also reached zero physical keys/sockets/sessions.

## Final candidate and expiry

A six-second Chromium probe exposed an important distinction: all six source
connections had closed and quotes were withheld, but candles still said
“Polling” and an imbalance value remained. The corrected service fences live
analytical reads and completed snapshots, including previously admitted candle
sources. The browser clears the live workspace and stops study requests.
The repeated probe saw **six → zero connections**, no current touch, book,
analytics or price chart, **403** on renewed live admission, and successful demo
Step both before and after reload. The 10-second browser regression also checks
for late polling. This is application-level withdrawal, not secure RAM erasure.

One serial characterization after this change, **not pooled with ABBA**:

- Launch → visible touch **2,289 ms**, qualifying book **2,225 ms**,
  book + individual prints **2,585 ms**, native DOM + two frames **2,686 ms**.
  A previously unmonitored selection took **892 ms** through two frames.
- In 3.564 seconds: backend **0.45 CPU s / 65.90 MB RSS**, Chromium
  **2.73 CPU s / 404.19 MB RSS**, renderer JS heap **19.89 MB**.
  **27 API requests**, **216 kB** encoded HTTP, **1.274 MB** decoded WS
  in **17** frames, maximum animation-frame gap **16.8 ms**.
- **48** current rows in **369 ms**, still four quote + two native connections.
  In the subsequent **1.066 s**, backend/Chromium CPU **0.15/0.86 s**, ending
  RSS **66.88/522.52 MB**. Graceful join in **297 ms**, zero owners left.

The four new authority regressions, Ruff, mypy, 338 focused frontend tests,
ESLint, production build and all 12 authored display Chromium cases passed.
A separate local 470-case Python selection reached its shell deadline after
400 pass markers. The remaining 70 collected cases passed separately; do not
treat the interrupted invocation as a full-suite receipt.

## Visible results and limits

Owner-local after screenshots show the price-first desk, 12-market quote ribbon, distinct native
book/tape, exact-primary inspection, perpetual context and explicit partial/warming states;
the baseline directory instead shows the older pinned-market workflow. No images are published.
Review covered six themes and widths 320, 390, 1280, 1440 and 1920 with recorded horizontal
overflow zero. At 320/390, Book and Tape remain separate usable panes, not a simultaneous desktop
layout; only one/two ribbon buttons fit. At 1280, the short ladder showed one ask/two bids,
versus six each at 1920 after recentering: zero overflow is not equal information density.
The 1440 measurements table needed local vertical scrolling. Review/analytics receipts reported
no errors across session delta, resting, executed, context and settled read-only replay; return
to authored live restored 12 monitored rows. Earlier replay/return captures taken before settling
are not readiness evidence. Screenshots alone do not prove analytical correctness or accessibility.
No real mobile hardware, year-scale history, long soak, production load or broad multi-user
concurrency was qualified; the two-owner case is not a four-owner capacity benchmark.

## Non-successes, corrections and stopping points

- The first archived-baseline launch lacked its workstation demo fixture and exited before measurement. Restoring the complete baseline was necessary; that run is not a result. A first paired cleanup incorrectly accepted session removal before native join, leaving two physical keys; the corrected observer requires both zeros within the original three-second bound.
- The aborted `exact-d1` comparison needed SIGKILL after owner retirement. A targeted 12-frame socket case, with 11 frames queued and reading paused, exposed close-handshake backpressure: **400.96 ms/local 1006 → 1.04 ms/local and server 1000**, under a **0.4 s local bound**. The drained control was 0.96 → 1.16 ms, code 1000. This supports the retirement correction, not a claim that every possible SIGKILL shares that cause.
- Quote gates first failed mixed match/boolean typing and exposed sequence/canonical-ID/old-fixture issues; corrections preceded **529** targeted passes. Service gates first had **18**, then **6**, failures (imports/validators/lifespan/scalar messages, handshake versus active state, historical prints, fifth-session status); **147** isolated passes followed. Shared callers then exposed **18** timeout failures and two non-display cause regressions; scoped timeout/cause and Retry-After fixes preceded **957** focused passes and Python static checks.
- UI gates caught unsafe `finally`, optional indices, seven invalid browser assumptions about aliases/controls/partial prices, phone settlement overlap, Escape focus and ladder centering. Packing initially failed TypeScript's possibly-undefined reference check. Corrected retained receipts record **338 focused frontend passes**, **11 Chromium display journeys**, and, after retirement correction, **160 display Python passes plus Ruff/mypy**. The **14 ordinary Chromium controls preceded packing**; five focused browser cases subsequently passed the Find/Escape correction. These overlapping selections are not one combined suite total.
- Retained warnings include Starlette/httpx deprecation, ignored dependency `use client` directives and a >500 kB frontend chunk. Short successful runs do not remove those warnings, the polling cost, the mixed RSS results or the limits above.
- Stop before any provider connection without independent current rights for that exact scope; no credential or software confirmation replaces consent. Stop on blocked/unavailable identity, exhausted budget, stale/recovering lanes or failed retirement; do not silently substitute a market, renew limits by restarting, or count retained pixels as current evidence. No capture, financial workflow, PR10.1 or Phase V approval follows from this record.

## Hosted provenance

These are the preceding milestones, not qualification of the final presentation changes.

| Change | PR and successful PR run | Exact main merge | Main run |
| --- | --- | --- | --- |
| Quote engines/research | [#54](https://github.com/karisheen/Limit-Orderbook/pull/54), [49148115487](https://github.com/karisheen/Limit-Orderbook/actions/runs/49148115487) | `c2a56db330f0d7dd63bb7d58e76f0b95b0e4ee0c` | [49149224486](https://github.com/karisheen/Limit-Orderbook/actions/runs/49149224486), success |
| Bounded transport | [#55](https://github.com/karisheen/Limit-Orderbook/pull/55), [49152261481](https://github.com/karisheen/Limit-Orderbook/actions/runs/49152261481) | `357fd3b8a740435a7bfd89ba8bf271abcbe644a9` | [49153135430](https://github.com/karisheen/Limit-Orderbook/actions/runs/49153135430), success |
| Display service | [#56](https://github.com/karisheen/Limit-Orderbook/pull/56), [49153772296](https://github.com/karisheen/Limit-Orderbook/actions/runs/49153772296) | `301bcee1ac9665acf108b2849a73172a7e15d193` | [49154752201](https://github.com/karisheen/Limit-Orderbook/actions/runs/49154752201), success on attempt 2 |
| Integrated desk | [#57](https://github.com/karisheen/Limit-Orderbook/pull/57), [49160068401](https://github.com/karisheen/Limit-Orderbook/actions/runs/49160068401) | `25574debd8fc319521deb1ec0f3a96d71e17bbdf` | [49160987449](https://github.com/karisheen/Limit-Orderbook/actions/runs/49160987449), success |

The integrated desk's main run passed 4,719 Python and 584 frontend tests, lint,
types, production build and 216 Chromium cases. Its three pre-existing live-only
skips account for the other three of 219 discovered cases, one attempt each.
The final gate also requires the new expiry journey.

The first main attempt for #56 failed Microsoft APT InRelease HTTP 403 during Chromium dependency
setup before shard 1 began; other runners passed. All five jobs were freshly requalified on the
same commit, without relaxing dependencies, protections, assertions or tests. #57's first
[run 49158729825](https://github.com/karisheen/Limit-Orderbook/actions/runs/49158729825) failed
ordinary Find/Escape focus; correction `08993c57f899df5910f033215b7c4af3a19b1c8c` preceded the
green PR run above. Final IV.6E hosted qualification belongs to the associated PR checks and
its exact main-push Actions result, not an inferred success from these earlier runs.
