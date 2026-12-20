# ClaimCheck technical design

Engineering specification for v1.0 inputs · 21 December 2026 · Offline reviewer submission available. See the [release decision](release.md) for pending external verification and hosted rollout conditions.
[Release notes](release.md) · [Acceptance cases](ClaimCheck_Cases_v1.0.json)

## 1. Follow one check from input to evidence

For C03, `python -m claimcheck check policy.txt answer.txt` reads the following two UTF-8 strings in order. The demo passes the same pair directly to `check(reference, answer)`.

**Policy**

> The return window is 30 days from delivery. A receipt is required for returns. Return shipping costs $5. Gift cards cannot be returned.

**Draft**

> The return window is 30 days from delivery. We offer free doorstep pickup.

Validate both strings. Scan the unchanged policy into four spans and index their comparison keys. Scan the draft from left to right. Its first sentence matches the first policy key. Skip the separating space at position 43. The second sentence has no matching statement. The shipping price establishes nothing about pickup. Return both findings so the agent can keep the deadline and investigate the promise.

Expected wire example with illustrative reasons, derived from the fixture. The CLI writes this object to stdout and exits 0.

```json
{
  "schema_version": "1.0",
  "claims": [
    {
      "text": "The return window is 30 days from delivery.",
      "start": 0, "end": 43,
      "verdict": "supported",
      "reason": "The full statement matches the supplied policy.",
      "evidence": [
        {"text": "The return window is 30 days from delivery.", "start": 0, "end": 43}
      ]
    },
    {
      "text": "We offer free doorstep pickup.",
      "start": 44, "end": 74,
      "verdict": "not_supported",
      "reason": "I could not verify this statement from the supplied policy.",
      "evidence": []
    }
  ]
}
```

## 2. Scope and source review

The policy is the sole evidence for English drafts. A person decides what to send. Exclude real-world truth judgments, inferred eligibility, policy rewriting, automatic replies and keyword blacklists. A negative result describes a gap in evidence. A genuine conflict needs stronger proof.

The PRD defines behavior, the backlog sequences delivery and the JSON defines expected fields. Both documents include R01–R18. The supplied directory contained only those three inputs. No blacklist file or blacklist rule was found. Preserve the originals. Design choices below are proposals wherever the inputs leave discretion.

| Milestone | What ships | Exit evidence |
| --- | --- | --- |
| P0 · A1–A6 | Offline function, CLI, three demos, tests and README | About one hour to build, about one minute for a reviewer to run a fresh checkout |
| P1 · B1–B5 | Opt-in extended matching, explicit obligations, comparison report | All nine core and 14 extended examples pass in their own profiles, unseen errors reviewed |
| P2 · C1–C5 | Authenticated, read-only review integration | Separate quality, operational and human release decisions |

**Input audit performed.** Parsed the Word document, backlog and fixtures. C01–C23 occur once each. Slicing the decoded inputs at the supplied offsets reproduced 23 claim texts, 16 evidence excerpts, four required-fact occurrences and one ignored span. These checks establish fixture consistency only. Later P0 test results appear in the [comparison report](evaluation.md). Production performance and pilot results remain unmeasured.

## 3. Offline implementation

### Self-service policy trial

The [offline launcher](../review_demo.py) runs a Python standard-library HTTP server restricted to loopback. It serves the same [review interface](../ui/index.html) as the optional service. Each new session receives an independent policy and decision collection in memory. No API installation, database or cloud account is required. The launcher is intended for local testing with non-sensitive text. It offers no hosted identity or approval controls.

**Try your policy** accepts pasted English text or UTF-8 files for both fields. The browser uses LF line breaks in textareas, so offsets refer to the text shown in the editor. Use the CLI to preserve original file line endings. Select Core for whole-statement comparisons or Extended for additional English rules. A preview lists the first distinct occurrences of policy statements. A selection binds up to 50 obligations to their exact spans. Editing the policy clears the selection. A new revision never inherits approval of an example paraphrase. The separate built-in examples remain available.

The trial replaces the custom policy only within its originating session. It rejects outdated revision IDs and checks for concurrent changes before recording a decision. The desktop trial stores the most recent 200 decision identifiers and finding metadata per session. Explicit JSON downloads include the current result with excerpts. Stop the process to release session memory.

### Boundaries and cost

