"""Glue between the bot tester and the web page.

The Bots view runs this in a background worker of its own, apart from the
game, so a test can be stopped at any moment by throwing the worker away.
Like bridge.py it is plain Python with JSON in and out, and is tested as such.
"""

from __future__ import annotations

import json

from marketsim import backtest

TIME_LIMIT = 120.0      # seconds before a test is stopped for taking too long
FILLS_SENT = 1500       # the most trades listed for one test
HISTORY = 40            # days of prices shown before the test begins

_last = None            # the latest full test, kept so its charts can be asked for


def run(source: str, seed: int = 1, days: int = 126, cash: float = 100_000.0,
        name: str = "bot", brief: bool = False, progress=None) -> dict:
    """Test a bot on one market.  `brief` returns just the headline figures,
    which is all the many-markets comparison needs."""
    global _last
    report = None
    if progress is not None:
        def report(done: int, total: int) -> None:
            if done % 3 == 0 or done == total:
                progress(done, total)

    result = backtest(source, seed, days, cash, name=name, progress=report,
                      time_limit=TIME_LIMIT)
    out = result.summary()
    if brief:
        return out
    _last = result
    market, broker = result.market, result.broker
    out["curve"] = [{"time": p.time, "equity": p.equity, "index": p.index}
                    for p in result.curve]
    fills = result.fills
    out["fills_total"] = len(fills)
    out["fills"] = [{"symbol": f.symbol, "side": f.side, "qty": f.qty, "price": f.price,
                     "commission": f.commission, "time": f.time - 60, "pnl": f.realized_pnl}
                    for f in fills[-FILLS_SENT:]]
    out["log"] = [{"time": t, "text": text} for t, text in result.log]
    out["log_dropped"] = result.log_dropped

    # What each stock earned: sales, what is still held and the dividends it
    # paid, less fees.
    traded = {}
    for f in fills:
        row = traded.setdefault(f.symbol, {"symbol": f.symbol, "trades": 0, "profit": 0.0})
        row["trades"] += 1
        row["profit"] += f.realized_pnl - f.commission
    for symbol, amount in broker.dividends_by_symbol.items():
        traded[symbol]["profit"] += amount
        traded[symbol]["dividends"] = amount
    for symbol, held in broker.positions.items():
        traded[symbol]["profit"] += held.qty * (market.price(symbol) - held.avg_cost)
        traded[symbol]["held"] = held.qty
    for row in traded.values():
        row["name"] = market.company(row["symbol"]).name
    out["traded"] = sorted(traded.values(), key=lambda row: -row["trades"])
    return out


def chart(symbol: str) -> dict:
    """Daily prices of one stock over the latest test, with the bot's trades
    in it gathered day by day."""
    if _last is None:
        raise RuntimeError("no test has been run yet")
    market = _last.market
    bars = market.bars(symbol, "1d", count=_last.days_run + HISTORY + 1)
    first_day = market.day - len(bars) + 1
    days = {}
    for f in _last.fills:
        if f.symbol != symbol or f.day < first_day:
            continue
        day = days.setdefault((f.day, f.side), {"time": int(bars.time[f.day - first_day]),
                                               "side": f.side, "qty": 0, "paid": 0.0, "count": 0})
        day["qty"] += f.qty
        day["paid"] += f.qty * f.price
        day["count"] += 1
    trades = [{"time": d["time"], "side": d["side"], "qty": d["qty"], "count": d["count"],
               "price": d["paid"] / d["qty"]} for d in days.values()]
    start = int(bars.time[max(len(bars) - _last.days_run, 0)]) if len(bars) else 0
    return {"symbol": symbol, "name": market.company(symbol).name, "start": start,
            "t": bars.time.tolist(), "o": bars.open.tolist(), "h": bars.high.tolist(),
            "l": bars.low.tolist(), "c": bars.close.tolist(),
            "trades": sorted(trades, key=lambda t: (t["time"], t["side"]))}


def call(command: str, payload: str = "{}", progress=None) -> str:
    """Run one command from the page and return its result as JSON text."""
    args = json.loads(payload) if payload else {}
    if command == "run":
        result = run(progress=progress, **args)
    elif command == "chart":
        result = chart(**args)
    elif command == "ready":
        result = {"ok": True}
    else:
        raise ValueError(f"unknown command {command!r}")
    return json.dumps(result, separators=(",", ":"))
