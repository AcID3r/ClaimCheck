"""Conservative English policy comparisons and explicit, revision-bound obligations."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re


class InputError(ValueError):
    """Safe, field-specific error code for invalid caller input."""


@dataclass(frozen=True)
class Fact:
    topic: str
    value: object
    plan: str = ""
    unit: str = ""
    condition: str = ""


# Full matches prevent an unparsed qualifier from being silently discarded.
_WINDOW = re.compile(r"(?:the )?(return|refund) window is (\d+) (days?|weeks?|hours?) from (delivery|purchase|receipt)")
_TIME = re.compile(r"(refunds?|delivery|shipping) takes? (\d+) (business days?|days?|weeks?|hours?)")
_PRICE = re.compile(
    r"(?:the )?(returns?|return shipping|shipping|delivery|refunds?|exchanges?|"
    r"delivery fee|shipping fee|refund fee|return fee) (?:costs?|is|are) "
    r"(\$|€|£)([0-9]+(?:\.[0-9]+)?)( per (?:item|order|shipment|return))?"
)
_ELIGIBILITY = re.compile(r"(gift cards|all items|sale items|opened items|vouchers) (can|cannot|can not) be (returned|refunded)")
_RECEIPT = re.compile(r"a receipt is (required|optional|not required) for returns")


def parse(key):
    text = key.lower()
    plan = ""
    if text.startswith(("standard ", "premium ")):
        plan, text = text.split(" ", 1)
    condition = ""
    if match := re.fullmatch(r"(.+?) (if .+|unless .+|for members|for nonmembers)", text):
        text, condition = match.groups()
    if match := re.fullmatch(r"(delivery|return shipping|shipping|returns|refunds) (?:is|are) free", text):
        return Fact(match[1].rstrip("s") + " price", Decimal(0), plan, "free", condition)
    if match := _WINDOW.fullmatch(text):
        action, value, unit, anchor = match.groups()
        return Fact(action + " window", Decimal(value), plan, unit.rstrip("s") + " from " + anchor, condition)
    if match := _TIME.fullmatch(text):
        action, value, unit = match.groups()
        return Fact(action.rstrip("s") + " time", Decimal(value), plan, unit.rstrip("s"), condition)
    if match := _PRICE.fullmatch(text):
        action, currency, value, unit = match.groups()
        return Fact(action.rstrip("s") + " price", Decimal(value), plan, currency + (unit or ""), condition)
    if match := _ELIGIBILITY.fullmatch(text):
        subject, polarity, action = match.groups()
        return Fact(subject + " " + action, polarity == "can", plan, "", condition)
    if match := _RECEIPT.fullmatch(text):
        return Fact("receipt", match[1] == "required", plan, "", condition)
    if text in ("you need a receipt for returns", "you do not need a receipt for returns"):
        return Fact("receipt", text.startswith("you need"), plan, "", condition)
    return None


def decision(verdict, reason, sources=()):
    return {"verdict": verdict, "reason": reason, "evidence": [s.copy() for s in sources]}


def literal(key, index, equivalents, policy):
    if source := index.get(key):
        return decision("supported", "The full statement matches the supplied policy.", [source])
    return decision("not_supported", "I could not verify this statement from the supplied policy.")


def analyze(index):
    """Preserve source order and the first span of each equivalent policy statement."""
    policy = defaultdict(list)
    for key, source in index.items():
        if fact := parse(key):
            policy[fact.topic].append((fact, source))
    return policy


def extended(key, index, equivalents, policy):
    claim = parse(key)
    if claim:
        related = list(policy.get(claim.topic, ()))
        # A universal allowance is disproved by one applicable explicit exclusion.
        if claim.topic.startswith("all items ") and claim.value:
            action = claim.topic.split()[-1]
            for topic, rows in policy.items():
                if topic != claim.topic and topic.endswith(" " + action):
                    if any(not f.value and f.condition == claim.condition and
                           (not claim.plan or not f.plan or f.plan == claim.plan) for f, _ in rows):
                        related.extend(rows)
        elif claim.topic.endswith((" returned", " refunded")) and not claim.topic.startswith("all items "):
            related.extend((f, s) for f, s in policy.get("all items " + claim.topic.split()[-1], ())
                           if f.value)
        def comparable(f):
            same_unit = (f.unit == claim.unit or
                         ("free" in (f.unit, claim.unit) and
                          {f.unit, claim.unit} <= {"free", "$", "£", "€"}))
            return same_unit and (not claim.plan or not f.plan or f.plan == claim.plan)

        candidates = sorted(
            ((f, s) for f, s in related if comparable(f) and f.condition == claim.condition),
            key=lambda row: row[1]["start"],
        )
        sources = [s for _, s in candidates]
        # An exact match cannot settle a conflicting exception of uncertain applicability.
        if candidates and any(comparable(f) and f.value != claim.value and
                              f.condition != claim.condition and not (f.condition and claim.condition)
                              for f, _ in related):
            evidence = [s for f, s in related if comparable(f) and
                        (not claim.condition or not f.condition or f.condition == claim.condition)]
            return decision("needs_review", "Check whether the policy exception applies.",
                            sorted(evidence, key=lambda s: s["start"]))
        if candidates and not claim.plan and any(f.plan for f, _ in candidates):
            return decision("needs_review", "The applicable plan is unclear. Check the plan before relying on this promise.", sources)
        if len({f.value for f, _ in candidates}) > 1:
            return decision("needs_review", "Applicable policy passages disagree. Ask the policy owner to resolve them.", sources)
        if candidates and candidates[0][0].value != claim.value:
            return decision("contradicted", "The cited policy rules out this statement under the same conditions.", sources[:1])
    if key in equivalents:
        return decision("supported", "Approved wording for this policy matches the cited statement.", [equivalents[key]])
    return literal(key, index, equivalents, policy)


def validate_facts(required, registered):
    if required is None:
        return []
    if not isinstance(required, list):
        raise InputError("invalid_checklist")
    seen = set()
    for fact in required:
        if not isinstance(fact, dict) or set(fact) != {"id", "text", "start", "end"}:
            raise InputError("invalid_fact")
        name = fact["id"]
        if not isinstance(name, str) or not name.strip() or name not in registered:
            raise InputError("unknown_fact")
        if name in seen:
            raise InputError("duplicate_fact")
        if (type(fact["start"]) is not int or type(fact["end"]) is not int or
                fact != {"id": name, **registered[name]}):
            raise InputError("invalid_fact")
        seen.add(name)
    return required


def coverage(facts, claims, key):
    """Read the findings without changing them or counting a contradiction as missing."""
    missing, flags, statuses = [], [], {}
    for fact in facts:
        name = fact["id"]
        states = set()
        topic = parse(key(fact["text"]))
        for claim in claims:
            cited = any((s["start"], s["end"]) == (fact["start"], fact["end"])
                        for s in claim["evidence"])
            if cited:
                states.add(claim["verdict"])
            elif claim["verdict"] in ("needs_review", "not_supported") and topic:
                parsed = parse(key(claim["text"]))
                clues = {"receipt": r"\breceipts?\b", "shipping": r"\breturn shipping\b",
                         "deadline": r"\breturn window\b", "gift_cards": r"\bgift cards?\b"}
                if (parsed and parsed.topic == topic.topic) or (
                    name in clues and re.search(clues[name], claim["text"], re.I)
                ):
                    states.add("needs_review")
        if not states:
            missing.append(name)
            status = "absent"
        elif len(states) > 1 or "needs_review" in states:
            flags.append("ambiguous_fact:" + name)
            status = "ambiguous"
        elif "contradicted" in states:
            status = "contradicted"
        else:
            status = "satisfied"
        statuses[name] = status
    return missing, flags, statuses
