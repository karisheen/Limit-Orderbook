# PR 5 · Simulation, risk and research

**What happened to this run's money, and what was known at the time?** Simulation answers with an exact order review, consumed native depth, fees, balances and a separate accounting frontier. Research answers a different question: what did a persisted, unfunded experiment observe, exclude or fail to establish? Neither workspace turns a chart or a trial into an order.

![Held-out trial 441: a negative net payoff with dated assumed fees versus unavailable net payoff without fees](evidence/12-native-trial-ab-negative.png)

**Local qualification:** 2,222 Python and 361 frontend tests passed. On the actual offline backend, Chromium passed 160 of 163 scenarios with zero failures and the three pre-existing live-only skips. The earlier catalog reset and hidden-stream timing observation remain recorded, not reclassified as successes.

## Owner route

1. **[Operate the workstation](operate.md).** Configure a new synthetic spot run, review and explicitly confirm an IOC. Compare its requested, filled and cancelled quantities. Open the actual fill, linked manual rationale and separate read-only archive. An assumed price or fee in a draft is not a fill receipt.
2. **[Inspect the money](accounting.md).** Follow native isolated margin, a signed modeled payment, partial protective liquidation and debt. In the registered-source continuity case the market recovered to **D882** while accounting stayed at **D874**. The ledger did not invent the missing interval. [Final exact collateral at the historical prefix](evidence/17-v5-exact-settlement-balance.png).
3. **[Compare the studies](research.md).** Jump to held-out trial **441**. With the assumed fee, 59 net samples have a negative native markout. With fees unknown, the same feature population has **zero net samples and an unavailable payoff**. Gross, net, support, exclusions and funded portfolio returns are not synonyms. Open the failed scan as well as the completed reports.
4. **[Compare the actual screens](gallery.md).** Seventeen native-sized selections, with [hashes and derivations](evidence/captures.json). The two qualified-base controls, fourteen corrected-workbench photographs and final collateral-layout supplement are identified separately. A five-chapter, unredacted Chromium walkthrough is retained privately for the owner, not committed or proposed for publication.

## Decision record

- [Verification receipts](verification.md) · [negative outcomes and repairs](negative-outcomes.md) · [acceptance checklist](checklist.md).
- Independent [product/design](review-visual.md) and [financial-integrity](review-financial.md) decisions retain the initial holds, observed corrections and final bounded approvals. They are not owner or release approval.
- [Scope and rejected alternatives](decision.md) · [publication hygiene](retention.md) · [changed paths](inventory.txt) · [proposed PR, not opened](proposed-pr.md) · [PR 6 decision boundary and future integration](handoff.md).

All financial evidence here is offline and synthetic. The source, eligibility, economics, ledgers, notes and immutable reports belong to the existing native implementation. No production backend, API, schema, dependency, wallet or live trading integration was introduced. **Local owner review only:** no push, merge, deployment, publication or subsequent milestone is authorized.
