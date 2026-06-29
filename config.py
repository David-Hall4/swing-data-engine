"""
Configuration for the swing-trade data ingestion engine.
Edit the watchlist and settings here. Nothing else needs to change.
"""

# Tickers you want to track. Add/remove freely, or use the CLI:
#   python ingest.py add-ticker NVDA
WATCHLIST = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL",
    "META", "TSLA", "AMD", "SPY", "QQQ",
]

# Where the local database lives (single file, no server needed).
DB_PATH = "market_data.db"

# How far back to pull the FIRST time we see a ticker (initial backfill).
# After that, each run only grabs new bars since the last stored date.
# Options: "1y", "2y", "5y", "10y", "max"
BACKFILL_PERIOD = "2y"

# Daily bar interval. Swing trading lives on daily bars; leave this alone
# unless you know you want something else ("1h", "1wk", etc.).
INTERVAL = "1d"

# Pull fundamentals snapshot (P/E, market cap, sector, etc.) each run.
FETCH_FUNDAMENTALS = True

# Pull recent news headlines each run (raw material for the LLM layer later).
FETCH_NEWS = True

# Which news providers to pull from. Order doesn't matter; results are merged
# and de-duped by item id. Options:
#   "yfinance"     - free, no key, keyless default
#   "alpaca"       - needs ALPACA_API_KEY / ALPACA_API_SECRET (your exec venue)
#   "alphavantage" - needs ALPHAVANTAGE_API_KEY; adds a sentiment score per article
#                    (free tier ~25 requests/day, so use sparingly)
# Set keys in a .env file (see .env.example) -- never hardcode them.
NEWS_PROVIDERS = ["yfinance"]
