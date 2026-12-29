"""Trading bots: what a script can see, when it is called, and how a test of
one is run and reported."""

import pathlib
import textwrap

import numpy as np
import pytest

from marketsim import MINUTES, Broker, BotRunner, Market, backtest, load_bot
from marketsim.bots import LOG_LINES, main

BOTS = sorted((pathlib.Path(__file__).resolve().parent.parent / "examples" / "bots").glob("*.py"))


def bot(text: str) -> str:
    return textwrap.dedent(text).strip() + "\n"


SPY = bot("""
    seen = []

    def on_bar(ctx):
        seen.append((ctx.day, ctx.minute, ctx.price("ORBX"), list(ctx.closes("ORBX", 5))))
        ctx.memory["seen"] = seen
""")


def run_spy(script: str = SPY, **settings):
    """Run a bot and hand back what it left in ctx.memory, with the result."""
    script = load_bot(script)
    market = Market(seed=settings.pop("seed", 11))
    broker = Broker(market)
    runner = BotRunner(script, market, broker)
    assert runner.start(), runner.error
    for _ in range(settings.pop("bars", 10)):
        runner.step_bar()
    return runner, market, broker


def test_a_daily_bot_is_called_once_at_every_close():
    runner, market, _ = run_spy(bars=10)
    seen = runner.ctx.memory["seen"]
    assert [day for day, *_ in seen] == list(range(1, 11))
    assert all(minute == MINUTES for _, minute, *_ in seen)
    assert runner.error is None and runner.bars_run == 10


def test_a_bot_only_ever_sees_the_past():
    runner, market, _ = run_spy(bars=30)
    history = market.bars("ORBX", "1d").close
    first_day = market.day - 30
    for day, _, price, closes in runner.ctx.memory["seen"]:
        today = first_day + day
        assert price == history[today]                       # the latest price is that day's close
        assert closes == list(history[today - 4:today + 1])  # and nothing after it


def test_orders_fill_on_the_next_bar_not_the_one_decided_on():
    result = backtest(bot("""
        def on_bar(ctx):
            if ctx.day == 3:
                ctx.memory["decided_at"] = ctx.price("KSTN")
                ctx.buy("KSTN", 10)
    """), seed=4, days=6)
    assert result.ok and len(result.fills) == 1
    fill = result.fills[0]
    days = result.market.bars("KSTN", "1d")
    first = result.market.day - 6
    assert fill.day == first + 4 and fill.minute == 0        # the next morning's first minute
    assert fill.price == pytest.approx(days.open[first + 4], rel=0.01)
    assert fill.price != pytest.approx(days.close[first + 3], abs=1e-9)


def test_the_same_market_gives_the_same_result():
    source = BOTS[0].read_text(encoding="utf-8")
    a, b, c = (backtest(source, seed=s, days=40) for s in (3, 3, 4))
    assert a.stats == b.stats and [f.price for f in a.fills] == [f.price for f in b.fills]
    assert a.stats["total_return"] != c.stats["total_return"]


def test_each_run_starts_with_a_clean_slate():
    source = bot("""
        calls = []

        def on_bar(ctx):
            calls.append(ctx.day)
            ctx.memory["calls"] = len(calls)
            print(len(calls))
    """)
    script = load_bot(source)
    first, second = backtest(script, days=5), backtest(script, days=5)
    assert [text for _, text in first.log] == [text for _, text in second.log] == list("12345")


@pytest.mark.parametrize("bar, a_day, days", [("1m", 390, 1), ("15m", 26, 2), ("1h", 7, 2), ("1d", 1, 2)])
def test_bars_of_every_size(bar, a_day, days):
    result = backtest(bot(f"""
        BAR = "{bar}"
        def on_start(ctx):
            ctx.memory["at"] = []
        def on_bar(ctx):
            ctx.memory["at"].append(ctx.minute)
            last = ctx.bars("ORBX", 3)
            assert len(last) == 3 and last.time[-1] < ctx._runner.market.time
            print(ctx.time)
    """), seed=2, days=days)
    assert result.ok, result.error
    assert result.bar == bar and len(result.log) == days * a_day
    assert result.log[-1][1] == "16:00"


