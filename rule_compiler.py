import re
from typing import Any, Dict, List, Optional, Tuple


class CompilationError(Exception):
    pass


ENUM_VALUE_MAP = {
    "npsb": "NPSB",
    "beftn": "BEFTN",
    "rtgs": "RTGS",
    "internal": "INTERNAL",
    "student": "STUDENT",
    "students": "STUDENT",
    "salaried": "SALARIED",
    "business": "BUSINESS",
    "elderly": "ELDERLY",
    "expat family": "EXPAT_FAMILY",
    "expat_family": "EXPAT_FAMILY",
    "general": "GENERAL",
    "18-25": "18-25",
    "26-35": "26-35",
    "36-45": "36-45",
    "46-59": "46-59",
    "60+": "60+",
    "60 or more": "60+",
    "aged 60 or more": "60+",
    "online": "ONLINE",
    "pos": "POS",
    "point of sale": "POS",
    "fraud": "FRAUD",
    "legit": "LEGIT",
    "legitimate": "LEGIT",
    "login": "LOGIN",
    "device change": "DEVICE_CHANGE",
    "sim swap": "SIM_SWAP",
    "password reset": "PASSWORD_RESET",
    "beneficiary add": "BENEFICIARY_ADD",
    "transfer": "TRANSFER",
    "mfs cash-out": "MFS_CASHOUT",
    "mfs cashout": "MFS_CASHOUT",
    "card payment": "CARD_TXN",
    "bill payment": "BILL_PAY",
    "salary credit": "SALARY_CREDIT",
    "incoming remittance": "REMITTANCE_IN",
    "analyst verdict": "ANALYST_VERDICT",
}

EVENT_TYPE_WORDS = {
    "login": "LOGIN",
    "log in": "LOGIN",
    "device change": "DEVICE_CHANGE",
    "sim swap": "SIM_SWAP",
    "password reset": "PASSWORD_RESET",
    "beneficiary add": "BENEFICIARY_ADD",
    "transfer": "TRANSFER",
    "mfs cash-out": "MFS_CASHOUT",
    "mfs cash out": "MFS_CASHOUT",
    "mfs cashout": "MFS_CASHOUT",
    "card payment": "CARD_TXN",
    "bill payment": "BILL_PAY",
    "salary credit": "SALARY_CREDIT",
    "incoming remittance": "REMITTANCE_IN",
    "analyst verdict": "ANALYST_VERDICT",
}

OUTGOING_4_RE = re.compile(
    r"\((?:a\s+)?transfers?,\s*mfs\s+cash-?outs?,\s*card\s+payments?,?\s+or\s+bill\s+payments?\)",
    re.IGNORECASE,
)


def _protect_quotes(text: str) -> Tuple[str, List[str]]:
    literals: List[str] = []

    def repl(m: re.Match) -> str:
        idx = len(literals)
        literals.append(m.group(1))
        return f"__STR_{idx}__"

    cleaned = text.replace("“", '"').replace("”", '"')
    protected = re.sub(r'"([^"]*)"', repl, cleaned)
    protected = protected.replace("’", "'").replace("‘", "'")
    return protected, literals


def _restore_literal(token: str, literals: List[str]) -> Any:
    token = token.strip().rstrip(".,;:")
    m_type_num = re.match(r"^(?:the\s+)?number\s+(-?\d+)$", token, re.IGNORECASE)
    if m_type_num:
        return int(m_type_num.group(1))
    m_type_str = re.match(r"^(?:the\s+)?string\s+__STR_(\d+)__$", token, re.IGNORECASE)
    if m_type_str:
        return literals[int(m_type_str.group(1))]
    m_str = re.match(r"^__STR_(\d+)__$", token)
    if m_str:
        return literals[int(m_str.group(1))]
    if re.match(r"^-?\d+$", token):
        return int(token)
    low = token.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None
    if low in ENUM_VALUE_MAP:
        return ENUM_VALUE_MAP[low]
    low_clean = re.sub(r"^(?:a|an|the)\s+", "", low)
    if low_clean in ENUM_VALUE_MAP:
        return ENUM_VALUE_MAP[low_clean]
    return token


