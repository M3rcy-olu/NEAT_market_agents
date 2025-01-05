import neat
import math
import pandas as pd
import pandas_ta as ta
import numpy as np
import matplotlib.pyplot as plt
import yfinance as yf
import random
import datetime 
import pickle

from scipy.stats import truncnorm

#Get List of SP500 Stocks -------------------------------------------------------------------------------------------------------------------------
# URL of the S&P 500 Wikipedia page
url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

# Scrape the table
table = pd.read_html(url)[0]

# Extract the ticker symbols
sp_tickers = table['Symbol'].tolist()
# sp_tickers.remove("BRK.B")


#Create Market Class & Market Functions -------------------------------------------------------------------------------------------------------------------------
class Market(): 
    def __init__(self, trading_days, volume_impact, max_events, etc = None): 
        #Market Parameters
        self.N = trading_days
        self.day_step = 1/trading_days
        self.Z = np.random.normal(0, 1, self.N)
        self.vol_impt = volume_impact
        self.intraday_steps = 420 # 1 minute data
        self.intraday_vol = 0.15
        self.stocks = {}
        self.day = 0

        #Growth Rate Parameters
        self.gr_mean = 0.05
        self.gr_stddev = 0.25
        self.lower, self.upper = -0.5, 0.5
        self.gr_affect = 0
        self.market_base_gr = 0.03
        self.gr_theta = 0.5
        self.org_theta = 0.5

        #Trend Parameters
        self.current_trend = None;
        self.trends = { #(drif_affect, volatility_affect)
            # 'v_bull': (0.1, -0.2), 
            'bull': (0.05, -0.1), 
            'sideways': (0, 0.1), 
            'bear': (-0.04, 0.25), 

        }
        self.trends_transition = {
            'bull': [0.6, 0.2, 0.2], #bull to bull, sideways, bear, 
            'sideways': [0.4, 0.4, 0.2], #sideways to bull, sideways, bear
            'bear': [0.4, 0.2, 0.4], #bear to bull, sideways, bear
        }
        self.trend_to_idx = {i: trend for i, trend in enumerate(self.trends.keys())}

        #Mean reversion tendencies
        self.reversion_theta = 0.4
        self.revserion_randomness = 0.5

        #News parameters 
        self.max_events = max_events
        self.lambda_events = 0
        self.mean_impact = 0
        self.impact_stddev = 0.025
    
    def add_stock(self, ticker, initial_p, gr, vol, avg_vol, vol_std, delta_gr=0): 
        stock = Stock(self, ticker, initial_p, gr, vol, avg_vol, vol_std, delta_gr)
        self.stocks[ticker] = stock
        return stock

    def sim_time_step(self): 
        #Determining year trend & gr affect
        if self.day % self.N == 0: #Define values for the beginning of each year
            #update year market events
            self.lambda_events = random.choice([x for x in range(self.max_events)])
            #update gr rate --> may need to make this individualized
            for ticker in self.stocks:
                stock = self.stocks[ticker]
                stock.update_gr()

            #gr affect
            self.gr_affect = self.gr_noise()

            #year trend
            if self.current_trend is None: 
                trend_idx = random.choice(list(self.trend_to_idx.keys()))
                trend = self.trend_to_idx[trend_idx]
                self.current_trend = trend
            else: 
                next_trend_idx = random.choices(list(self.trend_to_idx.keys()), weights=self.trends_transition[self.current_trend], k=1)[0]
                trend = self.trend_to_idx[next_trend_idx]
                self.current_trend = trend

            # print('Year Trend', self.current_trend)
            # print('gr variance', self.gr_affect)
            # print('yearly max number of news', self.lambda_events)

        #Computing next time_step price and volume
        for ticker in self.stocks: 
            stock = self.stocks[ticker]
            
            #update company gr's 
            if self.day % 252*2 == 0 and self.day > 0: #new 2 years
                new_gr = stock.update_gr()
                stock.gr = new_gr
            #news
            is_market_news = np.random.poisson(lam=self.lambda_events * self.day_step, size=1)[0]
            market_news_affect = np.random.normal(self.mean_impact, self.impact_stddev, 1)[0]
            market_news = (is_market_news, market_news_affect)
            # print(market_news)
            #volume
            buy, sell, new_vol = stock.next_daily_vol()
            
            #generate new price
            new_p, intraday_movement = stock.next_daily_p(day = self.day, 
                                       z_noise = self.Z, 
                                       buy_vol = buy, 
                                       sell_vol = sell, 
                                       trend_data = self.trends[self.current_trend], 
                                       gr_affect = self.gr_affect, 
                                       market_news = market_news)
            day_high = max(intraday_movement)
            day_low = min(intraday_movement)
            stock.add_daily_data(self.day, new_p, high = day_high, low = day_low, volume=new_vol, intraday = intraday_movement)
            
            
        #increment time_step
        self.day+=1

    def gr_noise(self): 
        a = (self.lower - self.gr_mean) / self.gr_stddev
        b = (self.upper - self.gr_mean) / self.gr_stddev
        return truncnorm.rvs(a, b, loc = self.gr_mean, scale = self.gr_stddev)
    
    def all_daily_data(self):
        '''
        Return a dictionary of each ticker (keys) and the generated data for that stock
        Data is a list of daily datapoints defined as [day, open, close, high, low, volume]
        '''
        data = {}
        for ticker in self.stocks: 
            daily_prices = [self.stocks[ticker].initial_p]
            for data_p in self.stocks[ticker].data: 
                #data_point format: [day, open, close, high, low, volume]
                daily_prices.append(data_p[2]) #adding closing price to daily price list
            data[ticker] = daily_prices 
        return data  

    def single_daily_data(self, ticker): 
        columns = ['Day', 'Open', 'Close', 'High', 'Low', 'Volume', 'Intraday_Prices']
        daily_data = []
        for data_p in self.stocks[ticker].data: 
            #data_point format: [day, open, close, high, low, volume]
            daily_data.append(data_p) 
        return pd.DataFrame(daily_data, columns=columns)
        
    #Run simulation for a set number of days --> this will be where I factor in new and other events
    def run_sim(self, years = 0, days = 0): 
        d = years * self.N + days
        self.Z = np.random.normal(0, 1, d)  # Random normal variables
        for i in range(d): 
            self.sim_time_step()
        return self.all_daily_data()
    
    def reset(self): 
        for ticker in self.stocks: 
            self.stocks[ticker].data = []
            self.stocks[ticker].news_events = []
            self.stocks[ticker].u = self.stocks[ticker].initial_p
        self.day = 0

