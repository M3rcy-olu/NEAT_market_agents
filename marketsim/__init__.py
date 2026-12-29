"""A stock market simulator to practise trading on and write trading bots for.

    from marketsim import Market, Broker

    market = Market(seed=7)
    broker = Broker(market, cash=100_000)
    broker.buy("ORBX", 10)
    market.step_day()
    print(broker.stats())

To test a trading bot, see marketsim.bots, or run:  python -m marketsim my_bot.py
"""

from .bots import BotError, BotRunner, Result, backtest, load_bot
from .broker import Broker, EquityPoint, Fill, Income, Order, Position
from .companies import Company, default_companies
from .engine import (DEFAULT_REGIMES, ENGINE_VERSION, MINUTES, TRADING_DAYS, Bar, Bars,
                     EarningsReport, Event, Fundamentals, Market, MarketConfig, Quote,
                     Regime, Scheduled, long_run_market_vol, regime_shares)
from .metrics import max_drawdown, performance

__all__ = [
    "Market", "MarketConfig", "Regime", "DEFAULT_REGIMES", "Company",
    "default_companies", "Bar", "Bars", "Quote", "Event", "Broker", "Order",
    "Fill", "Position", "EquityPoint", "Income", "performance", "max_drawdown",
    "TRADING_DAYS", "MINUTES", "ENGINE_VERSION", "EarningsReport", "Fundamentals",
    "Scheduled", "long_run_market_vol", "regime_shares",
    "backtest", "load_bot", "BotRunner", "BotError", "Result",
]
