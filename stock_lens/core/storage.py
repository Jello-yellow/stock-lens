"""SQLite storage for Stock Lens: watchlist, prices, predictions, model stats, patterns."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS watchlist (
    ticker TEXT PRIMARY KEY,
    added_at TEXT
);
CREATE TABLE IF NOT EXISTS prices (
    ticker TEXT NOT NULL,
    date TEXT NOT NULL,
    open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (ticker, date)
);
CREATE TABLE IF NOT EXISTS fundamentals (
    ticker TEXT PRIMARY KEY,
    updated_at TEXT,
    data TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    created_at TEXT,
    as_of_date TEXT NOT NULL,
    prob_up REAL,
    signal TEXT,
    conviction REAL,
    price REAL,
    model_name TEXT,
    metrics TEXT,
    top_drivers TEXT,
    features TEXT,
    actual_return REAL,
    actual_direction TEXT,
    correct INTEGER,
    resolved_at TEXT,
    UNIQUE (ticker, as_of_date)
);
CREATE TABLE IF NOT EXISTS model_stats (
    ticker TEXT PRIMARY KEY,
    trained_at TEXT,
    data TEXT
);
CREATE TABLE IF NOT EXISTS patterns (
    ticker TEXT PRIMARY KEY,
    scanned_at TEXT,
    data TEXT
);
"""

