import asyncio
import json
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from features import to_dhaka
from rule_compiler import CompilationError, compile_ruleset
from rule_engine import evaluate_ruleset
from validator import (
    MONEY_IN_TYPES,
    MONEY_TYPES,
    parse_timestamp,
    validate_event_structure,
)

ACK_BODY = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}


def canonical_payload(event: Dict[str, Any]) -> str:
    return json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


class SessionState:
    def __init__(self, session_id: str):
        self.session_id = session_id
        self.cond = asyncio.Condition()
        self.next_seq: int = 1
        self.responses: Dict[int, Tuple[int, Dict[str, Any]]] = {}
        self.payloads: Dict[int, str] = {}
        self.buffer: Dict[int, Dict[str, Any]] = {}

        self.gap_target_seq: Optional[int] = None
        self.gap_deadline: float = 0.0

        self.initialized: bool = False
        self.gap_timeout_s: float = 1.5
        self.hold_capacity_per_hour: int = 0
        self.accounts: Dict[str, int] = {}
        self.frozen_accounts: Set[str] = set()
        self.confirmed_fraud_payees: Set[str] = set()
        self.holds_by_seq: Dict[int, Dict[str, Any]] = {}
        self.hold_count_by_hour: Dict[tuple, int] = {}
        self.history: List[Dict[str, Any]] = []
        self.compiled_ruleset: Optional[Dict[str, Any]] = None
        self.ruleset_default: Dict[str, str] = {"decision": "APPROVE", "reason": "NONE"}

    def init_from_session_start(self, event: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        cfg = event["config"]
        self.gap_timeout_s = cfg["gap_timeout_ms"] / 1000.0
        self.hold_capacity_per_hour = cfg["hold_capacity_per_hour"]
        for acc in cfg["accounts"]:
            self.accounts[acc["account_id"]] = acc["balance"]
        self.ruleset_default = cfg["rules"]["default"]
        self.initialized = True

        try:
            self.compiled_ruleset = compile_ruleset(cfg["rules"])
            return (200, dict(ACK_BODY))
        except CompilationError:
            self.compiled_ruleset = {"version": cfg["rules"]["version"], "default": self.ruleset_default, "rules": []}
            return (422, {"error": "COMPILATION_FAILED"})

    def process_in_order(self, event: Dict[str, Any]) -> Tuple[int, Dict[str, Any]]:
        etype = event["type"]
        seq = event["seq"]
        ts = parse_timestamp(event["ts"])
        assert ts is not None

        if etype == "SESSION_START":
            if not self.initialized:
                return self.init_from_session_start(event)
            return (200, dict(ACK_BODY))

        if etype == "SESSION_END":
            return (200, dict(ACK_BODY))

        if etype == "RULES_UPDATE":
            try:
                new_rs = compile_ruleset(event["rules"])
                self.compiled_ruleset = new_rs
                self.ruleset_default = new_rs["default"]
                return (200, dict(ACK_BODY))
            except CompilationError:
                return (422, {"error": "COMPILATION_FAILED"})

        if etype == "ANALYST_VERDICT":
            ref_seq = event["ref_seq"]
            verdict = event["verdict"]
            hold = self.holds_by_seq.get(ref_seq)
            if hold is not None and hold["status"] == "OPEN":
                if verdict == "FRAUD":
                    self.accounts[hold["account_id"]] += hold["amount"]
                    hold["status"] = "FRAUD"
                elif verdict == "LEGIT":
                    hold["status"] = "LEGIT"
                    if hold["is_internal"] and hold["cp_account_id"] in self.accounts:
                        self.accounts[hold["cp_account_id"]] += hold["amount"]

            if verdict == "FRAUD":
                for h in self.history:
                    if h["seq"] == ref_seq and h["event"].get("type") == "TRANSFER":
                        cp_acc = (h["event"].get("counterparty") or {}).get("account_id")
                        if cp_acc:
                            self.confirmed_fraud_payees.add(cp_acc)
                        break

            self.history.append({"seq": seq, "ts": ts, "event": event})
            return (200, dict(ACK_BODY))

        if etype not in MONEY_TYPES:
            self.history.append({"seq": seq, "ts": ts, "event": event})
            return (200, dict(ACK_BODY))

        acc_id = event["account_id"]
        amount = event["amount"]

        if etype in MONEY_IN_TYPES:
            self.accounts[acc_id] += amount
            bal_after = self.accounts[acc_id]
            self.history.append({"seq": seq, "ts": ts, "event": event})
            return (
                200,
                {
                    "decision": "APPROVE",
                    "reason_codes": ["NONE"],
                    "matched_rules": [],
                    "actions": [],
                    "balance_after": bal_after,
                    "explanation": f"Approved incoming {etype} of {amount} Taka to {acc_id}.",
                },
            )

        if acc_id in self.frozen_accounts:
            bal_after = self.accounts[acc_id]
            self.history.append({"seq": seq, "ts": ts, "event": event})
            return (
                200,
                {
                    "decision": "DECLINE",
                    "reason_codes": ["ACCOUNT_FROZEN"],
                    "matched_rules": [],
                    "actions": [],
                    "balance_after": bal_after,
                    "explanation": f"Declined because account {acc_id} is frozen.",
                },
            )

        avail_bal = self.accounts[acc_id]
        if avail_bal < amount:
            self.history.append({"seq": seq, "ts": ts, "event": event})
            return (
                200,
                {
                    "decision": "DECLINE",
                    "reason_codes": ["INSUFFICIENT_FUNDS"],
                    "matched_rules": [],
                    "actions": [],
                    "balance_after": avail_bal,
                    "explanation": f"Declined due to insufficient funds ({avail_bal} < {amount}).",
                },
            )

        ruleset = self.compiled_ruleset or {"default": self.ruleset_default, "rules": []}
        decision, reason_codes, matched_rules, should_freeze, facts_resp = evaluate_ruleset(
            ruleset, event, ts, avail_bal, self.confirmed_fraud_payees, self.history
        )

        if decision == "HOLD":
            dhaka_dt = to_dhaka(ts)
            hour_key = (dhaka_dt.year, dhaka_dt.month, dhaka_dt.day, dhaka_dt.hour)
            used = self.hold_count_by_hour.get(hour_key, 0)
            if used >= self.hold_capacity_per_hour:
                decision = "APPROVE"
                reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
                should_freeze = False
            else:
                self.hold_count_by_hour[hour_key] = used + 1

        actions: List[Dict[str, str]] = []
        if decision == "DECLINE" and should_freeze:
            actions = [{"type": "FREEZE", "account_id": acc_id}]
            self.frozen_accounts.add(acc_id)

        is_internal = etype == "TRANSFER" and event.get("rail") == "INTERNAL"
        cp_acc = (event.get("counterparty") or {}).get("account_id") if etype == "TRANSFER" else None

        if decision == "APPROVE":
            self.accounts[acc_id] -= amount
            if is_internal and cp_acc in self.accounts:
                self.accounts[cp_acc] += amount
        elif decision == "HOLD":
            self.accounts[acc_id] -= amount
            self.holds_by_seq[seq] = {
                "account_id": acc_id,
                "amount": amount,
                "is_internal": is_internal,
                "cp_account_id": cp_acc,
                "status": "OPEN",
            }

        bal_after = self.accounts[acc_id]
        self.history.append({"seq": seq, "ts": ts, "event": event})

        facts_str = ", ".join(
            f"{k}={'true' if v is True else 'false' if v is False else 'null' if v is None else v}"
            for k, v in facts_resp.items()
        )
        rule_str = ",".join(matched_rules) if matched_rules else "default"
        explanation = f"{decision} by {rule_str} ({','.join(reason_codes)}); facts: {facts_str}."

        return (
            200,
            {
                "decision": decision,
                "reason_codes": reason_codes,
                "matched_rules": matched_rules,
                "actions": actions,
                "balance_after": bal_after,
                "facts": facts_resp,
                "explanation": explanation,
            },
        )


class SessionManager:
    def __init__(self):
        self.sessions: Dict[str, SessionState] = {}
        self._lock = asyncio.Lock()

    async def handle_event(self, event: Any) -> Tuple[int, Dict[str, Any]]:
        verr = validate_event_structure(event)
        if verr is not None:
            return (verr[0], {"error": verr[1]})

        session_id = event["session_id"]
        seq = event["seq"]
        etype = event["type"]

        async with self._lock:
            session = self.sessions.get(session_id)
            if session is None:
                if etype != "SESSION_START":
                    return (400, {"error": "UNKNOWN_SESSION"})
                session = SessionState(session_id)
                self.sessions[session_id] = session

        if etype in MONEY_TYPES and session.initialized:
            if event["account_id"] not in session.accounts:
                return (400, {"error": "UNKNOWN_ACCOUNT"})
            if etype == "TRANSFER" and event.get("rail") == "INTERNAL":
                cp_acc = (event.get("counterparty") or {}).get("account_id")
                if cp_acc not in session.accounts:
                    return (400, {"error": "UNKNOWN_ACCOUNT"})

        payload_str = canonical_payload(event)

        async with session.cond:
            if seq in session.responses:
                if session.payloads[seq] != payload_str:
                    return (409, {"error": "PAYLOAD_MISMATCH"})
                return session.responses[seq]

            if seq in session.buffer:
                if session.payloads[seq] != payload_str:
                    return (409, {"error": "PAYLOAD_MISMATCH"})
                while seq not in session.responses:
                    await session.cond.wait()
                return session.responses[seq]

            if seq < session.next_seq:
                return (409, {"error": "STALE_SEQ"})

            if etype in MONEY_TYPES and session.initialized:
                if event["account_id"] not in session.accounts:
                    return (400, {"error": "UNKNOWN_ACCOUNT"})
                if etype == "TRANSFER" and event.get("rail") == "INTERNAL":
                    cp_acc = (event.get("counterparty") or {}).get("account_id")
                    if cp_acc not in session.accounts:
                        return (400, {"error": "UNKNOWN_ACCOUNT"})

            session.buffer[seq] = event
            session.payloads[seq] = payload_str

            while seq > session.next_seq:
                now = time.monotonic()
                if session.gap_target_seq != session.next_seq:
                    session.gap_target_seq = session.next_seq
                    session.gap_deadline = now + session.gap_timeout_s

                remaining = session.gap_deadline - now
                if remaining <= 0:
                    session.next_seq += 1
                    session.gap_target_seq = None
                    session.cond.notify_all()
                    continue

                try:
                    await asyncio.wait_for(session.cond.wait(), timeout=remaining)
                except asyncio.TimeoutError:
                    pass

            session.buffer.pop(seq, None)
            status, body = session.process_in_order(event)
            session.responses[seq] = (status, body)
            session.next_seq += 1
            session.gap_target_seq = None
            session.cond.notify_all()
            return (status, body)