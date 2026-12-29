# Trading by hand

This is a tour of the Trade view: what each part of the screen is for, how
orders work, and what moves the prices.

## The screen

**The top bar** shows the date and time on the market's clock, the buttons
that move time, and your account: what it is worth, how it has done today,
and your cash.

**The list on the left** has the market index and the 15 companies, each with
its price, how far it has moved today, and a small chart of the last month.
Click one to open it. **Heatmap** shows the same companies grouped by sector,
coloured by how they are doing today.

**The chart in the middle** shows the price of the company you picked. Each
candle is one period: green if the price rose in it, red if it fell. The
buttons above it change the period, from one minute to one week, and add
moving averages. Letters on the chart mark what happened there:

| Mark | Meaning |
| --- | --- |
| B, S | You bought or sold |
| N | News about this company, its sector or the whole market |
| E | The company reported its earnings |
| D | The company paid a dividend |

Point at a mark to read the headline.

**The ticket on the right** is where you buy and sell. Under it, **About**
gives the facts on the company and **News** lists the latest headlines.
**Coming up** lists what is scheduled: earnings reports, dividends and
economic announcements.

**The tabs at the bottom** are your account in detail:

- **Positions**: what you own, what you paid, and what it is worth now.
- **Orders**: orders that are waiting, and recent ones.
- **Activity**: every filled order, every dividend and each month's interest.
- **Performance**: your return next to the market index.
- **Company**: the picked company's profits, dividend and past earnings reports.
- **Bot**: a bot trading in this game, if you start one.

## Time

The market is open from 09:30 to 16:00, Monday to Friday. Time only moves
when you move it:

- **Play** runs the clock. 1× is one market minute per second; 60× is an hour
  per second. The space bar starts and stops it.
- **To close** jumps to the end of today.
- **Next day** and **+1 week** jump to a later close.

Every game starts at a close, with a year of history already on the charts.

## Orders

An order never fills at the price you were looking at. It waits for the next
minute of trading and fills from that minute's prices. If the market is
closed, that means tomorrow's opening price, which can be quite different
from today's close.

| Order | What it does | Use it when |
| --- | --- | --- |
| Market | Buys or sells at the next price, whatever it is | You want the trade done now |
| Limit | Buys only at your price or lower; sells only at your price or higher | You are willing to wait for a better price, and to miss the trade if it never comes |
| Stop | Sells if the price falls to your price; buys if it rises to it | You want out automatically if a stock drops: a stop-loss |

A limit or stop order can last **until cancelled** or **for today only**.

A stop-loss is not a guarantee. If bad news sends the price straight through
your stop overnight, it sells at the next price available, which is lower.

You can only buy with cash you have and sell shares you own.

## What a trade costs

- **The fee**: half a cent a share, with a minimum of $1 per order.
- **The spread**: at any moment there is a price to buy at and a slightly
  lower price to sell at. Both are shown beside the price above the chart.
  Buy and sell straight away and you lose the gap.
- **Slippage**: a large market order pushes the price against you. It only
  matters when you trade a big share of what the stock normally trades in a
  day.

These are small on one trade and large on a hundred. Counting them is the
difference between a strategy that looks good and one that is good.

## What moves prices

**The market as a whole.** Most stocks rise and fall together, some more
strongly than others. The Company tab says how closely a stock follows the
market. The market has moods that last weeks or months: steady rises, falls,
panics. You are not told which one you are in.

**News.** A headline about a company moves that company. News about a sector
moves every company in it. Most of the move happens at once and a little
follows in the next minutes, so reacting after you read it is usually late.

**Earnings reports.** Four times a year each company says how much profit it
made. What matters is how that compares with what was expected, and what the
company says about the future. The date is known in advance and is shown in
About and in Coming up. The result is not, and the price often jumps at the
open that morning, up or down.

**Economic announcements.** A jobs report and an inflation report each month,
and an interest rate decision eight times a year. These move everything.

## Dividends

Some companies hand part of their profit to their shareholders as cash, four
times a year. About shows what a company pays in a year, and how that
compares with its share price. A bank or a utility might pay 3% a year. A
fast-growing company usually pays nothing and keeps the money to grow.

- The dividend goes to whoever holds the shares **at the close of the day
  before** it is paid. Coming up tells you which close that is.
- The cash arrives before the market opens, and shows under Activity.
- The share price opens lower by about the same amount. The company has just
  given that money away, so it is worth that much less. Buying a share the
  day before only to collect the dividend gains nothing.

Dividends are part of your return, and over many years a large part. The
market index counts them too, so the comparison stays fair.

## Interest on cash

Cash you are not using earns interest at the central bank's rate, shown next
to your cash in the top bar. It is added after each close, and Activity shows
the total for each month. When the central bank raises or cuts its rate, the
rate on your cash follows.

This is why "doing nothing" is a real choice. Cash earns a little with no
risk. Shares earn more on average and can lose a third of their value in a
bad year.

## How you are doing

The Performance tab compares your return with the **market index**: what you
would have made by owning every company equally and keeping the dividends.
Beating it is hard. Most professionals do not, after costs. If you are behind
it, the simplest strategy in the world would have done better than you.

- **Worst drop** is the biggest fall in your account from a high to a later
  low. It measures how much nerve the ride took.
- **Sharpe ratio** is your return above what cash earns, divided by how
  bumpy your account was. Above 1 is good.
- **Profitable sales** is the share of your sales made above what you paid.
  A high number with a poor return means you sell winners early and hold
  losers.

## Games and market numbers

Your game is saved in your browser as you play, so closing the tab loses
nothing. **New game** starts over with the cash you choose.

Every game has a **market number**. The same number always produces the same
market, so you can give a number to a friend and both play the same year, or
replay a market to try a different decision.
