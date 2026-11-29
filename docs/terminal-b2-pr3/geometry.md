# PR3 final measured geometry

## Evidence and comparison boundary

This is read-only reconciliation of retained native DOM rectangles, candle readiness and actual screenshots—not a fresh browser run. The [baseline](baseline.md) is merged PR2 revision `718afbc4d06bca50dea1cde67e286b896935f315`; the earlier sparse candidate and failed dense attempts are historical observations, not the final candidate. The final sparse collection supplies 21 scenes and 23 interaction scenes in eight documents; the final dense collection supplies 225 scenes in four documents. See [gallery](gallery.md), [rendering](rendering.md), [verification](verification.md) and the separate review dispositions. Collection completion does not itself authorize acceptance, push, PR creation, merge, release or live operation.

## All 15 sparse comparison keys

Independently joined every baseline `theme/viewport/DPR/price` key to the final sparse candidate. **All 15 agree** on native source object, exact instrument, primary scope, candle source choice, interval, generation, prefix, first and last candle, candle count and six-cell grid. Session/frame identifiers are document-local and intentionally not compared as market identity or published.

Common identity: offline synthetic 180-second / 38-stream demo; Coinbase Advanced Trade BTC-USD spot; USD price/BTC quantity; **Session trades, 1m, primary, balanced, Price action**; paused **generation 2, D3485/6970, event 0, speed 1**. Exactly two native candles:

| Candle | Receive-UTC half-open interval, ns | O / H / L / C | Volume BTC | Closed |
|---|---|---|---:|---|
| First | `[1793545260000000000,1793545320000000000)` | `60000 / 60000 / 60000 / 60000` | `0.41` | true |
| Last | `[1793545320000000000,1793545380000000000)` | `60000 / 60000 / 60000 / 60000` | `0.48` | false |

Grid tuples `(x,y,w,h)` match in all pairs: chart `(0,0,9,8)`, orderBook `(9,0,3,4)`, obi `(9,4,3,2)`, timeSales `(9,6,3,5)`, cvd `(0,8,4,3)`, volumeZ `(4,8,5,3)`. A matching layout key does not mean an unchanged rendered field.

**Every rectangle below is the first Lightweight Charts price data canvas in CSS pixels**, not the enclosing panel, plot frame, volume pane, price axis or backing bitmap. `y / W / H` is viewport-relative; all sparse rows were sampled at scroll `(0,0)`. Its x is 68 on desktop and 6 at 390px.

| Comparison key | Native/grid match | PR2 y / W / H | Earlier sparse y / W / H | Final sparse y / W / H |
|---|---|---|---|---|
| dark-dull/1280x800/dpr1/price | all | 172 / 822 / 163 | 203.796875 / 822 / 146 | 172 / 822 / 179 |
| light-dull/1280x800/dpr1/price | all | 172 / 822 / 163 | 203.796875 / 822 / 146 | 172 / 822 / 179 |
| dark-dull/1440x900/dpr1/price | all | 172 / 942 / 236 | 172 / 942 / 209 | 172 / 942 / 236 |
| light-dull/1440x900/dpr1/price | all | 172 / 942 / 236 | 172 / 942 / 209 | 172 / 942 / 236 |
| dark-dull/1536x900/dpr1/price | all | 172 / 1014 / 236 | 172 / 1014 / 219 | 172 / 1014 / 236 |
| light-dull/1536x900/dpr1/price | all | 172 / 1014 / 236 | 172 / 1014 / 219 | 172 / 1014 / 236 |
| dark-dull/1920x1080/dpr1/price | all | 144 / 1302 / 366 | 144 / 1302 / 366 | 144 / 1302 / 366 |
| light-dull/1920x1080/dpr1/price | all | 144 / 1302 / 366 | 144 / 1302 / 366 | 144 / 1302 / 366 |
| dark-dull/2560x1440/dpr1/price | all | 144 / 1782 / 566 | 144 / 1782 / 566 | 144 / 1782 / 566 |
| light-dull/2560x1440/dpr1/price | all | 144 / 1782 / 566 | 144 / 1782 / 566 | 144 / 1782 / 566 |
| dark-dull/3840x2160/dpr1/price | all | 144 / 2742 / 966 | 144 / 2742 / 966 | 144 / 2742 / 966 |
| light-dull/3840x2160/dpr1/price | all | 144 / 2742 / 966 | 144 / 2742 / 966 | 144 / 2742 / 966 |
| dark-dull/390x844/dpr1/price | all | 360.796875 / 298 / 251 | 404.78125 / 298 / 226 | 404.78125 / 298 / 243 |
| light-dull/390x844/dpr1/price | all | 360.796875 / 298 / 251 | 404.78125 / 298 / 226 | 404.78125 / 298 / 243 |
| dark-dull/1440x900/dpr2/price | all | 172 / 942 / 236 | 172 / 942 / 209 | 172 / 942 / 236 |

