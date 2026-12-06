"""Setup Truth Test: backtest the chart setups most often sold to retail traders.

Every setup goes long at the next day's open after its signal and exits on the
same rule, so the only thing that differs is the entry signal. Each setup is
compared with a baseline that enters on every day with the same exit rule: a
setup only has an edge if it beats entering at random.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

STOP_ATR = 2.0
TARGET_ATR = 4.0
MAX_HOLD = 20
COST_ROUND_TRIP = 0.0025


@dataclass(frozen=True)
class Setup:
    key: str
    name: str
    rule: str


SETUPS = [
    Setup("ema_cross", "EMA 20/50 crossover", "20 EMA crosses above 50 EMA"),
    Setup("rsi_oversold", "RSI oversold bounce", "RSI(14) crosses back above 30"),
    Setup("breakout_20d", "20-day high breakout", "Close above the highest high of the previous 20 days"),
    Setup("supertrend", "Supertrend buy", "Supertrend(10,3) flips from red to green"),
    Setup("macd_cross", "MACD crossover", "MACD(12,26) crosses above its 9-day signal line"),
    Setup("bb_bounce", "Bollinger Band bounce", "Close back above the lower band (20, 2) after closing below it"),
    Setup("engulfing", "Bullish engulfing", "Green candle whose body engulfs the previous red candle's body"),
    Setup("hammer_low", "Hammer at support", "Hammer candle making a 20-day low"),
    Setup("volume_breakout", "Volume breakout", "20-day high breakout on at least 2x average volume"),
    Setup("inside_bar", "Inside bar breakout", "Close above the high of an inside bar"),
]


def _ema(s: pd.Series, n: int) -> pd.Series:
    return s.ewm(span=n, adjust=False).mean()


def _rsi(close: pd.Series, n: int = 14) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def _atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["Close"].shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def _supertrend_up(df: pd.DataFrame, n: int = 10, mult: float = 3.0) -> pd.Series:
    hl2 = (df["High"] + df["Low"]) / 2
    atr = _atr(df, n).to_numpy()
    close = df["Close"].to_numpy()
    upper = (hl2 + mult * atr).to_numpy()
    lower = (hl2 - mult * atr).to_numpy()
    fu, fl = upper.copy(), lower.copy()
    up = np.ones(len(df), dtype=bool)
    for i in range(1, len(df)):
        fu[i] = upper[i] if (upper[i] < fu[i - 1] or close[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lower[i] if (lower[i] > fl[i - 1] or close[i - 1] < fl[i - 1]) else fl[i - 1]
        if up[i - 1]:
            up[i] = close[i] >= fl[i]
        else:
            up[i] = close[i] > fu[i]
    return pd.Series(up, index=df.index)


def _crossed_above(a: pd.Series, b) -> pd.Series:
    return (a > b) & (a.shift() <= (b.shift() if isinstance(b, pd.Series) else b))


def signals(df: pd.DataFrame) -> dict[str, pd.Series]:
    o, h, l, c, v = (df[k] for k in ("Open", "High", "Low", "Close", "Volume"))
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    prev_high20 = h.shift().rolling(20).max()
    mid = c.rolling(20).mean()
    lower_bb = mid - 2 * c.rolling(20).std()
    macd = _ema(c, 12) - _ema(c, 26)
    st_up = _supertrend_up(df)
    lower_wick = pd.concat([o, c], axis=1).min(axis=1) - l
    upper_wick = h - pd.concat([o, c], axis=1).max(axis=1)
    inside = (h < h.shift()) & (l > l.shift())

    out = {
        "ema_cross": _crossed_above(_ema(c, 20), _ema(c, 50)),
        "rsi_oversold": _crossed_above(_rsi(c), 30),
        "breakout_20d": c > prev_high20,
        "supertrend": st_up & ~st_up.shift(fill_value=True),
        "macd_cross": _crossed_above(macd, _ema(macd, 9)),
        "bb_bounce": (c > lower_bb) & (c.shift() < lower_bb.shift()),
        "engulfing": (c > o) & (c.shift() < o.shift()) & (c >= o.shift()) & (o <= c.shift()),
        "hammer_low": (lower_wick >= 2 * body) & (upper_wick <= 0.3 * rng) & (l <= l.rolling(20).min()),
        "volume_breakout": (c > prev_high20) & (v.shift().rolling(20).mean() > 0) & (v >= 2 * v.shift().rolling(20).mean()),
        "inside_bar": inside.shift(fill_value=False) & (c > h.shift()),
    }
    out["breakout_20d"] = out["breakout_20d"] & ~out["breakout_20d"].shift(fill_value=False)
    out["volume_breakout"] = out["volume_breakout"] & ~out["volume_breakout"].shift(fill_value=False)
    warm = pd.Series(np.arange(len(df)) >= 60, index=df.index)
    return {k: (s.fillna(False).astype(bool) & warm) for k, s in out.items()}


def simulate(df: pd.DataFrame, entries: pd.Series) -> pd.DataFrame:
    """Enter at the next open after each signal; exit at stop, target or MAX_HOLD days.

    If stop and target fall inside the same day's range, the stop is assumed hit first.
    """
    o, h, l, c = (df[k].to_numpy(float) for k in ("Open", "High", "Low", "Close"))
    atr = _atr(df).to_numpy(float)
    idx = np.flatnonzero(entries.to_numpy())
    rows = []
    n = len(df)
    for i in idx:
        e = i + 1
        if e >= n or not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        entry = o[e]
        stop, target = entry - STOP_ATR * atr[i], entry + TARGET_ATR * atr[i]
        last = min(e + MAX_HOLD - 1, n - 1)
        if last - e + 1 < MAX_HOLD and last == n - 1:
            continue
        exit_px, how, j = c[last], "time", last
        for j in range(e, last + 1):
            if o[j] <= stop and j > e:
                exit_px, how = o[j], "stop"
                break
            if l[j] <= stop:
                exit_px, how = stop, "stop"
                break
            if o[j] >= target and j > e:
                exit_px, how = o[j], "target"
                break
            if h[j] >= target:
                exit_px, how = target, "target"
                break
        else:
            j = last
        rows.append((df.index[i], df.index[e], df.index[j], entry, exit_px, how, exit_px / entry - 1 - COST_ROUND_TRIP, j - e + 1))
    return pd.DataFrame(rows, columns=["signal_date", "entry_date", "exit_date", "entry", "exit", "exit_reason", "net_return", "bars"])


def _stats(trades: pd.DataFrame) -> dict:
    if trades.empty:
        return {"trades": 0, "win_rate": np.nan, "avg_net_return": np.nan, "profit_factor": np.nan, "avg_bars": np.nan, "std": np.nan}
    r = trades["net_return"]
    gains, losses = r[r > 0].sum(), -r[r < 0].sum()
    return {
        "trades": int(len(r)),
        "win_rate": float((r > 0).mean()),
        "avg_net_return": float(r.mean()),
        "profit_factor": float(gains / losses) if losses > 0 else np.inf,
        "avg_bars": float(trades["bars"].mean()),
        "std": float(r.std(ddof=1)) if len(r) > 1 else np.nan,
    }


def _verdict(t: float) -> str:
    """Trades overlap in time, so t is optimistic: demand |t| >= 3, not 2."""
    if not np.isfinite(t):
        return "Too few trades"
    if t >= 3:
        return "Beats random entry"
    if t <= -3:
        return "Worse than random entry"
    return "No real edge"


def run(data: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return (summary per setup incl. baseline, all trades)."""
    all_trades = []
    for ticker, df in data.items():
        df = df.dropna(subset=["Open", "High", "Low", "Close"])
        if len(df) < 120:
            continue
        sig = signals(df)
        sig["baseline"] = pd.Series(np.arange(len(df)) >= 60, index=df.index)
        for key, s in sig.items():
            t = simulate(df, s)
            if not t.empty:
                t.insert(0, "setup", key)
                t.insert(1, "ticker", ticker)
                all_trades.append(t)
    trades = pd.concat(all_trades, ignore_index=True) if all_trades else pd.DataFrame()

    names = {s.key: (s.name, s.rule) for s in SETUPS}
    names["baseline"] = ("Random entry (baseline)", "Enter every day, same exit rule")
    base = _stats(trades[trades["setup"] == "baseline"]) if not trades.empty else _stats(pd.DataFrame())
    rows = []
    for key in [s.key for s in SETUPS] + ["baseline"]:
        st_ = _stats(trades[trades["setup"] == key]) if not trades.empty else _stats(pd.DataFrame())
        st_["edge_vs_random"] = st_["avg_net_return"] - base["avg_net_return"]
        se = st_["std"] / np.sqrt(st_["trades"]) if st_["trades"] else np.nan
        st_["edge_t"] = st_["edge_vs_random"] / se if se and np.isfinite(se) and key != "baseline" else np.nan
        st_["verdict"] = _verdict(st_["edge_t"]) if key != "baseline" else "Benchmark"
        st_.pop("std")
        rows.append({"setup": key, "name": names[key][0], "rule": names[key][1], **st_})
    summary = pd.DataFrame(rows)
    return summary, trades