class Stock(Market): 
    def __init__(self, market_instance, ticker, initial_p, gr, vol, avg_vol, vol_std, delta_gr): 
        self.__dict__.update(market_instance.__dict__)
        #parameters
        self.ticker = ticker
        self.initial_p = initial_p
        self.original_gr = gr
        self.gr = gr
        self.vol = vol
        self.delta_gr = delta_gr
        self.avg_vol = avg_vol
        self.vol_std = vol_std
        self.u = initial_p

        #Price data
        self.data = [] #Data point format [day, open, close, high, low, volume]
        #news data
        self.news_events = []

    def update_gr(self): 
        #update gr using mean reversion around baseline growth with noise. 
        rev_noise = self.gr_noise()
        org_noise = self.gr_noise()

        gr_rev = self.gr_theta * (self.market_base_gr - self.gr)
        # org_rev = self.org_theta * (self.original_gr - self.gr)
        
        # gr = self.gr + 0.5*((gr_rev* (1+rev_noise)) + (org_rev * (1+org_noise))) + (abs(self.gr)*self.delta_gr) #add noise 

        affect = org_noise * (self.gr * (1+rev_noise))
        gr = self.gr + affect + gr_rev
        return gr
    
    def next_daily_p(self, day, z_noise, buy_vol, sell_vol, trend_data, gr_affect, market_news): 
        #Market news condition: 
        self.news_events.append(market_news[0])
        #Volume interaction
        net_flow = buy_vol - sell_vol
        impact = self.vol_impt * net_flow
        # print(net_flow, impact)

        #Applying broad market trend affects to growth rate and volatility
        gr_pre = self.gr + trend_data[0]
        gr = gr_pre * (1 + gr_affect)
        vol = self.vol * (1 + trend_data[1])

        #company specific prints
        # if day % 252 == 0:
            # print(self.ticker, 'original gr', self.gr, 'gr pre var', gr_pre, 'gr post', gr )
        # print('volatility', self.vol, vol)

        #computing next price
        if day == 0: #if first day compute next daily price using initial price
            #np = prices[-1] * np.exp((mu - 0.5 * sigma**2) * dt + sigma * np.sqrt(dt) * Z[t])
            prev_price = self.initial_p
            new_p = prev_price * np.exp((gr- 0.5 * self.vol**2) * self.day_step + vol * np.sqrt(self.day_step) * z_noise[day])
        else:     
            prev_price = self.data[-1][2]
            if prev_price == 0 : 
                new_p = 0
            else: 
                new_p = prev_price * np.exp((gr- 0.5 * self.vol**2) * self.day_step + vol * np.sqrt(self.day_step) * z_noise[day])

                #adding mean reversion tendency
                if day % 21 == 0 : #choose a new mean reverse every 3 weeks
                    if len(self.data) > 21:
                        self.u = random.choice(self.data[-21:])[2] #close price of choice
                    else: 
                        self.u = random.choice(self.data)[2] #close price of choice
                # print(self.u)
                mean_reversion = self.reversion_theta * (self.u - new_p) * self.day_step
                diffusion = self.revserion_randomness * z_noise[day]

                new_p = abs(new_p + mean_reversion + diffusion)
        
        # print(impact, new_p, new_p * (1+impact)) #testing volume impact on price
        next_price = (new_p * (1+impact)) + (new_p * market_news[0] * market_news[1])

        intraday_movement = self.simulate_intraday_prices(prev_price, next_price, self.intraday_steps, self.intraday_vol)
        return next_price, intraday_movement
    
    def next_daily_vol(self): 
        buy_vol = int(abs(np.random.normal(self.avg_vol, self.vol_std, 1)[0] / 2)) #returns a list --> use [0] to extract the value
        sell_vol = int(abs(np.random.normal(self.avg_vol, self.vol_std, 1)[0] / 2)) #returns a list --> use [0] to extract the value
        tot_vol = buy_vol + sell_vol
        # print(buy_vol, sell_vol, tot_vol)
        return (buy_vol, sell_vol, tot_vol)

    def next_daily_news(self, lambda_events): 
        '''
        Returns a value 0 or 1 for weather some news event occured
        This is individualized company news
        '''
        return np.random.poisson(lam = lambda_events * self.day_step, size = 1)[0]
    
    def simulate_intraday_prices(self, open_price, close_price, n_steps, sigma):
        # Time intervals
        t = np.linspace(0, 1, n_steps)
        
        # Brownian motion
        noise = np.random.normal(0, sigma, size=n_steps)
        brownian_motion = np.cumsum(noise)
        
        # Adjust the path to create a Brownian bridge
        drift = open_price + (close_price - open_price) * t
        adjustment = brownian_motion - t * brownian_motion[-1]
        intraday_prices = drift + adjustment
        
        return intraday_prices
    
    def add_daily_data(self, day, new_p, high, low, volume, intraday):
        #format [day, open, close, high, low, volume]
        if day == 0: 
            data_point = [day, self.initial_p, new_p, high, low, volume, intraday] 
        else: 
            data_point = [day, self.data[day-1][2], new_p, high, low, volume, intraday] 
        self.data.append(data_point)

