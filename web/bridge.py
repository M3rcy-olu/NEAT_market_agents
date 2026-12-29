"""Glue between the simulator and the web page.

The page talks to this module through one function, `call(command, json)`,
and gets JSON text back.  Nothing in here knows about the browser, so it runs
and is tested as ordinary Python.

A session can be saved as a short list of what the player did (orders and
cancels, each with the moment it happened).  Because the market for a given
seed is always the same, replaying that list rebuilds the exact same account.
"""

from __future__ import annotations

import json

import numpy as np

from marketsim import ENGINE_VERSION, MINUTES, BotError, BotRunner, Broker, Market, headlines, load_bot

SAVE_VERSION = 2
# How many bars the chart loads for each timeframe.
CHART_BARS = {"1m": 3 * 390, "5m": 10 * 78, "15m": 30 * 26, "30m": 30 * 13,
              "1h": 30 * 7, "1d": 3000, "1w": 1500}
CALENDAR_DAYS = 25      # how many trading days ahead the "coming up" list looks
# News about the whole market is marked on every chart once it moved the
# market about as much as an ordinary day does.
MARKET_MARK = 1.0
BOT_LOG_LINES = 5000    # how much of a bot's output a game keeps


class OutdatedSave(ValueError):
    """The save was made with an earlier market engine."""