def test_a_live_bot_keeps_to_its_bars_however_time_is_moved():
    for size, step in ((15, 7), (60, 1), (15, 200)):
        market = Market(seed=6)
        broker = Broker(market)
        script = load_bot(bot(f"""
            BAR = "{'15m' if size == 15 else '1h'}"
            def on_start(ctx):
                ctx.memory["at"] = []
            def on_bar(ctx):
                ctx.memory["at"].append((ctx.day, ctx.minute))
        """))
        runner = BotRunner(script, market, broker, every_minute=True)
        assert runner.start()
        while market.day < runner.start_day + 2 or not market.day_complete:
            market.step(step)
        runner.stop()
        marks = [m for m in range(size, MINUTES, size)] + [MINUTES]
        seen = [at for at in runner.ctx.memory["at"] if at[0] <= 2]
        assert seen == [(day, minute) for day in (1, 2) for minute in marks]

    # A daily bot does not slow the game down: a quiet day still passes in two
    # strides (its first minute, then the rest), not 390.
    market = Market(seed=6)
    runner = BotRunner(load_bot(SPY), market, Broker(market), every_minute=True)
    assert runner.start()
    calls = []
    market.subscribe(lambda m: calls.append(m.minute), busy=lambda: False)
    market.step_day(3)
    assert calls == [1, MINUTES] * 3 and runner.bars_run == 3


def test_helpers_for_sizing_orders():
    result = backtest(bot("""
        def on_bar(ctx):
            if ctx.day == 1:
                ctx.target("ORBX", 0.25)
                ctx.buy_value("KSTN", 10_000)
                ctx.buy("MRDN", 12.9)                 # part shares are rounded down
                assert ctx.buy("PAYR", 0.4) is None   # less than one share: nothing to do
            if ctx.day == 3:
                ctx.memory["orbx"] = ctx.value("ORBX") / ctx.equity
                ctx.memory["kstn"] = ctx.value("KSTN")
                ctx.memory["mrdn"] = ctx.position("MRDN")
                ctx.target("ORBX", 0.10)
                ctx.sell("KSTN")
                ctx.sell("MRDN", 2)
            if ctx.day == 5:
                ctx.memory["after"] = (ctx.value("ORBX") / ctx.equity, ctx.position("KSTN"), ctx.position("MRDN"))
                assert ctx.sell("KSTN") is None       # nothing left to sell
                assert set(ctx.positions) == {"ORBX", "MRDN"}
                assert ctx.gain("MRDN") == ctx.price("MRDN") / ctx.avg_cost("MRDN") - 1
    """), seed=9, days=5)
    assert result.ok, result.error
    assert result.rejected == 0 and result.stats["orders_filled"] == 6
    held = {p.symbol: p.qty for p in result.broker.positions.values()}
    assert held["MRDN"] == 10 and "KSTN" not in held
    orbx = held["ORBX"] * result.market.price("ORBX") / result.broker.equity()
    assert 0.08 < orbx < 0.12


def test_an_order_the_account_cannot_pay_for_is_reported_not_fatal():
    result = backtest(bot("""
        def on_bar(ctx):
            ctx.buy("ORBX", 1_000_000)
            ctx.sell("KSTN", 5)
    """), days=6)
    assert result.ok and result.rejected == 12 and not result.fills
    lines = [text for _, text in result.log]
    assert len(lines) == 6 and "not enough cash" in lines[0] and "not enough shares" in lines[1]
    assert "only the first five" in lines[-1]


