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