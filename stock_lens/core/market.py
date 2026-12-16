"""Market data: live download through yfinance, plus deterministic demo data for offline use."""

from __future__ import annotations

import hashlib
import logging
import warnings

import numpy as np
import pandas as pd

INDEX_SYMBOLS = ["^GSPC", "^VIX"]
HISTORY_PERIOD = "5y"
DEMO_START = "2020-01-01"

PRICE_COLS = ["open", "high", "low", "close", "volume"]


class DataError(Exception):
    pass


def fetch_history(ticker: str, period: str = HISTORY_PERIOD) -> pd.DataFrame:
    """Download daily OHLCV history. Returns a DataFrame indexed by date."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            logging.getLogger("yfinance").setLevel(logging.CRITICAL)
            import yfinance as yf

            raw = yf.Ticker(ticker).history(
                period=period, interval="1d", auto_adjust=True, actions=False
            )
    except Exception as exc:
        raise DataError(f"Could not download data for {ticker}: {exc}") from exc

    if raw is None or raw.empty:
        raise DataError(f"No data returned for {ticker}. Check the symbol.")

    raw = raw.rename(columns=lambda c: str(c).lower())
    needed = {"open", "high", "low", "close"}
    if not needed.issubset(raw.columns):
        raise DataError(f"Unexpected data format for {ticker}.")

    df = raw.copy()
    if "volume" not in df.columns:
        df["volume"] = 0.0
    df = df[PRICE_COLS]

    idx = pd.to_datetime(df.index)
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    df.index.name = "date"
    df = df[~df.index.duplicated(keep="last")].sort_index()

    for col in PRICE_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    df["volume"] = df["volume"].fillna(0.0)
    df = df[df["close"] > 0]

    if len(df) < 5:
        raise DataError(f"Not enough history returned for {ticker}.")
    return df[PRICE_COLS]


def fetch_fundamentals(ticker: str):
    """Current company snapshot from yfinance. Returns None on failure."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            logging.getLogger("yfinance").setLevel(logging.CRITICAL)
            import yfinance as yf

            info = yf.Ticker(ticker).info or {}
    except Exception:
        return None
    if not isinstance(info, dict) or not info:
        return None

    data = {
        "name": info.get("longName") or info.get("shortName") or ticker,
        "sector": info.get("sector") or "—",
        "industry": info.get("industry") or "—",
        "marketCap": info.get("marketCap"),
        "trailingPE": info.get("trailingPE"),
        "forwardPE": info.get("forwardPE"),
        "trailingEps": info.get("trailingEps"),
        "dividendYield": info.get("dividendYield"),
        "beta": info.get("beta"),
        "profitMargins": info.get("profitMargins"),
        "returnOnEquity": info.get("returnOnEquity"),
        "fiftyTwoWeekHigh": info.get("fiftyTwoWeekHigh"),
        "fiftyTwoWeekLow": info.get("fiftyTwoWeekLow"),
    }
    if not any(v not in (None, "—") for v in data.values()):
        return None
    return data


# ---------------------------------------------------------------------------
# Demo data (simulated). Deterministic per ticker so series extend day by day.
# ---------------------------------------------------------------------------

def _seed_for(text: str) -> int:
    return int(hashlib.md5(text.encode("utf-8")).hexdigest()[:8], 16)


def demo_history(ticker: str, end=None) -> pd.DataFrame:
    ticker = ticker.upper()
    seed = _seed_for(ticker)
    rng = np.random.default_rng(seed)
    end_ts = (pd.Timestamp(end) if end is not None else pd.Timestamp.today()).normalize()
    dates = pd.bdate_range(DEMO_START, end_ts)
    n = len(dates)

    drift = np.empty(n)
    vol = np.empty(n)
    regimes = [
        (0.0007, 0.014),
        (-0.0006, 0.028),
        (0.0002, 0.018),
        (0.0009, 0.012),
        (-0.0002, 0.022),
        (0.0005, 0.016),
    ]
    i = 0
    r_i = seed % len(regimes)
    while i < n:
        block = int(rng.integers(70, 180))
        d, v = regimes[r_i % len(regimes)]
        d = d + rng.normal(0, 0.0003)
        v = v * rng.uniform(0.8, 1.25)
        drift[i:i + block] = d
        vol[i:i + block] = v
        i += block
        r_i += 1

    rets = drift + vol * rng.standard_normal(n)
    jump_mask = rng.random(n) < 0.015
    rets[jump_mask] += rng.choice([-1, 1], size=int(jump_mask.sum())) * rng.uniform(0.03, 0.08, size=int(jump_mask.sum()))
    rets = np.clip(rets, -0.18, 0.18)

    base = 40.0 + (seed % 260)
    close = base * np.exp(np.cumsum(rets))

    if ticker == "^GSPC":
        close = close * 18.0
    elif ticker == "^VIX":
        close = np.clip(18.0 * np.exp(np.cumsum(rets * 2.2)), 9.0, 85.0)

    gap = rng.normal(0.0, 0.004, n)
    open_ = np.empty(n)
    open_[0] = close[0] * (1.0 - rng.normal(0.0, 0.003))
    open_[1:] = close[:-1] * (1.0 + gap[1:])
    high = np.maximum(open_, close) * (1.0 + np.abs(rng.normal(0.0, 0.006, n)))
    low = np.minimum(open_, close) * (1.0 - np.abs(rng.normal(0.0, 0.006, n)))

    base_volume = 1.0e6 * (0.5 + (seed % 50) / 10.0)
    volume = base_volume * np.exp(rng.normal(0.0, 0.35, n)) * (1.0 + 8.0 * np.abs(rets))

    df = pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close, "volume": volume},
        index=pd.DatetimeIndex(dates, name="date"),
    )
    return df[PRICE_COLS]


def demo_fundamentals(ticker: str) -> dict:
    ticker = ticker.upper()
    seed = _seed_for("fund:" + ticker)
    rng = np.random.default_rng(seed)
    sectors = ["Technology", "Financials", "Health Care", "Consumer", "Energy", "Industrials"]
    return {
        "name": f"{ticker} (Demo)",
        "sector": sectors[seed % len(sectors)],
        "industry": "Simulated",
        "marketCap": float(rng.uniform(2e9, 3e12)),
        "trailingPE": float(rng.uniform(8, 45)),
        "forwardPE": float(rng.uniform(8, 40)),
        "trailingEps": float(rng.uniform(1, 15)),
        "dividendYield": float(rng.uniform(0, 4)),
        "beta": float(rng.uniform(0.5, 1.8)),
        "profitMargins": float(rng.uniform(0.02, 0.35)),
        "returnOnEquity": float(rng.uniform(0.05, 0.40)),
        "fiftyTwoWeekHigh": None,
        "fiftyTwoWeekLow": None,
    }
