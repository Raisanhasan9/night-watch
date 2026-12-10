from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set
from validator import MONEY_OUT_TYPES

DHAKA_TZ = timezone(timedelta(hours=6))


class _MissingType:
    pass


MISSING = _MissingType()

BUILTIN_FACTS: Set[str] = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

ALL_FEATURES: Set[str] = {
    "f.agents_90m",
    "f.bills_20m",
    "f.card_30m",
    "f.card_cnt_5m",
    "f.card_count_10m",
    "f.card_max_120m",
    "f.card_max_30m",
    "f.card_txn_15m",
    "f.cash_count_60m",
    "f.cash_max_45m",
    "f.cashouts_10m",
    "f.cp_senders_30m",
    "f.cust_amt_60m",
    "f.dev_big_60m",
    "f.dev_fail_30m",
    "f.dev_people_60m",
    "f.devices_60m",
    "f.failed_25m",
    "f.failed_logins_20m",
    "f.failed_logins_30m",
    "f.failed_logins_45m",
    "f.failed_logins_60m",
    "f.last_memo",
    "f.last_out_memo",
    "f.last_reset_method",
    "f.mins_since_device_change",
    "f.mins_since_fail",
    "f.mins_since_login",
    "f.mins_since_out",
    "f.mins_since_reset",
    "f.mins_since_sim_swap",
    "f.new_device",
    "f.out_cnt_60m",
    "f.out_count_10m",
    "f.out_count_15m",
    "f.out_count_20m",
    "f.out_count_25m",
    "f.out_count_30m",
    "f.out_new_sum_90m",
    "f.out_sum_30m_inc",
    "f.out_sum_15m",
    "f.out_sum_30m",
    "f.out_sum_60m",
    "f.out_sum_90m",
    "f.payers_60m",
    "f.senders_15m",
    "f.senders_to_cp_60m",
    "f.small_card_10m",
    "f.tr_max_60m",
}


def to_dhaka(ts: datetime) -> datetime:
    return ts.astimezone(DHAKA_TZ)


def get_event_field(event: Dict[str, Any], path: str) -> Any:
    if not path.startswith("event."):
        return MISSING
    parts = path[len("event."):].split(".")
    cur: Any = event
    for p in parts:
        if not isinstance(cur, dict) or p not in cur:
            return MISSING
        cur = cur[p]
        if cur is None:
            return MISSING
    if isinstance(cur, (dict, list)):
        return MISSING
    return cur


def _typed_key(val: Any) -> tuple:
    return (type(val).__name__, val)


