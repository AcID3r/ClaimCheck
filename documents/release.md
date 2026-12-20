# ClaimCheck release decision

21 December 2026 · Local reviewer submission · **Hold production rollout**

The [anonymous demo](hosting.md) is limited to synthetic examples. It provides no authorization for processing customer information.

The submission is available for offline evaluation with a reviewer’s own policy and draft. A reviewer can change either input, select required statements, inspect quotes and gaps, and export the current check. Downloaded reports contain draft and policy excerpts. Use non-sensitive examples. The trial requires Python 3.11+ and a browser. It runs locally without third-party packages or credentials.

## Scope and evidence

- The [comparison report](evaluation.md) covers nine core and 14 extended examples. The candidate passed all 23. C14, an incorrect approval of a deadline in a conflicting policy, now requests review. C07 cites the actual deadline. C16 and C18 cite the eligibility exclusion. C17 rejects an unsupported billing unit. C20 requires plan clarification. C23 rejects the altered price. These are development examples.
- [Custom policy tests](../tests/test_trial.py) cover replacing the policy, revised prices, an invented service, optional disclosures, Unicode, repeated statements, stale revisions and session separation. The [DOM test](../tests/review.cjs) also simulates file selection and policy replacement. Browser visual review and real assistive technology testing are outstanding.
- The checker build ID is recorded in [recovery results](recovery-results.json) and the [load report](load-results.json). The latter also identifies each measured API source by SHA-256. The API and offline trial share rule logic but have different storage and deployment models.
- Rule coverage is limited to whole statements and recognized English patterns. Unrecognized policy conflicts, unmodeled qualifiers and paraphrases remain risks. A person must decide the final reply.

## Operational evidence

The proposed workload is 10 checks per second for 900 seconds against a 10,000-character policy and 1,000-character answers. Run `python -m pip install -r requirements-ops.txt` if needed, followed by `python load_check.py`. For a short smoke run, use `python load_check.py --seconds 10`. Only the full run writes the report. The generator sends paced HTTP requests to an isolated loopback Uvicorn server and verifies the draft revision, policy revision, check ID, 29 ordered verdicts, reasons and claim slices. The client and server run in one process. Sampled CPU and memory include the generator. The nearest-rank response times include failed attempts. Peak CPU uses 100% per logical core.

The [first attempt](load-interrupted.json) was interrupted by long scheduling gaps. It recorded 8,352 completed checks, 645 client timeouts and three transport errors in 12,147 seconds. That run failed the planned workload. The generator now aborts if a scheduled start is more than two seconds late to prevent catch-up bursts.

**Verified repeat run.** The guarded run completed all 9,000 checks in 900.007 seconds, with zero client or server failures, incomplete results or timeouts. Median latency was 22.123 ms, p95 was 27.837 ms and p99 was 33.584 ms. Maximum latency was 50.639 ms. This meets the proposed p95 target below one second on the measured machine. Maximum start lag was 29.044 ms. Peak in-flight requests were one at this rate. This does not measure concurrent saturation.

The test used Python 3.11.3 on Windows, an Intel Core i9-14900HX with 24 physical cores, 32 logical processors and 31.6 GiB RAM. Peak sampled working set was 64.82 MiB. The combined process consumed 167.844 CPU seconds and peaked at 34.4% of one core. All measured source hashes remained unchanged during the repeat run.

The [recovery drill](recovery-results.json) ran in a separate synthetic database against the in-process HTTP application. A verifier outage returned 503 and a stalled check returned 504 after 3.009 seconds. Two failures in 100 valid attempts triggered the warning. A simulated clock advance cleared it. The server returned manual review during disablement. A fee change and rollback yielded supported, contradicted and supported across three activation events. After recovery, the second workspace could neither check nor retrieve the first workspace’s data. A simulated expiry removed 100 decision records.

## Operator procedure

1. Watch the `claimcheck.operations` warning log. The [monitor](../monitoring.py) tracks the latest five minutes and emits a transition above 1% failures with at least 100 valid attempts. A completed negative verdict is successful. Server failures and timeouts count as failures. Caller errors are excluded. The [tests](../tests/test_operations.py) cover the exact threshold and minimum traffic. Totals reset on process restart and at the UTC calendar boundary. No external paging service is configured.
2. For data exposure, an incorrect critical approval or sustained failure, use the affected workspace's approver credential. Read `operations/status` and submit `operations/control` with policy ID, disabled true, current expected_seq and expected_epoch. Confirm HTTP 503 with manual_review_required. Ask agents to use the approved manual process. Isolate the affected service separately if data exposure is suspected.
3. Inspect revision history and incident scope. Record timestamps, affected revisions and check IDs without copying drafts. Activate the last valid approved revision with rollback true and the current expected sequence. Do not resume if the prior build or revision fails validation.
4. Check the restored configuration and perform regression and isolation tests in a separate environment. After owner clearance, read status again and resume using disabled false and fresh sequence and epoch. Verify a known synthetic check, a denied cross-workspace lookup, and the alert state. Keep the manual route available until recovery is accepted.
5. The [API contract](api.md) specifies the local retention process. A 30-day window remains provisional. Owner confirmation, backup deletion policy, production identity mapping and sustained capacity evidence remain open.

## Gates that remain open

No approved real-world shadow sample, independent reviewer labels, adjudicated holdout or one-team pilot results were supplied. All six representative quality metrics and the monthly availability target of 99.5% remain unverified. A successful local benchmark cannot satisfy these gates.

The support lead must confirm workflow, review workload and required disclosures. The quality owner must review critical false approvals and representative results. The service owner must confirm access, retention and operational targets. No owner names, approval records or production authorization were supplied. Before widening access, follow the [review protocol](reviewer-guide.md), run a shadow evaluation, resolve every critical false approval, pilot with one team, rehearse recovery in the target environment, and obtain both quality and service sign-off. The current decision permits no production rollout.
