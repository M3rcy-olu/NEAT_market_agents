"""The words for the news feed.

The engine decides what happens (which company, how big a move, which way);
this module only turns that into a headline.  Every function is a plain
lookup: the same inputs always give the same text, and nothing here touches
prices.  `variant` is a random whole number from the engine that picks one
headline out of several that would fit.

All companies, people and events are made up.
"""

from __future__ import annotations

STRONG = 2.5    # news this many ordinary days' worth of movement gets a stronger headline

# Headlines that fit any company: (mild, strong) for good and for bad news.
_ANY_COMPANY = {
    True: (
        ["{name} wins a sizeable new contract",
         "Analysts raise their rating on {name}",
         "{name} announces it will buy back more of its own shares",
         "A large investor discloses a bigger stake in {name}",
         "{name} says orders are running ahead of plan",
         "{name} expands into two new countries"],
        ["{name} raises its sales forecast well above expectations",
         "{name} lands the largest contract in its history",
         "{name} is reported to have received a takeover approach",
         "Regulators clear {name} after a long investigation"],
    ),
    False: (
        ["Analysts cut their rating on {name}",
         "{name} loses a key customer to a rival",
         "{name}'s finance chief steps down unexpectedly",
         "A large investor trims its stake in {name}",
         "{name} is sued by a former business partner",
         "{name} says costs are running above plan"],
        ["{name} cuts its sales forecast, blaming weak demand",
         "Regulators open an investigation into {name}",
         "{name} finds accounting errors and will restate past results",
         "{name}'s chief executive resigns without explanation"],
    ),
}

# Headlines that only fit one of the built-in companies.
_THIS_COMPANY = {
    "ORBX": {True: (["{name}'s new phone draws long queues on launch day",
                     "{name} reports record sales of its wearables"],
                    ["{name}'s new laptop sells out within hours"]),
             False: (["{name} delays its next phone by several months",
                      "{name} recalls a laptop model over a battery fault"],
                     ["A court bans sales of {name}'s latest watch in a patent dispute"])},
    "QBIT": {True: (["{name} unveils a faster processor to warm reviews",
                     "A large cloud provider doubles its order with {name}"],
                    ["{name} says demand for its AI chips far exceeds supply"]),
             False: (["{name} warns of a shortage at a key supplier",
                      "A major customer says it will design its own chips instead of buying from {name}"],
                     ["New export rules block {name}'s sales to a large market"])},
    "SKYF": {True: (["{name} signs a multi-year cloud deal with a large retailer",
                     "{name} raises subscription prices with little pushback"],
                    ["{name} wins a ten-year government cloud contract"]),
             False: (["{name}'s cloud service suffers a day-long outage",
                      "Customers push back on {name}'s latest price increase"],
                     ["{name} discloses a security breach affecting business customers"])},
    "SRCH": {True: (["{name} reports a jump in video viewing hours",
                     "Advertisers increase their budgets on {name}'s search pages"],
                    ["{name} wins a court ruling that protects its search business"]),
             False: (["{name} is fined for favouring its own services in search results",
                      "A rival search service gains users at {name}'s expense"],
                     ["Competition regulators sue to break up {name}"])},
    "HIVM": {True: (["{name} reports record daily users",
                     "{name}'s new short-video feature takes off"],
                    ["{name}'s new app tops the download charts in its first week"]),
             False: (["{name} is fined over its handling of personal data",
                      "Several large advertisers pause their spending on {name}"],
                     ["Lawmakers propose banning {name}'s main app for under-16s"])},
    "CRTW": {True: (["{name} reports record holiday orders",
                     "{name} opens new warehouses to speed up delivery"],
                    ["{name}'s cloud division signs its largest customer yet"]),
             False: (["{name} warehouse staff walk out in a pay dispute",
                      "{name} warns that shoppers are choosing cheaper goods"],
                     ["Regulators accuse {name} of squeezing sellers on its marketplace"])},
    "VLTA": {True: (["{name} delivers more cars than expected this quarter",
                     "{name} cuts battery costs with a new design"],
                    ["{name} unveils a low-priced model; orders flood in"]),
             False: (["{name} recalls cars over a braking software fault",
                      "{name} cuts prices again as rivals gain ground"],
                     ["{name} halts production after a fire at a battery plant"])},
    "BSKT": {True: (["{name} gains shoppers as rivals raise prices",
                     "{name} will open 40 new stores this year"],
                    ["{name} agrees to buy a regional rival"]),
             False: (["{name} says higher wages are squeezing its profit",
                      "{name} recalls a store-brand product"],
                     ["A food-safety scare closes several {name} stores"])},
    "HELX": {True: (["{name} wins wider insurance coverage for a key medicine",
                     "{name} reports promising early results for a new treatment"],
                    ["{name}'s new treatment succeeds in a late-stage trial",
                     "Regulators approve a new {name} medicine"]),
             False: (["Regulators delay their decision on a {name} treatment",
                      "A rival's cheaper copy of a {name} medicine wins approval"],
                     ["{name}'s experimental drug fails in a late-stage trial"])},
    "WLSP": {True: (["{name} signs up more members than forecast",
                     "{name} wins a large government health contract"],
                    ["Medical claims at {name} come in well below forecast"]),
             False: (["{name} warns that medical costs are rising faster than premiums",
                      "{name} loses a large employer contract"],
                     ["Regulators cut payment rates for {name}'s largest health plans"])},
    "KSTN": {True: (["{name} raises its dividend after passing stress tests",
                     "{name}'s trading desk has a strong month"],
                    ["{name} buys a smaller lender at a bargain price"]),
             False: (["{name} sets aside more money for loans that may not be repaid",
                      "{name} is fined over weak money-laundering checks"],
                     ["{name} reveals a large trading loss"])},
    "PAYR": {True: (["Card spending on {name}'s network beats forecasts",
                     "{name} signs a large bank to its payment network"],
                    ["{name} wins a court fight over the fees it charges shops"]),
             False: (["A large retailer stops accepting {name} cards in a fee dispute",
                      "{name}'s network goes down for several hours"],
                     ["Lawmakers move to cap the fees {name} charges shops"])},
    "MRDN": {True: (["{name} reports a large new oil discovery",
                     "{name} raises its dividend"],
                    ["{name} wins approval for a major offshore project"]),
             False: (["{name} shuts a refinery for unplanned repairs",
                      "{name} writes down the value of a gas field"],
                     ["A pipeline spill forces {name} to halt output in a key region"])},
    "IRBR": {True: (["{name} reports a record backlog of orders",
                     "{name} wins a large mining-equipment order"],
                    ["{name} is chosen to supply a national infrastructure programme"]),
             False: (["{name} dealers report slowing equipment sales",
                      "A strike halts work at {name}'s largest plant"],
                     ["{name} recalls machines over a hydraulic fault"])},
    "TDWU": {True: (["Regulators approve {name}'s request for higher electricity rates",
                     "{name} switches on a large new wind farm"],
                    ["{name} signs a long-term deal to power new data centres"]),
             False: (["Regulators reject {name}'s request for higher electricity rates",
                      "Storm damage leaves {name} with a large repair bill"],
                     ["{name} cancels an offshore wind project as costs soar"])},
}