def test_news_reaches_a_bot_once_and_as_a_trader_would_read_it():
    result = backtest(bot("""
        def on_start(ctx):
            ctx.memory["news"] = []
        def on_bar(ctx):
            for item in ctx.news:
                assert (item.surprise is None) == (item.kind != "earnings")
                print(item.time, item.headline)
    """), seed=3, days=40)
    assert result.ok, result.error
    first = result.market.day - 40
    recent = [e for e in result.market.events if e.day > first]
    # A dividend being paid is on the calendar; it is not a headline to react to.
    happened = [(e.time, e.headline) for e in recent if e.kind != "dividend"]
    assert [tuple(text.split(" ", 1)) for _, text in result.log] == [(str(t), h) for t, h in happened]
    assert len(happened) > 10 and any(e.kind == "earnings" for e in recent)
    assert any(e.kind == "dividend" for e in recent)


def test_a_bot_can_see_dividends_coming_and_collects_them():
    result = backtest(bot("""
        def on_start(ctx):
            assert ctx.dividend_yield("QBIT") == 0 and ctx.days_to_dividend("QBIT") is None
            assert 0.005 < ctx.dividend_yield("KSTN") < 0.08
            assert ctx.fundamentals("KSTN").dividend > 0
            assert 0.0025 <= ctx.interest_rate <= 0.08
            ctx.buy("KSTN", 100)
        def on_bar(ctx):
            days = ctx.days_to_dividend("KSTN")
            listed = [c for c in ctx.calendar(12) if c.kind == "dividend" and c.symbol == "KSTN"]
            if days <= 12:
                assert [c.days for c in listed] == [days]
                assert (listed[0].amount is not None) == (days <= 10)
            print(days, round(ctx.cash, 2))
    """), seed=3, days=45)
    assert result.ok, result.error
    broker = result.broker
    paid = [entry for entry in broker.income if entry.kind == "dividend"]
    assert len(paid) == 1 and paid[0].symbol == "KSTN" and paid[0].qty == 100
    assert result.stats["dividends"] == pytest.approx(paid[0].amount) and result.stats["interest"] > 0
    assert result.summary()["stats"]["dividends"] == pytest.approx(paid[0].amount)
    # The countdown reached 1 on the last close to own the shares by, then started again.
    countdown = [int(text.split()[0]) for _, text in result.log]
    assert 1 in countdown and countdown[countdown.index(1) + 1] > 50


def test_the_calendar_and_company_facts():
    result = backtest(bot("""
        def on_bar(ctx):
            coming = ctx.calendar(30)
            assert coming and all(item.days >= 0 for item in coming)
            reports = {item.symbol: item.days for item in coming if item.kind == "earnings"}
            for ticker, days in reports.items():
                assert ctx.days_to_report(ticker) == days
            facts = ctx.fundamentals("KSTN")
            assert facts.pe > 0 and ctx.sector("KSTN") == "Financials"
            assert ctx.index not in ctx.tickers and len(ctx.tickers) == 15
            assert ctx.sma("KSTN", 5) == ctx.closes("KSTN", 5).mean()
            assert ctx.lowest("KSTN", 5) <= ctx.price("KSTN") <= ctx.highest("KSTN", 5)
            assert 0 <= ctx.rsi("KSTN") <= 100 and ctx.volatility("KSTN") > 0
            assert ctx.change("KSTN", 3) == ctx.closes("KSTN", 4)[-1] / ctx.closes("KSTN", 4)[0] - 1
    """), seed=5, days=20)
    assert result.ok, result.error