class Session:
    def __init__(self, seed: int, cash: float = 100_000.0):
        self.seed = int(seed)
        self.start_cash = float(cash)
        self.market = Market(seed=self.seed)
        self.broker = Broker(self.market, cash=self.start_cash)
        self.start_day = self.market.day
        self.actions: list = []
        self._chart = None            # [symbol, timeframe, time of last bar sent]
        self._events_sent = len(self.market.events)
        self._fills_sent = 0
        self._curve_sent = 0
        self._orders_sent = None
        self._income_sent = None      # what the list of dividends and interest looked like
        self._profile_day = None      # the day the chart's company facts were last sent
        self._calendar_day = None     # the day the calendar was last sent
        self._calendar_until = None   # the minute today's next calendar item is due
        self.bot = None               # a BotRunner, while a bot trades in this game
        self._bot_orders = 0
        self._bot_log_sent = 0
        self._bot_id = 0              # goes up with each bot started

    # ----------------------------------------------------------- save / load

    def save(self) -> dict:
        return {"v": SAVE_VERSION, "engine": ENGINE_VERSION, "seed": self.seed,
                "cash": self.start_cash, "tick": self.market.tick, "actions": self.actions}

    @classmethod
    def restore(cls, saved: dict) -> "Session":
        # The same seed gives a different market after an engine change, so
        # an older game cannot be replayed.
        if saved.get("v") != SAVE_VERSION or saved.get("engine") != ENGINE_VERSION:
            raise OutdatedSave("this game was saved by an earlier version")
        session = cls(saved["seed"], saved["cash"])
        for action in saved["actions"]:
            session._step_to(action["tick"])
            if action["do"] == "order":
                session.place_order(**{k: v for k, v in action.items()
                                       if k not in ("tick", "do")})
            elif action["do"] == "cancel":
                session.cancel_order(action["id"])
        session._step_to(saved["tick"])
        return session

    def _step_to(self, tick: int) -> None:
        behind = int(tick) - self.market.tick
        if behind > 0:
            self.market.step(behind)

    # ----------------------------------------------------------------- clock

    def advance(self, minutes: int) -> dict:
        minutes = max(1, int(minutes))
        self.market.step(minutes)
        return self.state(reload_chart=minutes > 30)

    def to_close(self) -> dict:
        if not self.market.day_complete:
            self.market.step(MINUTES - self.market.minute)
        return self.state(reload_chart=True)

    def next_day(self, days: int = 1) -> dict:
        self.market.step_day(max(1, int(days)))
        return self.state(reload_chart=True)

    # ---------------------------------------------------------------- orders

    def _place(self, side: str, symbol: str, qty, type: str = "market",
               price=None, tif: str = "gtc"):
        """Send an order to the broker and note it down, so that a saved game
        can be replayed.  Orders from the player and from a bot both come
        through here.  Raises ValueError if the order makes no sense."""
        if side not in ("buy", "sell"):
            raise ValueError("side must be buy or sell")
        kwargs = {"tif": tif}
        if type == "limit":
            kwargs["limit"] = float(price)
        elif type == "stop":
            kwargs["stop"] = float(price)
        elif type != "market":
            raise ValueError("order type must be market, limit or stop")
        place = self.broker.buy if side == "buy" else self.broker.sell
        order = place(symbol, qty, **kwargs)
        self.actions.append({"tick": order.tick, "do": "order", "side": side,
                             "symbol": symbol, "qty": order.qty, "type": type,
                             "price": price, "tif": tif})
        return order

    def place_order(self, side: str, symbol: str, qty, type: str = "market",
                    price=None, tif: str = "gtc") -> dict:
        try:
            order = self._place(side, symbol, qty, type, price, tif)
        except (ValueError, TypeError) as error:
            return {"ok": False, "error": str(error)}
        return {"ok": order.status != "rejected", "error": order.reason,
                "order": self._order(order)}

    def cancel_order(self, id: int) -> dict:
        done = self.broker.cancel(int(id))
        if done:
            self.actions.append({"tick": self.market.tick, "do": "cancel", "id": int(id)})
        return {"ok": done}

    # ------------------------------------------------------------------ bots

    def bot_start(self, source: str, name: str = "Bot") -> dict:
        """Let a bot trade in this game, next to the player.  Its orders go
        through the same door as the player's, so they are saved with the
        game; the bot itself is not, and stops when the page is closed."""
        if self.bot is not None:
            self.bot.stop()
        self.bot = None
        try:
            script = load_bot(source, name)
        except BotError as error:
            return {"ok": False, "error": error.to_dict(), "state": self._state_with_bot()}
        self._bot_orders = self._bot_log_sent = 0
        self._bot_id += 1
        self.bot = BotRunner(script, self.market, self.broker, place=self._bot_place,
                             cancel=lambda id: self.cancel_order(id)["ok"],
                             every_minute=True, log_lines=BOT_LOG_LINES)
        self.bot.start()
        error = self.bot.error
        return {"ok": error is None, "error": error.to_dict() if error else None,
                "state": self._state_with_bot()}

    def bot_stop(self) -> dict:
        if self.bot is not None:
            self.bot.stop()
        return {"ok": True, "state": self._state_with_bot()}

    def _state_with_bot(self) -> dict:
        """The state, always saying how the bot stands (None if there is none)."""
        state = self.state()
        state.setdefault("bot", None)
        return state

    def _bot_place(self, *order):
        self._bot_orders += 1
        return self._place(*order)

    def _bot_state(self, full: bool):
        bot = self.bot
        if bot is None:
            return None
        first = 0 if full else self._bot_log_sent
        self._bot_log_sent = len(bot.log)
        return {"id": self._bot_id, "name": bot.script.name, "running": bot.running, "bar": bot.bar,
                "bars": bot.bars_run, "orders": self._bot_orders,
                "error": bot.error.to_dict() if bot.error else None,
                "log": [{"time": t, "text": text} for t, text in bot.log[first:]],
                "log_dropped": bot.log_dropped}

    # ------------------------------------------------------------- the chart

    def set_chart(self, symbol: str, timeframe: str) -> dict:
        if timeframe not in CHART_BARS:
            raise ValueError(f"unknown timeframe {timeframe!r}")
        self.market.price(symbol)          # raises on an unknown symbol
        self._chart = [symbol, timeframe, 0]
        self._profile_day = self.market.day
        return {"chart": self._chart_payload(reload=True),
                "focus": self._focus(), "profile": self._profile(symbol)}

    def _chart_payload(self, reload: bool):
        if self._chart is None:
            return None
        symbol, timeframe, last_sent = self._chart
        market = self.market
        bars = market.bars(symbol, timeframe,
                           count=CHART_BARS[timeframe] if reload else 40)
        keep = slice(None) if reload else bars.time >= last_sent
        out = {"symbol": symbol, "tf": timeframe, "reload": reload,
               "t": bars.time[keep].tolist(), "o": bars.open[keep].tolist(),
               "h": bars.high[keep].tolist(), "l": bars.low[keep].tolist(),
               "c": bars.close[keep].tolist(), "v": bars.volume[keep].tolist()}
        if len(bars):
            self._chart[2] = int(bars.time[-1])
        if reload and len(bars):
            since = int(bars.time[0])
            out["news"] = [self._event(e) for e in market.events
                           if e.time >= since and self._on_chart(e, symbol)]
            out["trades"] = [self._fill(f) for f in self.broker.fills
                             if f.symbol == symbol and f.time - 60 >= since]
        return out

    def _focus(self):
        """Live details of the stock the chart is showing."""
        if self._chart is None:
            return None
        symbol, market = self._chart[0], self.market
        today = market.bars(symbol, "1d", count=1)
        out = {"symbol": symbol, "open": float(today.open[-1]),
               "high": float(today.high[-1]), "low": float(today.low[-1]),
               "volume": float(today.volume[-1])}
        if symbol in market.companies:
            quote = market.quote(symbol)
            out.update(bid=quote.bid, ask=quote.ask,
                       market_cap=market.market_cap(symbol))
        return out

    def _on_chart(self, e, symbol: str) -> bool:
        """Whether an event belongs on a stock's chart: its own news, its
        sector's news, and market-wide news that was big enough to matter."""
        if e.symbol is not None:
            return e.symbol == symbol
        if e.sector is not None:
            company = self.market.companies.get(symbol)
            return company is not None and company.sector == e.sector
        return abs(e.strength) >= MARKET_MARK

    def _profile(self, symbol: str) -> dict:
        """Facts about a stock that change at most once a day."""
        market = self.market
        year = market.bars(symbol, "1d", count=252)
        out = {"symbol": symbol, "high52": float(year.high.max()),
               "low52": float(year.low.min())}
        # How far it has really been moving lately, from its own history.
        recent = year.close[-61:]
        if len(recent) > 5:
            out["typical_day_move"] = float(np.abs(np.diff(np.log(recent))).mean())
        if symbol in market.companies:
            company = market.company(symbol)
            facts = market.fundamentals(symbol)
            days = market.bars(symbol, "1d")

            def opening_move(report):
                """How far the price opened from the close before the report."""
                if not 0 < report.day < len(days):
                    return None
                return float(days.open[report.day] / days.close[report.day - 1] - 1.0)

            dividend = {"yearly": facts.dividend, "yield": facts.dividend_yield, "next": None}
            if facts.next_dividend is not None:
                quarterly = round(facts.dividend / 4.0, 2)
                dividend["next"] = {
                    "time": facts.next_dividend_time,
                    "days": facts.next_dividend - market.day,
                    # The last close to own the shares by.
                    "hold_by": int(market._day_epoch(facts.next_dividend - 1)),
                    "amount": quarterly,
                    # Until the report before it is out, the amount is a guide.
                    "declared": facts.next_dividend - market.config.dividend_lag <= market.day,
                }
            out.update(
                name=company.name, sector=company.sector, about=company.about,
                beta=company.beta, avg_volume=company.avg_volume,
                eps=facts.eps, eps_growth=facts.eps_growth, dividend=dividend,
                next_report={"time": facts.next_report_time,
                             "days": facts.next_report - market.day},
                # The latest reports, newest first.
                reports=[{"time": r.time, "quarter": r.quarter, "eps": r.eps,
                          "estimate": r.estimate, "surprise": r.surprise,
                          "outlook": r.outlook, "open_move": opening_move(r),
                          "dividend": r.dividend}
                         for r in reversed(market.reports(symbol)[-8:])],
            )
        else:
            out.update(name="Market index",
                       sector=f"Average of all {len(market.tickers)} stocks")
        return out

    def _calendar(self) -> list:
        """What is scheduled over the coming weeks, soonest first."""
        market = self.market
        items = market.calendar(CALENDAR_DAYS)
        due = [item.minute for item in items if item.day == market.day]
        self._calendar_day = market.day
        self._calendar_until = min(due) if due else None
        out = []
        for item in items:
            row = {"time": item.time, "kind": item.kind, "symbol": item.symbol,
                   "title": item.title, "days": item.day - market.day,
                   "early": item.minute < 0}
            if item.kind == "dividend":
                name = market.company(item.symbol).name
                if item.amount is not None:
                    row["title"] = f"{name} pays a dividend of {_money(item.amount)} a share"
                row["hold_by"] = int(market._day_epoch(item.day - 1))
            out.append(row)
        return out

    # ----------------------------------------------------------------- state

    def info(self) -> dict:
        market = self.market
        return {
            "seed": self.seed, "start_cash": self.start_cash,
            "index": market.index_symbol, "symbols": market.symbols,
            "start_time": int(market._day_epoch(self.start_day)),
            "companies": [{"ticker": c.ticker, "name": c.name, "sector": c.sector}
                          for c in market.companies.values()],
            "sectors": market.sectors,
        }

    def state(self, full: bool = False, reload_chart: bool = False) -> dict:
        market, broker = self.market, self.broker
        prices = market.prices()
        curve = broker.equity_curve
        earlier = [p for p in curve if p.day < market.day]
        day_base = (earlier[-1] if earlier else curve[0]).equity
        out = {
            "clock": {"day": market.day, "minute": market.minute,
                      "time": market.time, "open": not market.day_complete,
                      "days_played": market.day - self.start_day},
            "last": [prices[s] for s in market.symbols],
            "prev": [market.prev_close(s) for s in market.symbols],
            "account": {
                "cash": broker.cash, "equity": broker.equity(),
                "day_base": day_base, "start_cash": self.start_cash,
                "unrealized": broker.unrealized_pnl(),
                "realized": broker.realized_pnl,
                "commissions": broker.commissions,
                "dividends": broker.dividends, "interest": broker.interest,
                # What cash earns in a year: the central bank's rate.
                "rate": market.interest_rate * broker.cash_interest,
                "index_start": curve[0].index,
                "reserved": sum(o.reserved for o in broker.open_orders),
            },
            "positions": [{"symbol": p.symbol, "qty": p.qty, "avg_cost": p.avg_cost}
                          for p in broker.positions.values()],
            "focus": self._focus(),
        }

        events = market.events
        first = max(0, len(events) - 40) if full else self._events_sent
        out["news"] = [self._event(e) for e in events[first:]]
        self._events_sent = len(events)

        fills = broker.fills
        first = max(0, len(fills) - 300) if full else self._fills_sent
        out["fills"] = [self._fill(f) for f in fills[first:]]
        self._fills_sent = len(fills)

        orders = [self._order(o) for o in broker.orders[-60:]]
        if full or orders != self._orders_sent:
            out["orders"] = orders
            self._orders_sent = orders

        # Dividends and interest: few enough to send whole when they change.
        income = broker.income[-120:]
        mark = (len(broker.income), round(broker.interest, 2), round(broker.dividends, 2))
        if full or mark != self._income_sent:
            out["income"] = [self._income(entry) for entry in income]
            self._income_sent = mark

        day_closed = len(curve) != self._curve_sent
        if full or day_closed:
            first = 0 if full else self._curve_sent
            out["curve"] = [{"time": p.time, "equity": p.equity, "index": p.index}
                            for p in curve[first:]]
            self._curve_sent = len(curve)
            out["spark"] = [market.bars(s, "1d", count=30).close.tolist()
                            for s in market.symbols]
        if full or day_closed or out["fills"]:
            out["stats"] = self._stats()

        # Company facts and the calendar change when a new day brings reports
        # and announcements, and when one of today's announcements is made.
        if self._chart is not None and (full or market.day != self._profile_day):
            out["profile"] = self._profile(self._chart[0])
            self._profile_day = market.day
        if (full or market.day != self._calendar_day or (
                self._calendar_until is not None and market.minute > self._calendar_until)):
            out["calendar"] = self._calendar()

        if full or self.bot is not None:
            out["bot"] = self._bot_state(full)
        if full:
            out["full"] = True
        chart = self._chart_payload(reload=reload_chart or full)
        if chart is not None:
            out["chart"] = chart
        return out

    def _stats(self) -> dict:
        stats = self.broker.stats()
        keys = ("periods", "total_return", "annual_return", "volatility", "sharpe",
                "max_drawdown", "benchmark_return", "excess_return",
                "orders_filled", "sells", "win_rate", "commissions",
                "dividends", "interest")
        return {k: stats.get(k, 0.0) for k in keys}

    # ------------------------------------------------------------ formatting

    def _order(self, o) -> dict:
        return {"id": o.id, "symbol": o.symbol, "side": o.side, "qty": o.qty,
                "type": o.type, "limit": o.limit_price, "stop": o.stop_price,
                "tif": o.tif, "status": o.status, "reason": o.reason,
                "time": o.time, "fill_price": o.fill_price}

    def _fill(self, f) -> dict:
        # f.time is the end of the minute it filled in; charts want the start.
        return {"order": f.order_id, "symbol": f.symbol, "side": f.side,
                "qty": f.qty, "price": f.price, "commission": f.commission,
                "time": f.time - 60, "pnl": f.realized_pnl}

    def _event(self, e) -> dict:
        out = {"time": e.time, "kind": e.kind, "symbol": e.symbol, "sector": e.sector,
               "up": e.impact > 0, "big": abs(e.strength) >= headlines.STRONG,
               "mark": e.symbol is not None or e.sector is not None
                       or abs(e.strength) >= MARKET_MARK,
               "early": e.minute < 0, "text": e.headline}
        if e.kind == "earnings" and e.detail:
            out["note"] = _earnings_note(e.detail)
        elif e.kind == "dividend":
            # Not good or bad news: cash changes hands and the price opens
            # lower by as much.
            out["up"] = None
            got = next((entry for entry in reversed(self.broker.income)
                        if entry.kind == "dividend" and entry.symbol == e.symbol
                        and entry.day == e.day), None)
            if got is not None:
                out["note"] = (f"You were paid {_money(got.amount)} for your {got.qty:,} "
                               f"share{'' if got.qty == 1 else 's'}. The share price opened "
                               "lower by about as much.")
            else:
                out["note"] = ("Paid to whoever held the shares at yesterday's close. "
                               "The share price opened lower by about as much.")
        return out

    def _income(self, entry) -> dict:
        out = {"kind": entry.kind, "amount": entry.amount, "time": entry.time}
        if entry.kind == "dividend":
            out.update(symbol=entry.symbol, qty=entry.qty, per_share=entry.per_share)
        else:
            out["month"] = entry.month
        return out


