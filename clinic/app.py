import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from anyio import CancelScope
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .booking import Calendar
from .pipeline import MicFrame, Session

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=True)
KEY = os.getenv("SARVAM_API_KEY", "").strip()
LOCAL = {"localhost", "127.0.0.1", "::1", "testserver"}
app = FastAPI(title="Clinic Voice Lab", docs_url=None, redoc_url=None)
app.mount("/assets", StaticFiles(directory=ROOT / "web"), name="assets")
calendar = Calendar()


@app.get("/")
async def index():
    return FileResponse(ROOT / "web" / "index.html")


@app.get("/health")
async def health():
    return {"ok": True, "sarvam_configured": bool(KEY)}


def trusted(ws):
    origin = ws.headers.get("origin")
    if not origin:
        return ws.url.hostname in LOCAL
    try:
        parsed = urlsplit(origin)
        expected_port = ws.url.port or (443 if ws.url.scheme == "wss" else 80)
        origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        expected_scheme = "https" if ws.url.scheme == "wss" else "http"
        return parsed.hostname in LOCAL and parsed.hostname == ws.url.hostname and origin_port == expected_port and parsed.scheme == expected_scheme
    except ValueError:
        return False


@app.websocket("/ws")
async def voice(ws: WebSocket):
    if not trusted(ws):
        await ws.close(code=1008)
        return
    await ws.accept()
    session = None
    try:
        start = await asyncio.wait_for(ws.receive_json(), timeout=5)
        if not isinstance(start, dict) or start.get("type") != "start":
            await ws.close(code=1008)
            return
        if not KEY:
            await ws.send_json({"type": "error", "code": "key_missing", "message": "Add SARVAM_API_KEY to .env and restart the server."})
            await ws.close(code=1008)
            return
        session = Session(ws, calendar, KEY)
        await session.start()
        while True:
            incoming = await ws.receive()
            if incoming["type"] == "websocket.disconnect":
                break
            if (chunk := incoming.get("bytes")) is not None:
                if 0 < len(chunk) <= 6400 and len(chunk) % 2 == 0:
                    await session.task.queue_frame(MicFrame(chunk))
            elif (body := incoming.get("text")) is not None and len(body) <= 4096:
                try:
                    message = json.loads(body)
                except ValueError:
                    continue
                if isinstance(message, dict):
                    await session.ingest(message)
    except (WebSocketDisconnect, asyncio.TimeoutError, ValueError):
        pass
    finally:
        if session:
            with CancelScope(shield=True):
                await session.close()
