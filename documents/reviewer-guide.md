# B5 independent review guide

**Status as of 20 December 2026** · Awaiting approved drafts and reviewer evidence. The [development comparison](evaluation.md) uses public synthetic examples only.

## Prepare a review

1. Record permission to use the sample, applicable policy revision, checklist and intended language. Keep private inputs and full labels in approved storage outside this repository. Use opaque IDs in the manifest. Do not enter real customer data in the example files.
2. Assign a family ID to each source draft and all its near duplicates, paraphrases and counterfactuals before splitting. Keep each family entirely in development, pilot or final holdout. Reserve all C01–C23 examples and variants for development. Sample across policy types, plans, prices, exclusions, negations and deadlines.
3. Give two reviewers the same frozen inputs independently. Hide checker predictions and each other's labels. For every draft each reviewer records ordered original claim spans, attached conditions, verdicts, policy quotes with positions, ignored spans, missing IDs, review flags and severity. Use the [technical decision rules](technical-design.md#4-extended-engine-and-compatibility). Mark uncertain applicability for review.
4. Save each label file and its digest. Reconcile every disagreement, including different spans. Keep both originals, the adjudicated labels and the reason for the decision. Record a resolution reference when digests differ. Freeze the agreed split and labels before running either build.
5. On pilot examples inspect each changed decision with reviewers. Record the case ID, policy revision, old and new verdicts, evidence, severity, adjudication, regression test and action. Investigate every approval of an incorrect critical promise. Keep final holdout cases out of tuning.

## Manifest check

Use a JSON array with one object per draft. This is an illustrative shape. Replace every placeholder with a record from the authorized review.

```json
[
  {
    "draft_id": "<opaque ID>",
    "family": "<related-draft group>",
    "split": "pilot",
    "policy_revision": "<frozen revision>",
    "approval_ref": "<permission record>",
    "reviews": [
      {"reviewer": "<first reviewer ID>", "label_digest": "<first digest>"},
      {"reviewer": "<second reviewer ID>", "label_digest": "<second digest>"}
    ],
    "resolution_ref": "<adjudication record if digests differ>",
    "verdicts": ["supported", "contradicted"]
  }
]
```

Run `python review_audit.py PATH_TO_MANIFEST`. The [audit](../review_audit.py) rejects reused IDs, known development IDs in other splits, families in multiple splits, missing reviewer pairs and unresolved digest differences. It reports counts and the final holdout size check (200 drafts, 500 claims, 100 unsupported or conflicting claims at minimum). It relies on the submitted IDs and references. A person must verify authorization, independence, source grouping and labeling accuracy.

## Release evidence

The [fixture evaluator](../evaluate.py) uses fixed development IDs and exact spans. Keep it separate from human evaluation. On representative data match claims one to one by meaning and span with conditions intact and verify evidence. Report the [six measures](technical-design.md#6-verification-and-release) with raw counts, grouped intervals, policy breakdowns, incomplete checks and failure examples. Zero denominators stay unverified. Record pilot reviewers' findings before closing B5. Final holdout scoring and production sign-off belong to the release stage.
