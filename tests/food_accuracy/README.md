# Pantry accuracy v1

[Findings and limitations](../../docs/food-rule-assessment-phase-2d.md) · [Sources](sources.md)

Run from the project root with the existing Python environment. On Windows replace `python` with `& .\.venv\Scripts\python.exe` as needed. The standalone tools import the evaluator from a disposable copy of application source and two public data files, with application settings and credentials removed. No real catalog, recipe content or account records are inputs. Output files must be new. Keep generated runs outside Git.

```powershell
python -IB tests/food_accuracy/cases.py
python -IB tests/food_accuracy/run.py --split dev
python -IB tests/food_accuracy/run.py --split held
python -IB tests/food_accuracy/run.py --out corrected.json
python -IB tests/food_accuracy/run.py --cached --out simulated.json
python -IB tests/food_accuracy/matrix17.py
```

The first command emits one fully expanded JSON object per line. The canonical digest checks the sorted-key Python JSON serialization of the entire list, independent of source file line endings. Never regenerate expectations from evaluator output. Bump the corpus version and re-review evidence before changing labels. Group related variants before a new split. Hold a fresh external product set for future claims about generalization.

For an independent baseline use the same runner with `--root` pointing at a separate source-only export of revision `afa9c161`. For example, from the current checkout with a fresh temporary folder on Windows

```powershell
$work = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString()))
git archive --format=zip --output="$work/original.zip" afa9c161 PushShoppingList/services PushShoppingList/routes PushShoppingList/workers PushShoppingList/app.py PushShoppingList/data
Expand-Archive -LiteralPath "$work/original.zip" -DestinationPath "$work/source"
python -IB tests/food_accuracy/run.py --root "$work/source" --out "$work/before.json"
```

Run the pytest files in an isolated **test checkout** containing application code, tests, synthetic fixtures and the required docs. Use a disposable home, no provider keys, local testing environment and no live databases. The full suite includes browser tests requiring the project's Node, Playwright and Chromium setup. Run `python -m pytest -q tests/test_food_accuracy.py` and `python -m pytest -q -s tests/benchmark_food_assessment.py` there. The latter explicitly exercises six mocked queue sizes. The matrix fixture uses the real two-person Household merge and a synthetic warm pair per rule for one identity. It scores marked observations, not every unmarked cell.

## Result files

- `results.csv` gives side-by-side outcomes for every ID. P means confirmed term, N no identified match, M possible, X cross-contact, U insufficient, V scoped verification, F preference, R requirement met, A missing requirement. Recipe component strings are ordered by the original ingredient list.
- Flags E exact, V accepted, R reassurance screen, U unsupported assertion, S source slot matched, X structural explanation, B shopping exclusion. Flags S and X enter percentages only for returned findings as defined in the report. For example a match can have source text but the wrong level of certainty.
- `breakdowns.csv` gives counts and ratios per run and stratum, with count pairs shown as numerator/denominator. Empty ratios mean undefined. Subgroups overlap across dimensions. `first_pass` is the historical reading when the held set was opened. `corrected` includes subsequent handling of incomplete evidence. `simulated_cache` injects six dated case-specific weak edges and leaves other cases unchanged.
- `performance.json` records machine observations, including Phase 2C comparison measurements. Counts and expected outcomes are reproducible. Timings will vary.

## Future authorized AI exercise

No live calls are part of Phase 2D. The following invocation is offline and uses fictional prices and a placeholder model for illustration only.

```powershell
python -IB tests/food_accuracy/live.py --dry-run --model example-only --limit 3 --budget 1 --context 128000 --input-rate 1 --output-rate 4 --prompt 2d --split held
```

1. Obtain authorization for this synthetic experiment and an isolated provider project. Verify the exact model snapshot, supported strict schema, current **upper** USD prices per million tokens, maximum context and any additional charges. Set a separate provider-side spending restriction where available. Do not use a fee model the estimator cannot bound. Use a dedicated session with no proxies or application credentials. Only `PANTRY_EVALUATION_KEY` is used as the evaluation key.
2. Dry-run each candidate with explicit limits, rates, model, split and prompt. Use the same cases and limits for each pair. The driver selects the frozen eligible single-name Avoid rows in corpus order, one per request. Never submit real labels or household data. The payload includes category, alternative terms and a name. It excludes the expected answer. Compare `2c` and `2d` with the same schema, output cap and current validation. Input planning uses serialized bytes divided by four. The conservative reservation uses the supplied full context plus 512 maximum output tokens **per attempt**. No provider billing guarantee is possible if the supplied bounds are wrong.
3. Only after explicit future authorization, replace `--dry-run` with `--live` and add `--out PATH` for a new directory. A provider key by itself never enables requests. No retries, one worker, 45-second timeout, no provider-side storage requested. Stop with Ctrl+C or create a file named `STOP` in the run directory. Remove that sentinel to resume with the same arguments and `--resume`. Each reservation consumes one slot even if the process dies. Preserve the manifest and all reservation files. Never reuse a directory across experiments. A changed prompt, schema, model, prices, limits or inputs blocks resume. Report failures and interruptions separately.
4. Compare two directories with `python -IB tests/food_accuracy/live.py compare PATH_A PATH_B`. Each case stores its sanitized validated finding and reason, token usage, estimated charge, returned model and elapsed time where available. Failures identify stage, class and HTTP status where known. No raw response bodies or private reasoning are stored. Compare only identical ID sets, isolate one changed variable at a time and report coverage.
5. Score this as **concern detection**, distinct from deterministic confirmation. A specific possible conflict can flag a positive. A no-indication on a positive is a miss. X requires a cross-contact response. Wrong warning kinds, abstentions, invalid responses and unattempted cases remain separate. A no-indication on a negative means no textual concern and gives no certification. Review each reason against the cited evidence blind to model identity, including unsupported justifications even on correct classifications. Record paired changes and report uncertainty by family. Run a separate, newly adjudicated product and restaurant set before any deployment decision. This driver does not measure OCR, recipe extraction or medical outcomes.
