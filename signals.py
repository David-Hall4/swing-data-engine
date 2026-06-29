"""
Signal rules. Each setup is a function that looks at the most recent COMPLETE
bar of an enriched DataFrame and decides whether it fired, returning a short
human-readable reason. This is deliberately rule-based and transparent -- you
want to be able to explain every candidate, and later let the LLM layer narrate
the same reasons in plain English.

These are screening heuristics for research, NOT trade advice.
"""

import pandas as pd

import indicators as ind


# --- tunable thresholds (kept here so they're easy to find and adjust) ---
PULLBACK_RSI_MAX = 45        # how oversold the dip must get in an uptrend
BREAKOUT_LOOKBACK = 20       # N-day high to break
BREAKOUT_VOL_MULT = 1.3      # volume must exceed this x the 20d average
MEANREV_RSI_MAX = 30         # oversold threshold for mean reversion


def enrich(df: pd.DataFrame) -> pd.DataFrame:
    """Attach all indicator columns the signals need. Expects columns:
    date, open, high, low, close, volume (ascending by date)."""
    df = df.copy()
    df["sma20"] = ind.sma(df["close"], 20)
    df["sma50"] = ind.sma(df["close"], 50)
    df["sma200"] = ind.sma(df["close"], 200)
    df["rsi14"] = ind.rsi(df["close"], 14)
    df["atr14"] = ind.atr(df["high"], df["low"], df["close"], 14)
    df["vol_avg20"] = ind.volume_avg(df["volume"], 20)
    # highest high of the PRIOR n bars (excludes today, so a close above it is a real break)
    df["prior_high"] = df["high"].shift(1).rolling(BREAKOUT_LOOKBACK, min_periods=BREAKOUT_LOOKBACK).max()
    return df


def trend_pullback(last, prev):
    """Uptrend + a controlled dip that's starting to turn back up."""
    uptrend = last.close > last.sma200 and last.sma50 > last.sma200
    dipped = last.rsi14 < PULLBACK_RSI_MAX and last.close >= last.sma50
    turning_up = last.close > prev.close
    if uptrend and dipped and turning_up:
        return f"uptrend pullback (RSI {last.rsi14:.0f}, holding 50DMA, turning up)"
    return None


def breakout(last, prev):
    """Close above the prior N-day high on above-average volume."""
    if pd.isna(last.prior_high) or pd.isna(last.vol_avg20):
        return None
    broke = last.close > last.prior_high
    volume_confirms = last.volume > BREAKOUT_VOL_MULT * last.vol_avg20
    if broke and volume_confirms:
        vx = last.volume / last.vol_avg20
        return f"{BREAKOUT_LOOKBACK}d breakout on {vx:.1f}x volume"
    return None


def mean_reversion(last, prev):
    """Oversold and stretched below the short-term average -- bounce candidate."""
    if pd.isna(last.sma20):
        return None
    oversold = last.rsi14 < MEANREV_RSI_MAX
    stretched = last.close < last.sma20
    if oversold and stretched:
        below = (last.sma20 - last.close) / last.sma20 * 100
        return f"oversold mean-reversion (RSI {last.rsi14:.0f}, {below:.1f}% below 20DMA)"
    return None


SETUPS = {
    "trend_pullback": trend_pullback,
    "breakout": breakout,
    "mean_reversion": mean_reversion,
}


def evaluate_at(df: pd.DataFrame, i: int):
    """
    Run every setup against bar `i` (using bar i and i-1 only -- never future
    data). Returns a list of {"setup", "reason"} for the ones that fired.
    This is the single source of truth for both the live report and the
    backtest, so they can never drift apart.
    """
    if i < 1 or i >= len(df):
        return []
    last, prev = df.iloc[i], df.iloc[i - 1]
    fired = []
    for name, fn in SETUPS.items():
        try:
            reason = fn(last, prev)
        except Exception:
            reason = None
        if reason:
            fired.append({"setup": name, "reason": reason})
    return fired


def evaluate(df: pd.DataFrame):
    """Run all setups against the latest bar (live use). Returns [] if too short."""
    if len(df) < 2:
        return []
    return evaluate_at(df, len(df) - 1)
