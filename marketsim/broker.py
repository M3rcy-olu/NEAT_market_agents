"""A brokerage account attached to a Market.

    broker = Broker(market, cash=100_000)
    broker.buy("ORBX", 10)                  # market order
    broker.buy("ORBX", 10, limit=340.00)    # only at $340.00 or less
    broker.sell("ORBX", 10, stop=320.00)    # sell if it falls to $320.00
    market.step()                           # orders can fill as time passes

The one rule that matters: an order never fills at the price that was on
screen when it was placed.  It waits for the next minute bar, and fills from
that bar's prices.  After the close, that means the next day's open, gap
included.

Costs:
  * the spread: you buy at the ask and sell at the bid;
  * slippage: market and stop orders move the price against you, more so
    when the order is large compared with the stock's normal daily volume;
  * commission per share, with a minimum per order.

Income:
  * dividends: when a company pays one, the account gets it for every share
    it held at the close of the day before;
  * interest: cash earns the central bank's interest rate, added after each
    close.

Short selling and borrowing are not supported: you can only spend cash you
have and sell shares you hold.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .engine import TRADING_DAYS, Market
from .metrics import performance


@dataclass
class Order:
    id: int
    symbol: str
    side: str                 # "buy" or "sell"
    qty: int
    type: str                 # "market", "limit" or "stop"
    limit_price: Optional[float] = None
    stop_price: Optional[float] = None
    tif: str = "gtc"          # "gtc" = until cancelled, "day" = expires at the close
    status: str = "open"      # open, filled, cancelled, rejected, expired
    reason: str = ""          # why it was rejected
    tick: int = 0             # market.tick when it was placed
    time: int = 0             # epoch seconds when it was placed
    fill_price: Optional[float] = None
    fill_time: Optional[int] = None
    commission: float = 0.0
    reserved: float = 0.0     # cash set aside for an open buy order

    @property
    def is_open(self) -> bool:
        return self.status == "open"


@dataclass(frozen=True)
class Fill:
    order_id: int
    symbol: str
    side: str
    qty: int
    price: float
    commission: float
    day: int
    minute: int
    time: int
    realized_pnl: float       # profit on the shares sold, before commission


@dataclass
class Income:
    """Money the account was paid: one dividend, or a month's interest."""

    kind: str                 # "dividend" or "interest"
    amount: float
    day: int                  # the day it arrived (interest: the latest day counted)
    time: int
    symbol: Optional[str] = None    # dividends: the company that paid
    qty: int = 0                    # dividends: shares it was paid on
    per_share: float = 0.0
    month: str = ""                 # interest: the calendar month, such as "2025-01"


@dataclass
class Position:
    symbol: str
    qty: int
    avg_cost: float           # average price paid per share


@dataclass(frozen=True)
class EquityPoint:
    day: int
    time: int
    equity: float
    cash: float
    index: float


