import pytest

from marketsim import MINUTES, Broker, Market
from marketsim.metrics import max_drawdown, performance


def open_account(seed=2, cash=100_000.0, **kwargs):
    market = Market(seed=seed, warmup_days=5)
    return market, Broker(market, cash, **kwargs)


def test_market_order_fills_on_the_next_bar_not_at_the_price_seen():
    market, broker = open_account()
    market.step(10)
    order = broker.buy("ORBX", 10)
    assert order.is_open and broker.position("ORBX") == 0   # nothing yet

    market.step()
    bar = market.last_bar("ORBX")
    assert order.status == "filled"
    assert order.fill_price > bar.open                      # paid the ask, plus slippage
    assert broker.position("ORBX") == 10
    assert broker.cash == pytest.approx(100_000 - 10 * order.fill_price - 1.0)
    fill = broker.fills[0]
    assert (fill.day, fill.minute) == (market.day, market.minute - 1)


def test_order_placed_after_the_close_gets_tomorrows_open():
    market, broker = open_account(slippage=0)
    assert market.day_complete
    yesterday_close = market.price("VLTA")
    order = broker.buy("VLTA", 5)
    market.step_day()
    todays_open = market.bars("VLTA", "1d").open[-1]
    assert todays_open != yesterday_close
    assert order.fill_price == pytest.approx(
        todays_open + market.half_spread("VLTA", todays_open), abs=1e-4)


def test_buying_and_selling_at_once_loses_the_spread_and_fees():
    market, broker = open_account(slippage=0)
    market.step(30)
    broker.buy("TDWU", 100)
    market.step()
    broker.sell("TDWU", 100)
    market.step()
    buy, sell = broker.fills
    quote_gap = 2 * market.half_spread("TDWU")
    assert broker.realized_pnl == pytest.approx((sell.price - buy.price) * 100)
    assert broker.commissions == pytest.approx(2.0)
    assert broker.equity() < 100_000 - 2.0 + 100 * (sell.price - buy.price) + 1e-6
    assert quote_gap > 0


def run_resting_orders(side, kind, factor, seed):
    """Place one resting order per stock, then step minute by minute and
    check each order fills on the first bar that reaches its price, and
    not a bar sooner.  Returns the orders that filled."""
    market, broker = open_account(seed=seed, cash=10_000_000)
    if side == "sell":
        for ticker in market.tickers:
            broker.buy(ticker, 10)
    market.step(5)
    orders = {}
    for ticker in market.tickers:
        level = round(market.price(ticker) * factor, 2)
        place = broker.buy if side == "buy" else broker.sell
        orders[ticker] = place(ticker, 10, **{kind: level})
    filled = []
    for _ in range(3 * MINUTES):
        market.step()
        for ticker, order in list(orders.items()):
            bar = market.last_bar(ticker)
            half = market.half_spread(ticker, bar.open)
            level = order.limit_price if kind == "limit" else order.stop_price
            reached = {
                ("buy", "limit"): bar.low + half <= level,
                ("sell", "limit"): bar.high - half >= level,
                ("buy", "stop"): bar.high >= level,
                ("sell", "stop"): bar.low <= level,
            }[side, kind]
            assert (order.status == "filled") == reached, (ticker, order, bar)
            if reached:
                filled.append(order)
                del orders[ticker]
    assert len(filled) >= 3          # enough of them to make the check meaningful
    return filled


def test_limit_buy_waits_for_its_price():
    for order in run_resting_orders("buy", "limit", 0.997, seed=4):
        assert order.fill_price <= order.limit_price


def test_limit_sell_waits_for_its_price():
    for order in run_resting_orders("sell", "limit", 1.003, seed=6):
        assert order.fill_price >= order.limit_price


def test_stop_sell_triggers_when_the_price_falls():
    # sold below the stop: a triggered stop pays the spread and slippage
    for order in run_resting_orders("sell", "stop", 0.997, seed=8):
        assert order.fill_price < order.stop_price


def test_stop_buy_triggers_when_the_price_rises():
    for order in run_resting_orders("buy", "stop", 1.003, seed=9):
        assert order.fill_price > order.stop_price


def test_limit_far_from_the_market_stays_open():
    market, broker = open_account()
    market.step(5)
    order = broker.buy("ORBX", 10, limit=round(market.price("ORBX") * 0.5, 2))
    market.step_day(5)
    assert order.is_open and broker.position("ORBX") == 0


