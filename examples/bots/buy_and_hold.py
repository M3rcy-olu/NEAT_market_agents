"""Buy and hold

Spread the money evenly over every company on day one, then do nothing.

This is the bot to beat.  It trades once, pays almost nothing in fees and
ends up close to the index.  A cleverer bot is only worth having if it does
better than this, after its own fees.
"""


def on_start(ctx):
    # Keep 5% back.  The orders fill at tomorrow's opening prices, which can
    # be higher than today's, and an order the account cannot pay for is
    # turned down.
    share = 0.95 / len(ctx.tickers)
    for ticker in ctx.tickers:
        ctx.target(ticker, share)


def on_bar(ctx):
    pass        # nothing to do: just hold