def compute_builtin_fact(
    name: str,
    event: Dict[str, Any],
    event_ts: datetime,
    account_balance: Optional[int],
    confirmed_fraud_payees: Set[str],
    history: List[Dict[str, Any]],
) -> Any:
    etype = event.get("type")
    is_money_out = etype in MONEY_OUT_TYPES

    if name == "account.balance":
        return account_balance if is_money_out and account_balance is not None else MISSING

    if name == "txn.hour":
        return to_dhaka(event_ts).hour if is_money_out else MISSING

    if name == "txn.geo_is_home":
        if not is_money_out:
            return MISSING
        geo = event.get("geo")
        cust = event.get("customer") or {}
        home_geo = cust.get("home_geo")
        if geo is None or home_geo is None:
            return MISSING
        return geo == home_geo

    if name == "txn.amount_pct_of_monthly_avg":
        if not is_money_out:
            return MISSING
        amount = event.get("amount")
        cust = event.get("customer") or {}
        avg_out = cust.get("avg_monthly_out")
        if amount is None or avg_out is None:
            return MISSING
        return (amount * 100) // max(1, avg_out)

    if etype != "TRANSFER":
        return MISSING

    cp = event.get("counterparty") or {}
    cp_acc = cp.get("account_id")
    first_seen = cp.get("first_seen")

    if name == "counterparty.is_new":
        return first_seen is None

    if name == "counterparty.first_seen_days":
        if first_seen is None:
            return MISSING
        fs_date = datetime.strptime(first_seen, "%Y-%m-%d").date()
        ev_date = to_dhaka(event_ts).date()
        return (ev_date - fs_date).days

    if name == "counterparty.confirmed_fraud":
        if cp_acc is None:
            return MISSING
        return cp_acc in confirmed_fraud_payees

    if name == "counterparty.mins_since_beneficiary_add":
        cust_id = (event.get("customer") or {}).get("id")
        if cust_id is None or cp_acc is None:
            return MISSING
        for h in reversed(history):
            he = h["event"]
            if he.get("type") == "BENEFICIARY_ADD":
                hc = (he.get("customer") or {}).get("id")
                hb = (he.get("beneficiary") or {}).get("account_id")
                if hc == cust_id and hb == cp_acc:
                    return int((event_ts - h["ts"]).total_seconds() // 60)
        return MISSING

    return MISSING


def compute_feature(
    name: str,
    event: Dict[str, Any],
    event_ts: datetime,
    history: List[Dict[str, Any]],
) -> Any:
    if name not in ALL_FEATURES:
        return MISSING

    def in_window(hts: datetime, mins: int) -> bool:
        delta = (event_ts - hts).total_seconds()
        return 0 <= delta <= mins * 60

    def cur_key(path: str) -> Any:
        return get_event_field(event, path)

    def count_earlier(allowed_types: Set[str], key_path: str, mins: int, predicate=None, include_current: bool = False) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        cnt = 0
        for h in history:
            he = h["event"]
            if he.get("type") not in allowed_types or not in_window(h["ts"], mins):
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            if predicate is not None and not predicate(he):
                continue
            cnt += 1
        if include_current and event.get("type") in allowed_types:
            if predicate is None or predicate(event):
                cnt += 1
        return cnt

    def sum_earlier(allowed_types: Set[str], key_path: str, mins: int, predicate=None, include_current: bool = False) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        total = 0
        for h in history:
            he = h["event"]
            if he.get("type") not in allowed_types or not in_window(h["ts"], mins):
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            if predicate is not None and not predicate(he):
                continue
            amt = get_event_field(he, "event.amount")
            if amt is not MISSING and isinstance(amt, int) and not isinstance(amt, bool):
                total += amt
        if include_current and event.get("type") in allowed_types:
            if predicate is None or predicate(event):
                amt = get_event_field(event, "event.amount")
                if amt is not MISSING and isinstance(amt, int) and not isinstance(amt, bool):
                    total += amt
        return total

    def max_earlier(allowed_types: Set[str], key_path: str, mins: int, include_current: bool = False) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        best = None
        for h in history:
            he = h["event"]
            if he.get("type") not in allowed_types or not in_window(h["ts"], mins):
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            amt = get_event_field(he, "event.amount")
            if amt is not MISSING and isinstance(amt, int) and not isinstance(amt, bool):
                if best is None or amt > best:
                    best = amt
        if include_current and event.get("type") in allowed_types:
            amt = get_event_field(event, "event.amount")
            if amt is not MISSING and isinstance(amt, int) and not isinstance(amt, bool):
                if best is None or amt > best:
                    best = amt
        return best if best is not None else MISSING

    def distinct_earlier(allowed_types: Set[str], key_path: str, target_path: str, mins: int, include_current: bool = False) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        seen = set()
        for h in history:
            he = h["event"]
            if he.get("type") not in allowed_types or not in_window(h["ts"], mins):
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            tv = get_event_field(he, target_path)
            if tv is not MISSING:
                seen.add(_typed_key(tv))
        if include_current and event.get("type") in allowed_types:
            tv = get_event_field(event, target_path)
            if tv is not MISSING:
                seen.add(_typed_key(tv))
        return len(seen)

    def mins_since(allowed_types: Set[str], key_path: str, predicate=None) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        for h in reversed(history):
            he = h["event"]
            if he.get("type") not in allowed_types:
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            if predicate is not None and not predicate(he):
                continue
            return int((event_ts - h["ts"]).total_seconds() // 60)
        return MISSING

    def latest_field(allowed_types: Set[str], key_path: str, target_path: str) -> Any:
        ck = cur_key(key_path)
        if ck is MISSING:
            return MISSING
        for h in reversed(history):
            he = h["event"]
            if he.get("type") not in allowed_types:
                continue
            hk = get_event_field(he, key_path)
            if hk is MISSING or hk != ck:
                continue
            return get_event_field(he, target_path)
        return MISSING

    if name == "f.agents_90m":
        return distinct_earlier({"MFS_CASHOUT"}, "event.account_id", "event.agent_id", 90, include_current=True)
    if name == "f.bills_20m":
        return count_earlier({"BILL_PAY"}, "event.account_id", 20)
    if name == "f.card_30m":
        return count_earlier({"CARD_TXN"}, "event.card_id", 30)
    if name == "f.card_cnt_5m":
        return count_earlier({"CARD_TXN"}, "event.card_id", 5)
    if name == "f.card_count_10m":
        return count_earlier({"CARD_TXN"}, "event.card_id", 10)
    if name == "f.card_max_120m":
        return max_earlier({"CARD_TXN"}, "event.card_id", 120, include_current=True)
    if name == "f.card_max_30m":
        return max_earlier({"CARD_TXN"}, "event.card_id", 30)
    if name == "f.card_txn_15m":
        return count_earlier({"CARD_TXN"}, "event.card_id", 15)
    if name == "f.cash_count_60m":
        return count_earlier({"MFS_CASHOUT"}, "event.customer.id", 60)
    if name == "f.cash_max_45m":
        return max_earlier({"MFS_CASHOUT"}, "event.account_id", 45)
    if name == "f.cashouts_10m":
        return count_earlier({"MFS_CASHOUT"}, "event.account_id", 10)
    if name == "f.cp_senders_30m":
        return distinct_earlier({"TRANSFER"}, "event.counterparty.account_id", "event.account_id", 30, include_current=True)
    if name == "f.cust_amt_60m":
        return sum_earlier({"TRANSFER", "LOGIN"}, "event.customer.id", 60)
    if name == "f.dev_big_60m":
        return count_earlier(
            {"TRANSFER", "MFS_CASHOUT"}, "event.device_id", 60,
            predicate=lambda e: isinstance(e.get("amount"), int) and not isinstance(e.get("amount"), bool) and e["amount"] >= 10000,
        )
    if name == "f.dev_fail_30m":
        return count_earlier({"LOGIN"}, "event.device_id", 30, predicate=lambda e: e.get("success") is False)
    if name == "f.dev_people_60m":
        return distinct_earlier({"LOGIN", "TRANSFER"}, "event.device_id", "event.customer.id", 60)
    if name == "f.devices_60m":
        return distinct_earlier({"LOGIN"}, "event.customer.id", "event.device_id", 60)
    if name == "f.failed_25m":
        return count_earlier({"LOGIN"}, "event.customer.id", 25, predicate=lambda e: e.get("success") is False)
    if name.startswith("f.failed_logins_") and name.endswith("m"):
        n = int(name[len("f.failed_logins_"):-1])
        return count_earlier({"LOGIN"}, "event.customer.id", n, predicate=lambda e: e.get("success") is False)
    if name == "f.last_memo":
        return latest_field({"TRANSFER"}, "event.account_id", "event.memo")
    if name == "f.last_out_memo":
        return latest_field({"TRANSFER", "MFS_CASHOUT"}, "event.account_id", "event.memo")
    if name == "f.last_reset_method":
        return latest_field({"PASSWORD_RESET"}, "event.customer.id", "event.method")
    if name == "f.mins_since_device_change":
        return mins_since({"DEVICE_CHANGE"}, "event.customer.id")
    if name == "f.mins_since_fail":
        return mins_since({"LOGIN"}, "event.customer.id", predicate=lambda e: e.get("success") is False)
    if name == "f.mins_since_login":
        return mins_since({"LOGIN"}, "event.customer.id", predicate=lambda e: e.get("success") is True)
    if name == "f.mins_since_out":
        return mins_since({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}, "event.account_id")
    if name == "f.mins_since_reset":
        return mins_since({"PASSWORD_RESET"}, "event.customer.id")
    if name == "f.mins_since_sim_swap":
        return mins_since({"SIM_SWAP"}, "event.customer.id")
    if name == "f.new_device":
        return latest_field({"DEVICE_CHANGE"}, "event.customer.id", "event.new_device_id")
    if name == "f.out_cnt_60m":
        return count_earlier({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}, "event.account_id", 60)
    if name.startswith("f.out_count_") and name.endswith("m"):
        n = int(name[len("f.out_count_"):-1])
        return count_earlier({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}, "event.account_id", n)
    if name == "f.out_new_sum_90m":
        return sum_earlier(
            {"TRANSFER"}, "event.account_id", 90,
            predicate=lambda e: (e.get("counterparty") or {}).get("first_seen") is None,
        )
    if name == "f.out_sum_30m_inc":
        return sum_earlier(
            {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}, "event.account_id", 30, include_current=True
        )
    if name.startswith("f.out_sum_") and name.endswith("m"):
        n = int(name[len("f.out_sum_"):-1])
        return sum_earlier({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}, "event.account_id", n)
    if name == "f.payers_60m":
        return distinct_earlier({"TRANSFER"}, "event.counterparty.account_id", "event.account_id", 60)
    if name == "f.senders_15m":
        return distinct_earlier({"TRANSFER"}, "event.counterparty.account_id", "event.account_id", 15, include_current=True)
    if name == "f.senders_to_cp_60m":
        return distinct_earlier({"TRANSFER"}, "event.counterparty.account_id", "event.account_id", 60, include_current=True)
    if name == "f.small_card_10m":
        return count_earlier(
            {"CARD_TXN"}, "event.card_id", 10,
            predicate=lambda e: isinstance(e.get("amount"), int) and not isinstance(e.get("amount"), bool) and e["amount"] <= 100,
        )
    if name == "f.tr_max_60m":
        return max_earlier({"TRANSFER"}, "event.account_id", 60)

    return MISSING