def test_limit_above_the_market_fills_at_the_market_not_the_limit():
    market, broker = open_account(slippage=0)
    market.step(5)
    order = broker.buy("ORBX", 10, limit=round(market.price("ORBX") * 1.05, 2))
    market.step()
    bar = market.last_bar("ORBX")
    assert order.status == "filled"
    assert order.fill_price == pytest.approx(bar.open + market.half_spread("ORBX", bar.open))
    assert order.fill_price < order.limit_price


def test_day_orders_expire_at_the_close():
    market, broker = open_account()
    market.step(10)
    price = market.price("ORBX")
    day_order = broker.buy("ORBX", 1, limit=round(price * 0.5, 2), tif="day")
    keeper = broker.buy("ORBX", 1, limit=round(price * 0.5, 2))
    market.step_day()
    assert day_order.status == "expired"
    assert keeper.is_open

    # placed after the close, a day order gets the whole next session
    overnight = broker.buy("ORBX", 1, limit=round(price * 0.5, 2), tif="day")
    market.step(MINUTES - 1)
    assert overnight.is_open
    market.step()
    assert overnight.status == "expired"


def test_cannot_spend_cash_you_do_not_have():
    market, broker = open_account(cash=1_000)
    price = market.price("ORBX")
    order = broker.buy("ORBX", int(2_000 / price) + 1)
    assert order.status == "rejected" and "not enough cash" in order.reason
    assert broker.open_orders == []

    # open buy orders hold cash back from later ones
    limit = round(price * 0.5, 2)
    qty = int(900 / limit)
    assert broker.buy("ORBX", qty, limit=limit).is_open
    assert broker.buy("ORBX", qty, limit=limit).status == "rejected"


def test_cannot_sell_shares_you_do_not_hold():
    market, broker = open_account()
    assert broker.sell("ORBX", 1).status == "rejected"
    broker.buy("ORBX", 10)
    market.step()
    first = broker.sell("ORBX", 6, limit=round(market.price("ORBX") * 2, 2))
    assert first.is_open
    second = broker.sell("ORBX", 6)
    assert second.status == "rejected" and "open sell orders" in second.reason
    assert broker.sell("ORBX", 4).is_open


def test_index_and_unknown_symbols_are_rejected():
    market, broker = open_account()
    assert broker.buy(market.index_symbol, 1).status == "rejected"
    assert broker.buy("NOPE", 1).status == "rejected"


@pytest.mark.parametrize("kwargs", [
    dict(qty=0), dict(qty=-5), dict(qty=1.5), dict(qty=1, limit=10, stop=10),
    dict(qty=1, limit=-1), dict(qty=1, tif="forever"),
])
def test_malformed_orders_raise(kwargs):
    market, broker = open_account()
    with pytest.raises(ValueError):
        broker.buy("ORBX", **kwargs)


def test_cancel():
    market, broker = open_account()
    order = broker.buy("ORBX", 1, limit=1.00)
    assert broker.cancel(order.id) is True
    assert order.status == "cancelled"
    assert broker.cancel(order.id) is False
    market.step_day()
    assert broker.position("ORBX") == 0


def test_the_books_always_balance():
    market, broker = open_account(seed=10)
    tickers = market.tickers
    for step in range(60):
        ticker = tickers[step % len(tickers)]
        if step % 3 == 2 and broker.position(ticker):
            broker.sell(ticker, broker.position(ticker))
        else:
            broker.buy(ticker, 3 + step % 7)
        other = tickers[(step * 7) % len(tickers)]
        if broker.position(other) > 2:
            broker.sell(other, 2)
        market.step(37)

    assert len(broker.fills) > 60
    held = sum(p.qty * market.price(s) for s, p in broker.positions.items())
    assert broker.equity() == pytest.approx(broker.cash + held)
    cost_basis = sum(p.qty * p.avg_cost for p in broker.positions.values())
    income = broker.dividends + broker.interest
    assert broker.interest > 0
    assert income == pytest.approx(sum(entry.amount for entry in broker.income))
    assert broker.cash + cost_basis == pytest.approx(
        broker.starting_cash + broker.realized_pnl - broker.commissions + income)
    assert broker.equity() - broker.starting_cash == pytest.approx(
        broker.realized_pnl + broker.unrealized_pnl() - broker.commissions + income)
    assert all(p.qty > 0 for p in broker.positions.values())
    assert broker.cash >= 0


