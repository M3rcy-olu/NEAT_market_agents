"""Dip buyer

Buy a stock after it has fallen hard for a few days, and sell once it has
bounced back.  The opposite idea to following the trend.

A stop-loss order limits the damage when the fall turns out to be the start
of something worse.
"""

SIZE = 0.08        # each holding is about 8% of the account
STOP = 0.07        # give up on a holding that falls 7% below what was paid
MOST = 8           # hold at most this many stocks at once


def on_bar(ctx):
    for ticker in ctx.tickers:
        held = ctx.position(ticker)
        if not held:
            # RSI under 15 on five days of prices: it has been falling hard.
            if ctx.rsi(ticker, 5) < 15 and len(ctx.positions) < MOST:
                ctx.target(ticker, SIZE)
        elif ctx.price(ticker) > ctx.sma(ticker, 10):
            ctx.cancel_all(ticker)           # take away the stop-loss first
            ctx.sell(ticker)                 # back above its 10-day average
        elif not any(order.symbol == ticker for order in ctx.orders):
            # Just bought and not yet protected: sell if it falls much further.
            ctx.sell(ticker, stop=round(ctx.avg_cost(ticker) * (1 - STOP), 2))
