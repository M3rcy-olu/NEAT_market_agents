"""Trading bots: short scripts that the market calls as time passes.

A bot is a Python file with one function, `on_bar`, which is called each time
a bar of prices is finished.  It looks at the market through `ctx` and places
orders through it:

    BAR = "1d"                    # how often on_bar runs: 1m, 5m, 15m, 30m, 1h or 1d

    def on_start(ctx):            # optional: once, before the first bar
        ctx.log("starting with", ctx.cash)

    def on_bar(ctx):
        if ctx.sma("ORBX", 10) > ctx.sma("ORBX", 50) and not ctx.position("ORBX"):
            ctx.buy("ORBX", 10)

To test one on a market it has never seen:

    from marketsim import backtest
    result = backtest(open("my_bot.py").read(), seed=7, days=252)
    print(result.stats["total_return"], result.stats["benchmark_return"])

or from a terminal:  python -m marketsim my_bot.py --days 252 --markets 10

Two rules keep a test honest.  A bot is only ever shown prices up to the
present moment, and an order placed on one bar fills from the prices of the
next, never from the ones the decision was based on.
"""

from __future__ import annotations

import datetime as _dt
import math
import time as _time
import traceback
from dataclasses import dataclass, field
from typing import Callable, NamedTuple, Optional

import numpy as np

from . import headlines
from .broker import Broker, Order
from .engine import MINUTES, Bars, Market

BARS = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60, "1d": MINUTES}
BOT_FILE = "<bot>"
LOG_LINES = 400           # the most lines of output kept from one run
LINE_LENGTH = 400
CUSHION = 0.01            # cash left spare when sizing a purchase, for the price moving


class BotError(Exception):
    """Something wrong in a bot's script, with the line it happened on."""

    def __init__(self, message: str, line: Optional[int] = None, code: str = ""):
        super().__init__(message)
        self.message = message
        self.line = line
        self.code = code

    def __str__(self) -> str:
        where = f"Line {self.line}: " if self.line else ""
        return where + self.message

    def to_dict(self) -> dict:
        return {"message": self.message, "line": self.line, "code": self.code}


class News(NamedTuple):
    """A headline, as a trader reads it."""

    time: int                   # epoch seconds
    kind: str                   # news, earnings, sector_news, market_news, rates, jobs, inflation
    symbol: Optional[str]       # the company it is about, if it is about one
    sector: Optional[str]       # the sector it is about, if it is about one
    headline: str
    good: bool                  # whether prices rose on it
    big: bool                   # whether it was a major story
    before_open: bool
    surprise: Optional[float]   # earnings only: profit against the forecast, 0.05 = 5% above
    outlook: Optional[int]      # earnings only: 1 raised, 0 unchanged, -1 cut


class Coming(NamedTuple):
    """Something on the calendar."""

    days: int                   # trading days from now (0 = later today)
    kind: str                   # earnings, dividend, rates, jobs or inflation
    symbol: Optional[str]
    title: str
    before_open: bool
    amount: Optional[float] = None   # dividends: dollars per share, once declared


@dataclass
class Script:
    """A bot's source, checked and ready to run."""

    source: str
    name: str = "bot"
    code: object = None
    lines: list = field(default_factory=list)


def _line_of(error: BaseException) -> Optional[int]:
    """The last line of the bot's own script that an error passed through."""
    line = None
    for frame in traceback.extract_tb(error.__traceback__):
        if frame.filename == BOT_FILE:
            line = frame.lineno
    return line


def load_bot(source: str, name: str = "bot") -> Script:
    """Check a script's grammar.  Raises BotError if Python cannot read it."""
    lines = source.splitlines()
    try:
        code = compile(source, BOT_FILE, "exec")
    except SyntaxError as error:
        line = error.lineno
        text = lines[line - 1].strip() if line and 0 < line <= len(lines) else ""
        raise BotError(f"Python cannot read this: {error.msg}", line, text) from None
    return Script(source, name, code, lines)


