# Pantry Evaluation · Private operator checklist

[Return to the preflight decision](README.md) · [Project administration guide](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform)

**Use existing read-only evidence first.** The links below identify the official dashboard locations for an authorized human reviewer. This report did not sign in, load private account data or make provider API calls. If a page is unavailable or requires a change, leave that check unknown and use an existing administrator record. Do not send requests, try a Playground prompt, reveal a secret, use the clipboard or change settings. Nothing in this checklist starts the evaluation.

Record the evidence date in UTC, the source type and one result per section. **Pass** requires evidence for all items in that section. **Unknown** and **fail** both block execution. Missing visibility means unknown. A contradictory value means fail. Stop at the first unresolved section if you only want the shortest path.

## A. Project and owner

1. In [Projects](https://platform.openai.com/projects), verify the intended API organization. Locate the active **Pantry Evaluation** project. If the organization-wide list is unavailable, use the project selector and [Settings](https://platform.openai.com/settings/organization).
2. Select that project and inspect **General** for the exact project name, project ID and geography. The runner expects the project ID beginning with `proj_`. Keep the full value private for local entry. A key tracking ID, organization ID or project display name cannot substitute for the project ID.
3. Open **Members** for the project. Establish the responsible owner and the operator's effective role. Identify authorized users and service accounts that could send traffic. If the owner or service-account inventory is hidden, use the owner's dated confirmation. The operator need not be the owner if effective permissions and exclusive custody are established.

**Pass** when the intended active project and its ID, owner and authorized users are unambiguous. Block on archive status, wrong organization, duplicate names without an ID match, unresolved ownership or unexplained access. [OpenAI documents project roles and visibility](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform).

**Safe reply** · Name matches, ID verified locally, owner confirmed, access accounted for. Omit the ID, member names, organization details and contact information.

## B. Credential assignment

1. Use an existing administrator inventory or a status-only record for **Pantry Evaluation → API Keys**. Check only the non-secret fields for the dedicated evaluation entry. Verify active status, expiration, intended owner type, effective permission to create Chat Completions, and any applicable key-level spend restriction. If a view would expose key material, use an owner's status-only summary instead. Never reveal, copy, edit, rotate or send a key.
2. Link that record to the original setup and the earlier local MATCH for the Windows user-level `PANTRY_EVALUATION_KEY`. The operator must have a trustworthy record of the original assignment and continuous custody, including no replacement of the Windows value, revocation, project change or rotation since then. Do not inspect the stored value, registry or environment.
3. Review the combination of project role and credential permissions. A read-only credential cannot perform the intended operation. Restricted access needs a verified applicable permission. See [platform permissions](https://developers.openai.com/api/docs/guides/rbac) and [project controls](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform).

**Pass** only with current status, sufficient permission and a documented chain to the unchanged Windows assignment. A matching name or active dashboard entry alone leaves the binding unknown. If continuity is unavailable, stop. No approved verification-only utility in this release can prove which secret is installed without accessing it.

**Safe reply** · Active and unexpired, endpoint permitted, assignment continuity established or unknown. Never include a key, any fragment, hash, tracking ID, credential screenshot or terminal output.

## C. Model access and limits

1. In [Settings](https://platform.openai.com/settings/organization) select **Pantry Evaluation → Limits → Model usage**. Check access to both `gpt-5.5-2026-04-23` and `gpt-5.4-mini-2026-03-17`. If the display lists only families or aliases, use current authoritative evidence of which snapshots the permission covers. Never substitute an alias.
2. Inspect project rate limits. Then open [Organization → Limits](https://platform.openai.com/settings/organization/limits) for the same organization. Review its usage tier, request and token limits, any shared pools and enforced caps. The lower effective limit governs. Positive limits alone do not establish enough unused capacity.
3. Confirm effective access to Chat Completions with structured output, default tier, reasoning effort none and 512 maximum completion tokens. The frozen schedule runs serially with no extra probes, retries or substitutions. Verify the available capacity for that pattern, accounting for shared traffic. [OpenAI's rate-limit guide](https://developers.openai.com/api/docs/guides/rate-limits) explains shared limits.

**Pass** when both dated models and the required operation are permitted with sufficient effective capacity. Block on unavailable snapshots, unclear mapping, a disabled endpoint, exhausted headroom or unknown restrictions.

**Safe reply** · Each snapshot allowed or unknown, endpoint permitted, project and organization limits sufficient or unknown. Omit unrelated models and account identifiers.

## D. Billing and routing

1. In project **General**, inspect geography and any data or inference residency restrictions. Confirm that the frozen global hostname `api.openai.com` is allowed for this workload. Resolve any required processing region and pricing effect from the [residency guidance](https://developers.openai.com/api/docs/guides/your-data) and current project terms. Leave settings untouched.
2. In [API billing](https://platform.openai.com/account/billing), review the API organization's current plan, available funding and restrictions. Inspect existing **Billing preferences**, applicable agreement and tax or fee treatment privately. Use a billing administrator's current determination if the interface cannot establish these facts. Do not infer tax treatment from a blank field, ChatGPT subscription or a rounded past invoice. See [API billing guidance](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform) and [tax guidance](https://help.openai.com/en/articles/9038389-updating-billing-information-tax-id-and-vat-id).
3. Compare actual terms with the [frozen rate and hold table](README.md#cost-and-access-checks). Check available headroom under organization, project and applicable credential limits. Distinguish alerts from enforced monthly limits. Account controls do not replace the runner's cumulative cap. [Spend-limit documentation](https://developers.openai.com/api/docs/guides/spend-limits).

**Pass** only if the Standard terms match, the frozen route is permitted, no additional charges apply to the run and the conservative bound holds. A different price, mandatory premium, tax, conflicting route or insufficient evidence blocks confirmation. The $11 ceiling is neither a target spend nor a reason to add funds.

**Safe reply** · Standard terms match, global route permitted, no extras verified, sufficient capacity. Report unknowns explicitly. Omit balances, invoices, contracts, addresses, tax details and payment information.

## E. Usage and custody

1. In [Analytics → Usage](https://platform.openai.com/analytics/usage), verify the organization and selected project. In organization analytics, scope the project filter to **Pantry Evaluation**. Check the UTC period from the known historical activity through the intended start. Include all sources initially. Compare requests and tokens by model and time. Use an owner-provided aggregate if you lack permission. Recent activity can be delayed. [Usage guidance](https://help.openai.com/en/articles/10478918-reviewing-api-usage-and-costs).
2. Reconcile earlier approved work separately. The [historical run](../../../../docs/food-rule-assessment-phase-2f.md) recorded 720 completed requests, 240 per model across three models, 257,736 input tokens and 51,052 output tokens. The 142-request checkpoint was included in that total. Prior activity is expected. Any unexplained later traffic, including test calls, needs resolution.
3. Check the independent operator log for this exact Phase 2F.3 fingerprint. Confirm the original operator, Windows user profile and machine, exclusive project use, no concurrent jobs or other clients, and no external interception, HTTP tracing, debugging or retry layer. An empty activity graph cannot establish these facts by itself.
4. For a first start, require positive evidence that this release has never been launched and that both live directories remain absent. If there was a prior launch, stop this first-start review. Require the original ledger and custody records and a verified clean boundary under the [recovery procedure](../../phase2f3/README.md#stop-pause-and-recovery) before considering continuation. Never remove, replace or recreate a directory or marker to clear a failure.

**Pass** only when the history is reconciled and exclusive custody is supported. Unknown delivery, missing records after a launch, concurrent use and inconsistent histories all block execution.

**Safe reply** · Time range checked, historical traffic reconciled or unexplained, exclusive custody confirmed or unknown, and previous launch status. Omit usernames, machine names, file paths, request IDs, application data and raw logs.

## Screenshots

No screenshot is necessary. A dated status-only summary is preferred. If visual evidence is essential, use an already-redacted image showing only the project name, relevant view label, date range and required result. For access, show only the two model rows and permission status. For usage, show only the selected scope, UTC period and aggregate counts. Hide the address bar, account and organization IDs, project ID, people, unrelated projects, personal data and all billing details. Never send an API Keys page, secret dialog, environment view or clipboard image. If safe redaction cannot be assured, omit the image.

## Status-only reply

Use the following only for another **read-only evidence review**. Replace each unknown only when supported. Keep the underlying private documentation locally.

```text
Review these Phase 2F.4.1 findings against preflight-02.
Verification only. No provider API requests, secret or clipboard access,
changes to settings or runner, operator entries or paid execution.

Evidence date and time in UTC — unknown
Evidence sources by type only — unknown
A  Project name and ID verified locally, owner and access accounted for — unknown
B  Active, unexpired, endpoint permitted, assignment continuously documented — unknown
C  GPT-5.5 dated snapshot permitted — unknown
C  GPT-5.4 mini dated snapshot permitted — unknown
C  Required endpoint, capabilities and effective limits sufficient — unknown
D  Frozen rates and route apply, no extra charges, capacity sufficient — unknown
E  UTC activity reconciled and exclusive custody confirmed — unknown
E  Prior launch of this exact release and local custody history — unknown
Unresolved discrepancies — unknown

Identify remaining blockers and stop before any live action.
```
