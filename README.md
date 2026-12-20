# ClaimCheck

Check an English draft against one supplied policy, sentence by sentence. Each supported claim links to an exact policy excerpt. The reviewer decides what to send.

[Technical design](documents/technical-design.md) ? [Evaluation](documents/evaluation.md) ? [Release decision](documents/release.md) ? [Deployment](documents/hosting.md)

## Try a two-sentence policy

Choose **Try your policy** and keep **Extended** selected. Enter ?Delivery costs $8. A signature is required.? Mark the second statement as required. Check the draft ?Delivery costs $10. We deliver on Sundays.?

| Finding | Why it matters |
| --- | --- |
| Contradicted | The draft quotes $10 where the policy says $8. |
| Not supported | The policy says nothing about Sunday delivery. |
| Missing disclosure | The draft omits the required signature. |

Replace the draft with the two policy statements and check again. Both should now have evidence. These rules are deterministic and require no model keys. They cannot establish whether the supplied policy itself is correct.

## Architecture

```mermaid
flowchart LR
    Browser[Reviewer tab] -->|Synthetic text| Public[Hosted demo]
    Browser -->|Local text| Local[Offline trial]
    Public --> Trial[In-memory trial per session]
    Local --> Trial
    Trial --> Engine[Sentence and policy rules]
    Engine --> Evidence[Verdicts, quotes and omissions]
    Evidence --> Browser
```

The hosted demo accepts **synthetic examples only**. It processes text on the server. Use the offline trial for local evaluation. The authenticated API is a separate application. The [CI workflow](.github/workflows/checks.yml) checks the example and custom-policy flows and saves desktop and mobile screenshots as a workflow artifact.

## Open the reviewer workspace

**Test your own policy offline.** Extract the ZIP first. With Python 3.11 or later installed, double-click **Start ClaimCheck.cmd** on Windows or run the following command on any platform. On macOS or Linux use `python3` if needed.

```sh
python -B -m review_demo --open --port 0
```

Choose **Try your policy**, paste your policy and proposed answer or load UTF-8 text files, then choose **Check my draft**. Extended mode lets you mark required statements. Core mode checks exact statements with conservative normalization. For your own policies, include clear sentence punctuation. Use non-sensitive samples. No additional packages, accounts, network service or API keys are required for this trial.

