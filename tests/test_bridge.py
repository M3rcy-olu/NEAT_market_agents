import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "web"))

import bridge  # noqa: E402
from marketsim import ENGINE_VERSION, MINUTES  # noqa: E402

NEWS_KEYS = {"time", "kind", "symbol", "sector", "up", "big", "mark", "early", "text"}


def call(command, **args):
    return json.loads(bridge.call(command, json.dumps(args)))


@pytest.fixture
def started():
    return call("start", seed=5, cash=50_000)


def test_start_describes_the_market(started):
    info, state = started["info"], started["state"]
    assert info["seed"] == 5 and info["start_cash"] == 50_000
    assert len(info["symbols"]) == 16 and info["symbols"][-1] == info["index"]
    assert len(info["companies"]) == 15
    assert len(state["last"]) == len(state["prev"]) == 16
    assert state["clock"]["open"] is False and state["clock"]["days_played"] == 0
    assert state["account"]["equity"] == state["account"]["cash"] == 50_000
    assert len(state["spark"]) == 16 and len(state["spark"][0]) == 30
    assert state["curve"] and state["stats"]["periods"] == 0
    assert state["news"] and all(set(n) - {"note"} == NEWS_KEYS for n in state["news"])
    assert all(n["text"] and "{" not in n["text"] for n in state["news"])
    assert sorted(info["sectors"]) == sorted({c["sector"] for c in info["companies"]})


def test_chart_loads_then_streams_only_new_bars(started):
    loaded = call("set_chart", symbol="ORBX", timeframe="1m")
    chart = loaded["chart"]
    assert chart["reload"] and len(chart["t"]) == 3 * MINUTES
    assert len(chart["t"]) == len(chart["o"]) == len(chart["v"])
    assert loaded["profile"]["name"] == "Orbex Devices"
    assert loaded["profile"]["low52"] <= chart["c"][-1] <= loaded["profile"]["high52"]

    state = call("advance", minutes=1)          # the next day opens
    delta = state["chart"]
    assert not delta["reload"]
    # the old last bar again (unchanged) plus the one new bar
    assert delta["t"][0] == chart["t"][-1] and len(delta["t"]) == 2
    assert delta["t"][-1] > chart["t"][-1]
    assert state["clock"]["open"] and state["clock"]["minute"] == 1
    assert state["focus"]["bid"] < state["focus"]["ask"]

    state = call("advance", minutes=5)
    assert len(state["chart"]["t"]) == 6        # the previous bar plus five new
    state = call("advance", minutes=60)         # a big jump reloads the chart
    assert state["chart"]["reload"]

    daily = call("set_chart", symbol="SMX", timeframe="1d")
    assert daily["chart"]["t"][-1] % 86400 == 0
    assert "bid" not in daily["focus"]
    with pytest.raises(ValueError):
        call("set_chart", symbol="ORBX", timeframe="2h")


def test_orders_fill_and_show_up_everywhere(started):
    call("set_chart", symbol="KSTN", timeframe="5m")
    placed = call("place_order", side="buy", symbol="KSTN", qty=10)
    assert placed["ok"] and placed["order"]["status"] == "open"

    state = call("advance", minutes=1)
    assert [f["symbol"] for f in state["fills"]] == ["KSTN"]
    assert state["positions"] == [
        {"symbol": "KSTN", "qty": 10, "avg_cost": state["fills"][0]["price"]}]
    assert state["orders"][-1]["status"] == "filled"
    assert state["account"]["cash"] < 50_000
    assert state["fills"][0]["time"] == state["chart"]["t"][-1]   # on the bar it filled in
    assert state["stats"]["orders_filled"] == 1                   # results follow every trade

    again = call("advance", minutes=1)
    assert again["fills"] == [] and "orders" not in again        # nothing new to report
    assert "stats" not in again

    reloaded = call("set_chart", symbol="KSTN", timeframe="5m")
    assert len(reloaded["chart"]["trades"]) == 1


def test_bad_orders_come_back_as_messages_not_crashes(started):
    too_big = call("place_order", side="buy", symbol="HELX", qty=100_000)
    assert not too_big["ok"] and "not enough cash" in too_big["error"]
    assert not call("place_order", side="sell", symbol="ORBX", qty=1)["ok"]
    assert not call("place_order", side="buy", symbol="ORBX", qty=0)["ok"]
    assert not call("place_order", side="buy", symbol="ORBX", qty=1, type="limit")["ok"]
    assert not call("place_order", side="hold", symbol="ORBX", qty=1)["ok"]
    with pytest.raises(ValueError):
        call("fly_to_the_moon")