class Broker:
    def __init__(self, market: Market, cash: float = 100_000.0, *,
                 commission_per_share: float = 0.005,
                 commission_min: float = 1.0,
                 slippage: float = 1.0,
                 cash_interest: float = 1.0):
        if cash < 0:
            raise ValueError("starting cash cannot be negative")
        self.market = market
        self.starting_cash = float(cash)
        self.cash = float(cash)
        self.commission_per_share = commission_per_share
        self.commission_min = commission_min
        self.slippage = slippage      # 0 turns slippage off, 1 is realistic
        # The share of the central bank's rate paid on cash (0 = no interest).
        self.cash_interest = cash_interest
        self.positions: dict = {}     # symbol -> Position
        self.orders: list = []        # every order ever placed
        self.fills: list = []
        self.realized_pnl = 0.0
        self.commissions = 0.0
        self.dividends = 0.0          # dividends received so far
        self.interest = 0.0           # interest earned on cash so far
        self.income: list = []        # each dividend, and each month's interest
        self.dividends_by_symbol: dict = {}
        self._dividend_day = market.day     # the last day whose dividends were handled
        self._interest_line: Optional[Income] = None
        self._open: list = []
        self._next_id = 1
        # One point per finished trading day, after a starting point.
        self.equity_curve: list = [self._equity_point()]
        self._recorded_day = market.day if market.day_complete else -2
        self._unsubscribe = market.subscribe(self._on_bars, busy=self._busy, watch=self._watch)

    def close(self) -> None:
        """Detach from the market.  Open orders are cancelled."""
        self.cancel_all()
        self._unsubscribe()

    # ---------------------------------------------------------------- orders

    def buy(self, symbol: str, qty: int, *, limit: Optional[float] = None,
            stop: Optional[float] = None, tif: str = "gtc") -> Order:
        return self._submit("buy", symbol, qty, limit, stop, tif)

    def sell(self, symbol: str, qty: int, *, limit: Optional[float] = None,
             stop: Optional[float] = None, tif: str = "gtc") -> Order:
        return self._submit("sell", symbol, qty, limit, stop, tif)

    def cancel(self, order_id: int) -> bool:
        """Cancel an open order.  Returns False if it was not open."""
        for order in self._open:
            if order.id == order_id:
                order.status = "cancelled"
                self._open.remove(order)
                return True
        return False

    def cancel_all(self) -> int:
        cancelled = len(self._open)
        for order in self._open:
            order.status = "cancelled"
        self._open.clear()
        return cancelled

    @property
    def open_orders(self) -> list:
        return list(self._open)

    def _submit(self, side, symbol, qty, limit, stop, tif) -> Order:
        if isinstance(qty, bool) or int(qty) != qty or qty <= 0:
            raise ValueError("quantity must be a whole number of shares above zero")
        if limit is not None and stop is not None:
            raise ValueError("give a limit price or a stop price, not both")
        for name, value in (("limit", limit), ("stop", stop)):
            if value is not None and not (value > 0 and math.isfinite(value)):
                raise ValueError(f"{name} price must be a positive number")
        if tif not in ("gtc", "day"):
            raise ValueError("tif must be 'gtc' or 'day'")

        market = self.market
        kind = "limit" if limit is not None else "stop" if stop is not None else "market"
        order = Order(id=self._next_id, symbol=symbol, side=side, qty=int(qty),
                      type=kind, limit_price=limit, stop_price=stop, tif=tif,
                      tick=market.tick, time=market.time)
        self._next_id += 1
        self.orders.append(order)

        if symbol not in market.companies:
            what = "the index cannot be traded" if symbol == market.index_symbol \
                else f"unknown symbol {symbol!r}"
            return self._reject(order, what)

        if side == "buy":
            reference = limit if limit is not None else stop if stop is not None \
                else market.quote(symbol).ask
            need = order.qty * reference + self._commission(order.qty)
            available = self.cash - sum(o.reserved for o in self._open)
            if need > available + 1e-9:
                return self._reject(
                    order, f"not enough cash: this needs about ${need:,.2f} "
                           f"and ${max(available, 0):,.2f} is available")
            order.reserved = need
        else:
            held = self.position(symbol)
            committed = sum(o.qty for o in self._open
                            if o.side == "sell" and o.symbol == symbol)
            if order.qty > held - committed:
                return self._reject(
                    order, f"not enough shares: you hold {held} {symbol}"
                           + (f", with {committed} already in open sell orders"
                              if committed else ""))
        self._open.append(order)
        return order

    def _reject(self, order: Order, reason: str) -> Order:
        order.status = "rejected"
        order.reason = reason
        if order in self._open:
            self._open.remove(order)
        return order

    # ----------------------------------------------------------------- fills

    def _busy(self) -> bool:
        # A market order fills from the very next minute, so that minute has
        # to be shown on its own.
        return any(order.type == "market" for order in self._open)

    def _watch(self) -> list:
        # Limit and stop orders only need the minutes in which the price gets
        # as far as they are waiting for; the quiet ones in between can pass
        # in one go.  (symbol, at or below, at or above)
        levels = []
        for order in self._open:
            if order.type == "limit":
                levels.append((order.symbol, order.limit_price, None) if order.side == "buy"
                              else (order.symbol, None, order.limit_price))
            elif order.type == "stop":
                levels.append((order.symbol, None, order.stop_price) if order.side == "buy"
                              else (order.symbol, order.stop_price, None))
        return levels

    def _on_bars(self, market: Market) -> None:
        tick = market.tick
        if market.day != self._dividend_day:
            # The first prices of a new day.  Dividends paid this morning go
            # to the shares held at yesterday's close, which is what the
            # account still holds: nothing has filled yet today.
            self._dividend_day = market.day
            self._collect_dividends()
        for order in list(self._open):
            # Only orders placed before this bar appeared may fill from it.
            if order.tick < tick:
                self._try_fill(order)
        if market.day_complete:
            for order in list(self._open):
                if order.tif == "day" and order.tick < tick:
                    order.status = "expired"
                    self._open.remove(order)
            if market.day != self._recorded_day:
                self._recorded_day = market.day
                self._earn_interest()
                self.equity_curve.append(self._equity_point())

    def _collect_dividends(self) -> None:
        market = self.market
        if not self.positions:
            return
        for symbol, per_share in market.dividends_today().items():
            held = self.position(symbol)
            if held <= 0:
                continue
            amount = round(held * per_share, 2)
            self.cash += amount
            self.dividends += amount
            self.dividends_by_symbol[symbol] = self.dividends_by_symbol.get(symbol, 0.0) + amount
            self.income.append(Income("dividend", amount, market.day, market.time - 60 * market.minute,
                                      symbol=symbol, qty=held, per_share=per_share))

    def _earn_interest(self) -> None:
        """One day's interest on the cash in the account, added at the close."""
        market = self.market
        amount = self.cash * market.interest_rate * self.cash_interest / TRADING_DAYS
        if amount <= 0:
            return
        self.cash += amount
        self.interest += amount
        month = f"{market.date:%Y-%m}"
        line = self._interest_line          # one line per calendar month
        if line is not None and line.month == month:
            line.amount += amount
            line.day, line.time = market.day, market.time
        else:
            self._interest_line = Income("interest", amount, market.day, market.time, month=month)
            self.income.append(self._interest_line)

    def _try_fill(self, order: Order) -> None:
        market = self.market
        bar = market.last_bar(order.symbol)
        half = market.half_spread(order.symbol, bar.open)
        price = None
        if order.side == "buy":
            if order.type == "market":
                price = (bar.open + half) * (1 + self._slippage(order.symbol, order.qty))
            elif order.type == "limit":
                if bar.open + half <= order.limit_price:
                    price = bar.open + half           # opened below the limit
                elif bar.low + half <= order.limit_price:
                    price = order.limit_price
            else:  # stop: buy once the price rises to the stop
                if bar.open >= order.stop_price:      # gapped through it
                    price = (bar.open + half) * (1 + self._slippage(order.symbol, order.qty))
                elif bar.high >= order.stop_price:
                    price = (order.stop_price + half) * (1 + self._slippage(order.symbol, order.qty))
        else:
            if order.type == "market":
                price = (bar.open - half) * (1 - self._slippage(order.symbol, order.qty))
            elif order.type == "limit":
                if bar.open - half >= order.limit_price:
                    price = bar.open - half
                elif bar.high - half >= order.limit_price:
                    price = order.limit_price
            else:  # stop: sell once the price falls to the stop
                if bar.open <= order.stop_price:
                    price = (bar.open - half) * (1 - self._slippage(order.symbol, order.qty))
                elif bar.low <= order.stop_price:
                    price = (order.stop_price - half) * (1 - self._slippage(order.symbol, order.qty))
        if price is not None:
            self._execute(order, max(round(price, 4), 0.0001))

    def _execute(self, order: Order, price: float) -> None:
        market = self.market
        fee = self._commission(order.qty)
        realized = 0.0
        if order.side == "buy":
            cost = price * order.qty + fee
            if cost > self.cash + 1e-9:
                self._reject(order, f"not enough cash when it came to fill: "
                                    f"needed ${cost:,.2f}, had ${self.cash:,.2f}")
                return
            self.cash -= cost
            pos = self.positions.get(order.symbol)
            if pos is None:
                self.positions[order.symbol] = Position(order.symbol, order.qty, price)
            else:
                total = pos.qty + order.qty
                pos.avg_cost = (pos.avg_cost * pos.qty + price * order.qty) / total
                pos.qty = total
        else:
            pos = self.positions[order.symbol]
            realized = (price - pos.avg_cost) * order.qty
            self.cash += price * order.qty - fee
            pos.qty -= order.qty
            if pos.qty == 0:
                del self.positions[order.symbol]
        self.realized_pnl += realized
        self.commissions += fee
        order.status = "filled"
        order.fill_price = price
        order.fill_time = market.time
        order.commission = fee
        order.reserved = 0.0
        self._open.remove(order)
        self.fills.append(Fill(order.id, order.symbol, order.side, order.qty, price,
                               fee, market.day, market.minute - 1, market.time, realized))

    def _commission(self, qty: int) -> float:
        fee = self.commission_per_share * qty
        return round(max(fee, self.commission_min), 2) if fee > 0 or self.commission_min > 0 else 0.0

    def _slippage(self, symbol: str, qty: int) -> float:
        """Fraction the price moves against a market order of this size."""
        if self.slippage <= 0:
            return 0.0
        market = self.market
        share_of_day = qty / max(market.avg_volume(symbol), 1.0)
        return self.slippage * market.daily_vol(symbol) * math.sqrt(share_of_day)

    # --------------------------------------------------------------- account

    def position(self, symbol: str) -> int:
        """Shares held of `symbol` (0 if none)."""
        pos = self.positions.get(symbol)
        return pos.qty if pos else 0

    def market_value(self) -> float:
        return sum(p.qty * self.market.price(s) for s, p in self.positions.items())

    def equity(self) -> float:
        """What the account is worth now: cash plus shares at the last price."""
        return self.cash + self.market_value()

    def unrealized_pnl(self) -> float:
        return sum(p.qty * (self.market.price(s) - p.avg_cost)
                   for s, p in self.positions.items())

    def _equity_point(self) -> EquityPoint:
        market = self.market
        return EquityPoint(market.day, market.time, self.equity(), self.cash,
                           market.price(market.index_symbol))

    def stats(self) -> dict:
        """Performance since the account was opened, measured on daily closes."""
        curve = self.equity_curve
        out = performance([p.equity for p in curve], [p.index for p in curve],
                          risk_free=self.market.config.risk_free)
        sells = [f for f in self.fills if f.side == "sell"]
        out.update(
            equity=self.equity(),
            cash=self.cash,
            realized_pnl=self.realized_pnl,
            unrealized_pnl=self.unrealized_pnl(),
            commissions=self.commissions,
            dividends=self.dividends,
            interest=self.interest,
            orders_filled=len(self.fills),
            sells=len(sells),
            winning_sells=sum(1 for f in sells if f.realized_pnl > 0),
            win_rate=(sum(1 for f in sells if f.realized_pnl > 0) / len(sells)
                      if sells else 0.0),
        )
        return out