# News about a whole sector: good news, then bad.
_SECTOR = {
    "Technology": (["Businesses plan to spend more on technology next year, a survey finds",
                    "Chip demand forecasts are raised across the industry"],
                   ["Businesses are cutting technology budgets, a survey finds",
                    "New export rules restrict sales of advanced technology"]),
    "Communication": (["Advertising spending rebounds faster than forecast",
                       "Lawmakers shelve a plan for strict new rules on online platforms"],
                      ["Advertising budgets shrink as companies cut costs",
                       "Lawmakers propose strict new rules for online platforms"]),
    "Consumer Discretionary": (["Consumer confidence climbs to a two-year high",
                                "Retail sales beat forecasts"],
                               ["Consumer confidence slides",
                                "Retail sales fall short of forecasts"]),
    "Consumer Staples": (["Food and packaging costs fall, easing pressure on grocers",
                          "Shoppers are switching to discount chains, new figures show"],
                         ["Food prices jump, squeezing grocers' profits",
                          "A price war breaks out among supermarkets"]),
    "Health Care": (["Lawmakers drop a plan to cap medicine prices",
                     "Forecasts for health spending are raised"],
                    ["Lawmakers advance a bill to cap medicine prices",
                     "Health insurers warn of rising medical costs"]),
    "Financials": (["Banks pass their yearly stress tests comfortably",
                    "Demand for loans picks up"],
                   ["Regulators propose making banks hold more capital",
                    "Loan defaults tick up across the industry"]),
    "Energy": (["Oil prices climb after producers agree to cut output",
                "A cold snap lifts natural gas prices"],
               ["Oil prices slide as stockpiles swell",
                "A mild winter forecast pushes natural gas prices down"]),
    "Industrials": (["The government approves a large infrastructure programme",
                     "Factory orders rise more than expected"],
                    ["Factory orders fall for a third month running",
                     "Steel prices jump, raising costs for manufacturers"]),
    "Utilities": (["Forecasts for electricity demand are raised as data centres multiply",
                   "Regulators signal they will allow higher electricity rates"],
                  ["Regulators signal they will hold electricity rates down",
                   "A harsh storm season leaves utilities with large repair bills"]),
}
_ANY_SECTOR = (["Analysts turn more optimistic about {sector} companies"],
               ["Analysts turn more cautious about {sector} companies"])

# News about the whole market: (mild, strong) for good and for bad news.
_MARKET = {
    True: (["Trade talks make progress",
            "Business confidence rises for a third month",
            "Oil prices ease, lowering costs across the economy",
            "Company profit forecasts are revised up across the board"],
           ["A trade deal is signed, removing tariffs on both sides",
            "The government announces a large package of tax cuts",
            "A ceasefire is agreed, calming markets worldwide"]),
    False: (["Trade talks stall",
             "A factory survey points to slower growth",
             "Government borrowing costs jump",
             "Company profit forecasts are revised down across the board"],
            ["New tariffs are announced on a wide range of imports",
             "A large lender collapses, raising fears for the banking system",
             "Fighting breaks out in a major oil-producing region"]),
}


