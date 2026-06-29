"""
Backtester.

Simulates the signal setups over the bars you've ingested and reports whether
they had an edge. Built specifically to AVOID the ways backtests lie:

  * No lookahead. A signal on bar i is detected using only data through bar i.
    The trade is entered at bar i+1's OPEN -- never the close of the bar you
    just "saw." (Indicators are causal: rolling/ewm only look backward, so
    reading row i never leaks future data.)
  * Gap-aware exits. If price gaps through your stop/target, you get the gap
    fill, not the ideal level.
  * Slippage on both sides. Buys fill a touch worse, sells fill a touch worse.
  * Open positions at the end of data are closed at the last close and counted,
    so the win rate isn't flattered by hiding losers that never resolved.

Exit logic: ATR-based stop and target (default 1.5R stop / 3.0R target = 2:1),
or a time stop after MAX_HOLD bars. Stop is checked before target on the same
bar (pessimistic tie-break).

Stats are trade-level (per-trade % returns), which is the honest way to measure
a signal's edge without entangling it with capital-allocation bugs. The equity
curve assumes one fully-reinvested trade at a time -- stated, not hidden.

This measures a research edge. It is not a promise of future returns, and it
does not model taxes, borrow, or position-level capital constraints.

Usage:
    python backtest.py                          # whole watchlist, all setups
    python backtest.py --ticker AAPL
    python backtest.py --setup breakout
    python backtest.py --stop 1.5 --target 3 --max-hold 15
    python backtest.py --save                   # write trades + equity CSVs
"""

import os
import csv
import argparse
from datetime import date

import pandas as pd

import config
import storage
import signals

# --- defaults (override via CLI) ---
STOP_MULT = 1.5         # stop distance = STOP_MULT * ATR below entry
TARGET_MULT = 3.0       # target distance = TARGET_MULT * ATR above entry
MAX_HOLD = 15           # bars before a time-based exit
SLIPPAGE_PCT = 0.05     # per side, percent
MIN_BARS = 60


def backtest_ticker(raw_df, setups_filter=None,
                    stop_mult=STOP_MULT, target_mult=TARGET_MULT,
                    max_hold=MAX_HOLD, slippage=SLIPPAGE_PCT):
    """Run the simulation for one ticker. Returns a list of closed trades."""
    df = signals.enrich(raw_df).reset_index(drop=True)
    n = len(df)
    trades = []
    pos = None

    for i in range(1, n):
        bar = df.iloc[i]

        # 1) handle an open position FIRST (exits resolve before new entries)
        if pos is not None:
            exit_price = exit_reason = None
            stop, target = pos["stop"], pos["target"]

            if bar.open <= stop:                       # gapped below stop
                exit_price, exit_reason = bar.open, "stop_gap"
            elif bar.low <= stop:                      # stop hit intrabar
                exit_price, exit_reason = stop, "stop"
            elif bar.open >= target:                   # gapped above target
                exit_price, exit_reason = bar.open, "target_gap"
            elif bar.high >= target:                   # target hit intrabar
                exit_price, exit_reason = target, "target"
            elif (i - pos["entry_i"]) >= max_hold:     # time stop
                exit_price, exit_reason = bar.close, "time"

            if exit_price is not None:
                fill = exit_price * (1 - slippage / 100)   # sell a touch worse
                ret = fill / pos["entry_fill"] - 1
                trades.append({
                    "ticker": pos["ticker"], "setup": pos["setup"],
                    "entry_date": pos["entry_date"], "exit_date": bar.date,
                    "entry": round(pos["entry_fill"], 4), "exit": round(fill, 4),
                    "ret_pct": round(ret * 100, 3),
                    "bars_held": i - pos["entry_i"], "exit_reason": exit_reason,
                })
                pos = None

        # 2) look for a new entry only when flat, and only if a next bar exists
        if pos is None and i < n - 1:
            fired = signals.evaluate_at(df, i)
            if setups_filter:
                fired = [f for f in fired if f["setup"] in setups_filter]
            if fired and not pd.isna(bar.atr14) and bar.atr14 > 0:
                nb = df.iloc[i + 1]                     # enter NEXT bar's open
                entry_level = nb.open
                pos = {
                    "ticker": raw_df_ticker(raw_df),
                    "setup": fired[0]["setup"],
                    "entry_i": i + 1,
                    "entry_date": nb.date,
                    "entry_fill": entry_level * (1 + slippage / 100),  # buy a touch worse
                    "stop": entry_level - stop_mult * bar.atr14,
                    "target": entry_level + target_mult * bar.atr14,
                }

    # close any still-open position at the last close (counted, not hidden)
    if pos is not None:
        last = df.iloc[-1]
        fill = last.close * (1 - slippage / 100)
        trades.append({
            "ticker": pos["ticker"], "setup": pos["setup"],
            "entry_date": pos["entry_date"], "exit_date": last.date,
            "entry": round(pos["entry_fill"], 4), "exit": round(fill, 4),
            "ret_pct": round((fill / pos["entry_fill"] - 1) * 100, 3),
            "bars_held": len(df) - 1 - pos["entry_i"], "exit_reason": "open_at_end",
        })

    return trades