class Context:
    """What a bot can see and do.  Passed to every function of a bot as `ctx`."""

    def __init__(self, runner: "BotRunner"):
        self._runner = runner
        self.memory: dict = {}        # anything the bot wants to remember between bars
        self.news: list = []          # headlines since the last bar

    # ------------------------------------------------------------------ time

    @property
    def date(self) -> _dt.date:
        """Today's date."""
        return self._runner.market.date

    @property
    def minute(self) -> int:
        """Minutes of trading so far today: 0 at the open, 390 at the close."""
        market = self._runner.market
        return min(market.minute, MINUTES)

    @property
    def time(self) -> str:
        """The time on the market's clock, such as "14:30"."""
        market = self._runner.market
        moment = _dt.datetime.fromtimestamp(market.time, _dt.timezone.utc)
        return f"{moment:%H:%M}"

    @property
    def day(self) -> int:
        """Trading days since the bot started."""
        return self._runner.market.day - self._runner.start_day

    @property
    def is_open(self) -> bool:
        return not self._runner.market.day_complete

    # ---------------------------------------------------------------- prices

    @property
    def tickers(self) -> list:
        """Every company that can be traded."""
        return list(self._runner.market.tickers)

    @property
    def index(self) -> str:
        """The symbol of the market index.  It has prices but cannot be traded."""
        return self._runner.market.index_symbol

    def company(self, ticker: str):
        """Name, sector and a line about what the company does."""
        return self._runner.market.company(ticker)

    def sector(self, ticker: str) -> str:
        return self._runner.market.company(ticker).sector

    def price(self, symbol: str) -> float:
        """The latest price."""
        return float(self._runner.market.price(symbol))

    def bars(self, symbol: str, count: int = 50, bar: Optional[str] = None) -> Bars:
        """The last `count` finished bars, oldest first, with .open .high .low
        .close .volume and .time as arrays.  `bar` defaults to the bot's own."""
        bar = bar or self._runner.bar
        if bar not in BARS:
            raise ValueError(f"unknown bar {bar!r}; use one of {', '.join(BARS)}")
        count = int(count)
        market = self._runner.market
        got = market.bars(symbol, bar, count=count + 1)
        if not market.day_complete and len(got):
            size = BARS[bar]
            forming = market.minute > 0 if size >= MINUTES else market.minute % size != 0
            if forming:
                got = _trim(got, len(got) - 1)        # leave out the bar still forming
        return _trim(got, count, from_end=True)

    def closes(self, symbol: str, count: int = 50, bar: Optional[str] = None) -> np.ndarray:
        """The closing prices of the last `count` finished bars, oldest first."""
        if (bar or self._runner.bar) == "1d":
            return self._runner.market.closes(symbol, count)
        return self.bars(symbol, count, bar).close

    def sma(self, symbol: str, count: int, bar: Optional[str] = None) -> float:
        """Simple moving average: the mean of the last `count` closes."""
        closes = self.closes(symbol, count, bar)
        return float(closes.mean()) if len(closes) else float("nan")

    def ema(self, symbol: str, count: int, bar: Optional[str] = None) -> float:
        """Moving average that weighs recent closes more."""
        closes = self.closes(symbol, count * 4, bar)
        if not len(closes):
            return float("nan")
        weight, value = 2.0 / (count + 1), float(closes[0])
        for close in closes[1:]:
            value += weight * (float(close) - value)
        return value

    def highest(self, symbol: str, count: int, bar: Optional[str] = None) -> float:
        """The highest price over the last `count` finished bars."""
        highs = self.bars(symbol, count, bar).high
        return float(highs.max()) if len(highs) else float("nan")

    def lowest(self, symbol: str, count: int, bar: Optional[str] = None) -> float:
        """The lowest price over the last `count` finished bars."""
        lows = self.bars(symbol, count, bar).low
        return float(lows.min()) if len(lows) else float("nan")

    def change(self, symbol: str, count: int = 1, bar: Optional[str] = None) -> float:
        """How far the close has moved over the last `count` bars: 0.02 = up 2%."""
        closes = self.closes(symbol, count + 1, bar)
        if len(closes) < 2:
            return 0.0
        return float(closes[-1] / closes[0] - 1.0)

    def rsi(self, symbol: str, count: int = 14, bar: Optional[str] = None) -> float:
        """Relative strength index, 0 to 100.  Low means it has been falling
        hard, high means it has been rising hard."""
        moves = np.diff(self.closes(symbol, count + 1, bar))
        if not len(moves):
            return 50.0
        gains, losses = moves.clip(min=0).sum(), -moves.clip(max=0).sum()
        if gains + losses == 0:
            return 50.0
        return float(100.0 * gains / (gains + losses))

    def volatility(self, symbol: str, count: int = 20, bar: Optional[str] = None) -> float:
        """How much the close typically moves from one bar to the next: 0.01 = 1%."""
        closes = self.closes(symbol, count + 1, bar)
        if len(closes) < 3:
            return 0.0
        return float(np.diff(np.log(closes)).std())

    # --------------------------------------------------------------- account

    @property
    def cash(self) -> float:
        """Cash not yet spent or set aside for an order that is waiting."""
        broker = self._runner.broker
        return float(broker.cash - sum(o.reserved for o in broker.open_orders))

    @property
    def equity(self) -> float:
        """What the whole account is worth: cash plus shares at today's prices."""
        return float(self._runner.broker.equity())

    def position(self, ticker: str) -> int:
        """How many shares of a stock the account holds (0 if none)."""
        return self._runner.broker.position(ticker)

    @property
    def positions(self) -> dict:
        """Everything held: {ticker: shares}."""
        return {s: p.qty for s, p in self._runner.broker.positions.items()}

    def avg_cost(self, ticker: str) -> float:
        """The average price paid for the shares held (0 if none)."""
        held = self._runner.broker.positions.get(ticker)
        return float(held.avg_cost) if held else 0.0

    def gain(self, ticker: str) -> float:
        """Profit on the shares held, against what was paid: 0.05 = up 5%."""
        cost = self.avg_cost(ticker)
        return self.price(ticker) / cost - 1.0 if cost else 0.0

    def value(self, ticker: str) -> float:
        """What the shares held of one stock are worth now."""
        return self.position(ticker) * self.price(ticker)

    @property
    def orders(self) -> list:
        """Orders that are still waiting to fill."""
        return self._runner.broker.open_orders

    # ---------------------------------------------------------------- orders

    def buy(self, ticker: str, shares, limit: Optional[float] = None,
            stop: Optional[float] = None, day_only: bool = False) -> Optional[Order]:
        """Buy shares.  With no price it is a market order, filled from the
        next bar.  `limit` buys only at that price or lower; `stop` buys once
        the price has risen to it."""
        return self._runner.order("buy", ticker, shares, limit, stop, day_only)

    def sell(self, ticker: str, shares=None, limit: Optional[float] = None,
             stop: Optional[float] = None, day_only: bool = False) -> Optional[Order]:
        """Sell shares: all of them unless a number is given.  `limit` sells
        only at that price or higher; `stop` sells once the price has fallen
        to it, which is how a stop-loss is made."""
        if shares is None:
            waiting = sum(o.qty for o in self._runner.broker.open_orders
                          if o.side == "sell" and o.symbol == ticker)
            shares = self.position(ticker) - waiting
            if shares <= 0:
                return None
        return self._runner.order("sell", ticker, shares, limit, stop, day_only)

    def buy_value(self, ticker: str, money: float) -> Optional[Order]:
        """Buy as many whole shares as `money` pays for."""
        money = min(float(money), self.cash * (1.0 - CUSHION))
        ask = self._runner.market.quote(ticker).ask
        return self.buy(ticker, math.floor(money / ask)) if money > 0 else None

    def target(self, ticker: str, share_of_account: float) -> Optional[Order]:
        """Buy or sell until this stock makes up a given share of the account:
        0.1 = a tenth of it, 0 = none.  Orders already waiting in the stock
        are cancelled first."""
        if not 0.0 <= share_of_account <= 1.0:
            raise ValueError("the share of the account must be between 0 and 1")
        self.cancel_all(ticker)
        price = self.price(ticker)
        wanted = math.floor(self.equity * share_of_account / price)
        change = wanted - self.position(ticker)
        if change > 0:
            ask = self._runner.market.quote(ticker).ask
            change = min(change, math.floor(self.cash * (1.0 - CUSHION) / ask))
            return self.buy(ticker, change) if change > 0 else None
        if change < 0:
            return self.sell(ticker, -change)
        return None

    def cancel(self, order) -> bool:
        """Cancel an order that is still waiting."""
        return self._runner.cancel(getattr(order, "id", order))

    def cancel_all(self, ticker: Optional[str] = None) -> int:
        """Cancel every waiting order, or every one in a single stock."""
        done = 0
        for order in self._runner.broker.open_orders:
            if ticker is None or order.symbol == ticker:
                done += bool(self._runner.cancel(order.id))
        return done

    # ----------------------------------------------------------- information

    def fundamentals(self, ticker: str):
        """What is publicly known about a company's profits: .eps (profit per
        share over the past year), .pe (price divided by it), .eps_growth,
        .last_report, .dividend (paid per share over a year) and
        .dividend_yield."""
        return self._runner.market.fundamentals(ticker)

    def dividend_yield(self, ticker: str) -> float:
        """A year of the company's dividends as a fraction of its share
        price: 0.03 = 3% a year.  0 if it pays none."""
        return float(self._runner.market.fundamentals(ticker).dividend_yield)

    def days_to_dividend(self, ticker: str) -> Optional[int]:
        """Trading days until the company next pays a dividend, or None if it
        pays none.  It goes to whoever holds the shares at the close of the
        day before.  An order placed at a close fills the next morning, so a
        daily bot that wants the dividend has to buy while this is 2 or more."""
        market = self._runner.market
        day = market.next_dividend(ticker)
        return None if day is None else day - market.day

    @property
    def interest_rate(self) -> float:
        """What cash in the account earns in a year: 0.03 = 3%.  It is the
        central bank's rate, and changes when the bank announces a change."""
        broker = self._runner.broker
        return float(self._runner.market.interest_rate * broker.cash_interest)

    def days_to_report(self, ticker: str) -> int:
        """Trading days until the company's next earnings report."""
        market = self._runner.market
        return market.next_report(ticker) - market.day

    def calendar(self, days: int = 10) -> list:
        """What is scheduled over the coming trading days, soonest first:
        earnings reports and economic announcements.  Only the dates are
        known, never the results."""
        market = self._runner.market
        return [Coming(item.day - market.day, item.kind, item.symbol, item.title,
                       item.minute < 0, item.amount) for item in market.calendar(days)]

    # ---------------------------------------------------------------- output

    def log(self, *things) -> None:
        """Write a line to the bot's output.  print() does the same."""
        self._runner.print(*things)


