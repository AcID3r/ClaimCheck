"""Reproduce the B2 comparison on the synthetic development suite, offline."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile

import claimcheck

ROOT = Path(__file__).resolve().parent
DOCS = ROOT / "documents"
METRICS = ("Support precision", "Support recall", "Claim recall", "Conflict recall",
           "Omission recall", "Review rate")
# Group related changes together. These are development groups, never a holdout.
GROUPS = {
    "deadline/pickup": "C01 C02 C03 C04 C05 C06 C07 C08 C14 C15 C21",
    "receipt": "C09 C10 C11 C19 C22",
    "unrelated": "C12", "greeting": "C13", "eligibility": "C16 C18",
    "shipping": "C17 C23", "plan": "C20",
}


def projected(actual, expected):
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            k in actual and projected(actual[k], v) for k, v in expected.items())
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            projected(a, b) for a, b in zip(actual, expected))
    return type(actual) is type(expected) and actual == expected


def passes(case, result):
    expected = {k: v for k, v in case["expected"].items() if k != "exit_code"}
    if not projected(result, expected):
        return False
    if "error" in expected:
        return "claims" not in result
    if result.get("schema_version") != ("1.0" if case["stage"] == "P0" else "2.0"):
        return False
    for claim in result["claims"]:
        if not isinstance(claim.get("reason"), str) or not claim["reason"].strip():
            return False
        for span, field in [(claim, "answer")] + [(q, "reference") for q in claim["evidence"]]:
            if case["input"][field][span["start"]:span["end"]] != span["text"]:
                return False
    return True


def run(inputs, profile):
    try:
        return claimcheck.check(**inputs, profile=profile)
    except claimcheck.InputError as exc:
        return {"error": str(exc)}


def cli_matches(case, profile, result):
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        args = [sys.executable, "-m", "claimcheck", "check"]
        for name in ("reference", "answer"):
            path = folder / name
            path.write_bytes(case["input"][name].encode())
            args.append(path)
        args.extend(["--profile", profile])
        if "required_facts" in case["input"]:
            path = folder / "facts.json"
            path.write_text(json.dumps(case["input"]["required_facts"]), encoding="utf-8")
            args.extend(["--facts", path])
        p = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=10)
        if p.returncode != case["expected"]["exit_code"]:
            return False
        if p.returncode:
            return not p.stdout and p.stderr.decode().strip() == result.get("error")
        return not p.stderr and json.loads(p.stdout) == result


def review(result):
    return "claims" in result and (not result["claims"] or bool(result.get("flags"))
                                   or any(c["verdict"] == "needs_review" for c in result["claims"]))


def counts(case, result):
    gold = case["expected"]["claims"]
    predicted = result.get("claims", [])
    remaining = {(c["start"], c["end"], c["text"]): c for c in gold}
    found = supported = conflict = 0
    for c in predicted:
        target = remaining.pop((c["start"], c["end"], c["text"]), None)
        if target:
            found += 1
            if projected(c, target):
                supported += int(c["verdict"] == "supported")
                conflict += int(c["verdict"] == "contradicted")
    missing = set(case["expected"].get("missing_fact_ids", []))
    return [(supported, sum(c["verdict"] == "supported" for c in predicted)),
            (supported, sum(c["verdict"] == "supported" for c in gold)),
            (found, len(gold)), (conflict, sum(c["verdict"] == "contradicted" for c in gold)),
            (len(missing.intersection(result.get("missing_fact_ids", []))), len(missing)),
            (int(review(result)), int("claims" in result))]


def metric(groups):
    n = sum(pair[0] for pair in groups)
    d = sum(pair[1] for pair in groups)
    if not d:
        return f"{n}/{d} unverified"
    rng = Random(42)
    samples = []
    for _ in range(2000):
        draw = rng.choices(groups, k=len(groups))
        denominator = sum(y for _, y in draw)
        if denominator:
            samples.append(sum(x for x, _ in draw) / denominator)
    samples.sort()
    low, high = (samples[int(p * len(samples))] for p in (.025, .975))
    return f"{n}/{d} ({n/d:.1%}) [{low:.1%}, {high:.1%}]"


def summarize(r):
    if "error" in r:
        return r["error"]
    parts = [c["verdict"] for c in r["claims"]] + r.get("flags", [])
    parts.extend("missing " + name for name in r.get("missing_fact_ids", []))
    return ", ".join(parts)


def main():
    cases = json.loads(claimcheck.CASES.read_text(encoding="utf-8"))["cases"]
    old = json.loads((DOCS / "b2-baseline.json").read_text(encoding="utf-8"))
    family = {cid: group for group, ids in GROUPS.items() for cid in ids.split()}
    if (len(cases) != 23 or {c["id"] for c in cases} != set(family) or
            Counter(c["stage"] for c in cases) != {"P0": 9, "P1": 14}):
        raise ValueError("Unexpected fixture set")
    totals = Counter()
    details, deferred, false_approvals = [], [], [[], []]
    pooled = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for case in cases:
        cid = case["id"]
        profile = "core" if case["stage"] == "P0" else "extended"
        snapshot = old["cases"][cid]
        key = json.dumps([profile, case["input"]], sort_keys=True).encode()
        if hashlib.sha256(key).hexdigest() != snapshot["input_sha256"]:
            raise ValueError(f"{cid} input changed since B2")
        before = snapshot["output"]
        after = run(case["input"], profile)
        old_ok = passes(case, before)
        new_ok = passes(case, after) and cli_matches(case, profile, after)
        totals[profile] += new_ok
        totals["old_" + profile] += old_ok
        change = ("stable" if new_ok else "regression") if old_ok else ("fixed" if new_ok else "failed")
        totals[change] += 1
        if review(after) and not review(before):
            deferred.append(cid)
        if "claims" in case["expected"]:
            for version, result in enumerate((before, after)):
                values = counts(case, result)
                if values[0][0] < values[0][1]:
                    false_approvals[version].append(cid)
                for i, (n, d) in enumerate(values):
                    pair = pooled[version, i][family[cid]]
                    pair[0] += n
                    pair[1] += d
        details.append(f"| {cid} | {profile} | {summarize(before)} | {summarize(after)} | {change} |")
    build = hashlib.sha256(b"".join((ROOT / f).read_bytes() for f in ("claimcheck.py", "policy_rules.py"))).hexdigest()
    lines = [
        "# B5 development comparison", "",
        "Generated by `python evaluate.py` from the [fixtures](ClaimCheck_Cases_v1.0.json) and "
        "[frozen B2 results](b2-baseline.json). All inputs are synthetic development examples.", "",
        f"B2 module SHA-256 `{old['build']}`  ",
        f"Candidate SHA-256 of claimcheck.py followed by policy_rules.py `{build}`", "",
        f"Core {totals['old_core']}/9 → {totals['core']}/9. Extended {totals['old_extended']}/14 → {totals['extended']}/14. "
        f"Fixed {totals['fixed']}, stable {totals['stable']}, regressions {totals['regression']}, still failing {totals['failed']}.", "",
        "False approvals in B2 " + (", ".join(false_approvals[0]) or "none") + ". Candidate " +
        (", ".join(false_approvals[1]) or "none") + ". Newly deferred " + (", ".join(deferred) or "none") + ".", "",
        "## Diagnostic rates across the two designated profiles", "",
        "| Metric | B2 | Candidate |", "| --- | --- | --- |",
    ]
    for i, name in enumerate(METRICS):
        lines.append(f"| {name} | {metric(list(pooled[0,i].values()))} | {metric(list(pooled[1,i].values()))} |")
    lines.extend(["", "Exclude invalid C05 and C06 from rates. A failed valid check contributes missed labels. "
                  "Only completed checks enter review rate. Review means unresolved flags, no claims or a review verdict. "
                  "Match exact claim spans and text once, requiring the labeled quotes for credit. "
                  "B2 checklist errors explain missed claims and omissions.", "",
                  "Brackets give descriptive 95% percentile ranges from 2,000 family resamples (seed 42, "
                  "seven development groups, excluding draws with zero denominator). Perfect or sparse labels can "
                  "produce a zero-width range. These ranges cannot establish field accuracy.", "",
                  "## Case trace", "",
                  "A passing candidate matches ordered projected fields, schema, reasons, slices and CLI behavior. "
                  "B2 used the Python interface. Four B2 errors were unavailable checklists. The other fixes compare "
                  "applicable deadlines, eligibility exclusions and plan-specific prices.", "",
                  "| Case | Profile | B2 | Candidate | Outcome |", "| --- | --- | --- | --- |", *details, "",
                  "## Unverified gates", "",
                  "No independently labeled representative drafts or reviewer decisions were supplied. "
                  "All six field metrics and release thresholds remain unverified. "
                  "See the [evaluation protocol](technical-design.md#6-verification-and-release).", ""])
    report = DOCS / "evaluation.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    print(f"Core {totals['core']}/9, extended {totals['extended']}/14. See documents/evaluation.md")
    return int(totals["core"] != 9 or totals["extended"] != 14)


if __name__ == "__main__":
    sys.exit(main())
