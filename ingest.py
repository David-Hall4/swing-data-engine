"""
Swing-trade data ingestion engine -- v1: ingest only.

This does ONE job: pull everything related to your watchlist and accumulate it
in a local database, day after day. No signals, no buy/sell calls, no opinions.
Just a growing, trustworthy record of what the market did.

Usage:
    python ingest.py run            # pull/refresh everything for the whole watchlist
    python ingest.py stats          # show what's stored (rows + date ranges)
    python ingest.py add-ticker NVDA
    python ingest.py remove-ticker TSLA
    python ingest.py list           # show current watchlist

First run backfills BACKFILL_PERIOD of history (see config.py). Every run after
that only grabs new bars since the last stored date, so it's cheap to run daily.
Re-running never creates duplicates -- safe to run as often as you like.
"""

import sys
import argparse
from datetime import datetime, timedelta

import config
import storage
import sources
import web_sources

# Load API keys from a local .env file if present (keys never live in code).
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv is optional; env vars set another way still work


def ingest_ticker(conn, ticker):
    ticker = ticker.upper()
    total_added = 0

    # --- bars (the backbone) ---
    last = storage.latest_bar_date(conn, ticker)
    try:
        if last:
            # pull from the day after our last bar (small overlap is fine; upsert dedupes)
            start = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=3)).strftime("%Y-%m-%d")
            bars = sources.fetch_bars(ticker, start=start, interval=config.INTERVAL)
        else:
            bars = sources.fetch_bars(ticker, period=config.BACKFILL_PERIOD, interval=config.INTERVAL)
        added = storage.upsert_bars(conn, ticker, bars)
        total_added += added
        print(f"  {ticker:6s}  bars: +{added:<4d} (now through {storage.latest_bar_date(conn, ticker)})")
    except Exception as e:
        storage.log_run(conn, ticker, 0, "error", f"bars: {e}")
        print(f"  {ticker:6s}  bars: ERROR {e}")
        return

    # --- fundamentals snapshot ---
    if config.FETCH_FUNDAMENTALS:
        try:
            snap = sources.fetch_fundamentals(ticker)
            storage.insert_fundamentals(conn, ticker, snap)
            print(f"          fundamentals: {snap.get('sector') or 'n/a'} | "
                  f"P/E {snap.get('trailing_pe')}")
        except Exception as e:
            print(f"          fundamentals: ERROR {e}")

    # --- news (multi-provider) ---
    if config.FETCH_NEWS:
        try:
            items = web_sources.fetch_news(ticker, config.NEWS_PROVIDERS)
            n = storage.upsert_news(conn, ticker, items)
            print(f"          news: +{n} new headline(s) from {', '.join(config.NEWS_PROVIDERS)}")
        except Exception as e:
            print(f"          news: ERROR {e}")

    storage.log_run(conn, ticker, total_added, "ok")


def cmd_run(conn):
    tickers = storage.get_watchlist(conn)
    print(f"Ingesting {len(tickers)} ticker(s) at {storage.now_iso()}\n")
    for t in tickers:
        ingest_ticker(conn, t)
    print("\nDone.")


def cmd_stats(conn):
    rows = storage.stats(conn)
    if not rows:
        print("No bars stored yet. Run:  python ingest.py run")
        return
    print(f"{'TICKER':8s}{'BARS':>8s}   {'FIRST':12s}{'LAST':12s}")
    print("-" * 44)
    for r in rows:
        print(f"{r['ticker']:8s}{r['bars']:>8d}   {r['first_date']:12s}{r['last_date']:12s}")


def main():
    parser = argparse.ArgumentParser(description="Stock data ingestion engine (ingest-only v1).")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="pull/refresh all watchlist data")
    sub.add_parser("stats", help="show stored data summary")
    sub.add_parser("list", help="show current watchlist")
    p_add = sub.add_parser("add-ticker", help="add a ticker to the watchlist")
    p_add.add_argument("ticker")
    p_rm = sub.add_parser("remove-ticker", help="remove a ticker from the watchlist")
    p_rm.add_argument("ticker")

    args = parser.parse_args()

    conn = storage.connect(config.DB_PATH)
    storage.seed_watchlist(conn, config.WATCHLIST)  # ensures config tickers exist

    if args.cmd == "run":
        cmd_run(conn)
    elif args.cmd == "stats":
        cmd_stats(conn)
    elif args.cmd == "list":
        print("\n".join(storage.get_watchlist(conn)))
    elif args.cmd == "add-ticker":
        storage.add_ticker(conn, args.ticker)
        print(f"Added {args.ticker.upper()}")
    elif args.cmd == "remove-ticker":
        storage.remove_ticker(conn, args.ticker)
        print(f"Removed {args.ticker.upper()}")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
