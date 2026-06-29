"""
Storage layer. Everything lands in a single local SQLite file.

Why SQLite: zero setup, one file you can back up or open in any DB browser,
and idempotent upserts mean you can re-run the ingest as often as you want
without ever creating duplicate rows. It builds up history "day to day"
exactly the way you described.

When you outgrow it, the table shapes map cleanly onto MySQL (your stack),
so migrating later is a copy-paste of the schema with minor tweaks.
"""

import sqlite3
import json
from datetime import datetime, timezone


SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_bars (
    ticker     TEXT    NOT NULL,
    date       TEXT    NOT NULL,          -- YYYY-MM-DD
    open       REAL,
    high       REAL,
    low        REAL,
    close      REAL,
    adj_close  REAL,
    volume     INTEGER,
    dividends  REAL DEFAULT 0,
    splits     REAL DEFAULT 0,
    PRIMARY KEY (ticker, date)
);

CREATE TABLE IF NOT EXISTS fundamentals (
    ticker          TEXT NOT NULL,
    fetched_at      TEXT NOT NULL,        -- ISO timestamp
    market_cap      REAL,
    trailing_pe     REAL,
    forward_pe      REAL,
    eps             REAL,
    beta            REAL,
    dividend_yield  REAL,
    fifty_two_high  REAL,
    fifty_two_low   REAL,
    sector          TEXT,
    industry        TEXT,
    raw_json        TEXT,                 -- full snapshot, for anything we didn't break out
    PRIMARY KEY (ticker, fetched_at)
);

CREATE TABLE IF NOT EXISTS news (
    ticker        TEXT NOT NULL,
    item_id       TEXT NOT NULL,          -- stable id/uuid/url from the source
    published_at  TEXT,
    title         TEXT,
    publisher     TEXT,
    link          TEXT,
    summary       TEXT,
    sentiment     REAL,                   -- provider-supplied score if any (e.g. Alpha Vantage); else NULL
    source        TEXT,                   -- which provider this came from: yfinance | alpaca | alphavantage
    PRIMARY KEY (ticker, item_id)
);

CREATE TABLE IF NOT EXISTS ingest_log (
    run_at      TEXT,
    ticker      TEXT,
    rows_added  INTEGER,
    status      TEXT,                     -- ok | error
    message     TEXT
);

CREATE TABLE IF NOT EXISTS watchlist (
    ticker  TEXT PRIMARY KEY,
    added_at TEXT
);
"""


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _migrate(conn):
    """Add columns to existing DBs created before the schema grew. No-op on fresh DBs."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(news)").fetchall()}
    if "sentiment" not in cols:
        conn.execute("ALTER TABLE news ADD COLUMN sentiment REAL")
    if "source" not in cols:
        conn.execute("ALTER TABLE news ADD COLUMN source TEXT")
    conn.commit()


# ---------- watchlist ----------

def seed_watchlist(conn, tickers):
    for t in tickers:
        conn.execute(
            "INSERT OR IGNORE INTO watchlist (ticker, added_at) VALUES (?, ?)",
            (t.upper(), now_iso()),
        )
    conn.commit()


def get_watchlist(conn):
    rows = conn.execute("SELECT ticker FROM watchlist ORDER BY ticker").fetchall()
    return [r["ticker"] for r in rows]


def add_ticker(conn, ticker):
    conn.execute(
        "INSERT OR IGNORE INTO watchlist (ticker, added_at) VALUES (?, ?)",
        (ticker.upper(), now_iso()),
    )
    conn.commit()


def remove_ticker(conn, ticker):
    conn.execute("DELETE FROM watchlist WHERE ticker = ?", (ticker.upper(),))
    conn.commit()


# ---------- bars ----------

def latest_bar_date(conn, ticker):
    """Most recent stored date for a ticker, or None if we've never seen it."""
    row = conn.execute(
        "SELECT MAX(date) AS d FROM daily_bars WHERE ticker = ?", (ticker,)
    ).fetchone()
    return row["d"] if row and row["d"] else None


def upsert_bars(conn, ticker, bars):
    """
    bars: list of dicts with keys
        date, open, high, low, close, adj_close, volume, dividends, splits
    Returns number of rows touched.
    """
    if not bars:
        return 0
    sql = """
        INSERT INTO daily_bars
            (ticker, date, open, high, low, close, adj_close, volume, dividends, splits)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker, date) DO UPDATE SET
            open=excluded.open, high=excluded.high, low=excluded.low,
            close=excluded.close, adj_close=excluded.adj_close,
            volume=excluded.volume, dividends=excluded.dividends, splits=excluded.splits
    """
    rows = [
        (
            ticker, b["date"], b.get("open"), b.get("high"), b.get("low"),
            b.get("close"), b.get("adj_close"), b.get("volume"),
            b.get("dividends", 0), b.get("splits", 0),
        )
        for b in bars
    ]
    conn.executemany(sql, rows)
    conn.commit()
    return len(rows)


# ---------- fundamentals ----------

def insert_fundamentals(conn, ticker, snap):
    conn.execute(
        """
        INSERT OR REPLACE INTO fundamentals
            (ticker, fetched_at, market_cap, trailing_pe, forward_pe, eps, beta,
             dividend_yield, fifty_two_high, fifty_two_low, sector, industry, raw_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ticker, now_iso(),
            snap.get("market_cap"), snap.get("trailing_pe"), snap.get("forward_pe"),
            snap.get("eps"), snap.get("beta"), snap.get("dividend_yield"),
            snap.get("fifty_two_high"), snap.get("fifty_two_low"),
            snap.get("sector"), snap.get("industry"),
            json.dumps(snap.get("raw", {})),
        ),
    )
    conn.commit()


# ---------- news ----------

def upsert_news(conn, ticker, items):
    if not items:
        return 0
    sql = """
        INSERT OR IGNORE INTO news
            (ticker, item_id, published_at, title, publisher, link, summary, sentiment, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """
    rows = [
        (
            ticker, it["item_id"], it.get("published_at"), it.get("title"),
            it.get("publisher"), it.get("link"), it.get("summary"),
            it.get("sentiment"), it.get("source"),
        )
        for it in items
    ]
    cur = conn.executemany(sql, rows)
    conn.commit()
    return cur.rowcount


# ---------- logging & stats ----------

def log_run(conn, ticker, rows_added, status, message=""):
    conn.execute(
        "INSERT INTO ingest_log (run_at, ticker, rows_added, status, message) VALUES (?, ?, ?, ?, ?)",
        (now_iso(), ticker, rows_added, status, message),
    )
    conn.commit()


def stats(conn):
    """Per-ticker summary: row count + date range of stored bars."""
    return conn.execute(
        """
        SELECT ticker,
               COUNT(*)      AS bars,
               MIN(date)     AS first_date,
               MAX(date)     AS last_date
        FROM daily_bars
        GROUP BY ticker
        ORDER BY ticker
        """
    ).fetchall()
