# Exercises

A path through the playground, from a first purchase to judging a trading bot
honestly. Each exercise takes five to fifteen minutes. Do them in order the
first time. After each one, ask yourself the question at the end before
reading on.

Nothing here is real money, so try the things you would never dare to.

## Part 1: Investing

### 1. Buy one share of something

Start a new game. Pick a company, read About, and buy 10 shares with a market
order while the market is closed. Press **Next day**.

Look at the Activity tab. The price you paid is not the price you saw when
you pressed Buy.

*Why not? What decides the price you get?*

### 2. Do nothing for a year

Start a new game and buy nothing. Press **+1 week** about fifty times.
Open Performance.

Your account went up a little, with no risk at all. The index line shows what
owning shares did over the same year.

*What did the cash earn, and where did it come from? Was owning shares
better or worse this year, and by how much?*

### 3. Own the whole market

New game. Split your money evenly over all 15 companies, about $6,000 each.
Run a year.

*How close did you finish to the market index? What accounts for the gap?*

This is the yardstick for everything after it. A cleverer plan is only worth
the trouble if it beats this one.

### 4. Pick three

New game, and note its market number. Put a third of your money into each of
three companies you choose for a reason: read About and the Company tab, and
look at the price compared with profit (P/E) and the dividend. Write your
reasons down. Run a year.

Then start a new game with the same market number and repeat exercise 3.

*Did your three beat the fifteen? Did your reasons turn out to be why?*

### 5. Collect a dividend

Find a company with a dividend due in Coming up. Buy 100 shares at least a
day before the close it names. Run past the payment.

Find the dividend in Activity, the D on the chart, and the opening price that
morning compared with the close before.

*You were paid cash, and the share price fell. Are you better off than a
minute before the payment?*

### 6. Live through an earnings report

Find a company that reports in the next few days (an E beside its name).
Buy some before the report. Run past it and read the headline.

Do it again with another company, several times.

*How often did the price jump the way the headline suggests? Could you have
known beforehand?*

## Part 2: Trading

### 7. Three kinds of order

On one company, place a market buy, a limit buy 2% below the price, and,
once you own shares, a stop sell 5% below. Press **Play** at 60× and watch
the Orders tab.

*Which filled, at what prices, and which is still waiting? What would have
to happen for it to fill?*

### 8. Count the costs

New game. Press **Play** at 1×. Buy $20,000 of a company and sell it again as
soon as it fills, ten times over.

*How much poorer are you, and the price has barely moved? Where did the
money go? What does that say about trading often?*

### 9. Trade the news

Play a few weeks at 20×. Whenever a headline appears about a company, buy on
good news and sell on bad, as fast as you can.

*Look at the chart around each N. Where was the price when you read the
headline, compared with a minute before?*

### 10. Protect a position

Buy a volatile company (the Company tab shows the typical daily move). Place
a stop sell 7% below what you paid. Run a few months. Then try the same
with the stop 2% below.

*How often were you sold out just before the price recovered? What is the
price of a tight stop?*

## Part 3: Bots

### 11. Run the bot to beat

Open **Bots**, pick **Buy and hold** and press **Run test**. Read the code:
it is ten lines. Look at the Result and Trades tabs.

*Why does it finish a little behind the index?*

### 12. Change one number

Pick **Trend follower** and run it on a year. Change `FAST` and `SLOW` to
other values and run it again on the same market number.

*Which setting was best? Now press **Another** for a new market and try the
same settings. Still best?*

### 13. Twenty markets

With your best settings from exercise 12, press **Test on 20 markets**.

*In how many did it beat the index? Is that more than you would expect from
tossing a coin?*

This is the most important exercise here. A result on one market tells you
almost nothing. Most strategies that look brilliant once are average on
twenty.

### 14. Write your own

Press **New bot**. Write one rule of your own. Some to try:

- Buy a company when it closes at its highest price in 50 days
  (`ctx.highest`), sell when it closes at its lowest in 20.
- Each month, hold the three companies that rose most over the last six
  months (`ctx.change(ticker, 126)`).
- Buy when `ctx.rsi(ticker, 14)` falls below 30, sell when it rises above 60.

Use `ctx.log` to print what the bot is thinking, and read it in Output.

*Before you run it on twenty markets: what do you expect? Write the number
down. Then run it.*

### 15. Read the news

Pick **Earnings watcher** and read how it uses `ctx.news`. Change it to do
the opposite: buy after a bad report.

*Which version does better over twenty markets? What does that suggest about
how prices here behave after a surprise?*

### 16. Make it cheaper

Take any bot that trades often and look at Fees paid. Change it to trade
less: act only once a week (`if ctx.day % 5: return`), or only when the
signal is strong.

*Did the return against the index improve? How much of the old result was
fees and spread?*

### 17. Let it loose

Press **Run in my game** and press Play. Watch the Bot tab while it trades in
your own account. Place a trade of your own beside it.

*Would you trust it with a year? What would you want to know first?*

## What to take away

- Owning everything and waiting is hard to beat, and costs almost nothing.
- The price you see is not the price you get, and every trade has a cost.
- News is in the price before you can act on it.
- A backtest on one market proves nothing. Test on many, and judge on ones
  you did not tune on.
- A strategy that works in a simulator has not been shown to work with real
  money. What carries over is the habit of testing an idea before trusting it.
