"""Income investor

Own the five companies that pay the biggest dividends for their price, and
look again about once a month.  Dividends arrive as cash, and the bot puts
that cash back to work at its next look.

A patient strategy: it trades little, and part of what it earns comes in
whatever the share prices do.  Compare it with Buy and hold.
"""

HOLD = 5            # how many companies to own
EVERY = 21          # trading days between looks, about a month


def on_start(ctx):
    choose(ctx)
    spread(ctx)


def on_bar(ctx):
    turn = ctx.day % EVERY
    if turn == 0:
        choose(ctx)             # sell what has dropped out of the top five
    elif turn == 1:
        spread(ctx)             # a day later that cash is in: buy with it


def choose(ctx):
    # A year of dividends compared with the share price, biggest first.
    ranked = sorted(ctx.tickers, key=ctx.dividend_yield, reverse=True)
    ctx.memory["chosen"] = ranked[:HOLD]
    for ticker in ctx.positions:
        if ticker not in ctx.memory["chosen"]:
            ctx.sell(ticker)


def spread(ctx):
    # An equal share of the account in each, with a little cash kept back.
    for ticker in ctx.memory["chosen"]:
        ctx.target(ticker, 0.95 / HOLD)