def test_clock_shortcuts(started):
    state = call("next_day")
    assert state["clock"]["days_played"] == 1 and not state["clock"]["open"]
    assert len(state["curve"]) == 1 and state["stats"]["periods"] == 1
    call("advance", minutes=10)
    state = call("to_close")
    assert state["clock"]["days_played"] == 2 and state["clock"]["minute"] == MINUTES
    state = call("next_day", days=5)
    assert state["clock"]["days_played"] == 7


def test_day_profit_is_measured_from_the_previous_close(started):
    call("place_order", side="buy", symbol="QBIT", qty=50)
    call("next_day")
    state = call("advance", minutes=30)
    account = state["account"]
    assert account["day_base"] != account["start_cash"]
    # yesterday's closing value is the base for today's profit
    yesterday = call("state", full=True)["curve"][-1]["equity"]
    assert account["day_base"] == pytest.approx(yesterday)


def test_a_saved_session_replays_to_the_same_account(started):
    call("place_order", side="buy", symbol="ORBX", qty=20)
    call("advance", minutes=45)
    stop = call("place_order", side="sell", symbol="ORBX", qty=20, type="stop", price=1.0)
    call("place_order", side="buy", symbol="VLTA", qty=5, type="limit", price=1.0, tif="day")
    call("place_order", side="buy", symbol="HELX", qty=10**7)      # rejected
    call("next_day", days=3)
    call("cancel_order", id=stop["order"]["id"])
    call("place_order", side="sell", symbol="ORBX", qty=5)
    call("advance", minutes=17)
    before = call("state", full=True)
    saved = call("save")
    assert len(saved["actions"]) == 6

    again = call("start", seed=999, cash=1, saved=saved)
    assert again["restored"] and again["info"]["seed"] == 5
    after = again["state"]
    for key in ("clock", "last", "account", "positions", "orders", "fills", "curve"):
        assert after[key] == before[key], key
    assert call("save") == saved


def test_a_broken_save_starts_a_fresh_game():
    result = call("start", seed=3, cash=1000, saved={"v": 99})
    assert result["restore_failed"] and not result["restored"]
    assert result["info"]["seed"] == 3


def test_a_save_from_an_older_market_is_not_replayed(started):
    saved = call("save")
    assert saved["engine"] == ENGINE_VERSION
    for stale in ({**saved, "engine": ENGINE_VERSION - 1}, {**saved, "v": 1},
                  {k: v for k, v in saved.items() if k != "engine"}):
        result = call("start", seed=5, cash=50_000, saved=stale)
        assert result["restore_failed"] and result["outdated"] and not result["restored"]
    assert not call("start", seed=5, cash=50_000, saved=saved)["outdated"]


def test_company_facts_come_with_the_chart(started):
    loaded = call("set_chart", symbol="KSTN", timeframe="1d")
    profile = loaded["profile"]
    assert profile["about"].startswith("A large bank")
    assert profile["eps"] > 0 and -1 < profile["eps_growth"] < 3
    assert 0.002 < profile["typical_day_move"] < 0.05
    reports = profile["reports"]
    assert 1 <= len(reports) <= 8 and reports == sorted(reports, key=lambda r: -r["time"])
    report = reports[0]
    assert report["quarter"].startswith("Q") and report["time"] < started["state"]["clock"]["time"]
    assert report["surprise"] == pytest.approx(report["eps"] / report["estimate"] - 1)
    upcoming = profile["next_report"]
    assert upcoming["days"] > 0 and upcoming["time"] > started["state"]["clock"]["time"]

    index = call("set_chart", symbol="SMX", timeframe="1d")["profile"]
    assert "eps" not in index and index["typical_day_move"] > 0


def test_the_calendar_and_company_facts_follow_the_days(started):
    calendar = started["state"]["calendar"]
    assert calendar and [c["time"] for c in calendar] == sorted(c["time"] for c in calendar)
    assert all(c["days"] >= 1 for c in calendar)              # the market is closed: nothing today
    assert {c["kind"] for c in calendar} <= {"earnings", "rates", "jobs", "inflation"}
    report = next(c for c in calendar if c["kind"] == "earnings")
    assert report["early"] and report["symbol"] in report["title"] or "reports" in report["title"]

    loaded = call("set_chart", symbol=report["symbol"], timeframe="1d")
    assert loaded["profile"]["next_report"] == {"time": report["time"], "days": report["days"]}
    before = loaded["profile"]["eps"]

    state = call("advance", minutes=5)                         # a new day: both are sent again
    assert state["calendar"][0]["days"] >= 0 and "profile" in state
    again = call("advance", minutes=5)
    assert "profile" not in again

    state = call("next_day", days=report["days"])              # past the report
    told = [n for n in call("state", full=True)["news"]
            if n["kind"] == "earnings" and n["symbol"] == report["symbol"]]
    assert told and told[-1]["note"].startswith("Q") and "a share" in told[-1]["note"]
    assert told[-1]["early"] and told[-1]["mark"]
    profile = state["profile"]
    assert profile["symbol"] == report["symbol"] and profile["eps"] != before
    assert profile["reports"][0]["time"] == report["time"]
    assert not any(c["symbol"] == report["symbol"] and c["time"] == report["time"]
                   for c in state["calendar"])
    marks = call("set_chart", symbol=report["symbol"], timeframe="1d")["chart"]["news"]
    assert any(n["kind"] == "earnings" and n["time"] == report["time"] for n in marks)


