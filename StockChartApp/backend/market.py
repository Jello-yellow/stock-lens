"""Market data: live download through yfinance."""

from __future__ import annotations

import logging
import warnings

import pandas as pd

INDEX_SYMBOLS = ["^GSPC", "^VIX"]
HISTORY_PERIOD = "max"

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
