"""Offline whole-statement evidence checks for English drafts."""

import argparse
import json
from pathlib import Path
import re
import sys

from policy_rules import InputError, analyze, coverage, extended, literal, validate_facts

CASES = Path(__file__).resolve().parent / "documents" / "ClaimCheck_Cases_v1.0.json"
END = re.compile(r"(?<![.!?])[.!?]+(?=\s|$)")
ABBREVIATION = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|e\.g|i\.e)\.$", re.I)


def _validate(text, field):
    if not isinstance(text, str) or not text.strip():
        raise InputError("invalid_" + field)


def _spans(text):
    """Scan original code points. Whitespace inside a span is significant for display."""
    start = 0
    for match in END.finditer(text):
        end = match.end()
        if ABBREVIATION.search(text, max(start, end - 8), end):
            continue
        while start < end and text[start].isspace():
            start += 1
        yield {"text": text[start:end], "start": start, "end": end}
        start = end
    end = len(text.rstrip())
    while start < end and text[start].isspace():
        start += 1
    if start < end:
        yield {"text": text[start:end], "start": start, "end": end}


def _key(text):
    normalized = " ".join(text.split())
    if normalized.endswith(".") and not normalized.endswith(".."):
        normalized = normalized[:-1].rstrip()
    return normalized


_GREETING = re.compile(
    r"(?:hello|hi|hey|thanks|thank you|thanks for asking|thank you for asking|"
    r"good morning|good afternoon|good evening)[.!]*", re.I
)
_JOIN = re.compile(r"\band\b", re.I)
_SHARED_SCOPE = re.compile(
    r"\b(?:if|unless|except|only|provided|providing|when|whenever|while|without|"
    r"excluding|subject to|as long as|but|or|nor|neither|no|not|never|cannot|"
    r"before|after|until|during|within|depending|that|which|because|under|"
    r"with|upon|assuming|including)\b|\bfor\b(?! returns(?:,? and|[.!?]?$))|n['’]t\b",
    re.I,
)
# Require an explicit subject and a familiar predicate with a complement.
_CLAUSE = re.compile(
    r"(?!(?:for|in|on|with|under|to|by|at|as|from)\b)"
    r"[\w'-]+(?: [\w'-]+){0,5} "
    r"(?:is|are|has|have|costs?|offers?|requires?|allows?|includes?|"
    r"needs?|accepts?|provides?|takes?|can|will|must) .+",
    re.I,
)


def _extract(answer, extended):
    """Yield (kind, span) pairs. Only slice the original, never normalized text."""
    for span in _spans(answer):
        if not extended:
            yield "claim", span
            continue
        text = span["text"]
        normalized = " ".join(text.split())
        if _GREETING.fullmatch(normalized):
            yield "ignored", span
            continue
        joins = list(_JOIN.finditer(text))
        if not joins:
            yield "claim", span
            continue
        # Split all clauses or none. Never detach an exception from a promise.
        parts = []
        start = 0
        for join in [*joins, None]:
            end = join.start() if join else len(text)
            part = text[start:end].rstrip()
            if join:
                part = part.removesuffix(",").rstrip()
            parts.append({"text": part, "start": span["start"] + start,
                          "end": span["start"] + start + len(part)})
            if join:
                start = join.end()
                while start < len(text) and text[start].isspace():
                    start += 1
        if _SHARED_SCOPE.search(normalized) or any(
            re.search(r'[,;:()“”"]', part["text"])
            or not _CLAUSE.fullmatch(_key(part["text"])) for part in parts
        ):
            yield "review", span
        else:
            for part in parts:
                yield "claim", part


_VERIFIERS = {"literal": literal, "extended": extended}
_PROFILES = {"core": ("1.0", "literal"), "extended": ("2.0", "extended")}

# Pin approvals to the complete English policy, including its precise revision.
_RETURNS_POLICY = (
    "The return window is 30 days from delivery. A receipt is required for returns. "
    "Return shipping costs $5. Gift cards cannot be returned."
)
_RULES = {
    ("en", _RETURNS_POLICY): (
        ("You need a receipt for returns.", "A receipt is required for returns."),
    ),
}


# Resolve registrations from actual source spans, independently of test expectations.
_FACTS = {
    ("en", _RETURNS_POLICY): {
        "deadline": "The return window is 30 days from delivery.",
        "receipt": "A receipt is required for returns.",
        "shipping": "Return shipping costs $5.",
        "gift_cards": "Gift cards cannot be returned.",
    },
}


def _resolve_rules(language, reference, index, rules=None):
    resolved = {}
    if rules is None:
        rules = _RULES.get((language, reference), ())
    for wording, target in rules:
        key = _key(wording)
        source = index.get(_key(target))
        if not key or key in resolved or key in index or not source or source["text"] != target:
            raise InputError("invalid_equivalence")
        resolved[key] = source
    return resolved


