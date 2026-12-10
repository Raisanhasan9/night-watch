import re
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

VALID_EVENT_TYPES = {
    "ANALYST_VERDICT",
    "BENEFICIARY_ADD",
    "BILL_PAY",
    "CARD_TXN",
    "DEVICE_CHANGE",
    "LOGIN",
    "MFS_CASHOUT",
    "PASSWORD_RESET",
    "REMITTANCE_IN",
    "RULES_UPDATE",
    "SALARY_CREDIT",
    "SESSION_END",
    "SESSION_START",
    "SIM_SWAP",
    "TRANSFER",
}

MONEY_IN_TYPES = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT_TYPES = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_TYPES = MONEY_IN_TYPES | MONEY_OUT_TYPES

VALID_RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
VALID_ENTRY_MODES = {"ONLINE", "POS"}
VALID_VERDICTS = {"FRAUD", "LEGIT"}
VALID_SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
VALID_AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
VALID_DECISIONS = {"APPROVE", "HOLD", "DECLINE"}

TS_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$")
DATE_REGEX = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def is_strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def is_strict_str(v: Any) -> bool:
    return isinstance(v, str)


def parse_timestamp(v: Any) -> Optional[datetime]:
    if not is_strict_str(v) or not TS_REGEX.match(v):
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_valid_date(v: Any) -> bool:
    if not is_strict_str(v) or not DATE_REGEX.match(v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def _require_fields(obj: Dict[str, Any], fields: list[str]) -> Optional[Tuple[int, str]]:
    for f in fields:
        if f not in obj or obj[f] is None:
            return (400, "MISSING_FIELD")
    return None


def _validate_customer(cust: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(cust, dict):
        return (400, "INVALID_FIELD")
    req = ["id", "segment", "age_band", "account_age_days", "last_active_days", "avg_monthly_out", "home_geo"]
    err = _require_fields(cust, req)
    if err:
        return err
    if not is_strict_str(cust["id"]) or not is_strict_str(cust["home_geo"]):
        return (400, "INVALID_FIELD")
    if cust["segment"] not in VALID_SEGMENTS:
        return (400, "INVALID_FIELD")
    if cust["age_band"] not in VALID_AGE_BANDS:
        return (400, "INVALID_FIELD")
    for int_f in ("account_age_days", "last_active_days", "avg_monthly_out"):
        if not is_strict_int(cust[int_f]) or cust[int_f] < 0:
            return (400, "INVALID_FIELD")
    return None


def _validate_counterparty(cp: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(cp, dict):
        return (400, "INVALID_FIELD")
    for f in ("account_id", "bank", "name"):
        if f not in cp or cp[f] is None:
            return (400, "MISSING_FIELD")
    if "first_seen" not in cp:
        return (400, "MISSING_FIELD")
    for f in ("account_id", "bank", "name"):
        if not is_strict_str(cp[f]):
            return (400, "INVALID_FIELD")
    if cp["first_seen"] is not None and not is_valid_date(cp["first_seen"]):
        return (400, "INVALID_FIELD")
    return None


def _validate_beneficiary(ben: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(ben, dict):
        return (400, "INVALID_FIELD")
    err = _require_fields(ben, ["account_id", "bank", "name"])
    if err:
        return err
    for f in ("account_id", "bank", "name"):
        if not is_strict_str(ben[f]):
            return (400, "INVALID_FIELD")
    return None


def _validate_merchant(m: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(m, dict):
        return (400, "INVALID_FIELD")
    err = _require_fields(m, ["id", "category", "country"])
    if err:
        return err
    for f in ("id", "category", "country"):
        if not is_strict_str(m[f]):
            return (400, "INVALID_FIELD")
    return None


def _validate_ruleset_obj(rules: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(rules, dict):
        return (400, "INVALID_FIELD")
    err = _require_fields(rules, ["version", "default", "rules"])
    if err:
        return err
    if not is_strict_str(rules["version"]) or not isinstance(rules["default"], dict) or not isinstance(rules["rules"], list):
        return (400, "INVALID_FIELD")
    if "decision" not in rules["default"] or "reason" not in rules["default"]:
        return (400, "MISSING_FIELD")
    if rules["default"]["decision"] not in VALID_DECISIONS or not is_strict_str(rules["default"]["reason"]):
        return (400, "INVALID_FIELD")
    return None


def validate_event_structure(event: Any) -> Optional[Tuple[int, str]]:
    if not isinstance(event, dict):
        return (400, "MALFORMED_JSON")

    err = _require_fields(event, ["session_id", "seq", "type", "ts", "received_at"])
    if err:
        return err

    if not is_strict_str(event["session_id"]) or not event["session_id"]:
        return (400, "INVALID_FIELD")
    if not is_strict_int(event["seq"]) or event["seq"] < 1:
        return (400, "INVALID_FIELD")
    if not is_strict_str(event["type"]):
        return (400, "INVALID_FIELD")

    etype = event["type"]
    if etype not in VALID_EVENT_TYPES:
        return (400, "UNKNOWN_TYPE")

    ts = parse_timestamp(event["ts"])
    rec = parse_timestamp(event["received_at"])
    if ts is None or rec is None:
        return (400, "INVALID_FIELD")

    if etype == "SESSION_START":
        err = _require_fields(event, ["config"])
        if err:
            return err
        cfg = event["config"]
        if not isinstance(cfg, dict):
            return (400, "INVALID_FIELD")
        err = _require_fields(cfg, ["night_start", "night_end", "hold_capacity_per_hour", "gap_timeout_ms", "accounts", "rules"])
        if err:
            return err
        if parse_timestamp(cfg["night_start"]) is None or parse_timestamp(cfg["night_end"]) is None:
            return (400, "INVALID_FIELD")
        if not is_strict_int(cfg["hold_capacity_per_hour"]) or cfg["hold_capacity_per_hour"] < 0:
            return (400, "INVALID_FIELD")
        if not is_strict_int(cfg["gap_timeout_ms"]) or cfg["gap_timeout_ms"] < 0:
            return (400, "INVALID_FIELD")
        if not isinstance(cfg["accounts"], list):
            return (400, "INVALID_FIELD")
        for acc in cfg["accounts"]:
            if not isinstance(acc, dict):
                return (400, "INVALID_FIELD")
            aerr = _require_fields(acc, ["account_id", "customer_id", "balance"])
            if aerr:
                return aerr
            if not is_strict_str(acc["account_id"]) or not is_strict_str(acc["customer_id"]):
                return (400, "INVALID_FIELD")
            if not is_strict_int(acc["balance"]) or acc["balance"] < 0:
                return (400, "INVALID_FIELD")
        return _validate_ruleset_obj(cfg["rules"])

    if etype == "SESSION_END":
        return None

    if etype == "RULES_UPDATE":
        err = _require_fields(event, ["rules"])
        if err:
            return err
        return _validate_ruleset_obj(event["rules"])

    if etype == "ANALYST_VERDICT":
        err = _require_fields(event, ["ref_seq", "verdict"])
        if err:
            return err
        if not is_strict_int(event["ref_seq"]) or event["ref_seq"] < 1:
            return (400, "INVALID_FIELD")
        if event["verdict"] not in VALID_VERDICTS:
            return (400, "INVALID_FIELD")
        return None

    err = _require_fields(event, ["customer"])
    if err:
        return err
    cerr = _validate_customer(event["customer"])
    if cerr:
        return cerr

    if etype == "SIM_SWAP":
        return None

    if etype == "LOGIN":
        err = _require_fields(event, ["device_id", "geo", "success"])
        if err:
            return err
        if not is_strict_str(event["device_id"]) or not is_strict_str(event["geo"]) or not isinstance(event["success"], bool):
            return (400, "INVALID_FIELD")
        return None

    if etype == "DEVICE_CHANGE":
        err = _require_fields(event, ["old_device_id", "new_device_id"])
        if err:
            return err
        if not is_strict_str(event["old_device_id"]) or not is_strict_str(event["new_device_id"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "PASSWORD_RESET":
        err = _require_fields(event, ["device_id", "method"])
        if err:
            return err
        if not is_strict_str(event["device_id"]) or not is_strict_str(event["method"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "BENEFICIARY_ADD":
        err = _require_fields(event, ["beneficiary"])
        if err:
            return err
        return _validate_beneficiary(event["beneficiary"])

    err = _require_fields(event, ["account_id", "amount"])
    if err:
        return err
    if not is_strict_str(event["account_id"]):
        return (400, "INVALID_FIELD")
    if not is_strict_int(event["amount"]) or event["amount"] <= 0:
        return (400, "INVALID_FIELD")

    if etype == "SALARY_CREDIT":
        err = _require_fields(event, ["source"])
        if err:
            return err
        if not is_strict_str(event["source"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "REMITTANCE_IN":
        err = _require_fields(event, ["source_country"])
        if err:
            return err
        if not is_strict_str(event["source_country"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "BILL_PAY":
        err = _require_fields(event, ["biller_category"])
        if err:
            return err
        if not is_strict_str(event["biller_category"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "CARD_TXN":
        err = _require_fields(event, ["card_id", "merchant", "entry_mode"])
        if err:
            return err
        if not is_strict_str(event["card_id"]) or event["entry_mode"] not in VALID_ENTRY_MODES:
            return (400, "INVALID_FIELD")
        return _validate_merchant(event["merchant"])

    if etype == "MFS_CASHOUT":
        err = _require_fields(event, ["agent_id", "geo"])
        if err:
            return err
        if not is_strict_str(event["agent_id"]) or not is_strict_str(event["geo"]):
            return (400, "INVALID_FIELD")
        if "memo" in event and event["memo"] is not None and not is_strict_str(event["memo"]):
            return (400, "INVALID_FIELD")
        return None

    if etype == "TRANSFER":
        err = _require_fields(event, ["rail", "device_id", "geo", "counterparty"])
        if err:
            return err
        if event["rail"] not in VALID_RAILS or not is_strict_str(event["device_id"]) or not is_strict_str(event["geo"]):
            return (400, "INVALID_FIELD")
        if "memo" in event and event["memo"] is not None and not is_strict_str(event["memo"]):
            return (400, "INVALID_FIELD")
        return _validate_counterparty(event["counterparty"])

    return None