@pytest.mark.parametrize("source, line, says", [
    ("def on_bar(ctx)\n    pass\n", 1, "Python cannot read this"),
    ("def on_bar(ctx):\n    x = 1\n    ctx.buy(ORBX, 10)\n", 3, "NameError"),
    ("import nothing_like_this\ndef on_bar(ctx):\n    pass\n", 1, "ModuleNotFoundError"),
    ("def helper(ctx):\n    return 1 / 0\n\ndef on_bar(ctx):\n    helper(ctx)\n", 2, "ZeroDivisionError"),
    ("def on_start(ctx):\n    ctx.price('NOPE')\ndef on_bar(ctx):\n    pass\n", 2, "NOPE"),
    ("x = 1\n", None, "on_bar"),
    ("BAR = '2h'\ndef on_bar(ctx):\n    pass\n", None, "BAR"),
    ("def on_bar(ctx):\n    ctx.buy('ORBX', 'lots')\n", 2, "number of shares"),
])
def test_a_broken_script_is_explained_not_raised(source, line, says):
    result = backtest(source, days=5)
    assert not result.ok and result.error.line == line
    assert says in str(result.error)
    if line:
        assert result.error.code == source.splitlines()[line - 1].strip()
        assert str(result.error).startswith(f"Line {line}: ")
    assert result.summary()["error"]["message"] == result.error.message


def test_a_bot_that_breaks_part_way_keeps_what_it_did():
    result = backtest(bot("""
        def on_bar(ctx):
            ctx.buy("ORBX", 1)
            if ctx.day == 4:
                raise RuntimeError("enough")
    """), days=30)
    assert result.days_run == 4 and len(result.fills) == 3 and len(result.curve) == 5
    assert "enough" in result.error.message and result.error.line == 4


def test_output_is_kept_but_not_without_limit():
    result = backtest(bot("""
        def on_bar(ctx):
            for n in range(100):
                print("line", n, sep="-")
            ctx.log("x" * 1000)
    """), days=8)
    assert len(result.log) == LOG_LINES and result.log_dropped == 8 * 101 - LOG_LINES
    assert result.log[0][1] == "line-0" and max(len(text) for _, text in result.log) < 410


def test_a_test_that_takes_too_long_is_stopped():
    result = backtest(bot("""
        import time
        def on_bar(ctx):
            time.sleep(0.05)
    """), days=200, time_limit=0.3)
    assert not result.ok and "too long" in result.stopped and 2 < result.days_run < 40


def test_progress_is_reported_day_by_day():
    seen = []
    backtest(SPY, days=7, progress=lambda done, days: seen.append((done, days)))
    assert seen == [(n, 7) for n in range(1, 8)]


def test_the_report_adds_up():
    result = backtest(BOTS[0].read_text(encoding="utf-8"), seed=8, days=60)
    summary, stats = result.summary(), result.stats
    assert summary["days_run"] == 60 and len(result.curve) == 61
    assert stats["excess_return"] == pytest.approx(stats["total_return"] - stats["benchmark_return"])
    assert stats["equity"] == pytest.approx(result.cash * (1 + stats["total_return"]))
    assert 0 <= stats["exposure"] <= 1
    assert set(summary["stats"]) >= {"total_return", "max_drawdown", "win_rate", "exposure"}
    assert not result.broker.open_orders                   # nothing is left waiting at the end


@pytest.mark.parametrize("path", BOTS, ids=lambda p: p.stem)
def test_every_starter_bot_runs(path):
    result = backtest(path.read_text(encoding="utf-8"), seed=21, days=45)
    assert result.ok, result.error
    assert result.rejected == 0 and result.days_run == 45
    if path.stem != "earnings_watcher":                     # which needs a report to come along
        assert result.fills


def test_the_command_line(capsys, tmp_path):
    assert main([str(BOTS[0]), "--days", "20", "--seed", "3"]) == 0
    assert "index return" in capsys.readouterr().out
    assert main([str(BOTS[0]), "--days", "20", "--markets", "3"]) == 0
    assert "of 3 markets" in capsys.readouterr().out
    broken = tmp_path / "broken.py"
    broken.write_text("def on_bar(ctx):\n    oops\n", encoding="utf-8")
    assert main([str(broken), "--days", "5"]) == 1
    assert "Line 2" in capsys.readouterr().out