#Function for Extractin inital data fro a stock
def initial_data(stock): 
    data = yf.download(stock, start='2019-01-07') #downloading data from start
    # print(data)
    open_price = data['Open'].iloc[0] #extract first open price
    open_date = data.index[0]

    #Most Recent Close
    last_close = data['Close'].iloc[-1]
    close_date = data.index[-1]

    #All Close prices --> compute volatility
    vol = round(np.std(data['Close']) / 365.25, 3)

    #Compute growth rate
    duration = math.ceil((close_date - open_date).days / 365.25)
    growth_rate = round((last_close - open_price) / (duration*100), 3) #ideal I compute the duration 

    #compute avg volume and variance of volume
    avg_vol = round(np.mean(data['Volume']), 3)
    volume_std = round(np.std(data['Volume']), 3)
    return (stock, open_price, growth_rate, vol, avg_vol, volume_std)

#Instansiate Market Object & stocks in the market
test_stocks = ['AAPL', 'NVDA', 'MSFT', 'GOOG', 'AMZN', 'META', 'TSLA', 'WMT', 'LLY', 'JPM', 'V', 'MA']#Manual Adding stocks
# test_stocks = sp_tickers[:5] #Use subset of sp500 stocks


#Defining Neat Algorithm -------------------------------------------------------------------------------------------------------------------------

