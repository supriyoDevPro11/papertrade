"""Pure trading math. No I/O, no clocks: easy to unit test. All money is Decimal USD."""
from decimal import Decimal as D


class CalcError(ValueError):
    pass


def quote_to_usd(quote: str, mids: dict) -> D:
    """USD value of 1 unit of the quote currency (USDT treated as USD)."""
    if quote in ("USD", "USDT"):
        return D(1)
    if f"{quote}USD" in mids:
        return mids[f"{quote}USD"]
    if f"USD{quote}" in mids:
        return D(1) / mids[f"USD{quote}"]
    raise CalcError(f"No conversion rate for {quote}")


def direction(side: str) -> int:
    return 1 if side == "long" else -1


def entry_price(side: str, bid: D, ask: D) -> D:
    return ask if side == "long" else bid      # buy at ask, sell at bid


def exit_price(side: str, bid: D, ask: D) -> D:
    return bid if side == "long" else ask      # longs close at bid, shorts at ask


def pnl(side: str, entry: D, exit_: D, units: D, q2usd: D) -> D:
    return (exit_ - entry) * units * direction(side) * q2usd


def required_margin(units: D, price: D, q2usd: D, leverage: int) -> D:
    return units * price * q2usd / D(leverage)


def fee(inst, units: D, price: D, q2usd: D, s) -> D:
    if inst.kind == "crypto":
        return units * price * q2usd * s.crypto_fee_rate
    return (units / inst.contract_size) * s.forex_commission_per_lot


def sl_tp_hit(side: str, sl, tp, bid: D, ask: D):
    """SL is checked first (conservative if both are crossed by a gap)."""
    px = exit_price(side, bid, ask)
    if side == "long":
        if sl is not None and px <= sl: return "stop_loss"
        if tp is not None and px >= tp: return "take_profit"
    else:
        if sl is not None and px >= sl: return "stop_loss"
        if tp is not None and px <= tp: return "take_profit"
    return None


def validate_sl_tp(side: str, ref_price: D, sl, tp):
    if side == "long":
        if sl is not None and sl >= ref_price: raise CalcError("Stop loss must be below entry for a long")
        if tp is not None and tp <= ref_price: raise CalcError("Take profit must be above entry for a long")
    else:
        if sl is not None and sl <= ref_price: raise CalcError("Stop loss must be above entry for a short")
        if tp is not None and tp >= ref_price: raise CalcError("Take profit must be below entry for a short")


def isolated_liq_price(side, entry, units, q2usd, margin, stopout_level: D) -> D:
    """Display estimate: price where this position alone loses (1 - stopout%) of its margin.
    Real liquidation is cross-margin at account level (see Engine._stopout)."""
    loss = margin * (D(1) - stopout_level / D(100))
    move = loss / (units * q2usd)
    return entry - move if side == "long" else entry + move
