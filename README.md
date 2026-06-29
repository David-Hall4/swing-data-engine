# Stock Data Ingestion Engine

A modular data pipeline for swing-trading research. It ingests market data,
fundamentals, and news for a watchlist of stocks, computes technical indicators,
screens for setups, backtests them historically, and writes plain-English
research notes for each candidate with an LLM. No automated trade execution —
this is a research and analysis engine.

## Architecture

| File            | Responsibility                                              |
|-----------------|-------------------------------------------------------------|
| `config.py`     | Watchlist + settings (the only file you normally edit)      |
| `sources.py`    | Market data: OHLCV bars + fundamentals (yfinance)           |
| `web_sources.py`| News: pluggable providers (yfinance / Alpaca / Alpha Vantage)|
| `indicators.py` | Technical indicators (pure functions)                       |
| `signals.py`    | Signal setups: trend pullback, breakout, mean reversion     |
| `report.py`     | Daily ranked candidate report                               |
| `backtest.py`   | Historical simulation of the setups (lookahead-safe)        |
| `llm_research.py`| LLM-written research notes (Anthropic / OpenAI)            |
| `storage.py`    | SQLite schema + idempotent writes                           |
| `ingest.py`     | Orchestrator + CLI                                          |

The source layers are deliberately isolated: data providers return normalized
dicts, so swapping yfinance for Alpaca (or adding a news API) never touches
storage or the rest of the pipeline.

## Setup

```bash
pip install -r requirements.txt
cp .env.example .env      # then add your API keys (optional — yfinance needs none)
```

## Usage

```bash
python ingest.py run             # pull/refresh everything for the watchlist
python ingest.py stats           # rows + date ranges of stored data
python ingest.py list            # show watchlist
python ingest.py add-ticker NVDA
python ingest.py remove-ticker TSLA
```

First `run` backfills history (default 2y). Every run after only grabs new bars
since the last stored date — cheap to run daily, and re-running never duplicates.

Once you have data, generate the daily candidate report:

```bash
python report.py            # ranked tickers that fired a setup, with reasons
python report.py --save     # also writes outputs/report_<date>.txt
```

Test whether the setups actually had an edge, historically:

```bash
python backtest.py                       # all setups, whole watchlist
python backtest.py --setup breakout      # one setup
python backtest.py --stop 1.5 --target 3 --max-hold 15
python backtest.py --save                # write trade log CSV
```

Generate plain-English research notes for the day's candidates (needs an LLM key):

```bash
python llm_research.py            # notes via the provider set in config.py
python llm_research.py --dry-run  # build prompts without calling the API
python llm_research.py --save     # write outputs/research_<date>.md
```

## News providers

Set `NEWS_PROVIDERS` in `config.py`. `yfinance` is keyless and on by default.
`alpaca` and `alphavantage` need keys in `.env`; Alpha Vantage adds a per-article
sentiment score (a free baseline to benchmark the LLM layer against later).

## Stored data (`market_data.db`)

- `daily_bars`   — OHLCV + adj close, dividends, splits
- `fundamentals` — P/E, market cap, beta, sector, + full raw snapshot (JSON)
- `news`         — headlines tagged by ticker, timestamp, source, sentiment
- `ingest_log`   — what ran, when, how many rows

## Roadmap

- [x] Data ingestion (bars, fundamentals, multi-source news)
- [x] `indicators.py` — SMA, EMA, RSI, ATR, volume avg, relative strength
- [x] `signals.py` — trend pullback, breakout, mean reversion rules
- [x] `report.py` — daily ranked candidate report with news context
- [x] `backtest.py` — simulate the signals historically (lookahead-safe)
- [x] `llm_research.py` — LLM-written research notes for each candidate
- [ ] `risk.py` — position sizing, stops, max exposure
- [ ] `journal.py` — log every decision and outcome
- [ ] `broker.py` — paper/live execution (Alpaca)

## Security

API keys are read from environment variables / a local `.env` file that is
gitignored. No secrets are ever committed. `market_data.db` is gitignored too.
