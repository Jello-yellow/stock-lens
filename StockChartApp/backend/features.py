"""Feature engineering: turn price, volume, market context and VIX data into model inputs."""

from __future__ import annotations

import numpy as np
import pandas as pd

FEATURES = [
    "ret_1d", "ret_5d", "ret_20d", "ret_60d",
    "price_sma20", "price_sma50", "sma10_sma50", "sma50_sma200",
    "rsi_14", "macd_hist", "bb_pos", "bb_width",
    "vol_20", "vol_ratio_5_20", "volume_ratio", "volume_change",
    "gap_ret", "intraday_ret", "range_pct", "close_pos",
    "high_52w", "drawdown_60", "up_days_5",
    "mkt_ret_1d", "mkt_ret_5d", "mkt_ret_20d", "beta_60", "rel_strength_20",
    "vix_level", "vix_change_5d",
]

FEATURE_LABELS = {
    "ret_1d": "1-day return",
    "ret_5d": "5-day return",
    "ret_20d": "20-day return",
    "ret_60d": "60-day return",
    "price_sma20": "Price vs 20-day average",
    "price_sma50": "Price vs 50-day average",
    "sma10_sma50": "10-day vs 50-day average",
    "sma50_sma200": "50-day vs 200-day average",
    "rsi_14": "RSI (14-day)",
    "macd_hist": "MACD histogram (scaled)",
    "bb_pos": "Bollinger band position",
    "bb_width": "Bollinger band width",
    "vol_20": "20-day volatility (annualized)",
    "vol_ratio_5_20": "Short vs long volatility",
    "volume_ratio": "Volume vs 20-day average",
    "volume_change": "1-day volume change",
    "gap_ret": "Overnight gap (open vs prior close)",
    "intraday_ret": "Intraday move (close vs open)",
    "range_pct": "High-low range vs close",
    "close_pos": "Close position in day's range",
    "high_52w": "Price vs 52-week high",
    "drawdown_60": "Drawdown from 60-day high",
    "up_days_5": "Up days in last 5 days",
    "mkt_ret_1d": "S&P 500 1-day return",
    "mkt_ret_5d": "S&P 500 5-day return",
    "mkt_ret_20d": "S&P 500 20-day return",
    "beta_60": "60-day beta vs S&P 500",
    "rel_strength_20": "20-day strength vs S&P 500",
    "vix_level": "VIX level",
    "vix_change_5d": "VIX 5-day change",
}

EXTRA_COLS = ["close", "sma50", "sma200", "high_20", "low_20", "max_252", "next_ret", "target"]


