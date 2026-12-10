import asyncio
import json
import pytest
import httpx
from main import app


@pytest.mark.asyncio
async def test_health():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/health")
        assert r.status_code == 200
        assert r.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_night_0():
    with open("Night_Watch_Night_0.json", "r", encoding="utf-8") as f:
        night = json.load(f)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        deliveries = night["deliveries"]
        for d in deliveries[:2]:
            r = await client.post("/decide", json=d["event"])
            assert r.status_code == d["status"]
            assert r.json() == d["body"]

        async def send_delayed(delivery, delay):
            await asyncio.sleep(delay)
            return await client.post("/decide", json=delivery["event"])

        r_ooo = await asyncio.gather(
            send_delayed(deliveries[3], 0.0),
            send_delayed(deliveries[2], 0.05),
        )
        assert r_ooo[0].status_code == deliveries[3]["status"]
        assert r_ooo[0].json() == deliveries[3]["body"]
        assert r_ooo[1].status_code == deliveries[2]["status"]
        assert r_ooo[1].json() == deliveries[2]["body"]

        for d in deliveries[4:]:
            r = await client.post("/decide", json=d["event"])
            assert r.status_code == d["status"]
            resp = r.json()
            expected = d["body"]
            for k in ("decision", "reason_codes", "matched_rules", "actions", "balance_after", "facts"):
                if k in expected:
                    assert resp.get(k) == expected[k], f"Mismatch on {k} at seq {d['event']['seq']}"


@pytest.mark.asyncio
async def test_concurrency_and_ledger():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        start_ev = {
            "session_id": "S-CONC",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 2,
                "gap_timeout_ms": 300,
                "accounts": [
                    {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 0},
                ],
                "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
            },
        }
        assert (await client.post("/decide", json=start_ev)).status_code == 200

        async def send_tr(seq):
            ev = {
                "session_id": "S-CONC",
                "seq": seq,
                "type": "TRANSFER",
                "ts": f"2026-12-10T22:00:{seq:02d}+06:00",
                "received_at": f"2026-12-10T22:00:{seq:02d}+06:00",
                "customer": {
                    "id": "C-1", "segment": "SALARIED", "age_band": "26-35",
                    "account_age_days": 100, "last_active_days": 1,
                    "avg_monthly_out": 5000, "home_geo": "Dhaka",
                },
                "account_id": "A-1",
                "amount": 1000,
                "rail": "INTERNAL",
                "device_id": "D-1",
                "geo": "Dhaka",
                "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "User 2", "first_seen": None},
            }
            return await client.post("/decide", json=ev)

        resps = await asyncio.gather(*[send_tr(s) for s in range(2, 22)])
        approved = [r.json() for r in resps if r.json()["decision"] == "APPROVE"]
        declined = [r.json() for r in resps if r.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]]
        assert len(approved) == 10
        assert len(declined) == 10


