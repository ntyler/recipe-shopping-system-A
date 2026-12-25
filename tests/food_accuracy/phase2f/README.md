# Phase 2F · Option B evidence

The [decision report](../../../docs/food-rule-assessment-phase-2f.md) and [local explorer](../../../docs/food-rule-assessment-phase-2f.html) describe a single authorized evaluation. These files grant no authority to repeat it. The frozen plan, scoring key, provider driver and private accounting ledger remain separate. No evaluation key is needed for analysis.

## Tables

* [scores.csv](tables/scores.csv) contains condition totals, the 112-case sensitivity view, and overlapping strata. Each view is a separate slice. Never sum across views. A blank ratio indicates a zero denominator. Rates are fractions, times are milliseconds and costs are USD.
* [comparisons.csv](tables/comparisons.csv) contains the 15 possible condition pairs in each view. Differences in percentage points are first minus second. A unilateral win requires strict credit on exactly one side. Different outcomes include one-sided validation failures. Different valid decisions require both answers to pass.
* [cases.csv](tables/cases.csv) lists the fixed references and six decisions. The sensitivity column marks retained cases. P is potential conflict, X is cross-contact, N is no indication, V asks to verify, U is unknown and ! is invalid. The reference alone also uses M for possible concern. Both M and P require a P decision for strict credit.
* [review.csv](tables/review.csv) has one row per paid attempt. The letters on review IDs come from a different deterministic order per case. A review ID never encodes a fixed condition. The four editorial columns are 1 for pass and 0 for issue. Blank means no assessable model explanation. [editorial.json](editorial.json) holds the annotations keyed by review ID. The letters a, s, c and v identify a problem with applicability, support, conditionality or verification. Empty issue strings provide context only. The review is an AI reading. It is not independent human adjudication.

## Verify locally

From the repository root on the original Windows account, run the following offline commands. The first rebuilds the tables in memory and compares them with the saved files. The second shows all cases with model and prompt names hidden. It requires the original ledger. Keep the unmasked tables and the explorer away from anyone conducting a fresh blind review.

```powershell
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f/report.py
& .\.venv\Scripts\python.exe -IB -X utf8 tests/food_accuracy/phase2f/report.py --inspect 1 120
```

The verifier checks the approved manifest digest, corpus, ledger identity and sequence, slot checksums, debits and per-condition totals. It opens the unique original database in read-only mode. It does not initialize a provider, rerun inference or create a ledger. The private ledger is required for independent reconstruction of the retained explanations. The CSV tables omit free-text responses, while the offline explorer includes the supplied public or synthetic evidence and validated explanations.