def test_commission_has_a_minimum_and_can_be_switched_off():
    market, broker = open_account(cash=10_000_000)
    broker.buy("TDWU", 10)
    broker.buy("TDWU", 1_000)
    market.step()
    assert [f.commission for f in broker.fills] == [1.0, 5.0]

    free = Broker(market, commission_per_share=0, commission_min=0)
    free.buy("TDWU", 10)
    market.step()
    assert free.fills[0].commission == 0.0


def test_bigger_orders_get_worse_prices():
    market = Market(seed=2, warmup_days=5)
    small = Broker(market, cash=1e12)
    large = Broker(market, cash=1e12)
    no_slip = Broker(market, cash=1e12, slippage=0)
    small.buy("ORBX", 10)
    large.buy("ORBX", 5_000_000)
    no_slip.buy("ORBX", 5_000_000)
    market.step()
    assert no_slip.fills[0].price < small.fills[0].price < large.fills[0].price
    assert large.fills[0].price / no_slip.fills[0].price - 1 > 0.001


def test_equity_curve_has_one_point_per_day():
    market, broker = open_account()
    broker.buy("ORBX", 10)
    market.step_day(10)
    assert len(broker.equity_curve) == 11
    assert [p.day for p in broker.equity_curve] == list(range(4, 15))
    stats = broker.stats()
    assert stats["periods"] == 10
    assert stats["equity"] == pytest.approx(broker.equity())
    index = market.bars(market.index_symbol, "1d").close
    assert stats["benchmark_return"] == pytest.approx(index[-1] / index[-11] - 1)


def test_account_opened_mid_day_still_records_that_days_close():
    market = Market(seed=2, warmup_days=5)
    market.step(100)
    broker = Broker(market)
    market.step_day(2)
    assert [p.day for p in broker.equity_curve] == [5, 5, 6]


def test_buy_and_hold_earns_exactly_the_price_change():
    market, broker = open_account(slippage=0, cash_interest=0)
    broker.buy("QBIT", 7)                   # a company that pays no dividend
    market.step_day(20)
    fill = broker.fills[0]
    assert broker.dividends == 0 and broker.interest == 0 and broker.income == []
    assert broker.equity() == pytest.approx(
        100_000 - fill.commission + 7 * (market.price("QBIT") - fill.price))


def test_cash_earns_the_central_banks_rate_after_each_close():
    market, broker = open_account()
    rate = market.interest_rate
    assert 0.0025 <= rate <= 0.08
    market.step(100)
    assert broker.cash == 100_000           # nothing until the close
    market.step_day()
    assert broker.cash == pytest.approx(100_000 * (1 + rate / 252))
    assert broker.equity_curve[-1].equity == pytest.approx(broker.cash)

    market.step_day(60)
    assert broker.interest == pytest.approx(broker.cash - 100_000)
    assert 100_000 * 0.0025 * 61 / 252 < broker.interest < 100_000 * 0.08 * 61 / 252
    # One line a month, in order, and nothing else.
    months = [entry.month for entry in broker.income]
    assert all(entry.kind == "interest" for entry in broker.income)
    assert months == sorted(set(months)) and 3 <= len(months) <= 4

    _, plain = open_account(cash_interest=0)
    plain.market.step_day(5)
    assert plain.cash == 100_000 and plain.interest == 0