def test_a_rate_decision_leaves_the_calendar_once_it_is_announced():
    call("start", seed=5, cash=50_000)
    calendar = call("state", full=True)["calendar"]
    decision = next(c for c in calendar if c["kind"] == "rates")
    assert not decision["early"] and decision["time"] % 86400 == 14 * 3600
    if decision["days"] > 1:
        call("next_day", days=decision["days"] - 1)            # the evening before
    state = call("advance", minutes=200)                       # 12:50 on the day
    assert state["calendar"][0]["days"] == 0
    assert any(c["kind"] == "rates" and c["days"] == 0 for c in state["calendar"])
    state = call("advance", minutes=75)                        # 14:05
    assert not any(c["kind"] == "rates" and c["days"] == 0 for c in state["calendar"])
    assert [n["kind"] for n in state["news"] if n["kind"] == "rates"] == ["rates"]


def test_charts_only_mark_the_news_that_concerns_them(started):
    call("next_day", days=60)
    feed = call("state", full=True)["news"]
    for symbol in ("ORBX", "SMX"):
        marks = call("set_chart", symbol=symbol, timeframe="1d")["chart"]["news"]
        assert marks
        for item in marks:
            assert item["mark"]
            if symbol == "SMX":
                assert item["symbol"] is None and item["sector"] is None
            else:
                assert item["symbol"] in (None, "ORBX") and item["sector"] in (None, "Technology")
    assert any(not n["mark"] for n in feed)        # small market-wide items stay off the charts


# ------------------------------------------------------------- bots in a game

DAILY_BOT = """
def on_start(ctx):
    print("ready")

def on_bar(ctx):
    if ctx.day == 1:
        ctx.buy("ORBX", 10)
        ctx.buy("KSTN", 5, limit=round(ctx.price("KSTN") * 0.99, 2))
    if ctx.day == 3:
        ctx.cancel_all()
        ctx.sell("ORBX")
    print("day", ctx.day)
"""


def test_a_bot_trades_in_the_game_and_its_orders_are_saved(started):
    begun = call("bot_start", source=DAILY_BOT, name="My bot")
    assert begun["ok"] and begun["state"]["bot"]["running"]
    assert begun["state"]["bot"]["log"][0]["text"] == "ready"

    state = call("next_day", days=5)
    bot = state["bot"]
    assert bot["name"] == "My bot" and bot["bars"] == 5 and bot["bar"] == "1d"
    assert [line["text"] for line in bot["log"]] == [f"day {n}" for n in range(1, 6)]
    assert bot["error"] is None and bot["orders"] == 3
    assert "ORBX" not in {p["symbol"] for p in state["positions"]}    # bought, then sold
    assert len(state["fills"]) >= 2

    # Only new lines of output are sent each time.
    assert call("next_day")["bot"]["log"] == [{"time": bot["log"][-1]["time"] + 86400,
                                              "text": "day 6"}]

    # The bot's orders were noted like the player's, so the game replays
    # without the bot and ends up in the same place.
    saved, before = call("save"), call("state", full=True)
    assert [a["do"] for a in saved["actions"]] in (["order", "order", "cancel", "order"],
                                                   ["order", "order", "order"])
    again = call("start", seed=5, cash=50_000, saved=saved)
    assert again["restored"] and again["state"]["bot"] is None
    assert again["state"]["account"] == before["account"]
    assert again["state"]["fills"] == before["fills"]


def test_a_bot_on_short_bars_is_called_on_time_however_the_clock_moves(started):
    source = """
BAR = "15m"
def on_bar(ctx):
    print(ctx.time)
    if ctx.minute == 30:
        ctx.buy("ORBX", 3)
"""
    assert call("bot_start", source=source)["ok"]
    lines = []
    for minutes in (1, 20, 44, 120, 300):
        lines += [line["text"] for line in call("advance", minutes=minutes)["bot"]["log"]]
    assert lines[:5] == ["09:45", "10:00", "10:15", "10:30", "10:45"]
    assert lines[25] == "16:00" and len(lines) == 26 + 6
    state = call("state", full=True)
    assert state["positions"][0]["qty"] == 6
    assert [f["time"] % 86400 for f in state["fills"]] == [10 * 3600, 10 * 3600]