def _money(value: float) -> str:
    return f"${value:,.2f}" if value >= 0 else f"-${-value:,.2f}"


def _earnings_note(detail: dict) -> str:
    """The figures behind an earnings headline, in one line."""
    eps, estimate = detail["eps"], detail["estimate"]
    made = f"earned {_money(eps)}" if eps >= 0 else f"lost {_money(-eps)}"
    text = f"{detail['quarter']}: {made} a share, {_money(estimate)} expected"
    if estimate:
        text += f" ({detail['surprise']:+.1%})"
    if detail["outlook"]:
        text += ". Forecast " + ("raised" if detail["outlook"] > 0 else "cut")
    change, dividend = detail.get("dividend_change"), detail.get("dividend")
    if change and dividend:
        text += f". Dividend {'raised' if change > 0 else 'cut'} to {_money(dividend)} a share"
    elif change:
        text += ". Dividend stopped"
    return text + "."


# ------------------------------------------------------------- entry point

_session = None


def _start(seed, cash=100_000.0, saved=None) -> dict:
    global _session
    restored = outdated = False
    if saved:
        try:
            _session = Session.restore(saved)
            restored = True
        except OutdatedSave:
            outdated = True
            _session = Session(seed, cash)
        except Exception:
            _session = Session(seed, cash)
    else:
        _session = Session(seed, cash)
    return {"info": _session.info(), "state": _session.state(full=True),
            "restored": restored, "restore_failed": bool(saved) and not restored,
            "outdated": outdated}


def call(command: str, payload: str = "{}") -> str:
    """Run one command from the page and return its result as JSON text."""
    args = json.loads(payload) if payload else {}
    if command == "start":
        result = _start(**args)
    elif _session is None:
        raise RuntimeError("no session has been started")
    elif command == "state":
        result = _session.state(full=bool(args.get("full")))
    elif command in ("advance", "to_close", "next_day", "set_chart",
                     "place_order", "cancel_order", "save", "bot_start", "bot_stop"):
        result = getattr(_session, command)(**args)
    else:
        raise ValueError(f"unknown command {command!r}")
    return json.dumps(result, separators=(",", ":"))