class Agent(): 
    def __init__(self, genome, actions, init_balance, config_file):
        '''
        Create a trading agent taking the following parameters: 
        Brain: the neural network controling the agents actions
        Actions: a dictionary of possible actions a bot can take at a given time mapped to idx
        Init_balance: the starting balance of the bot

        Current implementation only make 1 trade at a time.
        '''
        #decision parameters
        self.brain = neat.nn.FeedForwardNetwork.create(genome, config_file)
        self.actions = actions

        #trade parameters
        self.in_trade = 0
        self.holding = 0
        self.last_buy_price = 0
        self.went_negative = False
        self.init_balance = init_balance
        self.balance = init_balance
        self.trade_record = []

    def softmax(self, x): 
        """Compute softmax values for each sets of scores in x."""
        e_x = np.exp(x - np.max(x))  # Subtract max for numerical stability
        return e_x / e_x.sum(axis=0)

    def make_decision(self, data_input): 
        #output equals what we get from running the datapoint through the brain
        decision = self.brain.activate(data_input)
        return decision

    def take_action(self, action_vec, day, close): 
        if action_vec[-1] == float('inf'):
            amount = 0
        else:
            amount = int(action_vec[-1])
        action = action_vec[:3]
        # print(action, amount)
        action = self.softmax(action)

        act_idx = np.argmax(action)
        act = self.actions[act_idx] #action model takes

        if act == 'buy' and self.in_trade == 0:
            #update balance
            self.balance -= close * amount
            self.holding += amount
            self.last_buy_price = close

            if self.balance < 0 or close < 0: 
                self.went_negative = True

            self.in_trade = 1

            #record the trade for graphing later
            self.record_trade(day, act, close, amount)

        elif act == 'sell' and self.in_trade == 1: 
            
            self.balance += close * amount 
            self.in_trade = 0

            self.holding -= amount 

            if self.holding < 0: 
                self.went_negative = True
            #record the trade
            self.record_trade(day, act, close, amount)
        else: 
            self.balance = self.balance * 0.99

        return self.balance
    
    def record_trade(self, day, action, close, amount): 
        self.trade_record.append([day, action, close, amount])

    def score(self): 
        if self.went_negative or len(self.trade_record) == 0 or len(self.trade_record) % 2 != 0:
            return np.nan
        else: 
            pnl = self.balance - self.init_balance
            ot_penalty = len(self.trade_record) / 3*252 #learning to trade for 3 years

            day_prev = 0
            trade_distances = [0]
            for i, trade in enumerate(self.trade_record[:-1]):
                dist = trade[0] - day_prev#computing distance between days
                day_prev = trade[0]
                trade_distances.append(dist)

            avg_distance = np.mean(trade_distances) / 2*252
            t_rewards = (1 - avg_distance)

            return pnl + t_rewards*(len(self.trade_record)) - ot_penalty*(len(self.trade_record))
        
            #prev reward: 
            #if len(self.trade_Record) = 0 --> np.nan, if len(self.trade_record) > total trade --> np.nan
            #else: return Pnl



