# Writing trading bots

A bot is a short Python file that looks at the market and places orders. You
write it in the **Bots** view of the page, test it on a market it has never
seen, and read the result. This guide covers how a bot is put together,
everything it can see and do, and how to test one honestly.

You need a little Python: variables, `if`, `for` and functions are enough.

## The shape of a bot

```python
"""Trend follower

Own what is rising, drop what is not.
"""

BAR = "1d"                 # how often on_bar runs. Leave it out for once a day

FAST, SLOW = 20, 50        # your own settings


def on_start(ctx):         # optional: runs once, before the first bar
    ctx.log("starting with", ctx.cash)


def on_bar(ctx):           # runs each time a bar of prices is finished
    for ticker in ctx.tickers:
        rising = ctx.sma(ticker, FAST) > ctx.sma(ticker, SLOW)
        if rising and not ctx.position(ticker):
            ctx.target(ticker, 0.06)
        elif not rising and ctx.position(ticker):
            ctx.sell(ticker)
```

- **`on_bar(ctx)`** is the only thing a bot must have. The market calls it at
  the end of every bar and hands it `ctx`, which is the bot's window on the
  market and its account.
- **`BAR`** sets how long a bar is: `"1d"` (the default, once a day at the
  close), or `"1h"`, `"30m"`, `"15m"`, `"5m"`, `"1m"` for bots that trade
  within the day.
- **`on_start(ctx)`** is for anything to do once at the beginning.
- The text in triple quotes at the top is the bot's description. Its first
  line shows in the list of bots.

Two rules are built in, and they are what make a test worth believing:

1. **A bot only sees the past.** `ctx` gives it prices up to the bar that has
   just finished, and news that has already been published. It cannot peek.
2. **Orders fill on the next bar.** An order placed in `on_bar` fills from the
   prices that come next, never from the ones the decision was based on. A
   daily bot that decides at Monday's close buys at Tuesday's open.

## Everything in `ctx`

Tickers are text, such as `"ORBX"`. Fractions are fractions: `0.05` means 5%.

### Prices

| | |
| --- | --- |
| `ctx.tickers` | Every company you can trade |
| `ctx.index` | The symbol of the market index. It has prices but cannot be traded |
| `ctx.price("ORBX")` | The latest price |
| `ctx.closes("ORBX", 20)` | The last 20 closing prices, oldest first |
| `ctx.bars("ORBX", 20)` | The last 20 bars, with `.open .high .low .close .volume .time` |
| `ctx.sma("ORBX", 20)` | Simple moving average of the last 20 closes |
| `ctx.ema("ORBX", 20)` | Moving average that weighs recent closes more |
| `ctx.highest("ORBX", 20)`, `ctx.lowest("ORBX", 20)` | The highest and lowest price over 20 bars |
| `ctx.change("ORBX", 5)` | How far it has moved over 5 bars: `0.02` is up 2% |
| `ctx.rsi("ORBX", 14)` | Relative strength index, 0 to 100. Low means it has been falling hard |
| `ctx.volatility("ORBX", 20)` | How much it typically moves per bar: `0.01` is 1% |

All of these count in the bot's own bars. Add `bar="1d"` to any of them to
ask in days from a bot that runs on shorter bars: `ctx.sma("ORBX", 20, bar="1d")`.

### Your account

| | |
| --- | --- |
| `ctx.cash` | Money free to spend |
| `ctx.equity` | Cash plus shares at today's prices |
| `ctx.position("ORBX")` | Shares held, 0 if none |
| `ctx.positions` | Everything held, as `{ticker: shares}` |
| `ctx.avg_cost("ORBX")` | The average price paid |
| `ctx.gain("ORBX")` | Profit on the holding so far: `0.05` is up 5% |
| `ctx.value("ORBX")` | What the holding is worth now |
| `ctx.orders` | Orders still waiting, each with `.symbol .side .qty .type` |
| `ctx.interest_rate` | What idle cash earns in a year: `0.03` is 3% |

### Orders

| | |
| --- | --- |
| `ctx.buy("ORBX", 10)` | Buy 10 shares at the next price |
| `ctx.buy("ORBX", 10, limit=340)` | Buy only at $340 or less |
| `ctx.buy("ORBX", 10, stop=360)` | Buy once the price has risen to $360 |
| `ctx.sell("ORBX")` | Sell all of it. `ctx.sell("ORBX", 5)` sells 5 |
| `ctx.sell("ORBX", limit=360)` | Sell only at $360 or more |
| `ctx.sell("ORBX", stop=320)` | A stop-loss: sell if the price falls to $320 |
| `ctx.target("ORBX", 0.10)` | Buy or sell until it is 10% of the account. `0` sells out |
| `ctx.buy_value("ORBX", 5000)` | Buy about $5,000 worth |
| `ctx.cancel(order)` | Cancel one waiting order |
| `ctx.cancel_all("ORBX")` | Cancel waiting orders in one stock, or in all with no ticker |

Add `day_only=True` to a limit or stop order to drop it at the close.

A bot can only spend cash it has and sell shares it holds. An order it
cannot pay for is turned down, and the Output tab says so.

### News, earnings and dividends

| | |
| --- | --- |
| `ctx.news` | Headlines since the last bar. Each has `.kind .symbol .sector .headline .good .big`, and for earnings `.surprise .outlook` |
| `ctx.days_to_report("ORBX")` | Trading days until its next earnings report |
| `ctx.calendar(10)` | What is scheduled in the next 10 days. Each has `.days .kind .symbol .title` |
| `ctx.fundamentals("ORBX")` | `.eps` (yearly profit per share), `.pe`, `.eps_growth`, `.dividend`, `.dividend_yield`, `.last_report` |
| `ctx.dividend_yield("KSTN")` | A year of dividends against the price: `0.03` is 3%. 0 if it pays none |
| `ctx.days_to_dividend("KSTN")` | Trading days until it next pays one, or `None` |
| `ctx.company("ORBX")` | `.name .sector .about` |
| `ctx.sector("ORBX")` | The company's sector |

