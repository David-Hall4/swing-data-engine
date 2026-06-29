"""
News source layer (API-based).

This replaces the old homepage-scraper. Each provider hits a real news API and
returns the SAME normalized dict shape, so output drops straight into the `news`
table next to everything else. Swapping/adding providers never touches storage
or ingest -- same isolation pattern as sources.py.

Normalized news item:
    {
        "item_id":      str,    # stable id or url (used as the dedupe key)
        "published_at": str,    # ISO 8601
        "title":        str,
        "publisher":    str,
        "link":         str,
        "summary":      str,
        "sentiment":    float | None,   # provider score if available, else None
        "source":       str,    # "yfinance" | "alpaca" | "alphavantage"
    }

API KEYS NEVER LIVE IN CODE. They're read from environment variables (loaded
from a .env file by ingest.py). See .env.example. This is also exactly what
keeps the repo safe to push to GitHub -- nothing secret is ever committed.
"""

import os
from datetime import datetime, timezone

import requests


def _require(env_name):
    val = os.environ.get(env_name)
    if not val:
        raise RuntimeError(
            f"Missing {env_name}. Add it to your .env file (see .env.example)."
        )
    return val


# ----------------------------------------------------------------------
# Provider: yfinance (free, no key). Reuses the existing parser in sources.py
# so we don't duplicate yfinance's fiddly news-format handling.
# ----------------------------------------------------------------------

def fetch_news_yfinance(ticker, limit=20):
    import sources
    items = sources.fetch_news(ticker)
    for it in items:
        it.setdefault("sentiment", None)
        it["source"] = "yfinance"
    return items[:limit]


# ----------------------------------------------------------------------
# Provider: Alpaca (your execution venue; unifies the stack behind one vendor).
# No sentiment score, but clean, reliable, ticker-tagged + timestamped.
# Docs: https://docs.alpaca.markets/  (Market Data -> News)
# ----------------------------------------------------------------------

def fetch_news_alpaca(ticker, limit=20):
    key = _require("ALPACA_API_KEY")
    secret = _require("ALPACA_API_SECRET")
    resp = requests.get(
        "https://data.alpaca.markets/v1beta1/news",
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        params={"symbols": ticker, "limit": limit},
        timeout=15,
    )
    resp.raise_for_status()
    out = []
    for n in resp.json().get("news", []):
        out.append({
            "item_id": str(n.get("id")),
            "published_at": n.get("created_at"),
            "title": n.get("headline"),
            "publisher": n.get("source"),
            "link": n.get("url"),
            "summary": n.get("summary", ""),
            "sentiment": None,
            "source": "alpaca",
        })
    return out


# ----------------------------------------------------------------------
# Provider: Alpha Vantage NEWS_SENTIMENT (free key, AI sentiment per article).
# The sentiment field is the useful bit -- a free baseline to benchmark your
# own LLM scoring against later.
# NOTE: the free tier is heavily rate-limited (~25 requests/day), so keep this
# to a modest watchlist or run it less often than the keyless providers.
# Docs: https://www.alphavantage.co/documentation/#news-sentiment
# ----------------------------------------------------------------------

def _av_time(s):
    """Alpha Vantage uses '20220410T013000' -> return ISO 8601, or pass through."""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y%m%dT%H%M%S").replace(
            tzinfo=timezone.utc
        ).isoformat()
    except ValueError:
        return s


def fetch_news_alphavantage(ticker, limit=20):
    key = _require("ALPHAVANTAGE_API_KEY")
    resp = requests.get(
        "https://www.alphavantage.co/query",
        params={
            "function": "NEWS_SENTIMENT",
            "tickers": ticker,
            "limit": limit,
            "apikey": key,
        },
        timeout=15,
    )
    resp.raise_for_status()
    data = resp.json()

    # AV returns its rate-limit / error messages as plain JSON keys, not HTTP errors.
    if "feed" not in data:
        note = data.get("Note") or data.get("Information") or data.get("Error Message")
        raise RuntimeError(note or "Alpha Vantage returned no feed.")

    out = []
    for n in data["feed"]:
        # pull THIS ticker's sentiment out of the per-ticker list
        sentiment = None
        for ts in n.get("ticker_sentiment", []):
            if ts.get("ticker") == ticker:
                try:
                    sentiment = float(ts.get("ticker_sentiment_score"))
                except (TypeError, ValueError):
                    sentiment = None
                break
        out.append({
            "item_id": n.get("url"),          # AV has no stable id; url is stable enough
            "published_at": _av_time(n.get("time_published")),
            "title": n.get("title"),
            "publisher": n.get("source"),
            "link": n.get("url"),
            "summary": n.get("summary", ""),
            "sentiment": sentiment,
            "source": "alphavantage",
        })
    return out


# ----------------------------------------------------------------------
# Dispatcher
# ----------------------------------------------------------------------

PROVIDERS = {
    "yfinance": fetch_news_yfinance,
    "alpaca": fetch_news_alpaca,
    "alphavantage": fetch_news_alphavantage,
}


def fetch_news(ticker, providers=("yfinance",)):
    """
    Pull news for a ticker from one or more providers and merge the results.
    A failing provider (missing key, rate limit, network) is logged and skipped
    so it never kills the run.
    """
    merged = []
    for name in providers:
        fn = PROVIDERS.get(name)
        if fn is None:
            print(f"          news: unknown provider '{name}', skipping")
            continue
        try:
            merged.extend(fn(ticker))
        except Exception as e:
            print(f"          news[{name}]: {e}")
    return merged