def eval_genomes(genomes, config): 
    '''
    This function runs the neural networks using the agent class on the market above
    genomes is a list of tuples containing genomeid, and genome
    '''

    #for all genomes create the agent of that genome and map to genome id
    #for each stock simulate agents performance on that stock 
        #For each timestep in time interval
            #simulate time_step for stock and get latest value data 
            #pass data into agent and get agent decision
            #run agent action 
        #Get agent fitness
        #Reset timestep
    #take average of agent fitness across all stocks

    actions = {0: 'buy', 1:'sell', 2:'hold'}

    #Creating agents
    agents = {}
    agent_scores = {}
    for genome_id, genome in genomes: 
        agents[genome_id] = Agent(genome, actions, 10000, config)
        agent_scores[genome_id] = []

    #For each stock we want to train ai on, 
        #create a market with only the stock, 
        #generate daily data
        #get agent decisions for all agents
        #append the agents score from on that stock to a dic aggregating scores on all stocks 
        #set the genomes fitness to be the average of scores computed over all stocks
    for ticker in test_stocks: 
        ticker_scores = train_ai(3, agents, ticker)
        for genome_id in ticker_scores: 
            agent_scores[genome_id].append(ticker_scores[genome_id])
        
    for genome_id, genome in genomes: 
        scores = agent_scores[genome_id]
        genome.fitness = np.mean(scores)



def train_ai(years, agents, ticker): 
    '''
    agents is a dictionary of genome_ids to agent obj
    Returns a dictionary of agent scores for a specifc ticker
    '''
    #Create market with only the one stock from ticker
    market = Market(252, volume_impact=1e-9, max_events=10)
    stock_data = initial_data(ticker)
    ticker, init_p, gr, vol, avg_vol, volume_std = stock_data
    market.add_stock(ticker, init_p, gr, vol, avg_vol, volume_std)

    #create market data
    market.run_sim(years = years)
    stock_data = market.stocks[ticker].data #list of data_point lists

    #Normalize volume
    volumes = [data[5] for data in stock_data]
    max_vol = max(volumes)
    min_vol = min(volumes)
    for data in stock_data:
        data[5] = (data[5] - min_vol) / (max_vol - min_vol)

    #simulating timesteps
    for i in range(len(stock_data)): 
        day_data = stock_data[i][:-1] #a list of [day, open, close, high, low, volume, intraday] excluding intraday
        if i > 7: #more than a week of data
            past_week = []
            for day in stock_data[-8:-1]:
                past_week.extend(day[:-1])
        else: 
            past_week = [0]*42
        for genome_id in agents: 
            agent = agents[genome_id]
            decision = agent.make_decision([agent.in_trade, agent.holding, agent.last_buy_price, *day_data, *past_week]) #feed (in_trade, holding_amount, (day, open, close, high, low, volume) *8) current day and past 7 days
            agent.take_action(decision, day_data[0], day_data[2])
    
    scores = {}
    for genome_id in agents: #original scores from agent
        scores[genome_id] = agents[genome_id].score()
    
    all_scores = list(scores.values())
    # print(f'all_scores from {ticker}', all_scores)
    for genome_id in scores: 
        if np.isnan(scores[genome_id]):
            scores[genome_id] = np.nanmin(all_scores) - 100 #set np.nans to be less than the min score


    return scores