def test_a_bot_that_breaks_stops_and_says_why(started):
    broken = call("bot_start", source="def on_bar(ctx)\n    pass\n")
    assert not broken["ok"] and broken["error"]["line"] == 1

    source = "def on_bar(ctx):\n    if ctx.day == 2:\n        ctx.buy('ORBX', 1 / 0)\n"
    assert call("bot_start", source=source)["ok"]
    state = call("next_day", days=4)
    assert state["bot"]["running"] is False and state["bot"]["bars"] == 2
    assert state["bot"]["error"]["line"] == 3 and "ZeroDivisionError" in state["bot"]["error"]["message"]
    assert state["clock"]["days_played"] == 4            # the game itself carries on


def test_stopping_a_bot_and_starting_another(started):
    assert call("bot_start", source=DAILY_BOT, name="One")["ok"]
    call("next_day")
    stopped = call("bot_stop")
    assert stopped["state"]["bot"]["running"] is False
    assert call("next_day")["bot"]["bars"] == 1          # no longer called
    assert call("bot_start", source=DAILY_BOT, name="Two")["state"]["bot"]["name"] == "Two"
    assert call("next_day")["bot"]["bars"] == 1
    assert call("start", seed=6)["state"]["bot"] is None  # a new game has no bot



def test_dividends_and_interest_reach_the_page(started):
    assert started["state"]["income"] == []
    account = started["state"]["account"]
    assert account["dividends"] == 0 and account["interest"] == 0 and 0.0025 <= account["rate"] <= 0.08

    profile = call("set_chart", symbol="KSTN", timeframe="1d")["profile"]
    dividend = profile["dividend"]
    assert dividend["yearly"] > 0 and dividend["yield"] == pytest.approx(
        dividend["yearly"] / started["state"]["last"][started["info"]["symbols"].index("KSTN")])
    coming = dividend["next"]
    assert coming["days"] > 0 and coming["hold_by"] < coming["time"] and coming["amount"] > 0
    assert call("set_chart", symbol="QBIT", timeframe="1d")["profile"]["dividend"] == {
        "yearly": 0.0, "yield": 0.0, "next": None}
    assert "dividend" not in call("set_chart", symbol="SMX", timeframe="1d")["profile"]
    call("set_chart", symbol="KSTN", timeframe="1d")

    assert call("place_order", side="buy", symbol="KSTN", qty=40)["ok"]
    state = call("next_day")
    assert state["account"]["interest"] > 0
    assert [(i["kind"], i["month"]) for i in state["income"]] == [("interest", "2024-12")]

    listed = None
    for _ in range(coming["days"] - 2):                # to the close of the day before
        state = call("next_day")
        listed = next((item for item in state.get("calendar", [])
                       if item["kind"] == "dividend" and item["symbol"] == "KSTN"), listed)
    # On the calendar ahead of time, with the amount and the last close to own it by.
    assert listed and listed["hold_by"] == coming["hold_by"] and listed["early"]
    assert f"${coming['amount']:.2f} a share" in listed["title"]

    state = call("advance", minutes=1)                 # the morning it is paid
    paid = [i for i in state["income"] if i["kind"] == "dividend"]
    assert paid == [{"kind": "dividend", "amount": pytest.approx(40 * coming["amount"]),
                     "time": coming["time"], "symbol": "KSTN", "qty": 40,
                     "per_share": coming["amount"]}]
    assert state["account"]["dividends"] == pytest.approx(paid[0]["amount"])
    story = next(n for n in state["news"] if n["kind"] == "dividend" and n["symbol"] == "KSTN")
    assert story["up"] is None and story["mark"] and "You were paid $" in story["note"]
    assert "for your 40 shares" in story["note"]
    marks = call("set_chart", symbol="KSTN", timeframe="1d")["chart"]["news"]
    assert any(n["kind"] == "dividend" for n in marks)

    # A saved game replays to the same cash, dividends and interest included.
    before = call("next_day")["account"]
    saved = call("save")
    again = call("start", seed=saved["seed"], cash=saved["cash"], saved=saved)
    assert again["restored"]
    for key in ("cash", "equity", "dividends", "interest"):
        assert again["state"]["account"][key] == pytest.approx(before[key])
    assert again["state"]["stats"]["dividends"] == pytest.approx(before["dividends"])
    assert len(again["state"]["income"]) >= 3
