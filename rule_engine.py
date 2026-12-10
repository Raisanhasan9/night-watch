import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from features import (
    ALL_FEATURES,
    BUILTIN_FACTS,
    MISSING,
    compute_builtin_fact,
    compute_feature,
    get_event_field,
)


def _is_strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _same_json_type(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool)
    if isinstance(a, int) and isinstance(b, int):
        return True
    if isinstance(a, str) and isinstance(b, str):
        return True
    return False


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def collect_rule_facts(cond: Dict[str, Any], out: Set[str]) -> None:
    if "fact" in cond:
        out.add(cond["fact"])
    elif "all" in cond:
        for c in cond["all"]:
            collect_rule_facts(c, out)
    elif "any" in cond:
        for c in cond["any"]:
            collect_rule_facts(c, out)
    elif "not" in cond:
        collect_rule_facts(cond["not"], out)


def eval_condition(cond: Dict[str, Any], fact_values: Dict[str, Any]) -> bool:
    if "all" in cond:
        return all(eval_condition(c, fact_values) for c in cond["all"])
    if "any" in cond:
        return any(eval_condition(c, fact_values) for c in cond["any"])
    if "not" in cond:
        return not eval_condition(cond["not"], fact_values)

    fact_name = cond["fact"]
    op = cond["op"]
    target = cond["value"]
    val = fact_values.get(fact_name, MISSING)

    if op == "is_missing":
        return val is MISSING or val is None

    if val is MISSING or val is None:
        return False

    if op == "eq":
        return _same_json_type(val, target) and val == target

    if op == "neq":
        return _same_json_type(val, target) and val != target

    if op in ("gt", "gte", "lt", "lte"):
        if not _is_strict_int(val) or not _is_strict_int(target):
            return False
        if op == "gt":
            return val > target
        if op == "gte":
            return val >= target
        if op == "lt":
            return val < target
        if op == "lte":
            return val <= target

    if op in ("in", "not_in"):
        if not isinstance(target, list):
            return False
        matched = any(_same_json_type(val, elem) and val == elem for elem in target)
        return matched if op == "in" else not matched

    if op == "contains_any":
        if not isinstance(val, str) or not isinstance(target, list):
            return False
        norm_val = _nfc_lower(val)
        for elem in target:
            if isinstance(elem, str) and _nfc_lower(elem) in norm_val:
                return True
        return False

    return False


DECISION_RANK = {"APPROVE": 1, "HOLD": 2, "DECLINE": 3}


def evaluate_ruleset(
    compiled_ruleset: Dict[str, Any],
    event: Dict[str, Any],
    event_ts: datetime,
    account_balance: Optional[int],
    confirmed_fraud_payees: Set[str],
    history: List[Dict[str, Any]],
) -> Tuple[str, List[str], List[str], bool, Dict[str, Any]]:
    rules = compiled_ruleset.get("rules", [])
    enabled_rules = [r for r in rules if r.get("enabled", True)]
    enabled_rules.sort(key=lambda r: (r["priority"], r["id"]))

    referenced_facts: Set[str] = set()
    for r in enabled_rules:
        collect_rule_facts(r["when"], referenced_facts)

    fact_values: Dict[str, Any] = {}
    facts_response: Dict[str, Any] = {}

    for fname in referenced_facts:
        if fname.startswith("event."):
            val = get_event_field(event, fname)
            fact_values[fname] = val
        elif fname in BUILTIN_FACTS:
            val = compute_builtin_fact(
                fname, event, event_ts, account_balance, confirmed_fraud_payees, history
            )
            fact_values[fname] = val
            facts_response[fname] = None if val is MISSING else val
        elif fname in ALL_FEATURES:
            val = compute_feature(fname, event, event_ts, history)
            fact_values[fname] = val
            facts_response[fname] = None if val is MISSING else val
        else:
            fact_values[fname] = MISSING

    matched_rules: List[str] = []
    matched_reasons: List[str] = []
    best_decision: Optional[str] = None
    should_freeze = False

    for r in enabled_rules:
        if eval_condition(r["when"], fact_values):
            matched_rules.append(r["id"])
            then = r["then"]
            dec = then["decision"]
            rsn = then["reason"]
            if best_decision is None or DECISION_RANK[dec] > DECISION_RANK[best_decision]:
                best_decision = dec
            if rsn != "NONE" and rsn not in matched_reasons:
                matched_reasons.append(rsn)
            if dec == "DECLINE" and then.get("freeze", False):
                should_freeze = True
            if r.get("stop", False):
                break

    if not matched_rules:
        default = compiled_ruleset["default"]
        return default["decision"], [default["reason"]], [], False, facts_response

    if not matched_reasons:
        matched_reasons = ["NONE"]

    if best_decision != "DECLINE":
        should_freeze = False

    return best_decision, matched_reasons, matched_rules, should_freeze, facts_response