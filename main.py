import json
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from session_manager import SessionManager

app = FastAPI(title="Night Watch Fraud Rule Engine")
manager = SessionManager()


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    return JSONResponse(status_code=200, content={"status": "ok"})


@app.post("/decide")
async def decide(request: Request):
    try:
        raw_bytes = await request.body()
        payload = json.loads(raw_bytes)
    except Exception:
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})

    if not isinstance(payload, dict):
        return JSONResponse(status_code=400, content={"error": "MALFORMED_JSON"})

    status, body = await manager.handle_event(payload)
    return JSONResponse(status_code=status, content=body)