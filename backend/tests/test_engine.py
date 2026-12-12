import asyncio
import sys, os
from decimal import Decimal as D
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.engine import Engine, EngineError  # noqa
from app import calc  # noqa

S = SimpleNamespace(max_leverage=100, stopout_level=D(50), crypto_fee_rate=D("0.0005"),
                    forex_commission_per_lot=D("3.5"), max_quote_age=30.0)


class MemRepo:
    def __init__(self): self.closed, self.rows = [], {}
    async def load_accounts(self): return {"a": D(10000)}
    async def load_open(self): return []
    async def insert_position(self, p, bal): self.rows[p.id] = p
    async def update_sltp(self, *a): pass
    async def close_position(self, p, px, gross, fee, net, reason, bal, ts): self.closed.append((reason, px, gross, fee, net, bal))


def make():
    e = Engine(MemRepo(), S)
    e.balances = {"a": D(10000)}
    return e


def run(c): return asyncio.run(c)


def test_take_profit_long_crypto():
    async def go():
        e = make()
        await e.on_tick("BTCUSDT", D("49999"), D("50000"))
        p = await e.open_position("a", "BTCUSDT", "long", D("1"), 10, tp=D("51000"))
        assert p.margin == D("5000")                           # 50000 / 10
        await e.on_tick("BTCUSDT", D("51000"), D("51001"))     # bid hits TP
        reason, px, gross, fee, net, bal = e.repo.closed[0]
        assert reason == "take_profit" and gross == D("1000")
        assert fee == D("25.5") and not e.positions            # 0.05% of 51000
        assert bal == D(10000) - D(25) + D(1000) - D("25.5")   # open fee 25, close fee 25.5
    run(go())


def test_stop_loss_short():
    async def go():
        e = make()
        await e.on_tick("ETHUSDT", D("2999"), D("3000"))
        await e.open_position("a", "ETHUSDT", "short", D("2"), 5, sl=D("3100"))   # short enters at bid 2999
        await e.on_tick("ETHUSDT", D("3099"), D("3100"))       # ask hits SL
        assert e.repo.closed[0][0] == "stop_loss" and e.repo.closed[0][2] < 0
    run(go())


def test_cross_margin_liquidation():
    async def go():
        e = make()
        await e.on_tick("BTCUSDT", D("49999"), D("50000"))
        await e.open_position("a", "BTCUSDT", "long", D("10"), 100)   # margin 5000
        await e.on_tick("BTCUSDT", D("49500"), D("49501"))            # not yet
        assert not e.repo.closed
        await e.on_tick("BTCUSDT", D("49200"), D("49201"))            # equity < 50% margin
        assert e.repo.closed[0][0] == "liquidation" and not e.positions
        assert e.balances["a"] >= 0
    run(go())


def test_usdjpy_conversion_and_forex_fee():
    async def go():
        e = make()
        await e.on_tick("USDJPY", D("149.994"), D("150.006"))
        p = await e.open_position("a", "USDJPY", "long", D("0.1"), 50)   # 10k USD notional
        assert abs(p.margin - D("200")) < D("0.01")                      # 10000/50
        assert p.open_fee == D("0.35")                                    # 0.1 lot * $3.5
        await e.on_tick("USDJPY", D("150.994"), D("151.006"))             # +1 JPY on 10k units
        pnl = e._upl(p)
        assert abs(pnl - D("10000") * D("0.988") / D("151")) < D("0.01")   # buy ask 150.006, close bid 150.994
    run(go())


def test_rejections():
    async def go():
        e = make()
        for args in [("BTCUSDT", "long", D("1"), 10)]:        # no quote yet
            try: await e.open_position("a", *args); assert False
            except EngineError: pass
        await e.on_tick("BTCUSDT", D("49999"), D("50000"))
        for args in [("BTCUSDT", "long", D("1"), 101), ("BTCUSDT", "long", D("0.0005"), 10),
                     ("BTCUSDT", "long", D("100"), 1)]:        # leverage, min size, free margin
            try: await e.open_position("a", *args); assert False
            except EngineError: pass
    run(go())