P0 uses Python 3.11+ and was tested on 3.11.3. Demo and test data live in `documents/ClaimCheck_Cases_v1.0.json`. Keep P0 in `claimcheck.py` with standard-library `argparse`, `json`, `pathlib` and `unittest`. Put tests in `tests/test_claimcheck.py` and commands in `README.md`. No package install, credentials, database, model, network or framework. Literal matching is reproducible within the time budget but misses paraphrases.

```text
demo → C01–C03 inputs ─┐
files → UTF-8 decoder ─┴→ check → validate → scan → compare → assemble → JSON or demo text
                           ↑
                     Python callers
```

The pure function accepts strings and returns a JSON-compatible dictionary. Only the demo loader and test harness know the fixture path, resolved relative to the module. Pass only input fields. Keep IDs, descriptions, expected values and exit codes out of the engine. Build all output before writing. Render demo findings with case, claim, verdict, reason and any quotes.

### Positions, boundaries and comparison

1. Validate the reference first, then the answer. Reject nonstrings, empty strings and whitespace-only strings. Read files with strict UTF-8 decoding and `newline=""` to preserve CRLF. Never strip the original buffer.
2. Scan by Unicode code point. Emit immutable `Span(text,start,end)` where `0 <= start < end <= len(source)` and `source[start:end] == text`. Skip outer whitespace by moving indices. Retain punctuation, internal spacing and each occurrence. Never recover offsets by searching for extracted text.
3. Close a simple statement at a run of period, question or exclamation marks followed by whitespace or end. Keep decimal points inside numbers. Protect recognized abbreviations such as Mr. and e.g. inside sentences. Keep uncertain boundaries together and emit the final unterminated segment. A newline alone is whitespace. Leave compound clauses intact in core. Document abbreviations, quotations and complex clauses as limits.
4. On copies only, collapse whitespace runs to one space, trim and remove at most one ordinary terminal period, preserving ellipses. Keep case, accents, signs, currency, units, qualifiers and negation. Never support an empty comparison key or use substring similarity.
5. Store the earliest policy span per key with first-write-wins insertion. For each answer span emit one claim with that original text and a nonblank reason. A full match carries one original policy quote. A miss carries an empty list. Expected time is linear in total input plus output size with a hash index. Memory scales with the policy index and result.

**Position test.** For draft `"  Café  ☕.\r\nCafé ☕."` and policy `"Café ☕."`, draft slices [2,10) and [12,19) differ in spacing. Both match policy [0,7). The CR and LF occupy positions 10 and 11. Add an emoji outside the basic multilingual plane to UI tests. Browser integrations must convert code-point boundaries to UTF-16 positions and account for any editor newline conversion before highlighting. If the selected text differs, invalidate the highlight and recheck.

### Failure contract

| Condition | Function or adapter | CLI |
| --- | --- | --- |
| Complete, including negative findings | Return result | 0, JSON for check |
| Blank or wrong type | Raise typed input error with `invalid_reference` or `invalid_answer` | 2 |
| Unreadable file, bad encoding, bad arguments | Proposed `unreadable_reference`, `unreadable_answer`, `invalid_arguments` | 2 |
| Internal error or incomplete result | Propagate to boundary, map to `processing_failed` | 1 |

On failure return no report, leave stdout empty and write only a short code to stderr. Override parser diagnostics that echo arguments. Test two bad fields, invalid bytes and an injected failure. Keep the demo and tests available offline.

## 4. Extended engine and compatibility

### Profile selection

**B1 implementation.** The [checker](../claimcheck.py) resolves the profile and verifier before scanning. Core uses the literal verifier. Extended adds the approved receipt wording only for the exact English policy revision, including line endings. Each rule must point to an existing policy statement. Unknown profiles, incompatible or missing verifiers and unsupported languages fail explicitly. The [tests](../tests/test_profiles.py) cover both interfaces and rule isolation.

**B2 implementation.** The extended extractor identifies standalone greetings and keeps their exact spans in `ignored`. It emits `no_claims` for greeting-only drafts. For sentences joined by ?and?, each part must have an explicit subject and a recognized predicate. A shared qualifier or uncertain boundary keeps the original span together as `needs_review`. Exact evidence is retained when available. The [extraction tests](../tests/test_extraction.py) cover C08, C12, C13 and additional controls. This limited grammar can over-defer and miss unfamiliar conditions. Core still checks one sentence at a time.