### Earlier field loss and remaining narrow cost

The earlier 1280 header wrap moved the panel from y=107 to 138.796875 and shrank its height from 400 to 378.75. Its candle field lost 17px versus PR2. Final collection restores the panel to y=107/H=400 and gives the candle field **16px more than PR2**. At 1440 the earlier footer grew from 59 to 91px and the candle field lost 27px; at 1536 the footer grew to 79px and the field lost 17px. Final footer height is 59px at both and the original price fields return. Desktop 1920–3840 fields never changed in these three collections.

**390px is not geometry parity.** The final panel starts at y=275.78125 rather than 259.796875; Chart workspace chrome is 57px rather than 29px. Thus the first candle field remains **43.984375px lower and 8px shorter** than PR2, despite recovering 17px over the earlier candidate. Final plot-frame H=321 is not first-price-canvas H=243. The final footer is 139px (earlier candidate 175px; PR2 157px). Narrow toolbar and exact legend use explicit horizontal scroll affordances; not every control/value is simultaneously visible. The viewport screenshot cuts off lower provenance/footer content. This is a disclosed residual, not a claim that scrolling makes the field unchanged.

## Six themes and 390px reachability

All six actual theme IDs are present and enabled: `dark` (Midnight), `light` (Daylight), `forest` (Forest), `futuristic` (Neon), `dark-dull` (Graphite), `light-dull` (Paper). All six have final 1440×900/DPR1 Price captures with first canvas **y=172, 942×236 CSS** and zero horizontal document overflow. This is pairwise coverage, not six themes at every viewport or on every analytical surface. Dense native views exercise Graphite and Paper only.

Every one of the 21 final sparse scenes records zero horizontal document overflow. At 390×844 the ordinary page is **390×2656**, theoretical vertical extent **1812px**, versus PR2 390×2640/1796px. Retained interactions actually observe:

| Narrow state | Document height | Observed scroll y | Vertical extent H−844 |
|---|---:|---:|---:|
| Market entry | 2656 | 0 | 1812 |
| Expanded rail | 2805 | 0 | 1961 |
| Market after scroll | 2656 | 375 | 1812 |
| Source inspector | 2656 | 1812 | 1812 |
| Microstructure core | 3011 | 2167 | 2167 |
| Workflow inspector open | 2956 | 2058 | 2112 |
| Capture eligibility | 1206 | 362 | 362 |
| Research / simulation first read | 920 | 0 | 76 |
| System scopes | 1265 | 0 | 421 |

All these retained narrow interactions record zero horizontal document overflow. Arithmetic extents are not claims that every maximum was exercised. Pane-local horizontal scrolling and long vertical pages remain; book, tape and lower studies are not all in the initial viewport.

## Dense scene: a different composition and population

The dense offline synthetic recording uses six streams and **D1672/1744**, not the sparse demo. Price has 16 receive-UTC 1m candles (15 closed), first OHLCV **59961/59977/59939/59947/0.117**, last forming **60019/60034/60019/60034/0.072**. The bounded native grid, display-study population and price population differ; consult [quantitative boundaries](quantitative.md) and [populations](populations.md). Do not infer a dense speedup or PR2 field gain by comparing different active views, source cuts, scrolled screenshots or inspector states.

Actual candidate DOM and pixels report **native bid 60031, ask 60035, spread 4 USD / 400 ticks**, separately from grouped price rows. The latest retained tape capsule and first row report **15:24:19 UTC, 60034 USD, 0.002 BTC, unknown**; 50 shown / 100 retained is bounded tape, not full source history. PR3 adds independently labelled authoritative native ladder touch/spread beside the chart. The populated PR2 baseline image happened to show `Touch unavailable` in its header alongside a projected book; settlement of its native snapshot at that instant is not proven equivalent. This comparison therefore does **not** establish that PR2's header calculation was wrong or that PR3 repaired a native financial/readiness defect. Candidate values are observed DOM and pixels, not DTO values substituted for an unavailable display. Resting bucket overlay labels describe their sampled bucket; they are not the current ungrouped touch strip.

Dense Price first canvas: 1920×1080 at either DPR **y=144, 1302×366**; 1280×800/DPR1 **y=172, 822×179**. At 390px Graphite Price is **y=311.78125, 298×243**, at scroll y=93; its document y is **404.78125**, exactly the final sparse position. Paper is y=310.78125 at scroll 94. The apparent narrow improvement from comparing screenshot y alone is therefore false.

Native Canvas2D field/backing measurements, actual repaint limitations and timing are in [rendering](rendering.md). The [gallery](gallery.md) separates curated actual plot crops from full scenes and authored design references. No private manifests, runtime identities, local operator paths or unredacted walkthrough are published here.