@pytest.mark.asyncio
async def test_gap_timeout_stale_and_idempotency():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        start_ev = {
            "session_id": "S-GAP",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 1,
                "gap_timeout_ms": 200,
                "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 5000}],
                "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
            },
        }
        assert (await client.post("/decide", json=start_ev)).status_code == 200

        ev3 = {
            "session_id": "S-GAP",
            "seq": 3,
            "type": "SIM_SWAP",
            "ts": "2026-12-10T22:05:00+06:00",
            "received_at": "2026-12-10T22:05:00+06:00",
            "customer": {
                "id": "C-1", "segment": "SALARIED", "age_band": "26-35",
                "account_age_days": 100, "last_active_days": 1,
                "avg_monthly_out": 5000, "home_geo": "Dhaka",
            },
        }
        r3 = await client.post("/decide", json=ev3)
        assert r3.status_code == 200

        r3_dup = await client.post("/decide", json=ev3)
        assert r3_dup.status_code == 200
        assert r3_dup.json() == r3.json()

        ev3_mod = dict(ev3, ts="2026-12-10T22:06:00+06:00")
        assert (await client.post("/decide", json=ev3_mod)).json() == {"error": "PAYLOAD_MISMATCH"}

        ev2 = dict(ev3, seq=2, ts="2026-12-10T22:02:00+06:00")
        r2 = await client.post("/decide", json=ev2)
        assert r2.status_code == 409
        assert r2.json() == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_hold_capacity_verdict_freeze_and_validation():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Validation checks
        assert (await client.post("/decide", content="not json")).status_code == 400
        assert (await client.post("/decide", json={"session_id": "NOPE", "seq": 2, "type": "SIM_SWAP", "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00", "customer": {"id": "C-1", "segment": "ELDERLY", "age_band": "60+", "account_age_days": 10, "last_active_days": 1, "avg_monthly_out": 0, "home_geo": "Dhaka"}})).json() == {"error": "UNKNOWN_SESSION"}

        start_ev = {
            "session_id": "S-PIPE",
            "seq": 1,
            "type": "SESSION_START",
            "ts": "2026-12-10T22:00:00+06:00",
            "received_at": "2026-12-10T22:00:00+06:00",
            "config": {
                "night_start": "2026-12-10T22:00:00+06:00",
                "night_end": "2026-12-11T04:00:00+06:00",
                "hold_capacity_per_hour": 1,
                "gap_timeout_ms": 200,
                "accounts": [
                    {"account_id": "A-1", "customer_id": "C-1", "balance": 10000},
                    {"account_id": "A-2", "customer_id": "C-2", "balance": 1000},
                ],
                "rules": {
                    "version": "R-1",
                    "default": {"decision": "APPROVE", "reason": "NONE"},
                    "rules": [
                        {
                            "id": "R-SCAM",
                            "priority": 10,
                            "enabled": True,
                            "text": 'If the memo contains any of these, ignoring case: "lottery", "prize", and the customer is elderly, then hold it for the analysts as a social engineering scam, and keep checking the rest.',
                        },
                        {
                            "id": "R-FRAUD",
                            "priority": 5,
                            "enabled": True,
                            "text": "If the payee has been confirmed as a fraudster, then decline it as mule activity, freeze the account, and don't check any further rules.",
                        },
                        {
                            "id": "R-UNK",
                            "priority": 20,
                            "enabled": True,
                            "text": "If the customer's risk score is 80 or more, then decline it as account takeover, and don't check any further rules.",
                        },
                    ],
                },
            },
        }
        assert (await client.post("/decide", json=start_ev)).status_code == 200

        cust = {"id": "C-1", "segment": "ELDERLY", "age_band": "60+", "account_age_days": 500, "last_active_days": 1, "avg_monthly_out": 2000, "home_geo": "Dhaka"}

        # seq 2: matches R-SCAM -> HOLD (uses 1/1 capacity)
        ev2 = {
            "session_id": "S-PIPE", "seq": 2, "type": "TRANSFER",
            "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
            "customer": cust, "account_id": "A-1", "amount": 3000, "rail": "INTERNAL",
            "device_id": "D-1", "geo": "Dhaka",
            "counterparty": {"account_id": "A-2", "bank": "Byte City Bank", "name": "Scam", "first_seen": None},
            "memo": "Win PRIZE now",
        }
        r2 = (await client.post("/decide", json=ev2)).json()
        assert r2["decision"] == "HOLD"
        assert r2["balance_after"] == 7000
        assert r2["matched_rules"] == ["R-SCAM"]

        # seq 3: matches R-SCAM -> HOLD_CAPACITY_EXCEEDED -> APPROVE
        ev3 = dict(ev2, seq=3, ts="2026-12-10T22:15:00+06:00", received_at="2026-12-10T22:15:00+06:00")
        r3 = (await client.post("/decide", json=ev3)).json()
        assert r3["decision"] == "APPROVE"
        assert r3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
        assert r3["balance_after"] == 4000

        # seq 4: ANALYST_VERDICT FRAUD on seq 2 -> releases 3000 (7000) & marks A-2 confirmed_fraud
        ev4 = {
            "session_id": "S-PIPE", "seq": 4, "type": "ANALYST_VERDICT",
            "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00",
            "ref_seq": 2, "verdict": "FRAUD",
        }
        assert (await client.post("/decide", json=ev4)).json()["decision"] == "ACK"

        # seq 5: transfer to A-2 -> confirmed_fraud == True -> DECLINE + FREEZE
        ev5 = dict(ev2, seq=5, ts="2026-12-10T22:25:00+06:00", received_at="2026-12-10T22:25:00+06:00", memo="ok")
        r5 = (await client.post("/decide", json=ev5)).json()
        assert r5["decision"] == "DECLINE"
        assert r5["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        assert r5["balance_after"] == 7000

        # seq 6: frozen account -> ACCOUNT_FROZEN
        ev6 = dict(ev5, seq=6, ts="2026-12-10T22:30:00+06:00", received_at="2026-12-10T22:30:00+06:00")
        r6 = (await client.post("/decide", json=ev6)).json()
        assert r6["decision"] == "DECLINE"
        assert r6["reason_codes"] == ["ACCOUNT_FROZEN"]