def _pick(choices: list, variant: int) -> str:
    return choices[variant % len(choices)]


def _fill(text: str, name: str, sector: str = "") -> str:
    """Put the company's name in, as "Basket Stores'" rather than "Basket Stores's"."""
    owner = name + ("'" if name.endswith("s") else "'s")
    return text.replace("{name}'s", owner).format(name=name, sector=sector)


def company_news(ticker: str, name: str, sector: str, strength: float, variant: int) -> str:
    """A headline for surprise news about one company.  `strength` is the move
    it caused, measured in ordinary days' worth of that company's movement."""
    good = strength > 0
    tier = 1 if abs(strength) >= STRONG else 0
    choices = list(_ANY_COMPANY[good][tier])
    own = _THIS_COMPANY.get(ticker)
    if own:
        # Listed twice, so a company's own stories come up about as often as the general ones.
        choices += own[good][tier] * 2
    return _fill(_pick(choices, variant), name, sector)


def sector_news(sector: str, strength: float, variant: int) -> str:
    good, bad = _SECTOR.get(sector, _ANY_SECTOR)
    return _pick(good if strength > 0 else bad, variant).format(sector=sector)


def market_news(strength: float, variant: int) -> str:
    tier = 1 if abs(strength) >= STRONG else 0
    return _pick(_MARKET[strength > 0][tier], variant)


def rate_decision(action: str, rate: float, strength: float) -> str:
    """`action` is "cut", "hold" or "raise"; `rate` is the new rate in percent."""
    level = f"{rate:.2f}%"
    start = {"cut": f"Central bank cuts interest rates to {level}",
             "hold": f"Central bank holds interest rates at {level}",
             "raise": f"Central bank raises interest rates to {level}"}[action]
    if abs(strength) < 0.6:
        return start + ", as expected"
    good = strength > 0
    return start + {
        ("cut", True): " and signals more cuts to come",
        ("cut", False): " but warns that the economy is weakening",
        ("hold", True): " and hints that cuts are coming",
        ("hold", False): " and says they will stay high for longer",
        ("raise", True): " and says its work is nearly done",
        ("raise", False): " and says more increases are likely",
    }[action, good]


def jobs_report(jobs: int, strength: float) -> str:
    """`jobs` is the number of jobs added last month (negative if lost)."""
    if jobs < 0:
        return f"Jobs report: the economy lost {-jobs:,} jobs last month, a shock to forecasters"
    count = f"{jobs:,} jobs added last month"
    if strength >= 1.0:
        return f"Jobs report: {count}, far more than forecast"
    if strength >= 0:
        return f"Jobs report: {count}, a little more than forecast"
    if strength > -1.0:
        return f"Jobs report: {count}, a little fewer than forecast"
    return f"Jobs report: only {count}, far fewer than forecast"


def inflation_report(inflation: float, previous: float, strength: float) -> str:
    """`inflation` is the yearly rate in percent and `previous` last month's.
    `strength` is the market's reaction, so it is positive when inflation
    came in lower than feared."""
    level = f"{inflation:.1f}%"
    if strength >= 1.0:
        return f"Inflation comes in at {level}, well below forecasts"
    if strength <= -1.0:
        return f"Inflation comes in at {level}, well above forecasts"
    now, before = round(inflation, 1), round(previous, 1)
    start = (f"Inflation eases to {level}" if now < before else
             f"Inflation edges up to {level}" if now > before else
             f"Inflation holds at {level}")
    return start + (", a little below forecasts" if strength >= 0 else ", a little above forecasts")


def earnings(name: str, surprise: float, outlook: int, wide: bool) -> str:
    """A headline for a quarterly report.  `surprise` is how far profit came in
    above (+) or below (-) what analysts expected, as a fraction; `outlook`
    is +1 if the company raised its forecast, -1 if it cut it; `wide` marks an
    unusually large surprise."""
    if surprise > 0.02:
        result = "beats profit forecasts by a wide margin" if wide else "beats profit forecasts"
        tail = {1: " and raises its outlook", 0: "", -1: " but warns of slower growth ahead"}
    elif surprise < -0.02:
        result = "falls well short of profit forecasts" if wide else "misses profit forecasts"
        tail = {1: " but expects a stronger year ahead", 0: "", -1: " and cuts its outlook"}
    else:
        result = "reports profit in line with forecasts"
        tail = {1: " and raises its outlook", 0: "", -1: " but lowers its outlook"}
    return f"{name} {result}{tail[outlook]}"


def dividend(name: str, amount: float) -> str:
    """A company paying its shareholders: `amount` is dollars per share."""
    return f"{name} pays a dividend of ${amount:,.2f} a share"


def quarter_label(year: int, quarter: int) -> str:
    """`quarter` counts from 0: (2024, 3) is "Q4 2024"."""
    return f"Q{quarter + 1} {year}"