def build_frame(price_df: pd.DataFrame, market_df: pd.DataFrame | None) -> pd.DataFrame:
    """Build the full feature frame.

    Every feature on day T uses only data known at the close of day T.
    The target is whether day T+1 closes higher than day T.
    """
    if price_df is None or len(price_df) < 30:
        raise ValueError("Not enough price history to build features.")
    if (
        market_df is None
        or market_df.empty
        or "gspc" not in market_df.columns
        or "vix" not in market_df.columns
        or market_df["gspc"].dropna().empty
        or market_df["vix"].dropna().empty
    ):
        raise ValueError("Market context data (S&P 500 and VIX) is missing.")

    df = price_df.sort_index().copy()
    c = df["close"].astype(float)
    h = df["high"].astype(float) if "high" in df.columns else c
    l = df["low"].astype(float) if "low" in df.columns else c
    v = df["volume"].astype(float).fillna(0.0) if "volume" in df.columns else pd.Series(0.0, index=df.index)

    f = pd.DataFrame(index=df.index)
    ret = c.pct_change()
    f["ret_1d"] = ret
    f["ret_5d"] = c.pct_change(5)
    f["ret_20d"] = c.pct_change(20)
    f["ret_60d"] = c.pct_change(60)

    sma10 = c.rolling(10).mean()
    sma20 = c.rolling(20).mean()
    sma50 = c.rolling(50).mean()
    sma200 = c.rolling(200).mean()
    f["price_sma20"] = c / sma20 - 1.0
    f["price_sma50"] = c / sma50 - 1.0
    f["sma10_sma50"] = sma10 / sma50 - 1.0
    f["sma50_sma200"] = sma50 / sma200 - 1.0

    # RSI (Wilder style)
    delta = c.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)
    avg_gain = gain.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14.0, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi = rsi.where(avg_loss > 0, np.where(avg_gain > 0, 100.0, 50.0))
    rsi = rsi.where(avg_gain.notna() & avg_loss.notna())
    f["rsi_14"] = rsi

    # MACD histogram
    ema12 = c.ewm(span=12, adjust=False).mean()
    ema26 = c.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26
    signal = macd.ewm(span=9, adjust=False).mean()
    f["macd_hist"] = (macd - signal) / c

    # Bollinger bands
    std20 = c.rolling(20).std()
    upper = sma20 + 2.0 * std20
    lower = sma20 - 2.0 * std20
    f["bb_pos"] = (c - lower) / (upper - lower)
    f["bb_width"] = (upper - lower) / sma20

    # Volatility and volume
    f["vol_20"] = ret.rolling(20).std() * np.sqrt(252.0)
    vol5 = ret.rolling(5).std()
    f["vol_ratio_5_20"] = vol5 / f["vol_20"]
    vol_mean20 = v.rolling(20).mean()
    f["volume_ratio"] = v / vol_mean20.replace(0.0, np.nan)
    f["volume_change"] = v.pct_change().clip(-1.0, 5.0)

    # Intraday shape: all known at the close of day T.
    o = df["open"].astype(float) if "open" in df.columns else c
    prev_close = c.shift(1)
    f["gap_ret"] = (o / prev_close - 1.0).replace([np.inf, -np.inf], np.nan)
    f["intraday_ret"] = (c / o.replace(0.0, np.nan) - 1.0).replace([np.inf, -np.inf], np.nan)
    day_range = (h - l)
    f["range_pct"] = (day_range / c).replace([np.inf, -np.inf], np.nan)
    f["close_pos"] = ((c - l) / day_range.replace(0.0, np.nan)).clip(0.0, 1.0).fillna(0.5)

    max252 = c.rolling(252, min_periods=60).max()
    f["high_52w"] = c / max252
    f["drawdown_60"] = c / c.rolling(60).max() - 1.0
    f["up_days_5"] = (ret > 0).rolling(5).mean()

    # Market context, aligned to the stock's trading dates
    m = market_df.copy()
    m.index = pd.to_datetime(m.index).normalize()
    m = m[~m.index.duplicated(keep="last")].sort_index()
    m = m.reindex(m.index.union(df.index)).ffill().reindex(df.index)
    gspc = m["gspc"].astype(float)
    vix = m["vix"].astype(float)

    mkt_ret = gspc.pct_change()
    f["mkt_ret_1d"] = mkt_ret
    f["mkt_ret_5d"] = gspc.pct_change(5)
    f["mkt_ret_20d"] = gspc.pct_change(20)
    f["beta_60"] = ret.rolling(60).cov(mkt_ret) / mkt_ret.rolling(60).var()
    f["rel_strength_20"] = f["ret_20d"] - f["mkt_ret_20d"]
    f["vix_level"] = vix
    f["vix_change_5d"] = vix.pct_change(5)

    # Extra columns used for labels and pattern scanning (not model features)
    f["close"] = c
    f["sma50"] = sma50
    f["sma200"] = sma200
    f["high_20"] = h.rolling(20, min_periods=10).max().shift(1)
    f["low_20"] = l.rolling(20, min_periods=10).min().shift(1)
    f["max_252"] = max252

    next_ret = c.pct_change().shift(-1)
    f["next_ret"] = next_ret
    f["target"] = (next_ret > 0).astype(float).where(next_ret.notna())
    return f
