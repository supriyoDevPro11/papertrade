import asyncio
import hmac
import logging
import time
from contextlib import asynccontextmanager
from decimal import Decimal as D

import jwt
from fastapi import Depends, FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from . import analytics, feeds
from .config import settings
from .db import Repo
from .engine import Engine, EngineError
from .instruments import INSTRUMENTS

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("api")
state = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    repo = Repo(settings.database_url)
    await repo.init()
    state["account_id"] = await repo.ensure_account(settings.admin_username, settings.starting_balance)
    engine = Engine(repo, settings)
    await engine.load()                       # restore open positions + balances from Postgres
    state.update(repo=repo, engine=engine)
    tasks = [asyncio.create_task(feeds.run_binance(engine.on_tick, settings.binance_ws_base)),
             asyncio.create_task(feeds.run_finnhub(engine.on_tick, settings.finnhub_api_key))]
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="PaperTrade", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins.split(","),
                   allow_methods=["*"], allow_headers=["*"])
bearer = HTTPBearer()


def make_token() -> str:
    return jwt.encode({"sub": settings.admin_username, "exp": time.time() + 12 * 3600}, settings.jwt_secret, "HS256")


def verify(token: str):
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(401, "Invalid or expired token")


def auth(c: HTTPAuthorizationCredentials = Depends(bearer)):
    verify(c.credentials)
    return state["account_id"]


class Login(BaseModel):
    username: str
    password: str


class OrderIn(BaseModel):
    symbol: str
    side: str
    size: D
    leverage: int = 10
    sl: D | None = None
    tp: D | None = None


class SlTpIn(BaseModel):
    sl: D | None = None
    tp: D | None = None


@app.get("/health")                           # ping this every ~10 min (UptimeRobot) to stop Render free sleeping
async def health():
    return {"ok": True, "positions": len(state["engine"].positions), "quotes": len(state["engine"].quotes)}


@app.post("/auth/login")
async def login(b: Login):
    ok = hmac.compare_digest(b.username, settings.admin_username) & \
         hmac.compare_digest(b.password, settings.admin_password)
    if not ok:
        raise HTTPException(401, "Bad credentials")
    return {"token": make_token()}


@app.get("/instruments")
async def instruments(_=Depends(auth)):
    return [{"symbol": i.symbol, "kind": i.kind, "min_size": float(i.min_size), "step": float(i.size_step),
             "dp": i.price_dp} for i in INSTRUMENTS.values()]


@app.get("/snapshot")
async def snapshot(aid=Depends(auth)):
    return state["engine"].snapshot(aid)


@app.post("/orders")
async def place(o: OrderIn, aid=Depends(auth)):
    try:
        p = await state["engine"].open_position(aid, o.symbol, o.side, o.size, o.leverage, o.sl, o.tp)
    except EngineError as e:
        raise HTTPException(400, str(e))
    return {"id": p.id}


@app.patch("/positions/{pid}")
async def sltp(pid: str, b: SlTpIn, aid=Depends(auth)):
    try:
        await state["engine"].set_sl_tp(aid, pid, b.sl, b.tp)
    except EngineError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/positions/{pid}/close")
async def close(pid: str, aid=Depends(auth)):
    try:
        await state["engine"].close_manual(aid, pid)
    except EngineError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


def _trade(r):
    f = lambda x: None if x is None else float(x)
    return {"id": r.id, "symbol": r.symbol, "side": r.side, "size": f(r.size), "leverage": r.leverage,
            "entry": f(r.entry_price), "exit": f(r.exit_price), "gross_pnl": f(r.gross_pnl),
            "fees": f(r.open_fee) + f(r.close_fee), "net_pnl": f(r.net_pnl), "reason": r.close_reason,
            "opened_at": r.opened_at.isoformat(), "closed_at": r.closed_at.isoformat()}


@app.get("/trades")
async def trades(limit: int = 200, offset: int = 0, aid=Depends(auth)):
    return [_trade(r) for r in await state["repo"].closed_trades(aid, limit, offset)]


@app.get("/analytics")
async def stats(aid=Depends(auth)):
    return analytics.compute([_trade(r) for r in await state["repo"].closed_trades(aid, 10000)])


@app.websocket("/ws")
async def ws(sock: WebSocket, token: str):
    try:
        verify(token)
    except HTTPException:
        await sock.close(code=4401)
        return
    await sock.accept()
    try:
        while True:                           # push live P&L / quotes twice a second
            await sock.send_json(state["engine"].snapshot(state["account_id"]))
            await asyncio.sleep(0.5)
    except (WebSocketDisconnect, RuntimeError):
        pass