def run_neat(config): 
    '''
    Code for running neat trainer
    '''
    p = neat.Checkpointer.restore_checkpoint('neat-checkpoint-3') #load trainer from a generation checkpoint

    # p = neat.Population(config)
    p.add_reporter(neat.StdOutReporter(True))
    stats = neat.StatisticsReporter()
    p.add_reporter(stats)
    p.add_reporter(neat.Checkpointer(1))

    winner = p.run(eval_genomes, 70) #eval genomes is going to be a function to evaluate genomes. this will be where I use the class I define later
    with open('best.pickle', 'wb') as f: 
        pickle.dump(winner, f)

def test_ai(config, years):
    with open('best.pickle', 'rb') as f: 
        winner = pickle.load(f)
    
    print(winner)
    #Print Neural Net
    # nn = neat.nn.FeedForwardNetwork.create(winner, config)
    # print_network_structure(nn)

    for ticker in ['AAPL', 'NVDA', 'MSFT', 'GOOG', 'AMZN', 'META', 'TSLA', 'WMT', 'LLY', 'JPM', 'V', 'MA']:
        #Test Run Genome
        market = Market(252, volume_impact=1e-9, max_events=10)
        stock_data = initial_data(ticker)
        ticker, init_p, gr, vol, avg_vol, volume_std = stock_data
        market.add_stock(ticker, init_p, gr, vol, avg_vol, volume_std)

        actions = {0:'buy', 1:'sell', 2:'hold'}
        agent = Agent(winner, actions, 10_000, config)

        #sim market
        market.run_sim(years = years)
        stock_data = market.stocks[ticker].data #list of data_point lists

        #Normalize volume
        volumes = [data[5] for data in stock_data]
        max_vol = max(volumes)
        min_vol = min(volumes)
        for data in stock_data:
            data[5] = (data[5] - min_vol) / (max_vol - min_vol)

        #simulating timesteps
        for i in range(len(stock_data)):  
            day_data = stock_data[i][:-1] #a list of [day, open, close, high, low, volume, intraday] excluding intraday
            if i > 7: #more than a week of data
                past_week = []
                for day in stock_data[-8:-1]:
                    past_week.extend(day[:-1])
            else: 
                past_week = [0]*42
            
            decision = agent.make_decision([agent.in_trade, agent.holding, agent.last_buy_price, *day_data, *past_week]) #feed (in_trade, holding_amount, (day, open, close, high, low, volume) *8) current day and past 7 days
            agent.take_action(decision, day_data[0], day_data[2])
        
        
        print(agent.score())
        print(agent.trade_record)

        #print price movement
        for ticker in list(market.stocks.keys()):

            stock = ticker
            prices = market.all_daily_data()[stock]


            plt.figure(figsize=(10, 6))
            plt.plot(prices, label='Simulated Stock Price')
            event_indicies = np.where(np.array(market.stocks[stock].news_events) > 0)[0]
            buy_indicies = [x[0] for x in agent.trade_record if x[1] == 'buy']
            sell_indicies = [x[0] for x in agent.trade_record if x[1] == 'sell']
            buy_prices = [prices[i] for i in buy_indicies]
            sell_prices = [prices[i] for i in sell_indicies]

            plt.scatter(event_indicies, [prices[i] for i in event_indicies], color='blue', label='Event')
            plt.scatter(buy_indicies, buy_prices, color='green', label='buy')
            plt.scatter(sell_indicies, sell_prices, color='red', label='sell')


            plt.title(f'{ticker}: Stock Price Simulation using Geometric Brownian Motion')
            plt.xlabel('Time Steps')
            plt.ylabel('Price')
            plt.legend()
            plt.show()


if __name__ == '__main__':
    config_path = './config.txt'

    config = neat.Config(neat.DefaultGenome, neat.DefaultReproduction,
                         neat.DefaultSpeciesSet, neat.DefaultStagnation,
                         config_path)
    
    run_neat(config)
    
    # test_ai(config, 4)