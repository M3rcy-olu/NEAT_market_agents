"""Earnings watcher

Read the news.  When a company reports profits well above what was expected
and does not cut its outlook, buy it and hold for three weeks.

In this market, as in real ones, a price often keeps drifting the same way
for a while after an earnings surprise.  This bot tries to ride that.
"""

SURPRISE = 0.04    # profit at least 4% above the forecast
HOLD = 15          # trading days to hold
SIZE = 0.12        # each holding is about 12% of the account


def on_start(ctx):
    ctx.memory["sell_on"] = {}               # ticker -> the day to sell it


def on_bar(ctx):
    sell_on = ctx.memory["sell_on"]

    for item in ctx.news:                    # headlines since the last bar
        if item.kind != "earnings":
            continue
        if item.surprise >= SURPRISE and item.outlook >= 0 and not ctx.position(item.symbol):
            ctx.log("Buying on:", item.headline)
            ctx.target(item.symbol, SIZE)
            sell_on[item.symbol] = ctx.day + HOLD

    for ticker in list(sell_on):
        if ctx.day >= sell_on[ticker]:
            ctx.sell(ticker)
            del sell_on[ticker]