def raw_df_ticker(df):
    """Helper: the ticker column isn't on the bars df, so it's injected by the caller."""
    return df.attrs.get("ticker", "?")


def summarize(trades, label=""):
    if not trades:
        return f"{label or 'ALL'}: no trades."
    rets = [t["ret_pct"] for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = (gross_win / gross_loss) if gross_loss else float("inf")
    expectancy = sum(rets) / len(rets)

    # equity curve: order by exit date, compound one trade at a time
    ordered = sorted(trades, key=lambda t: t["exit_date"])
    equity, peak, max_dd = 1.0, 1.0, 0.0
    for t in ordered:
        equity *= (1 + t["ret_pct"] / 100)
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)

    lines = [
        f"{label or 'ALL SETUPS'}",
        f"  trades:        {len(trades)}   (win {len(wins)} / loss {len(losses)})",
        f"  win rate:      {len(wins)/len(trades)*100:.1f}%",
        f"  avg trade:     {expectancy:+.2f}%",
        f"  avg win/loss:  {(gross_win/len(wins) if wins else 0):+.2f}% / "
        f"{(sum(losses)/len(losses) if losses else 0):+.2f}%",
        f"  profit factor: {pf:.2f}",
        f"  avg hold:      {sum(t['bars_held'] for t in trades)/len(trades):.1f} bars",
        f"  best / worst:  {max(rets):+.2f}% / {min(rets):+.2f}%",
        f"  equity x:      {equity:.2f}   (max drawdown {max_dd*100:.1f}%)",
    ]
    return "\n".join(lines)


def run(conn, tickers, setups_filter, **params):
    all_trades = []
    for t in tickers:
        df = storage.bars_dataframe(conn, t)
        if len(df) < MIN_BARS:
            continue
        df.attrs["ticker"] = t
        all_trades.extend(backtest_ticker(df, setups_filter, **params))
    return all_trades


def main():
    p = argparse.ArgumentParser(description="Backtest the swing setups.")
    p.add_argument("--ticker", help="single ticker (default: whole watchlist)")
    p.add_argument("--setup", choices=list(signals.SETUPS.keys()),
                   help="only this setup (default: all)")
    p.add_argument("--stop", type=float, default=STOP_MULT)
    p.add_argument("--target", type=float, default=TARGET_MULT)
    p.add_argument("--max-hold", type=int, default=MAX_HOLD)
    p.add_argument("--slippage", type=float, default=SLIPPAGE_PCT)
    p.add_argument("--save", action="store_true")
    args = p.parse_args()

    conn = storage.connect(config.DB_PATH)
    tickers = [args.ticker.upper()] if args.ticker else storage.get_watchlist(conn)
    setups_filter = [args.setup] if args.setup else None
    params = dict(stop_mult=args.stop, target_mult=args.target,
                  max_hold=args.max_hold, slippage=args.slippage)

    trades = run(conn, tickers, setups_filter, **params)

    print(f"BACKTEST  -  {date.today()}")
    print(f"params: stop {args.stop}xATR, target {args.target}xATR, "
          f"max-hold {args.max_hold} bars, slippage {args.slippage}%/side")
    print("=" * 60)
    print(summarize(trades))
    print()
    # per-setup breakdown
    for name in signals.SETUPS:
        sub = [t for t in trades if t["setup"] == name]
        if sub:
            print(summarize(sub, label=name))
            print()
    print("=" * 60)
    print("In-sample research result. Not trade advice or a return forecast.")

    if args.save and trades:
        os.makedirs("outputs", exist_ok=True)
        path = os.path.join("outputs", f"trades_{date.today()}.csv")
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(trades[0].keys()))
            w.writeheader()
            w.writerows(trades)
        print(f"\nSaved {len(trades)} trades -> {path}")


if __name__ == "__main__":
    main()
