# PaperTrade: Architecture and Implementation Plan

## 1. System overview

```
Binance WS (bookTicker, real bid/ask) ─┐
Finnhub WS (OANDA forex ticks)  ───────┤
                                       ▼
 ┌──────────────────────────── FastAPI process (single worker) ───────────────────────────┐
 │  feeds.py  ──on_tick──►  Engine (in-memory hot state, one asyncio.Lock)                │
 │                           ├─ quotes cache                                              │
 │                           ├─ open positions indexed by symbol                          │
 │                           ├─ per tick: SL/TP check ► account stop-out check            │
 │                           └─ commands: open / modify SL-TP / close                     │
 │                                  │ persist first, then mutate memory                   │
 │  REST + WebSocket API ◄──snapshot┘                          ▼                          │
 └────────────────────────────────────────────────────── PostgreSQL ─────────────────────┘
                 ▲ JWT                                  users, accounts, positions
                 │                                      (open + closed in one table)
        Next.js (Binance + MT5 hybrid UI, Lightweight Charts)
```

Why one process: the engine needs sub-second reaction to ticks and Render Free gives one small instance. State lives in memory for speed, Postgres is the source of truth, and `Engine.load()` rebuilds memory on boot.

## 2. Trading model (rules the engine enforces)

| Topic | Rule |
|---|---|
| Fills | Long opens at ask, closes at bid. Short opens at bid, closes at ask. |
| Spread | Crypto: real Binance bid/ask. Forex: last price ± configured half-spread per pair. |
| Fees | Crypto 0.05% of notional per side. Forex $3.50 per lot per side. Both configurable. |
| Size | Forex in lots (1 lot = 100,000 units, min 0.01). Crypto in coins (per-symbol step). |
| Margin | notional_USD / leverage, locked at open. Leverage 1–100x per order. |
| Margin level | equity / used margin × 100. Equity = balance + unrealised P&L. |
| Liquidation | Account-level, MT5 style: margin level < 50% closes the worst-losing position, re-checks, repeats. |
| Safety | Balance never goes below 0. Orders need free margin ≥ margin + fee. |
| Non-USD quotes | P&L converted to USD (USDJPY via 1/rate, EURGBP via GBPUSD). |
| SL/TP | Checked on every tick against the closing side price. SL wins if both crossed by a gap. |

## 3. Data model

- `users(id, username)`
- `accounts(id, user_id, balance, starting_balance, currency)`
- `positions(id, account_id, symbol, side, size, units, leverage, entry_price, margin, open_fee, sl, tp, status, opened_at, closed_at, exit_price, gross_pnl, close_fee, net_pnl, close_reason)`. Trade history = `status='closed'`.
- Phase 4 adds `equity_snapshots(account_id, ts, balance, equity)` for the equity curve and `engine_state(last_tick_at)` for downtime catch-up.

## 4. API

`POST /auth/login` · `GET /instruments` · `GET /snapshot` · `POST /orders` · `PATCH /positions/{id}` (SL/TP) · `POST /positions/{id}/close` · `GET /trades` · `GET /analytics` · `GET /health` · `WS /ws?token=` (pushes snapshot every 500 ms)

## 5. Render Free constraints and mitigations

1. **Sleep after ~15 min idle** stops the engine. Mitigation: ping `/health` every 10 min (UptimeRobot) for the whole session. Keep a browser tab open too.
2. **Restart / redeploy** loses in-memory state. Mitigation: persist-before-mutate plus `load()` on boot.
3. **Downtime blind spot**: SL/TP/liquidation can't fire while the backend is off. Phase 4 catches up using 1-minute candle highs/lows since `last_tick_at` (Binance klines; forex via a candle API).
4. **Free Postgres is temporary** on Render (it expires after a limited period). Fine for testing; move to Neon/Supabase free or a paid DB before relying on history. Verify current Render free-tier terms.
5. **Binance geo-block**: binance.com refuses US IPs, so deploy to Frankfurt/Singapore, or set `BINANCE_WS_BASE=wss://data-stream.binance.vision`.
6. **Forex hours**: no ticks from Friday evening to Sunday evening UTC, so forex orders are rejected as "no fresh price" until the market reopens. Crypto trades 24/7.

## 6. Phases

| # | Scope | Status |
|---|---|---|
| 1 | Backend core: pricing math, engine (open/close/SL/TP/stop-out), Postgres persistence + restore, feeds, REST/WS API, auth, tests | **Done** |
| 2 | Deploy to Render (API + Postgres), env setup, UptimeRobot keep-alive, smoke test with live Binance feed | Next |
| 3 | Next.js app: login, Binance+MT5 hybrid layout (watchlist, chart, order panel, positions/history tabs), live WS P&L | |
| 4 | Charts: Lightweight Charts with candle history + live tick updates; downtime catch-up; equity snapshots | |
| 5 | Analytics dashboard (win rate, profit factor, drawdown, per-symbol), CSV export, account reset | |
| 6 | Hardening: rate limiting, structured logs, more tests (restart-restore, concurrency), pending limit/stop orders | |
