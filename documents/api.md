# ClaimCheck local API

C2 and C3 development contract · 20 December 2026 · Local synthetic use only

The [API](../api.py) uses FastAPI, Uvicorn and the [SQLite service adapter](../service_store.py). It runs separately from the offline checker. The approval and identity examples below are local simulations. Do not expose this server to a network or supply customer data. The hosted identity provider, TLS termination, retention approval, independent B5 review and operational gates are still pending.

## Run a complete example

From the project root with Python 3.11, install the optional dependencies if missing. The demo uses a temporary database, five random credentials and an ephemeral loopback port. It closes the server and removes the database afterward.

```sh
python -m pip install -r requirements-api.txt
python -m api_demo
python -m unittest discover -s tests -p test_api.py -v
```

The [demo](../api_demo.py) makes a real HTTP request for each step. Expect a supported $5 shipping charge, an unverified pickup promise, a missing receipt disclosure, then successful metadata retrieval and deletion. The [tests](../tests/test_api.py) use two synthetic workspaces with in-process HTTP requests to avoid exhausting temporary Windows ports.

## Reviewer workspace

Run `python -m review_demo` and open [the local trial](http://127.0.0.1:8766/). The [self-service launcher](../review_demo.py) uses the standard library and the shared checker. Each tab receives a random session token and an isolated policy. Choose **Try your policy** to enter custom text. The launcher implements a small, separate in-memory interface for trying the checker. It supports 32 sessions, expires access after an hour of inactivity and retains up to 200 decision records per session. Reloading starts a new session. Stop the process to discard all trial state. Do not enter private data or real credentials in the trial.

For the configured API, start the persistent instance below and open [the local interface](http://127.0.0.1:8765/). Supply the policy ID, agent token and optional reviewer token for the same workspace. Use only authorized local test identities. Changing connections clears the draft. Credentials stay in page memory. Session activity resets on reload. No browser storage is required.

1. Select the desired checklist. Edit the draft and choose **Check draft** or press Ctrl+Enter in the editor. A completed check displays clickable highlights, source passages and individual reasons. Tab through the controls and press Enter to follow a link. **Needs attention** filters the list. **All** restores it.
2. **Review** requires human judgment and takes precedence over **Revise**. **Checked** requires a nonempty set of supported claims with no flags or missing facts. **Unavailable** offers a retry while preserving the editable draft. **Out of date** removes previous clearance on edits or an observed policy change. The page verifies the activation sequence after checking, polls every five seconds while visible and rechecks when the tab returns. A switch can take up to the polling interval plus request latency to appear.
3. **Feedback** accepts correct, incorrect or unclear and a preset explanation. Use **Activity** to locate the original check ID. Each submission appends a new record. The API never changes an existing verdict, publishes an example or sends a message.
4. A quality lead must review disputes, remove identifying details, author an independent synthetic example and approve its expected evidence before adding a regression manually. The application has no automatic path from feedback to tests or live rules.

The [DOM test](../tests/review.cjs) needs Node.js with `linkedom@0.18.13` available to require. With the demo running, run `node tests/review.cjs` from the project root. It exercises the actual UI script with an emulated document and local HTTP, including simulated failures and delayed results. It does not verify browser layout or assistive technology.

## Start a persistent local instance

Use a dedicated, writable SQLite file for the service. The retention job acts on all decisions in that file. The database stores unencrypted policy text. Keep it outside source control. This PowerShell example starts a disposable local identity configuration. Each role has a separate randomly generated token. The example keeps tokens in memory and sends only their SHA-256 digests to the service configuration.

```powershell
$env:CLAIMCHECK_DB = Join-Path $PWD 'claimcheck-local.sqlite3'
$tokens = @{}
$identities = @{}
foreach ($role in 'agent','editor','approver','reviewer','custodian') {
    $token = python -c "import secrets; print(secrets.token_urlsafe(32))"
    $tokens[$role] = $token
    $digest = [System.Security.Cryptography.SHA256]::Create()
    $hash = $digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($token))
    $digest.Dispose()
    $key = [BitConverter]::ToString($hash).Replace('-', '').ToLowerInvariant()
    $identities[$key] = @{workspace='demo'; actor="local-$role"; roles=@($role)}
}
$env:CLAIMCHECK_IDENTITIES = ConvertTo-Json -InputObject $identities -Depth 4 -Compress
$server = Start-Process -FilePath python -ArgumentList '-m','api' -WindowStyle Hidden -PassThru
```

The server binds to `127.0.0.1:8765`. Use this function in the same shell once startup completes. The following example creates an inactive draft. Use a fresh database for the exercise. Inspect the comparison rows before approval.

```powershell
function Invoke-ClaimCheckLocalApi($Role, $Route, $Payload) {
    $headers = @{Authorization="Bearer $($tokens[$Role])"}
    $body = ConvertTo-Json -InputObject $Payload -Depth 8 -Compress
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/v1/$Route" -Headers $headers -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($body))
}
$draft = Invoke-ClaimCheckLocalApi editor revisions/create @{policy_id='returns'; reference='Shipping costs $5.'}
$rev = $draft.policy_revision
$report = Invoke-ClaimCheckLocalApi editor revisions/compare @{policy_id='returns'; policy_revision=$rev; probes=@{fee='Shipping costs $8.'}}
$report.rows | ConvertTo-Json -Depth 8
```

After reviewing the synthetic comparison, run the next commands to activate and check. Stop the example process when finished.

```powershell
Invoke-ClaimCheckLocalApi approver revisions/approve @{policy_id='returns'; policy_revision=$rev; report_id=$report.report_id}
Invoke-ClaimCheckLocalApi approver revisions/activate @{policy_id='returns'; policy_revision=$rev; expected_seq=$report.base_seq}
$decision = Invoke-ClaimCheckLocalApi agent checks @{policy_id='returns'; policy_revision=$rev; draft_revision='d1'; answer='Shipping costs $8.'}
$decision.result.claims
Stop-Process -Id $server.Id
```

Restart with a replacement identity map to rotate credentials. Never put bearer tokens in query strings, examples, logs or Git. No default credentials are provided. A missing or invalid configuration prevents startup.

## Wire contract

All listed paths are POST under `/v1/` on the configured service. Send `Content-Type: application/json` and `Authorization: Bearer <token>`. Every request requires `policy_id`. The principal supplies the workspace, role set and actor. Extra fields, query parameters and duplicate JSON keys are rejected. Identifiers contain 1–96 ASCII letters, digits, underscores or hyphens. Use opaque identifiers without customer details.

| Route | Role | Additional fields and behavior |
| --- | --- | --- |
| `operations/status` | approver | Reads the disabled flag, service epoch and current activation sequence. |
| `operations/control` | approver | Boolean `disabled`, integer `expected_seq` and `expected_epoch`. Pauses or resumes a policy in this workspace. A stale control returns 409. Disabled checks and version lookups return 503. |
| `revisions/create` | editor | Required `reference`. Optional `profile` (extended default), `facts`, `checklists`, `equivalents`, `effective_at`, `expires_at`. Returns 201 and policy_revision. |
| `revisions/compare` | editor | `policy_revision`, `probes` mapping synthetic IDs to drafts. Returns rows, report_id and base_seq. |
| `revisions/report` | editor, approver | `report_id` retrieves the saved comparison. |
| `revisions/inspect` | editor, approver | `policy_revision` returns the revision content, bindings and state. |
| `revisions/history` | editor, approver | Returns activation events for this policy. |
| `revisions/approve` | approver | `policy_revision` and its current `report_id`. |
| `revisions/activate` | approver | `policy_revision`, integer `expected_seq`, optional `rollback` boolean. |
| `checks` | agent | `policy_revision`, `draft_revision`, `answer`. Optional `checklist_id`, `profile_revision`, `result_schema`. |
| `review/context` | agent | Returns the active reference, passages, registered facts, checklists, profile, policy revision and activation sequence within this workspace. |
| `review/version` | agent | Returns only the active revision and sequence for currency checks. |
| `decisions/read` | reviewer | `check_id` returns retained metadata and verdict codes. |
| `checks/{check_id}/feedback` | reviewer | `finding_id`, `label` and a preset `explanation` from the [Feedback model](../api.py). Returns 201 with the correction ID. Applies to claims and omissions. |
| `decisions/feedback` | reviewer | `check_id` returns the ordered corrections. Each correction stores the scoped decision and finding IDs, reviewer ID, assessment, explanation and timestamp. Parent expiry or deletion cascades to corrections. |
| `decisions/delete` | custodian | `check_id` deletes the scoped decision and returns 204. |

For creation, a fact has `id`, `text`, `start`, `end` matching one exact policy span. Checklist names map to ordered fact ID arrays. Equivalents map approved phrases to fact IDs. Use timezone-aware ISO 8601 timestamps. The [revision lifecycle](technical-design.md#local-revision-lifecycle) explains approval and rollback.

A successful check returns 200 with `check_id`, `workspace`, `policy_id`, `policy_revision`, `bundle_id`, `activation_sequence`, `draft_revision`, `profile`, `profile_revision`, `rule_revision`, `checklist_id`, `checklist_revision`, `language`, `checker_build`, `schema_version`, `stamp`, `finding_ids`, `missing_finding_ids` and `result`. Components use the same immutable revision ID. Checklist fields are null when omitted. Each result claim carries a finding ID. Missing fact IDs map to separate finding IDs. Reviewers can retrieve the metadata and verdicts without the draft or policy excerpts. A negative finding still completes successfully.

## Limits and failures

- Limit the body to 1 MiB, reference to 100,000 Unicode code points, answer to 5,000 and fact registry and each checklist to 50 entries. A comparison supports up to 200 probe and candidate-checklist combinations including the no-checklist pass. Use synthetic comparisons only.
- Errors on listed routes contain only `code` and opaque `request_id`. Expect 400 for malformed JSON or query strings, 401 for unknown credentials, 403 for denied roles, 404 for missing or inaccessible objects, 409 for stale or expired revisions, 413 for limits, 422 for invalid fields or settings, 500 for incomplete processing, 503 for unavailable components and 504 for an exceeded check deadline.
- The three-second check deadline starts after body parsing. Timed-out evaluations may finish in a worker thread. They cannot initiate a subsequent save. The write path checks the deadline before committing. Client disconnects and operating-system scheduling can still leave uncertainty at commit time. Resource limits, load testing and operational monitoring remain C4 work.
- The API returns no-store headers. The launcher disables request access logging. Application error logs include only request ID, status and code. Use opaque labels for actors, facts and probes. Review decisions expire after a provisional 30 days. Reads deny expired rows immediately. A startup and hourly sweep deletes expired decision rows. Explicit deletion removes a decision from the live database. This is logical deletion, with no backup or physical erasure guarantee. Policy history, comparison metadata and approvals are separate from expiring decisions.

The local controls follow the endpoint access and logging principles in the [OWASP REST security guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html) and [OWASP logging guidance](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html). Hosted authentication, transport protection and operational verification still require review before use with real data.