PRICE_COLS = ["open", "high", "low", "close", "volume"]


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=20)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()

    # ---------- settings ----------
    def get_setting(self, key: str, default=None):
        conn = self._connect()
        try:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default
        finally:
            conn.close()

    def set_setting(self, key: str, value) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)),
                )
                conn.commit()
            finally:
                conn.close()

    # ---------- watchlist ----------
    def list_watchlist(self) -> list[str]:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT ticker FROM watchlist ORDER BY added_at, ticker").fetchall()
            return [r["ticker"] for r in rows]
        finally:
            conn.close()

    def add_ticker(self, ticker: str) -> None:
        ticker = ticker.strip().upper()
        if not ticker:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR IGNORE INTO watchlist(ticker, added_at) VALUES(?, ?)",
                    (ticker, datetime.now().isoformat(timespec="seconds")),
                )
                conn.commit()
            finally:
                conn.close()

    def remove_ticker(self, ticker: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM watchlist WHERE ticker=?", (ticker,))
                conn.commit()
            finally:
                conn.close()

    # ---------- prices ----------
    def upsert_prices(self, ticker: str, df: pd.DataFrame) -> int:
        ticker = ticker.upper()
        if df is None or df.empty:
            return 0
        rows = []
        for idx, r in df.iterrows():
            d = idx.strftime("%Y-%m-%d") if hasattr(idx, "strftime") else str(idx)[:10]
            try:
                o, h, l, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
                v = float(r.get("volume", 0.0) or 0.0)
            except (TypeError, ValueError, KeyError):
                continue
            if any(pd.isna(x) for x in (o, h, l, c)):
                continue
            rows.append((ticker, d, o, h, l, c, v))
        if not rows:
            return 0
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    "INSERT INTO prices(ticker, date, open, high, low, close, volume) "
                    "VALUES(?,?,?,?,?,?,?) "
                    "ON CONFLICT(ticker, date) DO UPDATE SET "
                    "open=excluded.open, high=excluded.high, low=excluded.low, "
                    "close=excluded.close, volume=excluded.volume",
                    rows,
                )
                conn.commit()
            finally:
                conn.close()
        return len(rows)

    def get_prices(self, ticker: str) -> pd.DataFrame:
        ticker = ticker.upper()
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT date, open, high, low, close, volume FROM prices "
                "WHERE ticker=? ORDER BY date",
                (ticker,),
            ).fetchall()
        finally:
            conn.close()
        if not rows:
            return pd.DataFrame(columns=PRICE_COLS)
        df = pd.DataFrame([dict(r) for r in rows])
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date").astype(float).sort_index()
        df.index.name = "date"
        return df[PRICE_COLS]

    def latest_price_date(self, ticker: str):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT MAX(date) AS d FROM prices WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            return row["d"] if row and row["d"] else None
        finally:
            conn.close()

    # ---------- fundamentals ----------
    def save_fundamentals(self, ticker: str, data: dict) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO fundamentals(ticker, updated_at, data) VALUES(?,?,?) "
                    "ON CONFLICT(ticker) DO UPDATE SET updated_at=excluded.updated_at, data=excluded.data",
                    (ticker.upper(), datetime.now().isoformat(timespec="seconds"), json.dumps(data)),
                )
                conn.commit()
            finally:
                conn.close()

    def get_fundamentals(self, ticker: str):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT updated_at, data FROM fundamentals WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            if not row:
                return None, None
            try:
                return json.loads(row["data"]), row["updated_at"]
            except Exception:
                return None, None
        finally:
            conn.close()

    # ---------- predictions ----------
    def save_prediction(self, pred: dict) -> None:
        """Insert or update the prediction for (ticker, as_of_date). Actual outcome fields are kept."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO predictions(ticker, created_at, as_of_date, prob_up, signal, "
                    "conviction, price, model_name, metrics, top_drivers, features) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(ticker, as_of_date) DO UPDATE SET "
                    "created_at=excluded.created_at, prob_up=excluded.prob_up, signal=excluded.signal, "
                    "conviction=excluded.conviction, price=excluded.price, model_name=excluded.model_name, "
                    "metrics=excluded.metrics, top_drivers=excluded.top_drivers, features=excluded.features",
                    (
                        pred["ticker"].upper(),
                        pred.get("created_at"),
                        pred["as_of_date"],
                        pred.get("prob_up"),
                        pred.get("signal"),
                        pred.get("conviction"),
                        pred.get("price"),
                        pred.get("model_name"),
                        json.dumps(pred.get("metrics") or {}),
                        json.dumps(pred.get("top_drivers") or []),
                        json.dumps(pred.get("features") or {}),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_predictions(self, ticker: str, limit: int = 12) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM predictions WHERE ticker=? ORDER BY as_of_date DESC LIMIT ?",
                (ticker.upper(), limit),
            ).fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            d = dict(r)
            for key in ("metrics", "top_drivers", "features"):
                try:
                    d[key] = json.loads(d.get(key) or ("{}" if key == "metrics" else "[]" if key == "top_drivers" else "{}"))
                except Exception:
                    d[key] = {} if key != "top_drivers" else []
            out.append(d)
        return out

    def get_latest_prediction(self, ticker: str):
        rows = self.get_predictions(ticker, limit=1)
        return rows[0] if rows else None

    def unresolved_predictions(self) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM predictions WHERE actual_direction IS NULL ORDER BY as_of_date"
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def resolve_prediction(self, pred_id: int, actual_return: float, actual_direction: str,
                           correct, resolved_at: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE predictions SET actual_return=?, actual_direction=?, correct=?, resolved_at=? "
                    "WHERE id=?",
                    (actual_return, actual_direction, correct, resolved_at, pred_id),
                )
                conn.commit()
            finally:
                conn.close()

    def prediction_hit_stats(self) -> tuple[int, int, int]:
        """Return (resolved_count, directional_calls, correct_calls)."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS resolved, "
                "SUM(CASE WHEN correct IS NOT NULL THEN 1 ELSE 0 END) AS calls, "
                "SUM(CASE WHEN correct = 1 THEN 1 ELSE 0 END) AS hits "
                "FROM predictions WHERE actual_direction IS NOT NULL"
            ).fetchone()
        finally:
            conn.close()
        return int(row["resolved"] or 0), int(row["calls"] or 0), int(row["hits"] or 0)

    # ---------- model stats ----------
    def save_model_stats(self, ticker: str, data: dict) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO model_stats(ticker, trained_at, data) VALUES(?,?,?) "
                    "ON CONFLICT(ticker) DO UPDATE SET trained_at=excluded.trained_at, data=excluded.data",
                    (ticker.upper(), data.get("trained_at"), json.dumps(data)),
                )
                conn.commit()
            finally:
                conn.close()

    def get_model_stats(self, ticker: str):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT data FROM model_stats WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["data"])
            except Exception:
                return None
        finally:
            conn.close()

    def get_all_model_stats(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT ticker, data FROM model_stats").fetchall()
        finally:
            conn.close()
        out = {}
        for r in rows:
            try:
                out[r["ticker"]] = json.loads(r["data"])
            except Exception:
                continue
        return out

    # ---------- patterns ----------
    def save_patterns(self, ticker: str, data: dict) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO patterns(ticker, scanned_at, data) VALUES(?,?,?) "
                    "ON CONFLICT(ticker) DO UPDATE SET scanned_at=excluded.scanned_at, data=excluded.data",
                    (ticker.upper(), data.get("scanned_at"), json.dumps(data)),
                )
                conn.commit()
            finally:
                conn.close()

    def get_patterns(self, ticker: str):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT data FROM patterns WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["data"])
            except Exception:
                return None
        finally:
            conn.close()

    def get_all_patterns(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT ticker, data FROM patterns").fetchall()
        finally:
            conn.close()
        out = {}
        for r in rows:
            try:
                out[r["ticker"]] = json.loads(r["data"])
            except Exception:
                continue
        return out

    # ---------- maintenance ----------
    def reset_market_data(self) -> None:
        """Clear all recorded market data (used when switching live/demo mode)."""
        with self._lock:
            conn = self._connect()
            try:
                for table in ("prices", "fundamentals", "predictions", "model_stats", "patterns"):
                    conn.execute(f"DELETE FROM {table}")
                conn.execute("DELETE FROM settings WHERE key IN ('has_data', 'last_refresh')")
                conn.commit()
            finally:
                conn.close()