A news item's `.kind` is one of `news`, `earnings`, `sector_news`,
`market_news`, `rates`, `jobs`, `inflation`. For earnings, `.surprise` is how
far profit came in above or below the forecast (`0.05` is 5% above) and
`.outlook` is 1 if the company raised its forecast, -1 if it cut it.

By the time a bot reads a headline the price has already moved on it. What a
bot can still trade on is what tends to happen afterwards.

A dividend goes to whoever holds the shares at the close of the day before it
is paid, and the share price opens lower by about as much. The account
collects dividends on what it holds without the bot doing anything.

### Time, memory and output

| | |
| --- | --- |
| `ctx.day` | Trading days since the bot started. 0 in `on_start`, 1 at the first bar |
| `ctx.minute` | Minutes since the open: 0 to 390 |
| `ctx.date`, `ctx.time` | Today's date, and the clock as `"14:30"` |
| `ctx.is_open` | Whether the market is open right now |
| `ctx.memory` | A dictionary that keeps what you put in it between bars |
| `ctx.log("price", p)` | Write a line to the Output tab. `print` does the same |

Ordinary Python variables at the top of the file keep their values between
bars too. `ctx.memory` is the tidy place for things the bot learns as it goes.

## Testing a bot

Pick a **market number**, how long to trade for, and press **Run test**
(or Ctrl+Enter in the editor). The same number always gives the same market,
so you can change one line and see exactly what difference it made. Every
market has a year of history before the bot starts, so a 50-day average has
50 days to work with from the first bar.

The **Result** tab shows the bot's return next to the market index.

- **Bot against index** is the number that matters. The index is what
  owning every company and doing nothing would have made. A bot that makes
  20% while the index makes 30% has lost to doing nothing.
- **Worst drop** is the biggest fall from a high to a later low. Two bots with
  the same return are not equally good if one of them fell by half on the way.
- **Time invested** is how much of the account was in shares on an average
  day. A bot that sits in cash most of the time will lag a rising market
  whatever else it does.
- **Fees paid**, **Dividends** and **Interest on cash** show where money
  leaked out and trickled in.

The **Trades** tab shows each stock the bot traded, what it made there, and
the buys and sells on that stock's chart. The **Output** tab shows what the
bot logged, and any mistake in the code with its line number.

### One market proves nothing

A bot can beat the index on one market by luck. **Test on 20 markets** runs
it on twenty it has never seen and shows all twenty results. Look at:

- **How many it beat the index in.** About half is what luck alone gives.
- **The average against the index.** Slightly below zero is what a bot with
  no edge gets, because of fees.
- **The worst one.** That is the market you might get.

If you keep changing a bot until it does well on market 417702, you have
taught it that one market. That is called overfitting, and it is the most
common way people fool themselves with backtests. The cure is the one built
into this page: tune on a few markets, then judge on ones you have not
looked at.

### Common mistakes

- **Buying with cash the bot does not have yet.** A sale placed on this bar
  fills on the next one, so its cash is not there to spend until then. Sell
  on one bar and buy on the next, or keep a little cash back.
- **Using all the cash.** Prices move between the decision and the fill.
  `ctx.target` and `ctx.buy_value` leave a small cushion for this; an order
  sized by hand to the last dollar is often turned down.
- **Trading too often.** Each order costs at least $1 and loses the spread.
  A bot that trades every day needs a real edge just to break even.
- **Forgetting the bot is already in.** Check `ctx.position(ticker)` before
  buying, or the bot buys again on every bar the signal is on.

## Let it trade in your game

**Run in my game** starts the bot in the game you are playing by hand. It
trades as the clock runs and the Bot tab shows what it is doing. It shares
your account: it spends your cash and can sell shares you bought. Stop it
whenever you like; what it bought stays yours.

## From a terminal

The same bots run outside the browser, which is handy for longer tests:

```
pip install -e .
python -m marketsim my_bot.py --seed 7 --days 252
python -m marketsim my_bot.py --days 252 --markets 50
```

Or from your own Python:

```python
from marketsim import backtest

result = backtest(open("my_bot.py").read(), seed=7, days=252)
print(result.stats["total_return"], result.stats["benchmark_return"])
for fill in result.fills[:5]:
    print(fill.symbol, fill.side, fill.qty, fill.price)
```

## The example bots

They are in `examples/bots/` and in the list on the page. Change anything in
one and it becomes your own copy.

| Bot | The idea | Worth noticing |
| --- | --- | --- |
| Buy and hold | Buy everything once, then do nothing | The bot to beat. Costs almost nothing |
| Trend follower | Own what is rising, drop what is not | Sidesteps long falls, gets chopped up in sideways markets |
| Dip buyer | Buy after a hard fall, sell the bounce | Many small wins, the occasional large loss. Uses stop-losses |
| Earnings watcher | Buy after a good earnings report | Reads `ctx.news`; trades on what happens after the jump |
| Income investor | Hold the biggest dividend payers | Sells on one bar and buys on the next |
| Opening breakout | Trade within the day on 15-minute bars | Shows `BAR`, and how fast fees add up |

None of them reliably beats buy and hold. That is the lesson, and the
starting point.
