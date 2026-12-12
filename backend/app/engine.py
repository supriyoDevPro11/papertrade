"""Trading engine: in-memory hot state, Postgres as the source of truth.

Hot path (per tick, symbol-indexed): SL/TP check -> account-level stop-out check.
Every state change is persisted BEFORE memory is mutated, so a crash never leaves
memory ahead of the database; on boot, load() rebuilds memory from Postgres.
"""
import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from decimal import Decimal as D

from . import calc
from .instruments import INSTRUMENTS

log = logging.getLogger("engine")


class EngineError(Exception):
    pass


@dataclass
class Pos:
    id: str
    account_id: str
    symbol: str
    side: str
    size: D
    units: D
    leverage: int
    entry: D
    margin: D
    open_fee: D
    sl: D | None
    tp: D | None
    opened_at: float


class Engine:
    def __init__(self, repo, settings):
        self.repo, self.s = repo, settings
        self.quotes: dict[str, tuple[D, D, float]] = {}   # symbol -> (bid, ask, ts)
        self.positions: dict[str, Pos] = {}
        self.by_symbol: dict[str, set[str]] = {}
        self.balances: dict[str, D] = {}
        self.lock = asyncio.Lock()

    # ---------- boot ----------
    async def load(self):
        self.balances = await self.repo.load_accounts()
        for r in await self.repo.load_open():
            self._index(Pos(r.id, r.account_id, r.symbol, r.side, D(r.size), D(r.units), r.leverage,
                            D(r.entry_price), D(r.margin), D(r.open_fee),
                            None if r.sl is None else D(r.sl), None if r.tp is None else D(r.tp),
                            r.opened_at.timestamp()))
        log.info("restored %d open positions, %d accounts", len(self.positions), len(self.balances))

    def _index(self, p: Pos):
        self.positions[p.id] = p
        self.by_symbol.setdefault(p.symbol, set()).add(p.id)

    def _unindex(self, p: Pos):
        self.positions.pop(p.id, None)
        self.by_symbol.get(p.symbol, set()).discard(p.id)

    # ---------- helpers ----------
    def _mids(self):
        return {k: (v[0] + v[1]) / 2 for k, v in self.quotes.items()}

    def _q2usd(self, inst) -> D:
        return calc.quote_to_usd(inst.quote, self._mids())

    def _upl(self, p: Pos) -> D:
        q = self.quotes.get(p.symbol)
        if not q:
            return D(0)
        try:
            q2 = self._q2usd(INSTRUMENTS[p.symbol])
        except calc.CalcError:
            return D(0)
        return calc.pnl(p.side, p.entry, calc.exit_price(p.side, q[0], q[1]), p.units, q2)

    def account_state(self, aid: str) -> dict:
        bal = self.balances[aid]
        mine = [p for p in self.positions.values() if p.account_id == aid]
        upl = sum((self._upl(p) for p in mine), D(0))
        used = sum((p.margin for p in mine), D(0))
        equity = bal + upl
        return {"balance": bal, "equity": equity, "unrealised": upl, "used_margin": used,
                "free_margin": equity - used, "margin_level": (equity / used * 100) if used else None}

    # ---------- price ingestion (hot path) ----------
    async def on_tick(self, symbol: str, bid: D, ask: D):
        self.quotes[symbol] = (bid, ask, time.time())
        if not self.positions:
            return
        async with self.lock:
            for pid in list(self.by_symbol.get(symbol, ())):
                p = self.positions.get(pid)
                if p and (hit := calc.sl_tp_hit(p.side, p.sl, p.tp, bid, ask)):
                    await self._close(p, hit)
            # cross-currency moves (e.g. GBPUSD) can change margin on other pairs, so check every account
            for aid in {p.account_id for p in self.positions.values()}:
                await self._stopout(aid)

    async def _close(self, p: Pos, reason: str):
        bid, ask, _ = self.quotes[p.symbol]
        inst = INSTRUMENTS[p.symbol]
        px = calc.exit_price(p.side, bid, ask)
        q2 = self._q2usd(inst)
        gross = calc.pnl(p.side, p.entry, px, p.units, q2)
        fee = calc.fee(inst, p.units, px, q2, self.s)
        new_bal = max(self.balances[p.account_id] + gross - fee, D(0))   # negative-balance protection
        await self.repo.close_position(p, px, gross, fee, gross - fee - p.open_fee, reason, new_bal, time.time())
        self.balances[p.account_id] = new_bal
        self._unindex(p)
        log.info("closed %s %s %s reason=%s net=%s", p.id[:8], p.symbol, p.side, reason, gross - fee - p.open_fee)

    async def _stopout(self, aid: str):
        while True:
            st = self.account_state(aid)
            if st["margin_level"] is None or st["margin_level"] >= self.s.stopout_level:
                return
            mine = [p for p in self.positions.values() if p.account_id == aid]
            await self._close(min(mine, key=self._upl), "liquidation")   # worst loser first, like MT5

    # ---------- commands ----------
    async def open_position(self, aid, symbol, side, size: D, leverage: int, sl=None, tp=None) -> Pos:
        inst = INSTRUMENTS.get(symbol)
        if not inst: raise EngineError("Unknown symbol")
        if side not in ("long", "short"): raise EngineError("side must be long or short")
        if not 1 <= leverage <= self.s.max_leverage: raise EngineError(f"Leverage must be 1-{self.s.max_leverage}")
        if size < inst.min_size or (size / inst.size_step) % 1 != 0:
            raise EngineError(f"Size must be a multiple of {inst.size_step} (min {inst.min_size})")
        async with self.lock:
            q = self.quotes.get(symbol)
            if not q or time.time() - q[2] > self.s.max_quote_age:
                raise EngineError("No fresh price (market closed or feed down)")
            px = calc.entry_price(side, q[0], q[1])
            try:
                calc.validate_sl_tp(side, px, sl, tp)
                q2 = self._q2usd(inst)
            except calc.CalcError as e:
                raise EngineError(str(e))
            units = size * inst.contract_size
            margin = calc.required_margin(units, px, q2, leverage)
            fee = calc.fee(inst, units, px, q2, self.s)
            if self.account_state(aid)["free_margin"] < margin + fee:
                raise EngineError("Insufficient free margin")
            p = Pos(str(uuid.uuid4()), aid, symbol, side, size, units, leverage, px, margin, fee, sl, tp, time.time())
            new_bal = self.balances[aid] - fee
            await self.repo.insert_position(p, new_bal)
            self.balances[aid] = new_bal
            self._index(p)
            return p

    async def set_sl_tp(self, aid, pid, sl, tp):
        async with self.lock:
            p = self.positions.get(pid)
            if not p or p.account_id != aid: raise EngineError("Position not found")
            q = self.quotes.get(p.symbol)
            if q:
                try:
                    calc.validate_sl_tp(p.side, calc.exit_price(p.side, q[0], q[1]), sl, tp)
                except calc.CalcError as e:
                    raise EngineError(str(e))
            await self.repo.update_sltp(pid, sl, tp)
            p.sl, p.tp = sl, tp
            return p

    async def close_manual(self, aid, pid):
        async with self.lock:
            p = self.positions.get(pid)
            if not p or p.account_id != aid: raise EngineError("Position not found")
            if p.symbol not in self.quotes: raise EngineError("No price available")
            await self._close(p, "manual")

    # ---------- read model for API / websocket ----------
    def snapshot(self, aid: str) -> dict:
        f = float
        rows = []
        for p in self.positions.values():
            if p.account_id != aid: continue
            inst, q = INSTRUMENTS[p.symbol], self.quotes.get(p.symbol)
            upl = self._upl(p)
            try:
                liq = calc.isolated_liq_price(p.side, p.entry, p.units, self._q2usd(inst), p.margin, self.s.stopout_level)
            except calc.CalcError:
                liq = None
            rows.append({"id": p.id, "symbol": p.symbol, "side": p.side, "size": f(p.size), "leverage": p.leverage,
                         "entry": f(p.entry), "mark": f(calc.exit_price(p.side, *q[:2])) if q else None,
                         "margin": f(p.margin), "pnl": f(upl - p.open_fee), "pnl_gross": f(upl),
                         "pnl_pct": f(upl / p.margin * 100) if p.margin else 0,
                         "sl": None if p.sl is None else f(p.sl), "tp": None if p.tp is None else f(p.tp),
                         "liq_price": None if liq is None else f(liq), "opened_at": p.opened_at})
        st = {k: (None if v is None else f(v)) for k, v in self.account_state(aid).items()}
        quotes = {k: {"bid": f(v[0]), "ask": f(v[1]), "ts": v[2]} for k, v in self.quotes.items()}
        return {"account": st, "positions": rows, "quotes": quotes, "ts": time.time()}