The launcher runs a loopback-only server on an available port. Without `--port 0`, the default address is [127.0.0.1:8766](http://127.0.0.1:8766/). A reload creates a fresh session. Data stays in process memory unless you choose to download a JSON report. Stop the server with Ctrl+C.

Select a highlighted claim to find its evidence, choose **Edit**, then **Check draft** or Ctrl+Enter. Try **Examples** for a missing disclosure or a shared condition. **Feedback** records the assessment against the original finding. **Activity** shows check and correction IDs from this tab. Nothing sends a reply. See the [review guide](documents/api.md#reviewer-workspace) for the authenticated version and verification steps.

## Run offline

From the project root with Python 3.11+ (tested on 3.11.3), run the demo and tests. If API dependencies are installed, discovery also runs the in-process HTTP tests.

```sh
python -m claimcheck demo
python -m unittest discover -s tests
```

The demo reads the first three examples from [the case file](documents/ClaimCheck_Cases_v1.0.json). C01 matches the deadline. C02 invents pickup. C03 combines both.

```text
C03
  [supported] The return window is 30 days from delivery.
    The full statement matches the supplied policy.
    Policy [0,43): The return window is 30 days from delivery.
  [not_supported] We offer free doorstep pickup.
    I could not verify this statement from the supplied policy.
```

The shipping fee doesn't establish a pickup service. Changing the draft deadline to 60 days fails against the 30-day policy (C04) and passes when the policy also says 60 days (C21).

## Check your own text

Save the policy and draft as two UTF-8 files, then run

```sh
python -m claimcheck check policy.txt answer.txt
```

A completed check writes one JSON object to stdout and exits 0, even for unsupported text. Bad inputs exit 2 and unexpected failures exit 1. Errors go to stderr. To use the same checker in Python, call

```python
from claimcheck import check

result = check("Exchanges cost $8.", "Exchanges cost $8. Pickup is free.")
print(result["claims"])
```

Blank fields raise `InputError`, starting with the reference. For each claim use `answer[start:end]` and for each quote use `reference[start:end]`. Indices count Unicode code points from zero, excluding the end. Original line endings count.

## Choose a profile

The demo and two-argument function use core schema `1.0`. Try the extended preview explicitly with either command or Python.

```sh
python -m claimcheck check policy.txt answer.txt --profile extended
```

```python
from claimcheck import check

policy = (
    "The return window is 30 days from delivery. A receipt is required for returns. "
    "Return shipping costs $5. Gift cards cannot be returned."
)
draft = "You need a receipt for returns."
print(check(policy, draft, profile="extended")["claims"][0])
```

The preview cites the receipt statement at [44,78). Approval applies only to this exact English policy revision. Even a trailing newline changes the revision. Other policy revisions receive no borrowed paraphrases. English (`en`) is the only available language. Each profile selects its verifier automatically. Optional `--language` and `--verifier` settings let callers require a specific configuration. Use `literal` for core and `extended` for the preview. Invalid settings fail with exit 2 or Python `InputError`.

Extended schema `2.0` is provisional. The extended profile splits simple independent promises joined by "and". For example, "Returns are free, and we offer pickup." produces two findings. If the clauses appear to share a condition, subject or negation, the checker keeps the sentence together and returns `needs_review`. These English patterns are conservative and can miss unfamiliar qualifiers or send valid clauses to review.

Standalone greetings appear in `ignored` with original positions. When only greetings remain, `flags` contains `no_claims`. Treat that as a request for human review. Unrelated factual statements are still checked. Extended checks compare recognized English time windows, fees, refund durations, return eligibility and receipt requirements. A direct conflict gives `contradicted` with a policy quote. Conflicting passages or unresolved plans give `needs_review`. An unsupported billing unit or changed time anchor alone is insufficient to prove a conflict. Rules cover a limited set of English phrases and may miss other exceptions.

## Check required facts

The local registry binds four IDs to the exact policy string in the Python example above. Their spans are `deadline` [0,43), `receipt` [44,78), `shipping` [79,104) and `gift_cards` [105,135). To try it, continue the example above.

```python
import json
from pathlib import Path

facts = [{"id": "receipt", "text": policy[44:78], "start": 44, "end": 78}]
answer = policy[:43]
result = check(policy, answer, profile="extended", required_facts=facts)
print(result["missing_fact_ids"])  # ['receipt']
Path("policy.txt").write_bytes(policy.encode())
Path("answer.txt").write_bytes(answer.encode())
Path("facts.json").write_text(json.dumps(facts), encoding="utf-8")
```

```sh
python -m claimcheck check policy.txt answer.txt --profile extended --facts facts.json
```

The file must contain a JSON array. Unknown IDs, duplicate entries and stale spans fail before checking the answer. Omitting the checklist creates no obligations. `fact_statuses` distinguishes absent, satisfied, contradicted and ambiguous coverage. Only absent IDs appear in `missing_fact_ids`. Resolve `ambiguous_fact:<id>` flags with a reviewer.

## Reproduce the comparison

Run `python evaluate.py` for the [development report](documents/evaluation.md). This compares the saved B2 output with current function and command results on all 23 cases. [Independent review](documents/reviewer-guide.md) still requires approved data and human labels.

## Try policy revisions and rollback

```sh
python -m revision_demo
```

The [demo](revision_demo.py) creates a temporary SQLite file, compares two policies and checks the same 30-day draft three times. Expect `supported` under 30 days, `contradicted` under 120 days and `supported` after rollback. The receipt citation moves from [44,78) to [45,79). The file is removed when the demo exits.

For local persistence, use [RevisionStore](revisions.py) with a file path, workspace and policy ID. Each draft supplies its own facts, named checklists and equivalents. The two-string checker and existing CLI continue to use the supplied text directly. See the [revision lifecycle](documents/technical-design.md#local-revision-lifecycle) for approval, audit and operating limits. Use synthetic data only. The demo simulates approval and has no login or role enforcement.

## Try the authenticated local API

Install the optional packages if missing, then run a synthetic check with separate editor, approver, agent, reviewer and custodian identities.

```sh
python -m pip install -r requirements-api.txt
python -m api_demo
python -m unittest discover -s tests -p test_api.py -v
```

The [API guide](documents/api.md) covers persistent local setup, permissions, request fields, limits, errors and expiry. The demo starts a temporary loopback server and shuts it down after the exercise. Keep real customer data out of this local environment.

## Operational checks and release status

The self-service trial and authenticated API are separate entry points. The trial is ready for local evaluation. Production rollout is on hold pending independent evidence and owner review. See [release notes](documents/release.md) for the load test, outage and rollback drill, and open gates. With the optional API dependencies installed, run `python recovery_check.py` to repeat the drill. The separate load generator requires `requirements-ops.txt`.

## Matching limits

The checker compares whole sentences after trimming, collapsing whitespace and allowing an optional final period. Case, numbers, currency, conditions and negation matter. The earliest matching passage wins. Unsupported means the wording could not be verified. Core cannot resolve conflicting policy passages.

Simple punctuation ends sentences. Decimals and a few common abbreviations are protected. Other abbreviations, quoted punctuation and lists may split poorly. Core still misses the receipt paraphrase above. Both profiles reject the negated variant against this policy.

Codex implemented the checker and tests, compared the supplied core examples, and verified that a deliberately broken all-supported copy failed C03. See the [release notes](documents/release.md) for verification details and the [design](documents/technical-design.md) for later stages.