def _extract_outcome_and_stop(text: str) -> Tuple[Dict[str, Any], bool, str]:
    low = text.lower()

    stop: Optional[bool] = None
    if re.search(r"don'?t\s+check\s+any\s+further\s+rules|do\s+not\s+check\s+any\s+further\s+rules", low):
        stop = True
    elif re.search(r"keep\s+checking\s+the\s+rest", low):
        stop = False
    if stop is None:
        raise CompilationError("Missing stop instruction")

    decision: Optional[str] = None
    if re.search(r"\bdecline\s+(?:it|the\s+\w+)\b|\bdecline\b", low):
        decision = "DECLINE"
    elif re.search(r"\bhold\s+(?:it|the\s+\w+)\b|\bhold\b(?=\s+(?:for|as)\b)", low):
        decision = "HOLD"
    elif re.search(r"\bapprove\s+(?:it|the\s+\w+)\b|\bapprove\b", low):
        decision = "APPROVE"
    if decision is None:
        raise CompilationError("Missing decision")

    reason: Optional[str] = None
    reason_patterns = [
        (r"account\s+takeover", "ACCOUNT_TAKEOVER"),
        (r"mule\s+activity", "MULE_ACTIVITY"),
        (r"social\s+engineering\s+scam", "SOCIAL_ENGINEERING_SCAM"),
        (r"card\s+testing", "CARD_TESTING"),
        (r"dormant\s+reactivation", "DORMANT_REACTIVATION"),
        (r"no\s+fraud\s+reason", "NONE"),
    ]
    for pat, code in reason_patterns:
        if re.search(pat, low):
            reason = code
            break
    if reason is None:
        raise CompilationError("Missing reason")

    freeze = bool(re.search(r"freeze\s+the\s+account", low)) and decision == "DECLINE"

    cond_text = text
    cond_text = re.sub(
        r"(?:\.\s*|,\s*)(?:once\s+(?:that|it)\s+matches|if\s+(?:it|that)\s+matches)?,?\s*"
        r"(?:and\s+)?(?:don'?t\s+check\s+any\s+further\s+rules|do\s+not\s+check\s+any\s+further\s+rules|keep\s+checking\s+the\s+rest)\.?\s*$",
        "",
        cond_text,
        flags=re.IGNORECASE,
    ).strip()

    m_front = re.match(
        r"^(?:approve|hold|decline)\b.*?\b(?:when|if)\s+(.+)$",
        cond_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if m_front:
        cond_text = m_front.group(1).strip()
    else:
        m_tail = re.search(
            r"(?:,\s*then\s+|,\s+|\.\s*then\s+|\s+then\s+)(?:approve|hold|decline)\s+(?:it|the\b)",
            cond_text,
            flags=re.IGNORECASE,
        )
        if m_tail:
            cond_text = cond_text[: m_tail.start()].strip()

    cond_text = cond_text.strip().rstrip(".")
    return {"decision": decision, "reason": reason, "freeze": freeze}, stop, cond_text


def _mask_parens(text: str) -> Tuple[str, List[str]]:
    groups: List[str] = []

    def repl(m: re.Match) -> str:
        idx = len(groups)
        groups.append(m.group(0))
        return f"__PAREN_{idx}__"

    out = re.sub(r"\([^)]*\)", repl, text)
    return out, groups


def _unmask_parens(text: str, groups: List[str]) -> str:
    for i, g in enumerate(groups):
        text = text.replace(f"__PAREN_{i}__", g)
    return text


def _split_top_level(text: str, sep_kind: str) -> List[str]:
    pattern = re.compile(
        r"(?:,\s*and\s+on\s+top\s+of\s+(?:both\s+of\s+those|all\s+of\s+those|that)\s+"
        r"|,\s*and\s+"
        r"|,\s*or\s+"
        r"|\band\s+on\s+top\s+of\s+(?:both\s+of\s+those|all\s+of\s+those|that)\s+"
        r"|\bboth\b"
        r"|\beither\b"
        r"|\band\b"
        r"|\bor\b)",
        re.IGNORECASE,
    )

    depth_both = 0
    depth_either = 0
    parts: List[str] = []
    last_idx = 0

    for m in pattern.finditer(text):
        tok = m.group(0).strip().lower()
        after_raw = text[m.end():].lstrip()
        after = after_raw.lower()
        before = text[:m.start()].rstrip().lower()

        if tok == "both":
            if not after.startswith("ends"):
                depth_both += 1
            continue
        if tok == "either":
            depth_either += 1
            continue

        if "or" in tok and (
            after.startswith("more")
            or after.startswith("less")
            or after.startswith("null")
            or before.endswith("missing")
        ):
            continue

        # Don't split inside value lists like "one of: __STR_0__ or __STR_1__"
        if re.match(r"^(?:__STR_\d+__|-?\d+)(?:\s*(?:,|$))", after_raw):
            seg_low = text[last_idx:m.start()].lower()
            if "one of" in seg_low or "none of" in seg_low or "ignoring case" in seg_low:
                continue

        # Don't split "transfers or logins" / "transfers and logins" inside feature descriptions
        if before.endswith("transfer") or before.endswith("transfers"):
            if after.startswith("login") or after.startswith("mfs"):
                continue

        if "and" in tok and depth_both > 0 and sep_kind == "and":
            if depth_both == 1 and text.lstrip().lower().startswith("both "):
                pass
            else:
                depth_both -= 1
                continue

        if "or" in tok and depth_either > 0:
            if depth_either == 1 and text.lstrip().lower().startswith("either "):
                pass
            else:
                depth_either -= 1
                continue

        if (depth_both == 0 and depth_either == 0) or (
            (depth_both == 1 and text.lstrip().lower().startswith("both ") and sep_kind == "and" and "and" in tok)
            or (depth_either == 1 and text.lstrip().lower().startswith("either ") and sep_kind == "or" and "or" in tok)
        ):
            if sep_kind == "and" and "and" in tok:
                parts.append(text[last_idx:m.start()].strip())
                last_idx = m.end()
                if depth_both == 1 and text.lstrip().lower().startswith("both "):
                    depth_both = 0
            elif sep_kind == "or" and "or" in tok:
                parts.append(text[last_idx:m.start()].strip())
                last_idx = m.end()
                if depth_either == 1 and text.lstrip().lower().startswith("either "):
                    depth_either = 0

    parts.append(text[last_idx:].strip())
    return [p for p in parts if p]


def _split_group_items(body: str) -> List[str]:
    pattern = re.compile(
        r"(?:;\s*|,\s*and\s+|,\s*or\s+|,\s+|\bboth\b|\beither\b|\band\b|\bor\b)",
        re.IGNORECASE,
    )
    depth_both = 0
    depth_either = 0
    items: List[str] = []
    last_idx = 0

    for m in pattern.finditer(body):
        tok = m.group(0).strip().lower()
        after = body[m.end():].lstrip()
        after_low = after.lower()

        if tok == "both":
            if not after_low.startswith("ends"):
                depth_both += 1
            continue
        if tok == "either":
            depth_either += 1
            continue
        if tok == "and":
            if depth_both > 0:
                depth_both -= 1
            continue
        if tok == "or":
            if after_low.startswith("more") or after_low.startswith("less") or after_low.startswith("null"):
                continue
            if depth_either > 0:
                depth_either -= 1
            continue

        if depth_both == 0 and depth_either == 0:
            if after_low.startswith("ignoring case") or after_low.startswith("which is"):
                continue
            if re.match(r"^(?:(?:and|or)\s+)?(?:__STR_\d+__|-?\d+)(?:\s*(?:,|$))", after):
                continue
            if re.match(r"^(?:(?:and|or)\s+)?__STR_\d+__\b", after):
                seg_low = body[last_idx:m.start()].lower()
                if "one of" in seg_low or "none of" in seg_low or "ignoring case" in seg_low:
                    continue
            items.append(body[last_idx:m.start()].strip())
            last_idx = m.end()

    tail = body[last_idx:].strip()
    if tail:
        items.append(tail)
    return [it for it in items if it]


def _parse_value_list(text: str, literals: List[str]) -> List[Any]:
    low = text.lower().strip()
    if "empty list" in low:
        return []
    raw_items = re.split(r"\s*(?:,\s+(?:and|or)\s+|,\s+|\s+(?:and|or)\s+)\s*", text.strip().rstrip("."))
    return [_restore_literal(item, literals) for item in raw_items if item.strip()]


def _infer_fact_from_value(val: Any, clause_low: str) -> str:
    sample = val[0] if isinstance(val, list) and val else val
    if sample in ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"):
        return "event.customer.segment"
    if sample in ("18-25", "26-35", "36-45", "46-59", "60+"):
        return "event.customer.age_band"
    if sample in ("NPSB", "BEFTN", "RTGS", "INTERNAL"):
        return "event.rail"
    if sample in ("ONLINE", "POS"):
        return "event.entry_mode"
    if sample in ("FRAUD", "LEGIT"):
        return "event.verdict"
    if sample in set(EVENT_TYPE_WORDS.values()):
        return "event.type"
    return "unknown.fact"


def _match_fact_keyword(clause_low: str) -> str:
    c = OUTGOING_4_RE.sub("OUTGOING_4", clause_low)
    inc = (
        "also counts" in c
        or "including this" in c
        or "including the current" in c
        or "current event also" in c
    )

    if "available balance" in c or "could still spend" in c or "account balance" in c:
        return "account.balance"
    if "hour" in c and ("dhaka" in c or "clock" in c or "transaction hour" in c or "time of day" in c):
        return "txn.hour"
    if "home city" in c or "home district" in c or "home_geo" in c or "home location" in c or "usual city" in c or "usual district" in c:
        if "whether" in c or "same as" in c or "at their home" in c or "from their home" in c or "in their home" in c or "in the customer's home" in c:
            return "txn.geo_is_home"
        if "customer's usual" in c or "customer usual" in c or "customer's home" in c:
            return "event.customer.home_geo"
        return "txn.geo_is_home"
    if "percentage of" in c and ("monthly" in c or "average" in c):
        return "txn.amount_pct_of_monthly_avg"
    if "never paid before" in c or "payee is new" in c or "new payee" in c or "whether the payee is new" in c:
        return "counterparty.is_new"
    if "days ago" in c and "first paid" in c:
        return "counterparty.first_seen_days"
    if "confirmed" in c and ("fraudster" in c or "fraud" in c) and ("payee" in c or "analysts" in c):
        return "counterparty.confirmed_fraud"
    if ("minutes" in c or "mins" in c) and "beneficiary" in c and ("added" in c or "add" in c):
        return "counterparty.mins_since_beneficiary_add"

    if "sim" in c and ("swap" in c or "replaced" in c):
        return "f.mins_since_sim_swap"
    if "device change" in c or "moved the account from an old device" in c:
        if "new device" in c and ("minutes" not in c and "mins" not in c):
            return "f.new_device"
        return "f.mins_since_device_change"
    if "password" in c and "reset" in c:
        if "method" in c or "how" in c:
            return "f.last_reset_method"
        return "f.mins_since_reset"

    if "latest" in c and "memo" in c:
        if "mfs" in c or "outgoing" in c or "cash-out" in c or "cashout" in c:
            return "f.last_out_memo"
        return "f.last_memo"
    if ("new device" in c or "latest device" in c) and ("device change" in c or "changed to" in c):
        return "f.new_device"

    m_win = re.search(r"\b(\d+)\s+minutes?\b", c)
    win = int(m_win.group(1)) if m_win else None

    if ("minutes since" in c or "minutes ago" in c or "ago" in c) and ("latest" in c or "last" in c or "since" in c or "ago" in c):
        if "failed" in c and "login" in c:
            return "f.mins_since_fail"
        if "login" in c or "logged in" in c:
            return "f.mins_since_login"
        if "OUTGOING_4" in c or "outgoing payment" in c:
            return "f.mins_since_out"

    if ("different" in c or "distinct" in c) and "agent" in c:
        return "f.agents_90m" if win == 90 else "unknown.fact"

    if "bill payment" in c and ("number of" in c or "times" in c or "earlier" in c) and "OUTGOING_4" not in c:
        return "f.bills_20m" if win == 20 else "unknown.fact"

    if "card" in c and "OUTGOING_4" not in c:
        if "largest" in c or "max" in c:
            if win == 120 and inc:
                return "f.card_max_120m"
            if win == 30 and not inc:
                return "f.card_max_30m"
            return "unknown.fact"
        if ("100" in c and ("at most 100" in c or "100 taka or less" in c or "100 or less" in c or "no more than 100" in c or "small" in c)) and win == 10:
            return "f.small_card_10m"
        if win == 5:
            return "f.card_cnt_5m"
        if win == 10:
            return "f.card_count_10m"
        if win == 15:
            return "f.card_txn_15m"
        if win == 30:
            return "f.card_30m"
        return "unknown.fact"

    if ("mfs cash-out" in c or "mfs cashout" in c or "cash-out" in c or "cash out" in c) and "OUTGOING_4" not in c and "device" not in c:
        if "largest" in c or "max" in c:
            return "f.cash_max_45m" if win == 45 else "unknown.fact"
        if "same customer" in c and win == 60:
            return "f.cash_count_60m"
        if "same account" in c and win == 10:
            return "f.cashouts_10m"
        return "unknown.fact"

    if ("different" in c or "distinct" in c) and ("account" in c or "sender" in c or "payer" in c) and ("payee" in c or "recipient" in c or "counterparty" in c):
        if win == 30 and inc:
            return "f.cp_senders_30m"
        if win == 15 and inc:
            return "f.senders_15m"
        if win == 60:
            return "f.senders_to_cp_60m" if inc else "f.payers_60m"
        return "unknown.fact"

    if "same device" in c:
        if ("different" in c or "distinct" in c) and "customer" in c:
            return "f.dev_people_60m" if win == 60 else "unknown.fact"
        if "failed" in c and "login" in c:
            return "f.dev_fail_30m" if win == 30 else "unknown.fact"
        if "10000" in c:
            return "f.dev_big_60m" if win == 60 else "unknown.fact"
        return "unknown.fact"

    if ("different" in c or "distinct" in c) and "device" in c and "same customer" in c:
        return "f.devices_60m" if win == 60 else "unknown.fact"

    if ("failed to log in" in c or "failed login" in c or ("login" in c and "failed" in c)) and win is not None:
        if win == 25:
            return "f.failed_25m"
        if win in (20, 30, 45, 60):
            return f"f.failed_logins_{win}m"
        return "unknown.fact"

    if ("sum" in c or "total" in c) and ("transfers or logins" in c or "transfers and logins" in c or "transfer or login" in c or "transfer and login" in c):
        return "f.cust_amt_60m" if win == 60 else "unknown.fact"

    if ("sum" in c or "total" in c) and "transfer" in c and ("never paid" in c or "new" in c or "first_seen" in c or "first seen" in c or "missing or null" in c):
        return "f.out_new_sum_90m" if win == 90 else "unknown.fact"

    if ("largest" in c or "max" in c) and "transfer" in c and "OUTGOING_4" not in c:
        return "f.tr_max_60m" if win == 60 else "unknown.fact"

    if "OUTGOING_4" in c or "outgoing payment" in c:
        if "sum" in c or "total amount" in c:
            if win == 30 and inc:
                return "f.out_sum_30m_inc"
            if win in (15, 30, 60, 90) and not inc:
                return f"f.out_sum_{win}m"
            return "unknown.fact"
        else:
            if win == 60:
                return "f.out_cnt_60m"
            if win in (10, 15, 20, 25, 30):
                return f"f.out_count_{win}m"
            return "unknown.fact"

    if "amount" in c:
        return "event.amount"
    if "memo" in c:
        return "event.memo"
    if "rail" in c or "sent by" in c:
        return "event.rail"
    if "entry mode" in c or "card was used" in c:
        return "event.entry_mode"
    if "biller" in c:
        return "event.biller_category"
    if "merchant" in c:
        if "country" in c:
            return "event.merchant.country"
        if "category" in c or "sells" in c:
            return "event.merchant.category"
        return "event.merchant.id"
    if "segment" in c:
        return "event.customer.segment"
    if "age band" in c or "age group" in c or "aged" in c:
        return "event.customer.age_band"
    if "account age" in c or "account was opened" in c:
        return "event.customer.account_age_days"
    if "last active" in c or "last activity" in c:
        return "event.customer.last_active_days"
    if "average monthly" in c or "monthly outgoing" in c:
        return "event.customer.avg_monthly_out"
    if "source country" in c or "remittance came from" in c:
        return "event.source_country"
    if "who paid the salary" in c or "salary source" in c:
        return "event.source"
    if "reset method" in c or "password was reset" in c:
        return "event.method"
    if "agent" in c:
        return "event.agent_id"
    if "payee" in c or "counterparty" in c:
        if "bank" in c:
            return "event.counterparty.bank"
        if "name" in c:
            return "event.counterparty.name"
        if "first_seen" in c or "first paid" in c:
            return "event.counterparty.first_seen"
        if "account" in c:
            return "event.counterparty.account_id"
    if "beneficiary" in c:
        if "bank" in c:
            return "event.beneficiary.bank"
        if "name" in c:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"
    if "device" in c:
        if "old" in c or "before" in c:
            return "event.old_device_id"
        if "new" in c or "after" in c:
            return "event.new_device_id"
        return "event.device_id"
    if "geo" in c or "city" in c or "district" in c or "place" in c:
        return "event.geo"
    if "login" in c and ("worked" in c or "succeeded" in c or "success" in c):
        return "event.success"
    if "event type" in c:
        return "event.type"

    return "unknown.fact"


def _parse_leaf(clause: str, literals: List[str]) -> Dict[str, Any]:
    c = clause.strip().rstrip(".,;:")
    c_low = c.lower()

    m_ev_type = re.match(r"^(?:it(?:'s|\s+is)|this(?:\s+event)?\s+is)\s+(?:a|an)\s+(.+)$", c_low)
    if m_ev_type:
        rest = m_ev_type.group(1).strip()
        if rest.startswith("transfer to a payee") and "never paid before" in rest:
            return {"fact": "counterparty.is_new", "op": "eq", "value": True}
        for k, v in EVENT_TYPE_WORDS.items():
            if rest == k or rest.startswith(k + " "):
                return {"fact": "event.type", "op": "eq", "value": v}

    m_rail = re.match(r"^(?:it(?:'s|\s+is)\s+)?sent\s+(?:by|via|over)\s+(\w+)$", c_low)
    if m_rail and m_rail.group(1) in ENUM_VALUE_MAP:
        return {"fact": "event.rail", "op": "eq", "value": ENUM_VALUE_MAP[m_rail.group(1)]}

    if re.search(r"\belderly\s+customer", c_low) or re.match(r"^(?:the\s+)?customer\s+is\s+elderly$", c_low):
        return {"fact": "event.customer.segment", "op": "eq", "value": "ELDERLY"}

    if re.search(r"\baged\s+60\s+or\s+more\b", c_low):
        return {"fact": "event.customer.age_band", "op": "eq", "value": "60+"}

    if re.match(r"^(?:the\s+)?login\s+succeeded$", c_low):
        return {"fact": "event.success", "op": "eq", "value": True}
    if re.match(r"^(?:the\s+)?login\s+failed$", c_low):
        return {"fact": "event.success", "op": "eq", "value": False}

    # Explicit boolean idioms before generic eq
    if not re.search(r"\b(?:equals|is\s+equal\s+to)\b", c_low):
        if re.search(r"\bconfirmed\s+(?:as\s+)?(?:a\s+)?fraudster|\bconfirmed\s+fraud\b", c_low) and "false" not in c_low:
            return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": True}
        if re.search(r"\b(?:payee|counterparty)\s+(?:is|was)\s+new\b|\bnever\s+paid\s+before\b", c_low) and "false" not in c_low:
            return {"fact": "counterparty.is_new", "op": "eq", "value": True}
        if re.search(r"\b(?:from|at|in)\s+(?:the\s+|their\s+)?home\s+(?:city|district|geo|location)\b", c_low) and "__STR_" not in c:
            return {"fact": "txn.geo_is_home", "op": "eq", "value": True}

    if re.search(r"\bis\s+missing\s+or\s+null\b", c_low):
        fact_part = re.sub(r"\bis\s+missing\s+or\s+null\b.*", "", c_low).strip()
        return {"fact": _match_fact_keyword(fact_part), "op": "is_missing", "value": None}

    m_ca = re.search(r"\bcontains\s+any\s+of\s+(?:these|the\s+following),?\s+ignoring\s+case:?\s*(.+)$", c, re.IGNORECASE)
    if m_ca:
        fact_part = c[: m_ca.start()].lower()
        vals = _parse_value_list(m_ca.group(1), literals)
        return {"fact": _match_fact_keyword(fact_part), "op": "contains_any", "value": [str(v) for v in vals]}

    m_in = re.search(r"\b(?:is|was)\s+(one|none)\s+of(?:\s+(?:these|the\s+following))?:?\s*(.+)$", c, re.IGNORECASE)
    if m_in:
        op = "in" if m_in.group(1).lower() == "one" else "not_in"
        fact_part = c[: m_in.start()].lower()
        vals = _parse_value_list(m_in.group(2), literals)
        fact = _match_fact_keyword(fact_part)
        if fact == "unknown.fact":
            fact = _infer_fact_from_value(vals, c_low)
        return {"fact": fact, "op": op, "value": vals}

    unit = r"(?:\s+(?:taka|minutes?|mins?|times?|days?|percent|%))?(?:\s+ago)?"
    op_found = None
    val_num = None
    fact_part = c_low

    patterns = [
        ("gte", rf"(-?\d+){unit}\s+or\s+more\b"),
        ("lte", rf"(-?\d+){unit}\s+or\s+less\b"),
        ("gte", rf"\bat\s+least\s+(-?\d+){unit}"),
        ("lte", rf"\bno\s+more\s+than\s+(-?\d+){unit}"),
        ("lte", rf"\bat\s+most\s+(-?\d+){unit}"),
        ("gt", rf"\bmore\s+than\s+(-?\d+){unit}"),
        ("lt", rf"\bless\s+than\s+(-?\d+){unit}"),
    ]
    for op_name, pat in patterns:
        m = re.search(pat, c_low)
        if m:
            op_found = op_name
            val_num = int(m.group(1))
            fact_part = (c_low[: m.start()] + " " + c_low[m.end():]).strip()
            break

    if op_found is not None:
        fact = _match_fact_keyword(c_low)
        if fact == "unknown.fact":
            fact = _match_fact_keyword(fact_part)
        return {"fact": fact, "op": op_found, "value": val_num}

    m_neq = re.search(r"\b(?:is|was)\s+(?:not\s+equal\s+to|something\s+other\s+than)\s+(.+)$", c, re.IGNORECASE)
    if m_neq:
        fact_part = c[: m_neq.start()].lower()
        val = _restore_literal(m_neq.group(1), literals)
        fact = _match_fact_keyword(fact_part)
        if fact == "unknown.fact":
            fact = _infer_fact_from_value(val, c_low)
        return {"fact": fact, "op": "neq", "value": val}

    m_eq = re.search(r"\b(?:is\s+equal\s+to|equals|is|was)\s+(.+)$", c, re.IGNORECASE)
    if m_eq:
        fact_part = c[: m_eq.start()].lower()
        val = _restore_literal(m_eq.group(1), literals)
        fact = _match_fact_keyword(fact_part)
        if fact == "unknown.fact":
            fact = _infer_fact_from_value(val, c_low)
        return {"fact": fact, "op": "eq", "value": val}

    fact = _match_fact_keyword(c_low)
    return {"fact": fact, "op": "eq", "value": True}


def _parse_condition(text: str, literals: List[str]) -> Dict[str, Any]:
    s = text.strip().strip(",").strip()
    low = s.lower()

    if "empty list of conditions" in low:
        if low.startswith("all") or "always true" in low:
            return {"all": []}
        return {"any": []}

    if low.startswith("if "):
        s = s[3:].strip()
        low = s.lower()
    elif low.startswith("when "):
        s = s[5:].strip()
        low = s.lower()

    m_not = re.match(r"^it\s+is\s+not\s+the\s+case\s+that\s+(.+)$", s, re.IGNORECASE | re.DOTALL)
    if m_not:
        inner = m_not.group(1).strip()
        inner_low = inner.lower()
        # Only wrap whole remaining text if it starts with a group keyword
        if re.match(r"^(?:both\b|either\b|all\s+of\b|any\s+(?:one\s+)?of\b|(?:two|three|four|five|six|\d+)\s+things)", inner_low):
            return {"not": _parse_condition(inner, literals)}

    m_group = re.match(
        r"^(?:(all\s+of\s+(?:these|the\s+following)|(?:two|three|four|five|six|\d+)\s+things(?:\s+come\s+together|\s+are\s+true|\s+hold)?)|"
        r"(any\s+(?:one\s+)?of\s+(?:these|the\s+following)|at\s+least\s+one\s+of\s+(?:these|the\s+following)))\s*:\s*(.+)$",
        s,
        re.IGNORECASE | re.DOTALL,
    )
    if m_group:
        is_all = m_group.group(1) is not None
        body = m_group.group(3)
        masked, groups = _mask_parens(body)
        items = _split_group_items(masked)
        children = [_parse_condition(_unmask_parens(it, groups), literals) for it in items]
        return {"all": children} if is_all else {"any": children}

    masked, groups = _mask_parens(s)

    and_parts = _split_top_level(masked, "and")
    if len(and_parts) > 1:
        children = [_parse_condition(_unmask_parens(p, groups), literals) for p in and_parts]
        return {"all": children}

    or_parts = _split_top_level(masked, "or")
    if len(or_parts) > 1:
        children = [_parse_condition(_unmask_parens(p, groups), literals) for p in or_parts]
        return {"any": children}

    if m_not:
        return {"not": _parse_condition(m_not.group(1), literals)}

    if low.startswith("both "):
        return _parse_condition(s[5:], literals)
    if low.startswith("either "):
        return _parse_condition(s[7:], literals)

    return _parse_leaf(_unmask_parens(masked, groups), literals)


def compile_rule(rule_obj: Dict[str, Any]) -> Dict[str, Any]:
    text = rule_obj["text"]
    protected, literals = _protect_quotes(text)
    then, stop, cond_text = _extract_outcome_and_stop(protected)
    when = _parse_condition(cond_text, literals)
    return {
        "id": rule_obj["id"],
        "priority": rule_obj["priority"],
        "enabled": rule_obj.get("enabled", True),
        "when": when,
        "then": then,
        "stop": stop,
    }


def compile_ruleset(ruleset: Dict[str, Any]) -> Dict[str, Any]:
    compiled_rules = [compile_rule(r) for r in ruleset.get("rules", [])]
    return {
        "version": ruleset["version"],
        "default": ruleset["default"],
        "rules": compiled_rules,
    }