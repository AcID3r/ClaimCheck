"""Audit an externally prepared, de-identified review manifest without printing drafts."""

import argparse
from collections import Counter
import json
from pathlib import Path

from evaluate import GROUPS

DEVELOPMENT = {cid for members in GROUPS.values() for cid in members.split()}


def audit(rows):
    seen, splits, totals = set(), {}, Counter()
    if not isinstance(rows, list) or not rows:
        raise ValueError("Expected a nonempty array")
    for row in rows:
        fields = ("draft_id", "family", "split", "policy_revision", "approval_ref")
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k].strip() for k in fields):
            raise ValueError("Missing draft, family, split, policy or approval reference")
        draft, family, split = row["draft_id"], row["family"], row["split"]
        if draft in seen or split not in ("development", "pilot", "holdout"):
            raise ValueError("Duplicate draft or invalid split")
        if split != "development" and (draft in DEVELOPMENT or family in GROUPS):
            raise ValueError("Development example reused outside development")
        if splits.setdefault(family, split) != split:
            raise ValueError("Related drafts span multiple splits")
        seen.add(draft)
        if split == "development":
            continue
        reviews = row.get("reviews")
        if not isinstance(reviews, list) or len(reviews) != 2:
            raise ValueError("Two independent review records required")
        for review in reviews:
            if not isinstance(review, dict) or not all(isinstance(review.get(k), str) and review[k].strip()
                                                       for k in ("reviewer", "label_digest")):
                raise ValueError("Missing reviewer or label digest")
        a, b = reviews
        if a["reviewer"].strip() == b["reviewer"].strip():
            raise ValueError("Reviewer IDs must differ")
        if a["label_digest"] != b["label_digest"]:
            totals[split + "_disagreements"] += 1
            if not isinstance(row.get("resolution_ref"), str) or not row["resolution_ref"].strip():
                raise ValueError("Unresolved label disagreement")
        labels = row.get("verdicts")
        if not isinstance(labels, list) or any(v not in ("supported", "not_supported", "contradicted", "needs_review")
                                               for v in labels):
            raise ValueError("Expected adjudicated claim verdicts")
        totals[split + "_drafts"] += 1
        totals[split + "_claims"] += len(labels)
        totals[split + "_negative"] += sum(v in ("not_supported", "contradicted") for v in labels)
    totals["holdout_size_met"] = (totals["holdout_drafts"] >= 200 and totals["holdout_claims"] >= 500
                                  and totals["holdout_negative"] >= 100)
    return dict(totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        summary = audit(json.loads(args.manifest.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc) if type(exc) is ValueError else "Cannot read the review manifest")
    print(json.dumps(summary, indent=2))
