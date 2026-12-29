"""Trend follower

Own a stock while its price is trending up, and stand aside while it is not.

"Trending up" here means the average of the last 20 closes is above the
average of the last 50.  Try other numbers for FAST and SLOW, then test the
bot on many markets before believing the result.
"""

FAST = 20          # days in the short average
SLOW = 50          # days in the long average
SIZE = 0.06        # each holding is about 6% of the account


def on_bar(ctx):
    for ticker in ctx.tickers:
        rising = ctx.sma(ticker, FAST) > ctx.sma(ticker, SLOW)
        held = ctx.position(ticker)
        if rising and not held:
            ctx.target(ticker, SIZE)
        elif held and not rising:
            ctx.sell(ticker)                 # sells all of it
