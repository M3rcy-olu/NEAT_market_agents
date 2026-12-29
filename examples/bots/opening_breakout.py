"""Opening breakout  (a bot that trades within the day)

Watch the first half hour.  If a stock then climbs above the highest price of
that half hour, buy it, and sell before the close whatever happens.

BAR = "15m" makes on_bar run every 15 minutes instead of once a day.  Bots
like this trade often, so watch what the fees and the spread do to them.
"""

BAR = "15m"
WATCH = ["ORBX", "QBIT", "VLTA", "HIVM"]
SIZE = 0.20        # each holding is about 20% of the account


def on_start(ctx):
    ctx.memory["top"] = {}                   # ticker -> highest price of the first half hour


def on_bar(ctx):
    top = ctx.memory["top"]

    if ctx.minute == 30:                     # 10:00, half an hour after the open
        for ticker in WATCH:
            top[ticker] = ctx.highest(ticker, 2)

    elif 30 < ctx.minute < 300:              # until 14:30: look for a breakout
        for ticker in WATCH:
            if ticker in top and ctx.price(ticker) > top[ticker] and not ctx.position(ticker):
                ctx.target(ticker, SIZE)
                del top[ticker]              # one try a day for each stock

    elif ctx.minute >= 375:                  # 15:45: go home with no shares
        top.clear()
        for ticker in ctx.positions:
            ctx.cancel_all(ticker)
            ctx.sell(ticker)
