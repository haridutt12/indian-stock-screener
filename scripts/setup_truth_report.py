"""Run the Setup Truth Test on Nifty 50 stocks and write the results to reports/setup_truth/.

Usage: python scripts/setup_truth_report.py [--universe nifty50|world] [--years 10]
"""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analysis.setup_truth import COST_ROUND_TRIP, MAX_HOLD, STOP_ATR, TARGET_ATR, run  # noqa: E402
from config.stock_universe import NIFTY_50  # noqa: E402


WORLD_INDICES = {
    "^GSPC": "S&P 500 (US)",
    "^NDX": "Nasdaq 100 (US)",
    "^RUT": "Russell 2000 (US)",
    "^N225": "Nikkei 225 (Japan)",
    "1306.T": "TOPIX, via its largest ETF (Japan)",
    "000001.SS": "Shanghai Composite (China)",
    "^HSI": "Hang Seng (Hong Kong)",
    "^FTSE": "FTSE 100 (UK)",
    "^GDAXI": "DAX (Germany)",
    "^FCHI": "CAC 40 (France)",
    "^GSPTSE": "S&P/TSX (Canada)",
    "^NSEI": "Nifty 50 (India)",
}


def load(tickers: list[str], years: int) -> dict[str, pd.DataFrame]:
    raw = yf.download(tickers, period=f"{years}y", interval="1d", auto_adjust=True,
                      group_by="ticker", progress=False, threads=True)
    out = {}
    for t in tickers:
        try:
            df = raw[t][["Open", "High", "Low", "Close", "Volume"]].dropna()
        except KeyError:
            continue
        if len(df) > 250:
            out[t] = df
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=["nifty50", "world"], default="nifty50")
    ap.add_argument("--years", type=int, default=10)
    args = ap.parse_args()

    if args.universe == "world":
        tickers, label, folder = list(WORLD_INDICES), "major world stock indices", "setup_truth_world"
    else:
        tickers, label, folder = sorted(NIFTY_50.values()), "Nifty 50 stocks", "setup_truth"
    data = load(tickers, args.years)
    summary, trades = run(data)

    outdir = ROOT / "reports" / folder
    outdir.mkdir(parents=True, exist_ok=True)
    summary.to_csv(outdir / "summary.csv", index=False)
    trades.to_csv(outdir / "trades.csv.gz", index=False, compression="gzip")

    start = min(df.index.min() for df in data.values()).date()
    end = max(df.index.max() for df in data.values()).date()
    meta = (
        f"Run on {date.today()} | {len(data)} {label} ({', '.join(data)}) | {start} to {end} | daily data, adjusted\n"
        f"Entry next day's open; stop {STOP_ATR}x ATR(14), target {TARGET_ATR}x ATR(14), max hold {MAX_HOLD} days; "
        f"stop assumed first if both hit in a day; costs {COST_ROUND_TRIP:.2%} round trip\n"
    )
    (outdir / "meta.txt").write_text(meta)

    show = summary.copy()
    for col in ("win_rate", "avg_net_return", "edge_vs_random"):
        show[col] = (show[col] * 100).round(2)
    show["profit_factor"] = show["profit_factor"].round(2)
    show["avg_bars"] = show["avg_bars"].round(1)
    show["edge_t"] = show["edge_t"].round(1)
    print(meta)
    print(show[["name", "trades", "win_rate", "avg_net_return", "profit_factor", "edge_vs_random", "edge_t", "verdict"]].to_string(index=False))


if __name__ == "__main__":
    main()
