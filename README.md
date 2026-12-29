# Market Playground

A pretend stock market that runs in your browser. Use it to practise investing
and trading by hand, and to learn to write trading bots in Python.

**Open it: https://m3rcy-olu.github.io/NEAT_market_agents/**

There are 15 made-up companies, an index that averages them, and a pile of
pretend money. Prices move minute by minute. News breaks, companies report
their profits every quarter and pay dividends, the central bank changes
interest rates. None of it is real, so mistakes cost nothing.

It is one web page. There is no account to create and nothing to install to
use it, and nothing you do in it is sent anywhere: your game and your bots are
kept in your own browser.

## What you can do

**Trade by hand.** Pick a company, read what it does and what it earns, look at
its chart, and buy. Then let time pass and see what happens. You pay the
costs a real investor pays (a fee per trade, the gap between the buying and
selling price) and your orders fill at the next price, not the one you were
looking at. The Performance tab compares you with the market index, which is
what owning every company would have made.

**Write bots.** A bot is a short Python file that decides when to buy and sell:

```python
def on_bar(ctx):                       # called at every close
    for ticker in ctx.tickers:
        rising = ctx.sma(ticker, 20) > ctx.sma(ticker, 50)
        if rising and not ctx.position(ticker):
            ctx.target(ticker, 0.06)   # put 6% of the account in it
        elif not rising and ctx.position(ticker):
            ctx.sell(ticker)           # sell all of it
```

Press **Run test** and it trades a year of market in a few seconds. Press
**Test on 20 markets** and you see how often the idea works, which is the
honest way to tell skill from luck. Six example bots are included to read,
run and change. A bot can also trade live in your own game, next to you.

## Open it

**From a link.** Open https://m3rcy-olu.github.io/NEAT_market_agents/ and that is
all. The first visit downloads about 12 MB and takes a few seconds.

**On your own computer.** You need [Python](https://www.python.org/downloads/)
3.10 or newer, and an internet connection the first time (the page fetches
Python-for-the-browser and its chart library from a public CDN).

- Windows: double-click `start.bat`.
- Mac or Linux: run `./start.sh` in a terminal.

Either one starts a small local web server and opens the page. To do the same
by hand: `python tools/serve.py`, then open http://localhost:8911/web/.

Opening `web/index.html` by double-clicking it does not work. Browsers only
let a page load its Python files when it comes from a web server.

**From Python, without the page.** The market is an ordinary Python package
that needs only numpy:

```
pip install -e .
python examples/quickstart.py
python -m marketsim examples/bots/trend_follower.py --days 252 --markets 10
```

## Where to start

| If you want to | Read |
| --- | --- |
| Find your way around the trading screen | [docs/trading-guide.md](docs/trading-guide.md) |
| Write and test a bot | [docs/bot-guide.md](docs/bot-guide.md) |
| Work through it step by step | [docs/exercises.md](docs/exercises.md) |
| Watch instead of read | the videos in [docs/tutorial](docs/tutorial) |

The page itself opens with a short welcome, and the **?** button at the top
brings it back.

## How real is it?

Real enough to learn on. Honest about what it leaves out.

What it gets right:

- Prices behave like real ones in the ways that matter to a trader: calm
  spells and stormy ones, more extreme days than you would expect, stocks that
  fall together in a panic, overnight gaps, jumps on news and earnings. The
  companies borrow the measured volatility of real large companies, and
  `tools/realism.py` checks the simulated market against real figures.
- You cannot trade on information you would not have had. Orders fill on the
  next bar. A bot is only ever shown prices up to the present moment.
- Costs are charged: half a cent a share with a $1 minimum, the bid/ask
  spread, and a worse price for orders that are large for the stock.
- Dividends come off the share price on the morning they are paid. Idle cash
  earns the central bank's rate.

What it leaves out:

- You can only buy with cash you have and sell shares you hold. There is no
  short selling, no borrowing, no options.
- No taxes, no trading halts, no companies going bust or being taken over.
- The news is generated, so there is nothing to research beyond what the page
  shows. A real market rewards knowing things; this one rewards discipline.
- A strategy that works here is not proven to work with real money. This is a
  place to learn how markets and backtests behave. It is not financial advice.

## Share it

**As a link, for free.** Send people https://m3rcy-olu.github.io/NEAT_market_agents/.
The page is a static site, hosted by GitHub Pages at no cost, and the
"Publish the playground" workflow in this repository republishes it on every
push to `main`.

To host a copy of your own: fork the repository, and in the fork's Settings,
under Pages, set Source to "GitHub Actions". After the next push the site
appears at `https://<your-username>.github.io/<repository>/`.

**As a folder.** `python tools/package.py` writes `dist/market-playground.zip`
with everything a person needs: the page, the engine, the example bots, the
guides and the start scripts. They unzip it and run `start.bat` or `start.sh`.

## What is in here

```
web/             the page: trading screen, bot editor, and the Python glue
marketsim/       the market engine, the broker and the bot runner (numpy only)
examples/        six example bots, and a first look at the Python package
docs/            the guides and the tutorial videos
tests/           the test suite:  python -m pytest
tools/           serve.py (local server), package.py (site and zip),
                 realism.py and calibrate.py (how the market was tuned),
                 make_tutorial.py (records the videos)
```

The repository also holds `neet_algoritm.py`, `market_sim.ipynb` and
`config.txt`: the earlier experiment this grew out of, neural networks trained
with NEAT to trade a simpler simulator. They are kept for reference and are
not part of the playground or of the zip.

## Credits

Python runs in the browser thanks to [Pyodide](https://pyodide.org). Charts
are drawn with [TradingView Lightweight Charts](https://www.tradingview.com/lightweight-charts/).
The code editor is [CodeMirror](https://codemirror.net/5/). The engine is
built on [NumPy](https://numpy.org).

Every company, price and headline is invented. Any resemblance to a real
company is in the statistics only.

## Licence

[MIT](LICENSE). You may use, change and share this, including in your own
teaching, as long as the copyright notice stays with it. The libraries named
above are loaded from the web as the page opens and keep their own licences.
