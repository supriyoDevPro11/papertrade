"""Upstream price feeds. Each feed calls `await on_tick(symbol, bid, ask)` with Decimals."""
import asyncio
import json
import logging
from decimal import Decimal as D

import websockets

from .instruments import INSTRUMENTS, CRYPTO, FOREX

log = logging.getLogger("feeds")


async def _forever(name, connect_and_read):
    backoff = 1
    while True:
        try:
            await connect_and_read()
            backoff = 1
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("%s feed error: %r; retry in %ss", name, e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


async def run_binance(on_tick, base_url: str):
    """Real bid/ask from Binance bookTicker (no API key needed)."""
    streams = "/".join(f"{s.lower()}@bookTicker" for s in CRYPTO)
    url = f"{base_url}/stream?streams={streams}"

    async def read():
        async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
            log.info("binance connected")
            async for raw in ws:
                d = json.loads(raw).get("data", {})
                if "s" in d:
                    await on_tick(d["s"], D(d["b"]), D(d["a"]))

    await _forever("binance", read)


async def run_finnhub(on_tick, api_key: str):
    """Forex last-trade ticks from Finnhub (OANDA). Synthetic spread is added around the price.
    Forex is closed Fri evening -> Sun evening (UTC): no ticks then, and orders are rejected."""
    if not api_key:
        log.warning("FINNHUB_API_KEY not set: forex feed disabled")
        return
    by_feed = {i.feed_symbol: i for i in INSTRUMENTS.values() if i.kind == "forex"}

    async def read():
        async with websockets.connect(f"wss://ws.finnhub.io?token={api_key}", ping_interval=20) as ws:
            for fs in by_feed:
                await ws.send(json.dumps({"type": "subscribe", "symbol": fs}))
            log.info("finnhub connected (%d symbols)", len(by_feed))
            async for raw in ws:
                m = json.loads(raw)
                if m.get("type") != "trade":
                    continue
                for t in m["data"]:
                    inst = by_feed.get(t["s"])
                    if inst:
                        mid, half = D(str(t["p"])), inst.spread / 2
                        await on_tick(inst.symbol, mid - half, mid + half)

    await _forever("finnhub", read)