def test_a_dividend_goes_to_whoever_held_the_shares_at_the_close_before():
    market = Market(seed=4)
    pays = market.next_dividend("KSTN")
    assert pays is not None and market.next_dividend("QBIT") is None
    holder = Broker(market, cash_interest=0)
    late = Broker(market, cash_interest=0)
    seller = Broker(market, cash_interest=0)
    holder.buy("KSTN", 50)
    seller.buy("KSTN", 20)
    market.step_day(pays - 1 - market.day)   # the close of the day before
    assert market.day == pays - 1 and market.day_complete
    assert holder.dividends == 0
    late.buy("KSTN", 50)                     # fills at tomorrow's open: too late
    seller.sell("KSTN", 20)                  # also fills at the open: still paid
    close = market.price("KSTN")
    market.step(1)

    per_share = market.dividends_today()["KSTN"]
    assert per_share > 0 and round(per_share, 2) == per_share
    assert per_share == market.reports("KSTN")[-1].dividend
    assert holder.dividends == pytest.approx(50 * per_share)
    assert seller.dividends == pytest.approx(20 * per_share) and seller.position("KSTN") == 0
    assert late.dividends == 0 and late.position("KSTN") == 50
    entry = holder.income[-1]
    assert (entry.kind, entry.symbol, entry.qty, entry.per_share) == ("dividend", "KSTN", 50, per_share)
    assert entry.day == pays and holder.dividends_by_symbol == {"KSTN": entry.amount}
    # The company is worth that much less: the price opens about that much lower.
    opened = market.bars("KSTN", "1d", count=1).open[-1]
    assert opened < close and abs((close - opened) - per_share) < 0.05 * close

    market.step_day(3)                       # and it is paid once only
    assert holder.dividends == pytest.approx(50 * per_share)
    assert holder.equity() == pytest.approx(
        100_000 + holder.dividends + holder.unrealized_pnl() - holder.commissions)


def test_fast_forward_gives_the_same_trades_as_minute_stepping():
    def run(minute_by_minute):
        market = Market(seed=14, warmup_days=5)
        broker = Broker(market)
        if minute_by_minute:
            market.subscribe(lambda m: None)       # always busy
        for day in range(30):
            ticker = market.tickers[day % 5]
            if broker.position(ticker):
                broker.sell(ticker, broker.position(ticker), tif="day")
            else:
                broker.buy(ticker, 20)
            if day % 4 == 0:
                broker.buy("KSTN", 5, limit=round(market.price("KSTN") * 0.99, 2))
            market.step_day()
        return broker

    fast, slow = run(False), run(True)
    assert len(fast.fills) > 30
    assert fast.fills == slow.fills
    assert fast.equity_curve == slow.equity_curve


def test_performance_numbers():
    flat = performance([100, 100, 100])
    assert flat["total_return"] == 0 and flat["sharpe"] == 0 and flat["max_drawdown"] == 0

    stats = performance([100, 110, 99, 120.0], benchmark=[10, 11, 9.9, 12.0])
    assert stats["total_return"] == pytest.approx(0.20)
    assert stats["max_drawdown"] == pytest.approx(-0.10)
    assert stats["best_period"] == pytest.approx(120 / 99 - 1)
    assert stats["worst_period"] == pytest.approx(-0.10)
    assert stats["benchmark_return"] == pytest.approx(0.20)
    assert stats["excess_return"] == pytest.approx(0.0)
    assert stats["beta"] == pytest.approx(1.0)
    assert stats["annual_return"] > stats["total_return"]   # 3 days annualised

    assert max_drawdown([100, 50, 200, 150]) == pytest.approx(-0.5)
    assert performance([100])["periods"] == 0
    with pytest.raises(ValueError):
        performance([1, 2, 3], benchmark=[1, 2])


def test_waiting_orders_fill_the_same_however_fast_time_passes():
    """Quiet minutes pass in one go while limit and stop orders wait.  That
    must change nothing: same fills, at the same minute, at the same price."""

    def play(minute_by_minute: bool):
        market = Market(seed=14, warmup_days=30)
        broker = Broker(market, 100_000.0)
        strides = []
        market.subscribe(lambda m: strides.append(m.tick),
                         busy=None if minute_by_minute else (lambda: False))
        for ticker in ("ORBX", "KSTN", "MRDN", "QBIT"):
            price = market.price(ticker)
            broker.buy(ticker, 20)
            broker.buy(ticker, 10, limit=round(price * 0.985, 2))
            broker.buy(ticker, 10, stop=round(price * 1.02, 2), tif="day")
        market.step_day(2)
        for ticker in ("ORBX", "KSTN", "MRDN", "QBIT"):
            price = market.price(ticker)
            broker.sell(ticker, 10, limit=round(price * 1.01, 2))
            broker.sell(ticker, 10, stop=round(price * 0.985, 2))
        market.step_day(12)
        fills = [(f.order_id, f.day, f.minute, f.price) for f in broker.fills]
        return fills, [o.status for o in broker.orders], broker.equity(), len(strides)

    slow, fast = play(True), play(False)
    assert slow[:3] == fast[:3]
    assert len(slow[0]) > 8 and "expired" in slow[1]
    assert slow[3] == 14 * 390 and fast[3] < 150