def _trim(bars: Bars, count: int, from_end: bool = False) -> Bars:
    cut = slice(max(len(bars) - count, 0), None) if from_end else slice(0, max(count, 0))
    return Bars(bars.symbol, bars.timeframe, bars.time[cut], bars.open[cut], bars.high[cut],
                bars.low[cut], bars.close[cut], bars.volume[cut])


def _news(event) -> News:
    detail = event.detail or {}
    earnings = event.kind == "earnings"
    return News(event.time, event.kind, event.symbol, event.sector, event.headline,
                event.impact > 0, abs(event.strength) >= headlines.STRONG, event.minute < 0,
                detail.get("surprise") if earnings else None,
                detail.get("outlook") if earnings else None)


class BotRunner:
    """Runs one bot against a market and an account.

    `place` and `cancel` let whoever owns the account see the bot's orders as
    they are made (the game records them, so a saved game can be replayed).
    """

    def __init__(self, script: Script, market: Market, broker: Broker, *,
                 place: Optional[Callable] = None, cancel: Optional[Callable] = None,
                 every_minute: bool = False, log_lines: int = LOG_LINES):
        self.script = script
        self.market = market
        self.broker = broker
        self.bar = "1d"
        self.bar_minutes = MINUTES
        self.start_day = market.day
        self.error: Optional[BotError] = None
        self.log: list = []           # (epoch seconds, text)
        self.log_dropped = 0
        self.rejected = 0
        self.bars_run = 0
        self.running = False
        self._place = place
        self._cancel = cancel
        self._every_minute = every_minute
        self._log_lines = log_lines
        self._events_seen = len(market.events)
        self._last_bar = None
        self._unsubscribe = None
        self._on_start = self._on_bar = None
        self.ctx = Context(self)

    # ------------------------------------------------------------- lifecycle

    def start(self) -> bool:
        """Read the script and run its on_start.  Returns False, with
        `error` set, if the script is broken."""
        space = {"__name__": "bot", "print": self.print}
        if not self._guard(lambda: exec(self.script.code, space)):      # noqa: S102
            return False
        on_bar = space.get("on_bar")
        if not callable(on_bar):
            self.error = BotError("The script needs a function called on_bar(ctx).")
            return False
        bar = space.get("BAR", "1d")
        if bar not in BARS:
            self.error = BotError(f"BAR is {bar!r}; it must be one of {', '.join(BARS)}.")
            return False
        self.bar, self.bar_minutes = bar, BARS[bar]
        self._on_bar, self._on_start = on_bar, space.get("on_start")
        self._last_bar = self._bar_key()
        self.running = True
        if callable(self._on_start) and not self._guard(lambda: self._on_start(self.ctx)):
            return False
        # A bot on intraday bars has to be shown every minute; a daily one is
        # happy to hear at each close, which lets quiet days pass in one go.
        busy = (lambda: self.running and self.bar_minutes < MINUTES) if self._every_minute \
            else (lambda: False)
        self._unsubscribe = self.market.subscribe(self._on_time, busy=busy)
        return True

    def stop(self) -> None:
        self.running = False
        if self._unsubscribe:
            self._unsubscribe()
            self._unsubscribe = None

    def _guard(self, action: Callable) -> bool:
        """Run a piece of the bot.  A mistake in it stops the bot, cleanly."""
        try:
            action()
            return True
        except BotError as error:
            self.error = error
        except Exception as error:            # noqa: BLE001  (a bot may raise anything)
            line = _line_of(error)
            lines = self.script.lines
            code = lines[line - 1].strip() if line and 0 < line <= len(lines) else ""
            self.error = BotError(f"{type(error).__name__}: {error}", line, code)
        self.stop()
        return False

    # ------------------------------------------------------------------ time

    def _bar_key(self):
        market = self.market
        if self.bar_minutes >= MINUTES:
            return market.day if market.day_complete else market.day - 1
        done = market.minute // self.bar_minutes if not market.day_complete \
            else -(-MINUTES // self.bar_minutes)
        return market.day * 1000 + done

    def _on_time(self, market: Market) -> None:
        if not self.running:
            return
        if not (market.day_complete or market.minute % self.bar_minutes == 0):
            return
        key = self._bar_key()
        if key == self._last_bar:
            return
        self._last_bar = key
        events = market.events
        # A dividend being paid is on the calendar, not in the news.
        self.ctx.news = [_news(e) for e in events[self._events_seen:] if e.kind != "dividend"]
        self._events_seen = len(events)
        self.bars_run += 1
        self._guard(lambda: self._on_bar(self.ctx))

    def step_bar(self) -> None:
        """Move the market on by one of the bot's bars (for backtests)."""
        market, size = self.market, self.bar_minutes
        if market.day_complete:
            market.step(min(size, MINUTES))
        else:
            market.step(min(size - market.minute % size, MINUTES - market.minute))

    # ---------------------------------------------------------------- orders

    def order(self, side: str, ticker: str, shares, limit, stop, day_only) -> Optional[Order]:
        try:
            shares = math.floor(float(shares))
        except (TypeError, ValueError):
            raise ValueError(f"the number of shares must be a number, not {shares!r}") from None
        if shares <= 0:
            return None                       # nothing to do: less than one share
        kind = "limit" if limit is not None else "stop" if stop is not None else "market"
        price = limit if limit is not None else stop
        tif = "day" if day_only else "gtc"
        if self._place:
            order = self._place(side, ticker, shares, kind, price, tif)
        else:
            place = self.broker.buy if side == "buy" else self.broker.sell
            order = place(ticker, shares, limit=limit, stop=stop, tif=tif)
        if order.status == "rejected":
            self.rejected += 1
            if self.rejected <= 5:
                self.print(f"Order turned down ({side} {shares} {ticker}): {order.reason}")
            elif self.rejected == 6:
                self.print("More orders were turned down; only the first five are listed.")
        return order

    def cancel(self, order_id: int) -> bool:
        if self._cancel:
            return bool(self._cancel(order_id))
        return self.broker.cancel(order_id)

    # ---------------------------------------------------------------- output

    def print(self, *things, sep: str = " ", end: str = "\n", **_ignored) -> None:
        text = sep.join(str(thing) for thing in things)
        for line in (text + ("" if end == "\n" else end)).split("\n"):
            if len(self.log) >= self._log_lines:
                self.log_dropped += 1
                continue
            if len(line) > LINE_LENGTH:
                line = line[:LINE_LENGTH] + "..."
            self.log.append((self.market.time, line))


# ------------------------------------------------------------------ backtests

@dataclass
class Result:
    """What a bot did in one test."""

    seed: int
    days: int                     # trading days asked for
    days_run: int                 # trading days completed
    cash: float
    bar: str
    curve: list                   # the broker's EquityPoint for every close
    stats: dict
    fills: list
    log: list
    log_dropped: int
    rejected: int
    error: Optional[BotError]
    stopped: str = ""             # why it ended early, if it did
    market: Optional[Market] = None
    broker: Optional[Broker] = None

    @property
    def ok(self) -> bool:
        return self.error is None and not self.stopped

    def summary(self) -> dict:
        """The headline figures, ready to be sent as JSON."""
        keys = ("total_return", "benchmark_return", "excess_return", "max_drawdown",
                "sharpe", "volatility", "orders_filled", "sells", "win_rate",
                "commissions", "exposure", "equity", "dividends", "interest")
        return {"seed": self.seed, "days": self.days, "days_run": self.days_run,
                "bar": self.bar, "cash": self.cash, "rejected": self.rejected,
                "stats": {k: float(self.stats.get(k, 0.0)) for k in keys},
                "error": self.error.to_dict() if self.error else None,
                "stopped": self.stopped}


def backtest(source, seed: int = 1, days: int = 126, cash: float = 100_000.0, *,
             name: str = "bot", progress: Optional[Callable[[int, int], None]] = None,
             time_limit: Optional[float] = None, config=None) -> Result:
    """Run a bot on market number `seed` for `days` trading days.

    `source` is the script's text (or a Script from load_bot).  The market
    has a year of history before the bot starts.  `progress(done, days)` is
    called after each day; `time_limit` stops a test that runs longer than
    that many seconds.  A broken script does not raise: the result carries
    the error.
    """
    days = max(1, int(days))
    market = Market(seed=int(seed), config=config) if config is not None else Market(seed=int(seed))
    broker = Broker(market, cash=cash)
    stopped = ""
    try:
        script = source if isinstance(source, Script) else load_bot(source, name)
    except BotError as error:
        return Result(int(seed), days, 0, cash, "1d", list(broker.equity_curve), _stats(broker),
                      [], [], 0, 0, error, market=market, broker=broker)
    runner = BotRunner(script, market, broker)
    first_day = market.day
    last_day = first_day + days
    began = _time.monotonic()
    if runner.start():
        seen = first_day
        while runner.running and not (market.day >= last_day and market.day_complete):
            runner.step_bar()
            if market.day_complete and market.day != seen:
                seen = market.day
                if progress:
                    progress(seen - first_day, days)
                if time_limit and _time.monotonic() - began > time_limit:
                    stopped = f"Stopped after {time_limit:.0f} seconds: the test was taking too long."
                    break
    runner.stop()
    broker.cancel_all()
    return Result(int(seed), days, market.day - first_day, cash, runner.bar,
                  list(broker.equity_curve), _stats(broker), list(broker.fills),
                  list(runner.log), runner.log_dropped, runner.rejected, runner.error,
                  stopped, market, broker)


def _stats(broker: Broker) -> dict:
    stats = broker.stats()
    curve = broker.equity_curve
    # The share of the account that was in shares, on an average day.
    invested = [1.0 - p.cash / p.equity for p in curve[1:] if p.equity > 0]
    stats["exposure"] = float(np.mean(invested)) if invested else 0.0
    stats.setdefault("benchmark_return", 0.0)
    stats.setdefault("excess_return", stats["total_return"])
    return stats


# -------------------------------------------------------------- command line

def _percent(value: float) -> str:
    return f"{value:+.1%}"


def main(argv: Optional[list] = None) -> int:
    import argparse
    import pathlib

    parser = argparse.ArgumentParser(
        prog="python -m marketsim",
        description="Test a trading bot on simulated markets.")
    parser.add_argument("script", help="the bot's Python file")
    parser.add_argument("--seed", type=int, default=1, help="which market to test on (default 1)")
    parser.add_argument("--days", type=int, default=252,
                        help="trading days to run; 252 is a year (default 252)")
    parser.add_argument("--cash", type=float, default=100_000.0, help="starting cash")
    parser.add_argument("--markets", type=int, default=1,
                        help="test on this many markets, numbered from --seed, and compare")
    args = parser.parse_args(argv)

    path = pathlib.Path(args.script)
    try:
        script = load_bot(path.read_text(encoding="utf-8"), path.stem)
    except OSError as error:
        print(f"Could not read {path}: {error}")
        return 2
    except BotError as error:
        print(error)
        return 1

    if args.markets <= 1:
        result = backtest(script, args.seed, args.days, args.cash)
        for moment, line in result.log:
            stamp = _dt.datetime.fromtimestamp(moment, _dt.timezone.utc)
            print(f"  {stamp:%d %b %Y %H:%M}  {line}")
        if result.error:
            print(f"\nThe bot stopped on day {result.days_run}. {result.error}")
            if result.error.code:
                print(f"    {result.error.code}")
        stats = result.stats
        print(f"\nMarket {result.seed}, {result.days_run} trading days, one bar = {result.bar}")
        print(f"  bot return        {_percent(stats['total_return']):>9}")
        print(f"  index return      {_percent(stats['benchmark_return']):>9}")
        print(f"  bot minus index   {_percent(stats['excess_return']):>9}")
        print(f"  worst drop        {_percent(stats['max_drawdown']):>9}")
        print(f"  trades            {stats['orders_filled']:>9}")
        print(f"  profitable sales  {stats['win_rate']:>9.0%}  of {stats['sells']}")
        print(f"  fees paid         {stats['commissions']:>9,.2f}")
        print(f"  dividends         {stats['dividends']:>9,.2f}")
        print(f"  interest on cash  {stats['interest']:>9,.2f}")
        print(f"  time invested     {stats['exposure']:>9.0%}")
        return 1 if result.error else 0

    print(f"{'market':>8} {'bot':>9} {'index':>9} {'bot - index':>12} {'worst drop':>11} {'trades':>7}")
    ahead, rows = 0, []
    for seed in range(args.seed, args.seed + args.markets):
        result = backtest(script, seed, args.days, args.cash)
        if result.error:
            print(f"The bot stopped in market {seed}. {result.error}")
            return 1
        stats = result.stats
        rows.append(stats)
        ahead += stats["excess_return"] > 0
        print(f"{seed:>8} {_percent(stats['total_return']):>9} {_percent(stats['benchmark_return']):>9} "
              f"{_percent(stats['excess_return']):>12} {_percent(stats['max_drawdown']):>11} "
              f"{stats['orders_filled']:>7}")
    mean = float(np.mean([s["excess_return"] for s in rows]))
    print(f"\nBeat the index in {ahead} of {len(rows)} markets; "
          f"on average it finished {_percent(mean)} against the index.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