def _configuration(profile, language, verifier):
    if not isinstance(profile, str) or profile not in _PROFILES:
        raise InputError("invalid_profile")
    if language != "en":
        raise InputError("unsupported_language")
    schema, expected = _PROFILES[profile]
    name = expected if verifier is None else verifier
    if not isinstance(name, str) or not callable(_VERIFIERS.get(name)):
        raise InputError("unavailable_verifier")
    if name != expected:
        raise InputError("incompatible_verifier")
    return schema, _VERIFIERS[name]


def check(reference: str, answer: str, *, profile="core", language="en",
          verifier=None, required_facts=None, **options) -> dict:
    """Return ordered findings using core by default or the opt-in extended preview."""
    if options:
        raise InputError("unknown_option")
    return _run(reference, answer, profile, language, verifier, required_facts)


def _run(reference, answer, profile, language, verifier, required_facts, *, bindings=None):
    """Use explicit revision bindings without mutating the standalone registries."""
    schema, verify = _configuration(profile, language, verifier)
    if required_facts is not None and profile == "core":
        raise InputError("extended_only")
    if required_facts is not None and not isinstance(required_facts, list):
        raise InputError("invalid_checklist")
    _validate(reference, "reference")
    _validate(answer, "answer")
    index = {}
    for span in _spans(reference):
        key = _key(span["text"])
        if key:
            index.setdefault(key, span)

    equivalents = {}
    policy = None
    if profile == "extended":
        if bindings is None:
            registered = {name: index[_key(text)]
                          for name, text in _FACTS.get((language, reference), {}).items()
                          if _key(text) in index and index[_key(text)]["text"] == text}
            rules = None
        else:
            registered, rules = bindings
        equivalents = _resolve_rules(language, reference, index, rules)
        facts = validate_facts(required_facts, registered)
        policy = analyze(index)
    claims = []
    ignored = []
    for kind, span in _extract(answer, profile == "extended"):
        if kind == "ignored":
            ignored.append(span)
            continue
        if kind == "review":
            source = index.get(_key(span["text"]))
            claims.append({
                **span,
                "verdict": "needs_review",
                "reason": "The clauses may share a condition or subject. Review them together.",
                "evidence": [source.copy()] if source else [],
            })
            continue
        finding = verify(_key(span["text"]), index, equivalents, policy)
        claims.append({**span, **finding})
    result = {"schema_version": schema, "claims": claims}
    if profile == "extended":
        missing, flags, statuses = coverage(facts, claims, _key)
        result.update(ignored=ignored, missing_fact_ids=missing,
                      flags=([] if claims else ["no_claims"]) + flags, fact_statuses=statuses)
    return result


def _demo():
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    inputs = {case["id"]: case["input"] for case in cases}
    lines = []
    for case_id in ("C01", "C02", "C03"):
        lines.append(case_id)
        for claim in check(**inputs[case_id])["claims"]:
            lines.append(f"  [{claim['verdict']}] {claim['text']}")
            lines.append(f"    {claim['reason']}")
            for quote in claim["evidence"]:
                lines.append(f"    Policy [{quote['start']},{quote['end']}): {quote['text']}")
    return "\n".join(lines)


def _read(path, field):
    try:
        with open(path, encoding="utf-8", newline="") as stream:
            value = stream.read()
    except (OSError, UnicodeError) as exc:
        raise InputError("unreadable_" + field) from exc
    _validate(value, field)
    return value


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise InputError("invalid_arguments")


def main(argv=None):
    parser = _Parser(prog="claimcheck")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Run the three included examples")
    files = commands.add_parser("check", help="Check two UTF-8 text files", allow_abbrev=False)
    files.add_argument("--profile", default="core", help="core (default) or extended (preview)")
    files.add_argument("--language", default="en", help="Policy language (en only)")
    files.add_argument("--verifier", help="Require the profile's verifier (literal or extended)")
    files.add_argument("--facts", help="UTF-8 JSON array of registered obligations (extended only)")
    files.add_argument("reference")
    files.add_argument("answer")
    try:
        args = parser.parse_args(argv)
        if args.command == "demo":
            output = _demo()
        else:
            _configuration(args.profile, args.language, args.verifier)
            required = None
            if args.facts is not None:
                if args.profile != "extended":
                    raise InputError("extended_only")
                try:
                    required = json.loads(_read(args.facts, "facts"))
                except json.JSONDecodeError as exc:
                    raise InputError("invalid_checklist") from exc
                if not isinstance(required, list):
                    raise InputError("invalid_checklist")
            reference = _read(args.reference, "reference")
            answer = _read(args.answer, "answer")
            output = json.dumps(check(reference, answer, profile=args.profile,
                                      language=args.language, verifier=args.verifier,
                                      required_facts=required))
        print(output)
        return 0
    except InputError as exc:
        print(exc, file=sys.stderr)
        return 2
    except Exception:
        # Do not expose file paths or customer text in command-line diagnostics.
        print("processing_failed", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
