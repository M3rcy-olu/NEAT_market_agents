"""A first look at the simulator.  Run from the repository root:

    python examples/quickstart.py
"""

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from marketsim import Broker, Market  # noqa: E402

market = Market(seed=7)                 # the same seed always gives the same market
broker = Broker(market, cash=100_000)

print(f"Today is {market.date}. The market has a year of history already.\n")
print(f"{'':6}{'company':24}{'sector':24}{'price':>10}{'P/E':>7}  next report")
for ticker in market.tickers:
    company = market.company(ticker)
    facts = market.fundamentals(ticker)             # what is publicly known about its profits
    print(f"{ticker:6}{company.name:24}{company.sector:24}{market.price(ticker):>10.2f}"
          f"{facts.pe:>7.1f}  {market.date_of(facts.next_report):%d %b}")

# Dates are known in advance; what gets announced on them is not.
print("\nComing up in the next three weeks:")
for item in market.calendar(days=15):
    print(f"  {market.date_of(item.day):%a %d %b}  {item.title}")

# Buy three stocks at tomorrow's open, protect one with a stop, hold for a quarter.
for ticker in ("ORBX", "KSTN", "MRDN"):
    broker.buy(ticker, int(20_000 / market.price(ticker)))
market.step()                           # the first minute of the next session
bought = market.day
broker.sell("ORBX", broker.position("ORBX"), stop=round(market.price("ORBX") * 0.92, 2))
market.step_day(63)

print(f"\nThree months later ({market.date}):")
for fill in broker.fills:
    print(f"  {fill.side:4} {fill.qty:4} {fill.symbol} at {fill.price:9.2f}")

print("\nWhat Keystone Bank reported while you held it:")
for report in market.reports("KSTN"):
    if report.day >= bought:
        print(f"  {report.quarter}: earned {report.eps:.2f} a share, {report.estimate:.2f} expected "
              f"({report.surprise:+.1%}); the price moved {report.move:+.1%} at the open")

print("\nThe five headlines that moved prices most:")
news = [event for event in market.events if event.day >= bought]
for event in sorted(news, key=lambda event: -abs(event.strength))[:5]:
    print(f"  {market.date_of(event.day):%d %b}  {event.headline}")

stats = broker.stats()
print(f"\n  account value    {stats['equity']:>12,.2f}")
print(f"  your return      {stats['total_return']:>12.2%}")
print(f"  index return     {stats['benchmark_return']:>12.2%}")
print(f"  worst drop       {stats['max_drawdown']:>12.2%}")
print(f"  commissions      {stats['commissions']:>12,.2f}")
