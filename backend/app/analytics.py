from collections import defaultdict


def compute(trades: list[dict]) -> dict:
    """trades: closed trades, any order, each with symbol, net_pnl (float), closed_at (sortable)."""
    if not trades:
        return {"trades": 0}
    ts = sorted(trades, key=lambda t: t["closed_at"])
    pnls = [t["net_pnl"] for t in ts]
    wins, losses = [x for x in pnls if x > 0], [x for x in pnls if x <= 0]
    eq = peak = dd = 0.0
    for x in pnls:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    by_symbol = defaultdict(lambda: {"trades": 0, "net_pnl": 0.0})
    for t in ts:
        by_symbol[t["symbol"]]["trades"] += 1
        by_symbol[t["symbol"]]["net_pnl"] += t["net_pnl"]
    gl = abs(sum(losses))
    return {"trades": len(ts), "net_pnl": sum(pnls), "win_rate": len(wins) / len(ts) * 100,
            "avg_win": sum(wins) / len(wins) if wins else 0, "avg_loss": sum(losses) / len(losses) if losses else 0,
            "profit_factor": (sum(wins) / gl) if gl else None, "max_drawdown": dd,
            "best": max(pnls), "worst": min(pnls), "by_symbol": dict(by_symbol),
            "equity_curve": [{"t": str(t["closed_at"]), "cum": c} for t, c in
                             zip(ts, [sum(pnls[:i + 1]) for i in range(len(pnls))])]}
