"""The bot tester behind the page's Bots view."""

import json
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "web"))

import lab  # noqa: E402

BOTS = pathlib.Path(__file__).resolve().parent.parent / "examples" / "bots"
TREND = (BOTS / "trend_follower.py").read_text(encoding="utf-8")


def call(command, progress=None, **args):
    return json.loads(lab.call(command, json.dumps(args), progress))


@pytest.fixture(scope="module")
def tested():
    seen = []
    result = call("run", lambda done, total: seen.append((done, total)),
                  source=TREND, seed=12, days=90, cash=50_000, name="Trend follower")
    return result, seen


def test_a_test_reports_everything_the_page_draws(tested):
    result, seen = tested
    assert result["error"] is None and result["stopped"] == ""
    assert result["seed"] == 12 and result["days_run"] == 90 and result["bar"] == "1d"
    assert len(result["curve"]) == 91 and result["curve"][0]["equity"] == 50_000
    times = [point["time"] for point in result["curve"]]
    assert times == sorted(times) and len(set(times)) == len(times)
    assert result["fills"] and result["fills_total"] == len(result["fills"])
    assert {"symbol", "side", "qty", "price", "commission", "time", "pnl"} == set(result["fills"][0])
    assert seen[-1] == (90, 90) and len(seen) == 30


def test_profit_by_stock_adds_up_to_the_account(tested):
    result, _ = tested
    earned = sum(row["profit"] for row in result["traded"])
    stats = result["stats"]
    assert stats["interest"] > 0 and stats["dividends"] >= 0
    assert earned + stats["interest"] == pytest.approx(stats["equity"] - 50_000, abs=0.01)
    assert sum(row.get("dividends", 0) for row in result["traded"]) == pytest.approx(stats["dividends"])
    assert sum(row["trades"] for row in result["traded"]) == result["fills_total"]
    assert all(row["name"] for row in result["traded"])
    assert result["traded"] == sorted(result["traded"], key=lambda row: -row["trades"])


def test_the_chart_of_a_traded_stock(tested):
    result, _ = tested
    symbol = result["traded"][0]["symbol"]
    chart = call("chart", symbol=symbol)
    assert chart["symbol"] == symbol and len(chart["t"]) == 90 + lab.HISTORY + 1
    assert chart["t"][-90] == chart["start"]
    assert chart["t"] == sorted(chart["t"])
    assert chart["trades"] and all(t["time"] in chart["t"] and t["time"] >= chart["start"]
                                   for t in chart["trades"])
    shares = sum(f["qty"] for f in result["fills"] if f["symbol"] == symbol)
    assert sum(t["qty"] for t in chart["trades"]) == shares
    for trade in chart["trades"]:
        day = chart["t"].index(trade["time"])
        assert chart["l"][day] * 0.99 <= trade["price"] <= chart["h"][day] * 1.01


def test_brief_results_for_comparing_markets():
    result = call("run", source=TREND, seed=13, days=30, brief=True)
    assert set(result) == {"seed", "days", "days_run", "bar", "cash", "rejected",
                           "stats", "error", "stopped"}
    assert result["stats"]["excess_return"] == pytest.approx(
        result["stats"]["total_return"] - result["stats"]["benchmark_return"])


def test_a_broken_bot_comes_back_as_a_result():
    result = call("run", source="def on_bar(ctx):\n    ctx.buy(ORBX, 1)\n", days=10)
    assert result["error"] == {"message": "NameError: name 'ORBX' is not defined",
                               "line": 2, "code": "ctx.buy(ORBX, 1)"}
    assert result["days_run"] == 1 and result["fills"] == [] and result["traded"] == []
    assert call("ready") == {"ok": True}
    with pytest.raises(ValueError):
        call("nothing")
