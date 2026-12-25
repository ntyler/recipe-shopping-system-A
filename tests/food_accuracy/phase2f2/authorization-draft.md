# Phase 2F.2 · Draft for a future authorization

**Unissued. No requests or spending authorized.** This is proposed wording for the user to send only after a reviewed execution adapter and live safeguards are available. The [offline verifier](README.md) cannot send requests. If the implementation changes any bound input, this draft must be replaced after a fresh dry run.

```text
I authorize one AI Pantry Phase 2F.2 diagnostic evaluation under exactly this proposal fingerprint

0f489ef4c78928d83d23f53a4240a88fab1e405484154e7ac9575a0b5a5be4f7

Use only the 12 frozen public or synthetic cases and the exact 24 ordered packets in tests/food_accuracy/phase2f2/readiness/manifest.json. Use prompt B unchanged, pair-v1 unchanged, one trial per case on gpt-5.5-2026-04-23 and gpt-5.4-mini-2026-03-17. Keep the original validator, observer, grading rules and safety checks unchanged.

Across the entire run, including failures, interruptions and resumes, never exceed 24 total provider requests or US$11 in cumulative spending. No other API calls, retries, substitutions, warmups, probes, replacements or second runs. The earlier Phase 2F authorization is exhausted.

Before sending anything, reproduce the offline checks and fingerprint. Verify the reviewed execution adapter, current pricing and context limits, access to both snapshots, exclusive Pantry Evaluation project and key binding, absence of competing usage, and one durable ledger with trustworthy history. Use independent read-only evidence for provider checks without verification API calls. If any prerequisite is missing or unverifiable, stop and report the blocker. This does not authorize building or changing the runner.

Only the verified runner may use PANTRY_EVALUATION_KEY for authentication to the approved endpoint. Never access the clipboard, reveal or log a key, or use a fallback credential. Disable provider storage, redirects and retries at every layer. Use only the pinned serial settings.

Reserve each request permanently and its full maximum charge before sending. Maintain one exclusive ledger for all interruptions. Stop on insufficient headroom, ambiguous delivery, open reservation on restart, missing or invalid usage, project or snapshot mismatch, schedule or source drift, ledger error, stop marker, unclassified rejection, validator disagreement, lost diagnostic or privacy failure. Never reset or replace the ledger. Resume only from a verified clean boundary at the next untouched slot within the same authorization.

Keep only allowlisted diagnostics and accounting metadata. Do not retain raw responses, rejected text, private reasoning, credentials or exception messages. Keep semantic review blind and mark unreviewed answers pending.

Return a reconciled diagnostic and safety report even if stopped early. Show request counts, spend and holds, first-failure codes, coverage, normalization, matched outcomes and safety flags. Do not attribute new failure causes to historical rejections. Any false reassurance blocks advancement.

No production data, production changes, settings changes, deployment, commits, pushes, model selection, Phase 2G work or further evaluations.
```