**B3 and B4 implementation.** [Policy rules](../policy_rules.py) parse a limited English grammar into topic, value, plan, unit with time anchor and condition. Decimal amounts avoid floating-point rounding. Compare applicable passages before accepting literal support. The first original span represents repeated identical statements. Other wordings and exceptions may escape conflict detection. Keep a human reviewer in the loop.

[The local registry](../claimcheck.py) binds deadline, receipt, shipping and gift_cards to the exact example revision. Resolve each text to its original policy span. Reject unknown IDs or stale offsets. A final pass reads citations and possible partial coverage without mutating claims. Extended results add `fact_statuses` and use `ambiguous_fact:<id>` for uncertain coverage. See the [CLI and Python examples](../README.md#check-required-facts).

**Target pilot contract**

Keep `check(reference, answer)` on core. Add keyword-only `profile="core"` and `required_facts=None` in P1. Offer explicit extended selection in the CLI with `--profile extended` and an optional `--facts FILE`. Select the profile from fixture stage in the harness, never from claim content. Reject unknown options, unknown profiles, unavailable verifiers and extended-only settings on core before evaluating. Select policy-scoped, language-scoped rules from a validated registry. A new policy without approved rules gets no borrowed equivalents.

Core stays on schema `1.0`. Propose `2.0` for extended results because two new verdicts can break existing consumers. B1 uses this version provisionally for local testing. Confirm it with the integration owner before external adoption. The fixtures leave this field open. Preserve span and reason semantics. Always include ordered `ignored[]` spans, `missing_fact_ids[]` and `flags[]` in extended results. Reject incompatible requests explicitly. Add optional fields within a major version.

### Extraction and evidence decisions

Separate extraction, verification and obligation coverage into pure functions. A parser returns ordered spans with explicit ignored spans and any unsafe splits. A verifier receives a claim and the pinned policy index and returns verdict, reason and evidence. A checklist pass reads these decisions without changing them. Use a small set of reviewed English patterns first. A broader parser must pass the same contract and comparison runs before replacement.

- Split independent clauses only when both retain subjects and actions. C08 yields [0,42) and [48,78). Keep shared conditions, exclusions and negations intact. Route an unsafe split such as “If unopened, returns and exchanges are allowed.” to review as one span.
- Ignore only clear nonclaims such as C13. If none remain to check, emit `no_claims` and route to Review. Keep unrelated factual assertions such as C12. Evaluate relevance only with explicit scope.
- Index **all** applicable policy spans by subject and action. Parse plan, condition, exception, quantifier, polarity, value, currency, unit and time anchor into separate fields. Preserve unknowns. Use decimal amounts without rounding. Compare all candidates in policy order before choosing a result. Never manufacture evidence from parsed fields.
- Apply the following precedence. For multiple relevant quotes, deduplicate by position and retain policy order.

| First applicable decision | Evidence and examples |
| --- | --- |
| Unsafe split, inconsistent applicable rules or unresolved plan → `needs_review` | C14 cites [0,43) and [136,179) despite an exact 30-day match. C20 cites Standard [0,25) and Premium [26,50) because no plan was specified. |
| Direct exclusion or incompatible value under the same conditions → `contradicted` | C07 cites 30 days from delivery against 60. C16 reverses gift card eligibility. C18 makes a universal promise defeated by the same explicit exception. C11 reverses the receipt requirement. |
| Entire statement established → `supported` | Cite the exact source for a literal match or an approved equivalent. C19 maps “You need a receipt for returns.” to [44,78). Match the entire wording and reject the negated variant. |
| Insufficient evidence → `not_supported` | Empty evidence for changed anchor C15 or added billing unit C17. A missing qualifier cannot establish a direct conflict by itself. |

Core C04 has no full match for 60 days and therefore no quote. Extended C07 uses the same inputs and can prove a conflict. Core C21 matches a revised 60-day policy. A fixed list of forbidden numbers would fail this test.

### Checklist lifecycle

Resolve each selected ID against the policy owner's fact registry for this revision. In local tests seed the receipt registration from the policy sentence independently of expected outputs. Require a nonblank unique ID, integer bounds, exact text, correct registered span and matching policy. Reject unknown, duplicate, stale or malformed entries as one input failure before checking. Without a checklist return an empty missing list.

For each obligation in declaration order, collect relevant decisions. A supported equivalent satisfies it (C10, C19). A direct contradiction is reported once through its claim (C11). Conflicting coverage or uncertain applicability sets a review flag linked to the fact. Only absence adds the ID once (C09). Test the same draft with and without a checklist to prove claim decisions stay fixed.

**Upgrade example.** Replace 30 with 120 in the original deadline. The receipt moves from [44,78) to [45,79). The old slice now starts with a space and loses its period. Reject the old binding, have the editor reselect the sentence, validate the new exact span and compare both versions. Even a same-length change such as C21 requires revalidation.

## 5. Hosted service and reviewer workflow

### Local revision lifecycle

C1 is available offline in [revisions.py](../revisions.py). SQLite provides transactional writes without installing a database server. This local implementation supports development while the independent B5 review remains open. It does not authorize a hosted pilot.

1. Open `RevisionStore(path, workspace, policy_id)` on a local file. Use `create` to save an immutable draft with its profile, exact English policy, explicitly selected facts, named checklists, equivalent phrases and optional timezone-aware effective and expiry times. The default is effective immediately without expiry. A new ID versions all components together. Even unchanged text inherits no rules implicitly. Corrections create another draft.
2. Call `compare(revision, probes)` with a nonempty mapping from synthetic test IDs to answers. It checks the current and proposed versions without a checklist and with each named checklist. Inspect the report before approval. A missing side means the version or checklist was absent. Rows preserve claim positions, verdicts, quote positions, flags and obligation results. Keep test inputs separately for replay. Retrieve the report with `report(report_id)`.
3. Call `approve(revision, report_id, actor=...)` after reviewing changes. Approval requires valid bindings and the matching comparison against the current activation sequence. Activate using the report's `base_seq` as `expected_seq`. A SQLite write transaction verifies the sequence and appends the next event. The latest event selects the active bundle. Previous active revisions become retired. If another writer wins, compare again before approval. For an already approved but stale candidate, create a new draft and comparison.
4. Use `check(answer, draft_revision=..., checklist=...)` to capture the active revision in a short transaction. Evaluation uses the captured contents outside the transaction. Every decision records the immutable bundle, activation sequence, profile, rules, checker build, schema, draft and optional checklist revision. `decision(check_id)` returns metadata and verdicts without the answer or quotes. `inspect(revision)` returns the policy and approval details. `history()` lists switches.
5. Restore a previously active, still valid revision with `activate(revision, expected_seq=current_seq, actor=..., rollback=True)`. This adds a new event. In-flight checks keep their previous snapshot. [Concurrency tests](../tests/test_revisions.py) exercise the live switch, stale writes, original decisions and rollback.

**Operating limits.** The file contains plaintext policy content, rule definitions, probe IDs, actor labels and decision metadata. Use synthetic identifiers. Direct C1 library calls trust the caller. The C2 service enforces workspace, role, expiry and deletion controls at the HTTP boundary. The build fingerprint covers the checker, rules and revision module. A mismatched build fails closed. Retain the matching source for replay. Cross-build migration is outside this local prototype. The [demo](../revision_demo.py) uses a fresh disposable file and synthetic approvals.

### Local API implementation

The [C2 contract](api.md) documents the implemented routes, example requests and controls. [FastAPI](../api.py) validates local bearer credentials before interpreting the body. The [service adapter](../service_store.py) reads the requested and active revisions in one SQLite transaction, checks the pinned snapshot outside the transaction and validates all result spans before persisting metadata. The service uses a dedicated file and a provisional 30-day retention period. [API tests](../tests/test_api.py) cover access decisions, invalid inputs, partial processing, expiry and deletion.

### Local reviewer implementation

The [review page](../ui/index.html) and [client logic](../ui/review.js) use native controls, an editable textarea and a separate highlighted view. The client slices Unicode code points and compares them with the supplied claim and policy text before displaying results. Each run has a new draft ID and request sequence. Edits invalidate pending responses. The page verifies the active policy before rendering and through periodic checks. [Reviewer instructions](api.md#reviewer-workspace) describe polling latency and manual review.

Feedback requires reviewer access and a retained finding in the same scoped decision. SQLite stores separate append-only corrections using a controlled explanation vocabulary. Deleting the decision also removes its corrections. No code promotes a correction to a rule or test. The [DOM checks](../tests/review.cjs) cover state precedence, stale responses, evidence navigation and feedback. Browser rendering and keyboard behavior with real assistive technology still require inspection.

### Proposed deployment and data model

After B5, place the same engine behind a Python HTTP service, for example FastAPI, with a PostgreSQL transaction for version changes. Use the support tool's authenticated session and editor integration. A single service avoids separate worker and queue failure modes for the synchronous check. Confirm the identity provider, UI hooks and hosting environment before integrating. Keep external model calls disabled.

| Record | Key data and invariant |
| --- | --- |
| Policy revision | Workspace, policy ID, revision, original text, effective/expiry times. Freeze approved content. |
| Bundle | Immutable policy, profile and rule revisions, language, verifier build, schema, fact registry, checklists and equivalents. Store validation and comparison references. |
| Activation | Workspace and policy key, current bundle pointer, activation sequence, actor and time. Append history on each switch. |
| Decision | Opaque check ID, workspace, draft revision, bundle and component versions, checklist revision, schema, time, outcome codes and approved finding IDs. No draft or quote by default. |
| Correction | Workspace, check and finding IDs, correct/incorrect/unclear, reviewed explanation, time. Limit free text to approved redacted content. |

Use workspace-scoped keys and foreign keys. Agents check, reviewers add corrections, editors prepare drafts and approvers activate reviewed bundles. Verify each operation and object against the authenticated workspace. Deny other access. Keep policy storage separate from expiring decision metadata. Keep live drafts in memory. The support tool must supply the exact authorized draft revision for later reconstruction. If unavailable, show that limitation. Never reconstruct it from a newer draft.

Move draft → approved → active → retired. Before approval validate spans, run the comparison suite and show every changed verdict. In one transaction verify expected current pointer, switch it and append history. At request start read one immutable snapshot, then evaluate outside the transaction. An in-flight check finishes on its pinned version. Restore a validated prior bundle by a new activation event affecting future checks only. Test concurrent activation, rejected stale writes and rollback.

### Proposed HTTP contract

`POST /v1/checks` accepts JSON over the authenticated connection. The transport version and result schema are separate. Example identifiers are illustrative.

```json
{
  "draft_revision": "d7",
  "answer": "The return window is 30 days from delivery.",
  "policy_id": "returns",
  "policy_revision": "p3",
  "checklist_id": "returns-disclosure",
  "profile_revision": "p3",
  "result_schema": "2.0"
}
```

Resolve workspace from identity, reject workspace overrides and validate the requested active bundle. Resolve optional checklist within that bundle. Proposed maxima are 100,000 policy code points, 5,000 answer code points and 50 facts. Enforce on ingestion and resolution. Accept boundaries and reject one over. Treat content as data. Never truncate.

- **200** returns `check_id`, `draft_revision`, `policy_id`, `policy_revision`, `bundle_id`, `activation_sequence`, `profile_revision`, `checker_build`, `checklist_revision` (nullable), `result` with schema and arrays, and stable finding IDs for feedback. Validate completeness and slice integrity before success. For the example with a registered receipt obligation, expect a supported deadline and missing receipt, hence Revise.
- **Errors** return only a code and opaque request ID. Use 400 malformed request, 401 missing identity, 403 forbidden operation, 404 missing or inaccessible object, 409 expired or stale revision, 413 limit exceeded, 422 invalid checklist or incompatible configuration, 503 verifier unavailable, 504 deadline exceeded and 500 internal or incomplete result. Never substitute another policy or send partial findings as success.
- **Feedback** via `POST /v1/checks/{check_id}/feedback` validates reviewer, workspace, finding, label and sanitized explanation. Return 201 with a correction ID. Keep the original decision immutable. A quality lead reviews disputes, removes identifying details and approves synthetic regression examples. Feedback cannot update live rules.

### UI state and failure drills

Bind results to the editor's request sequence, draft revision and active policy bundle. Invalidate immediately on edits or activation events and revalidate currency before displaying clearance. Ignore late responses. For a current run, failures or missing fields yield **Unavailable**. For completed results choose **Review** for ambiguity, unresolved flags or no claims, then **Revise** for unsupported, contradicted or missing facts, then **Checked** only for at least one fully supported claim and no issues. Preserve every finding even when Review wins.

| Drill | Expected observation |
| --- | --- |
| Agent requests another workspace's revision | 404 with no policy details. Unavailable and manual review remain visible. |
| Verifier stalls | Cancel at three seconds. Show Unavailable with retry and manual route. No stale clearance. |
| Draft d7 changes to d8 during retry | Show Out of date immediately. Ignore the late d7 response. Apply the same rule to a bundle switch. |
| Retry d8 against current policy | Use a new check ID. Show Checked only if all conditions pass. Otherwise link each issue to the matching words or missing obligation. |

Make all findings, evidence and gaps reachable by keyboard with meaningful text labels and visible focus. Announce state changes. Preserve selection context and all reasons. Keep send controls under agent control.

## 6. Verification and release

### Regression and independent evaluation

Compare only expected object fields recursively, matching array lengths and order exactly. Assert schema, nonempty reasons, source slices and deterministic repeats separately. Check exit codes in subprocesses. Deliberately force all-supported behavior in a disposable test run and require C03 to fail on claim two. Restore and rerun. Add unseen fee, refund, decimal, negation, condition, Unicode and duplicate examples. Passing fixtures alone cannot measure field accuracy.

For production reserve at least 200 representative approved drafts, 500 human-labeled claims and 100 unsupported or conflicting claims across policies. Group related drafts and paraphrases before splitting to prevent leakage. Keep development examples outside the holdout. Two reviewers independently label original spans, conditions, applicable evidence, verdicts, obligations and severity without seeing predictions. Resolve disagreements with documented rationale. Freeze inputs, labels, policy versions and split manifest. Match predictions to labels one to one by span and meaning with conditions intact. Count duplicate predictions separately and missed labels in recall denominators.

| Proposed gate | Numerator / denominator |
| --- | --- |
| Support precision ≥98% | Correct support with valid evidence / all predicted support |
| Support recall ≥85% | Correct support with valid evidence / human-supported claims |
| Claim recall ≥95% | Intact matched claims / all human claims |
| Conflict recall ≥90% | Correct contradictions / all human contradictions including missed claims |
| Omission recall ≥90% | Correct missing IDs per draft / all labeled missing obligations |
| Review rate ≤20% | Review drafts / completed current drafts, also by policy |

Report raw fractions, percentages and 95% intervals by resampling draft families with a recorded seed. A zero denominator is unverified. Track incomplete and stale runs separately. Quality owners must confirm thresholds and how intervals affect decisions. Do not tune on the final holdout.

**Observed B2 comparison.** [The reproducible report](evaluation.md) records build digests, case-level changes and diagnostic rates. Core remained 9/9. Extended moved from 5/14 to 14/14. C14 changed from an incorrect approval to review with both quotes. C20 also routes to review. B2 rejected C19 with a checklist. The current check supports the approved equivalent and satisfies the obligation. The negated variant is contradicted in [the pilot tests](../tests/test_pilot.py).

**Pending independent evidence.** Follow the [review guide](reviewer-guide.md) for grouped splits, two-person labeling, adjudication and manifest checks. Development intervals do not establish release performance.

Attach per-policy counts of fixes, regressions, false approvals, newly deferred cases and unchanged errors. Review fees, deadlines, exceptions, plan names, negation and eligibility separately. Block any unresolved critical false approval, add a regression and rerun before expansion.

### Operations and rollout

- Log request IDs, versions, duration, outcome and failure codes only. Exclude draft text, quotes, identifiers and payloads from logs, traces and errors. Confirm allowed metadata and proposed 30-day retention before hosting. Expire linked records, check deletion and repeat after restore. Test with synthetic markers.
- Run 10 requests/second for 15 minutes (9,000 scheduled) with 10,000-character policies and 1,000-character drafts. Record hardware, build, concurrency, actual counts, p50/p95/p99, resource peaks, failures, timeouts and incomplete runs. Proposed p95 below one second with a three-second deadline. Include failed requests in the report.
- Target monthly availability ≥99.5% measured as completed valid checks / valid requests. Count timeouts and incomplete checks as failures. Alert above 1% failures in five minutes with at least 100 valid requests. Exercise the threshold, operator response and recovery.
- Shadow approved drafts without affecting decisions. Compare human labels by revision, then pilot one team. Check review burden, disputes, stale results and rollback. Obtain quality and service owner approval before gradual expansion. A short load run cannot prove monthly availability.
- On exposure, critical false approval or sustained failure disable affected checks, route to humans, identify impacted versions, restore a safe bundle when appropriate and verify access, regression and health checks before re-enabling. Record the incident and release decision.

**Open decisions.** Support lead selects the first policy, language scope, critical promises and required disclosures. Integration owner confirms schema negotiation, editor revision events and identity mapping. Service owner confirms volume, retention, latency, incident thresholds and hosting. Quality reviewers confirm evaluation and workload gates using pilot evidence. None blocks the local exercise.
