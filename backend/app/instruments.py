from dataclasses import dataclass
from decimal import Decimal as D


@dataclass(frozen=True)
class Instrument:
    symbol: str
    kind: str            # "crypto" | "forex"
    base: str
    quote: str
    contract_size: D     # units per 1.0 of size (forex: 100000 per lot; crypto: 1 coin)
    min_size: D
    size_step: D
    price_dp: int
    spread: D            # synthetic spread in price units (forex only; crypto uses real bid/ask)
    feed_symbol: str     # symbol used by the upstream feed


def _fx(sym, base, quote, dp, spread):
    return Instrument(sym, "forex", base, quote, D(100000), D("0.01"), D("0.01"), dp, D(spread),
                      f"OANDA:{base}_{quote}")


def _cx(sym, base, dp, step="0.001"):
    return Instrument(sym, "crypto", base, "USDT", D(1), D(step), D(step), dp, D(0), sym)


INSTRUMENTS = {i.symbol: i for i in [
    _fx("EURUSD", "EUR", "USD", 5, "0.00012"),
    _fx("GBPUSD", "GBP", "USD", 5, "0.00015"),
    _fx("USDJPY", "USD", "JPY", 3, "0.012"),
    _fx("AUDUSD", "AUD", "USD", 5, "0.00014"),
    _fx("USDCAD", "USD", "CAD", 5, "0.00018"),
    _fx("USDCHF", "USD", "CHF", 5, "0.00016"),
    _fx("EURGBP", "EUR", "GBP", 5, "0.00016"),
    _cx("BTCUSDT", "BTC", 2),
    _cx("ETHUSDT", "ETH", 2),
    _cx("BNBUSDT", "BNB", 2, "0.01"),
    _cx("SOLUSDT", "SOL", 2, "0.01"),
    _cx("XRPUSDT", "XRP", 4, "1"),
]}
CRYPTO = [s for s, i in INSTRUMENTS.items() if i.kind == "crypto"]
FOREX = [s for s, i in INSTRUMENTS.items() if i.kind == "forex"]
