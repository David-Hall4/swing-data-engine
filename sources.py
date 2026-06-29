"""
Data source layer.

Right now this uses yfinance (free, no API key, very broad coverage) so you can
run the whole thing immediately. Everything returned is NORMALIZED into plain
dicts before it leaves this file. That matters: when you swap in Alpaca later
for your live execution venue, you only rewrite functions in here. The storage
layer and the rest of the pipeline never know or care where the data came from.

Each function returns clean Python data structures, never a raw API object.
"""

import math


def _clean(x):
    """yfinance hands back NaNs and numpy types; flatten to plain floats/None."""
    if x is None:
        return None
    try:
        if isinstance(x, float) and math.isnan(x):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return float(x)
    except (TypeError, ValueError):
        return x


def fetch_bars(ticker, start=None, period=None, interval="1d"):
    """
    Daily OHLCV bars. Provide EITHER start (YYYY-MM-DD, for incremental pulls)
    OR period (e.g. '2y', for the first backfill).
    Returns a list of normalized bar dicts, oldest first.
    """
    import yfinance as yf

    t = yf.Ticker(ticker)
    if start:
        df = t.history(start=start, interval=interval, auto_adjust=False, actions=True)
    else:
        df = t.history(period=period or "2y", interval=interval, auto_adjust=False, actions=True)

    if df is None or df.empty:
        return []

    bars = []
    for idx, row in df.iterrows():
        bars.append({
            "date": idx.strftime("%Y-%m-%d"),
            "open": _clean(row.get("Open")),
            "high": _clean(row.get("High")),
            "low": _clean(row.get("Low")),
            "close": _clean(row.get("Close")),
            "adj_close": _clean(row.get("Adj Close")),
            "volume": int(row["Volume"]) if not math.isnan(row.get("Volume", float("nan"))) else None,
            "dividends": _clean(row.get("Dividends")) or 0,
            "splits": _clean(row.get("Stock Splits")) or 0,
        })
    return bars


def fetch_fundamentals(ticker):
    """Snapshot of key fundamentals + the full raw info dict for later mining."""
    import yfinance as yf

    info = {}
    try:
        info = yf.Ticker(ticker).info or {}
    except Exception:
        info = {}

    return {
        "market_cap": _clean(info.get("marketCap")),
        "trailing_pe": _clean(info.get("trailingPE")),
        "forward_pe": _clean(info.get("forwardPE")),
        "eps": _clean(info.get("trailingEps")),
        "beta": _clean(info.get("beta")),
        "dividend_yield": _clean(info.get("dividendYield")),
        "fifty_two_high": _clean(info.get("fiftyTwoWeekHigh")),
        "fifty_two_low": _clean(info.get("fiftyTwoWeekLow")),
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "raw": info,
    }


def fetch_news(ticker):
    """
    Recent headlines. yfinance has changed this format a couple of times, so we
    defend against both the old flat shape and the newer nested 'content' shape.
    """
    import yfinance as yf

    try:
        raw = yf.Ticker(ticker).news or []
    except Exception:
        return []

    items = []
    for n in raw:
        # newer yfinance nests everything under "content"
        c = n.get("content", n) if isinstance(n, dict) else {}
        item_id = (
            n.get("uuid")
            or n.get("id")
            or c.get("id")
            or c.get("canonicalUrl", {}).get("url")
            or c.get("title")
        )
        if not item_id:
            continue

        link = ""
        if isinstance(c.get("canonicalUrl"), dict):
            link = c["canonicalUrl"].get("url", "")
        link = link or n.get("link", "")

        publisher = ""
        if isinstance(c.get("provider"), dict):
            publisher = c["provider"].get("displayName", "")
        publisher = publisher or n.get("publisher", "")

        items.append({
            "item_id": str(item_id),
            "published_at": c.get("pubDate") or n.get("providerPublishTime"),
            "title": c.get("title") or n.get("title"),
            "publisher": publisher,
            "link": link,
            "summary": c.get("summary") or n.get("summary", ""),
        })
    return items
