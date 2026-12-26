# Shopping performance checks

Aim for less than one second from clicking a recipe or Next issue to being able to edit the targeted ingredient. Measure Save through the refreshed quantities in the dock. Track unit search separately. Record the median and the slowest run alongside the number of samples. Six local runs help compare changes but cannot establish a production percentile.

## Repeat the measurements

Run the commands from the repository root in a test environment. The browser probe uses the same Node Playwright and Chrome setup as the shopping regression tests. The test fixtures create a temporary account and stub AI suggestions. They do not use the running site on port 5083. Run the two benchmarks separately and avoid running other CPU-intensive tests at the same time.

```powershell
python -m pytest -s -q tests/benchmark_shopping.py::test_browser
python -m pytest -s -q tests/benchmark_shopping.py::test_scale
```

The browser probe uses six new desktop sessions with 82 synthetic recipes and 220 shopping rows. It opens the cart, requests estimates, switches from Passion Fruit (Pitcher) to Inca Kola, searches for bottle, saves a correction, then opens the next issue. Browser timings include Playwright actions and waits. The recipe page is already open at the start. External provider latency and first page load are separate measurements.

The server probe measures a first and repeated cart request, two source lookups and a full review. It runs on 82, 250, 1,000 and 5,000 recipes with 220, 500, 2,000 and 5,000 list rows respectively. Two recipes use the normal editor fixture. The remaining scale records model simpler legacy JSON. The first request is cold for the staged data, though the operating system may have cached file contents. Response sizes are uncompressed bytes. The largest probe can take minutes.

## Initial local results

Six desktop Chrome runs on the starting revision `fbc8bc38` and six on the updated app gave the following timings. Values are in milliseconds, rounded to whole numbers. The slowest column also represents the nearest-rank 90th percentile for this small sample.

| Browser action | Prior median | Updated median | Prior slowest | Updated slowest |
| --- | ---: | ---: | ---: | ---: |
| Open cart with totals | 1,063 | 578 | 1,098 | 1,081 |
| Show estimates with stubbed AI | 534 | 421 | 570 | 440 |
| Open the linked recipe at the ingredient | 3,130 | 1,303 | 3,332 | 1,386 |
| Search for a unit | 110 | 116 | 131 | 117 |
| Save and refresh quantities | 2,353 | 1,295 | 2,583 | 1,397 |
| Next issue | 3,174 | 1,502 | 3,268 | 1,666 |

The server probes below show individual requests in milliseconds. The lookup column shows the second lookup. Initial reads still scale with library size. The 5,000-recipe cold cart was slower in the updated run even though repeated requests improved. Allow for machine load and repeat before treating a single result as a trend.

| Recipes / items | First cart before → after | Repeat cart before → after | Lookup before → after | Review before → after |
| --- | ---: | ---: | ---: | ---: |
| 82 / 220 | 320 → 304 | 296 → 104 | 307 → 82 | 285 → 88 |
| 250 / 500 | 917 → 943 | 879 → 257 | 819 → 208 | 823 → 233 |
| 1,000 / 2,000 | 3,677 → 3,171 | 3,617 → 863 | 3,311 → 758 | 3,317 → 854 |
| 5,000 / 5,000 | 16,024 → 18,026 | 16,351 → 6,035 | 15,490 → 4,528 | 15,887 → 5,894 |

## Guardrails for future changes

- Separate browser rendering and focus time from server processing. Use a confirmed save and an updated shopping row as the finish line. Never mark an unconfirmed edit as saved.
- Keep the initial header light. Reuse the mounted review when navigating between clean previews. Preserve pending corrections, recipe edit guards, history, keyboard focus, unit aliases, and mobile access.
- Only reuse derived shopping data for the same signed-in account and identical inputs. Read the current recipe, choices, SQL requirements and relevant unit definitions before reuse. Apply manual quantities, meal-plan contributions and shopper decisions against their current sources. Validate both the shopping version and recipe revision on writes.
- The process-local caches have separate serialized data limits of 32 MiB for recipe projections and 16 MiB for summaries. Guest requests bypass them. They contain no cached authentication decisions or write permissions. No Redis process or background worker is needed.
- Keep timing experiments opt-in. Use deterministic checks for repeated work, stale edits and navigation in the regression suite.

```powershell
python -m pytest -q tests/test_shopping_estimates.py tests/test_shopping_workspace.py tests/test_shopping_totals.py tests/test_performance_regressions.py
```

## Remaining work

On large libraries the server still reads the live recipe files and checks SQL choices before calculating quantities. A future index of ingredient contributions should validate changes to recipe files, quantities, selected options, aliases and meal snapshots, with a complete rebuild available when the index is uncertain. In the browser the full recipe form still supports Quick Edit. Measure the cost of constructing its hidden fields before changing how those fields are created.
