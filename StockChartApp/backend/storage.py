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
CREATE TABLE IF NOT EXISTS model_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    trained_at TEXT,
    data TEXT
);
CREATE INDEX IF NOT EXISTS idx_model_history_ticker ON model_history(ticker, id);
CREATE TABLE IF NOT EXISTS model_choices (
    ticker TEXT PRIMARY KEY,
    choice TEXT NOT NULL,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    choice TEXT NOT NULL,
    created_at TEXT,
    is_created INTEGER NOT NULL DEFAULT 0,
    overwrite_training INTEGER NOT NULL DEFAULT 0,
    UNIQUE (ticker, choice)
);
CREATE INDEX IF NOT EXISTS idx_bots_ticker ON bots(ticker, id);
CREATE TABLE IF NOT EXISTS bot_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER NOT NULL,
    ticker TEXT NOT NULL,
    created_at TEXT,
    as_of_date TEXT NOT NULL,
    prob_up REAL,
    raw_prob_up REAL,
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
    UNIQUE (bot_id, as_of_date)
);
CREATE INDEX IF NOT EXISTS idx_bot_predictions_bot ON bot_predictions(bot_id, as_of_date);
"""

DEFAULT_MODEL_CHOICE = "AUTO"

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
            self._migrate_schema(conn)
            self._seed_bots(conn)
            self._migrate_predictions(conn)
            conn.commit()
        finally:
            conn.close()

    def _migrate_schema(self, conn: sqlite3.Connection) -> None:
        """Add columns introduced after the first per-bot release."""
        def table_cols(table: str) -> set[str]:
            return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}

        bot_cols = table_cols("bots")
        added_created = False
        if "is_created" not in bot_cols:
            conn.execute("ALTER TABLE bots ADD COLUMN is_created INTEGER NOT NULL DEFAULT 0")
            added_created = True
        if "overwrite_training" not in bot_cols:
            conn.execute("ALTER TABLE bots ADD COLUMN overwrite_training INTEGER NOT NULL DEFAULT 0")
        if added_created:
            # Bots after the first one for a stock are user-added bots.
            conn.execute(
                "UPDATE bots SET is_created=1 WHERE id NOT IN "
                "(SELECT MIN(id) FROM bots GROUP BY ticker)"
            )
        if "raw_prob_up" not in table_cols("bot_predictions"):
            conn.execute("ALTER TABLE bot_predictions ADD COLUMN raw_prob_up REAL")

    def _seed_bots(self, conn: sqlite3.Connection) -> None:
        """Give each watched stock one bot, keeping its saved model choice."""
        rows = conn.execute("SELECT ticker FROM watchlist").fetchall()
        now = datetime.now().isoformat(timespec="seconds")
        for row in rows:
            ticker = row["ticker"]
            exists = conn.execute(
                "SELECT 1 FROM bots WHERE ticker=? LIMIT 1", (ticker,)
            ).fetchone()
            if exists:
                continue
            saved = conn.execute(
                "SELECT choice FROM model_choices WHERE ticker=?", (ticker,)
            ).fetchone()
            choice = saved["choice"] if saved and saved["choice"] else DEFAULT_MODEL_CHOICE
            conn.execute(
                "INSERT OR IGNORE INTO bots(ticker, choice, created_at, is_created, overwrite_training) "
                "VALUES(?,?,?,0,0)",
                (ticker, choice, now),
            )

    def _migrate_predictions(self, conn: sqlite3.Connection) -> None:
        """Move the old single-stock predictions to each stock's main bot once."""
        done = conn.execute(
            "SELECT value FROM settings WHERE key='bot_predictions_migrated'"
        ).fetchone()
        if done:
            return
        rows = conn.execute("SELECT * FROM predictions").fetchall()
        for row in rows:
            primary = conn.execute(
                "SELECT id FROM bots WHERE ticker=? ORDER BY id LIMIT 1", (row["ticker"],)
            ).fetchone()
            if not primary:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO bot_predictions(bot_id, ticker, created_at, as_of_date, "
                "prob_up, signal, conviction, price, model_name, metrics, top_drivers, features, "
                "actual_return, actual_direction, correct, resolved_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    primary["id"], row["ticker"], row["created_at"], row["as_of_date"],
                    row["prob_up"], row["signal"], row["conviction"], row["price"],
                    row["model_name"], row["metrics"], row["top_drivers"], row["features"],
                    row["actual_return"], row["actual_direction"], row["correct"], row["resolved_at"],
                ),
            )
        conn.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES('bot_predictions_migrated', '1')"
        )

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
                has_bot = conn.execute(
                    "SELECT 1 FROM bots WHERE ticker=? LIMIT 1", (ticker,)
                ).fetchone()
                if not has_bot:
                    conn.execute(
                        "INSERT OR IGNORE INTO bots(ticker, choice, created_at, is_created, overwrite_training) "
                        "VALUES(?,?,?,0,0)",
                        (ticker, DEFAULT_MODEL_CHOICE, datetime.now().isoformat(timespec="seconds")),
                    )
                conn.commit()
            finally:
                conn.close()

    def remove_ticker(self, ticker: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM watchlist WHERE ticker=?", (ticker,))
                conn.execute("DELETE FROM model_choices WHERE ticker=?", (ticker,))
                conn.execute("DELETE FROM bots WHERE ticker=?", (ticker,))
                conn.execute("DELETE FROM bot_predictions WHERE ticker=?", (ticker,))
                conn.commit()
            finally:
                conn.close()

    # ---------- bots (each bot is one ticker + one model choice) ----------
    def list_bots(self, ticker: str | None = None) -> list[dict]:
        conn = self._connect()
        try:
            if ticker:
                rows = conn.execute(
                    "SELECT id, ticker, choice, created_at, is_created, overwrite_training FROM bots WHERE ticker=? ORDER BY id",
                    (ticker.upper(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, ticker, choice, created_at, is_created, overwrite_training FROM bots ORDER BY id"
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_bot(self, bot_id: int):
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT id, ticker, choice, created_at, is_created, overwrite_training FROM bots WHERE id=?",
                (int(bot_id),),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    def get_primary_bot(self, ticker: str):
        rows = self.list_bots(ticker)
        return rows[0] if rows else None

    def count_bots(self, ticker: str) -> int:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM bots WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            return int(row["n"] or 0)
        finally:
            conn.close()

    def add_bot(self, ticker: str, choice: str, is_created: bool = True) -> dict:
        ticker = ticker.upper()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "INSERT INTO bots(ticker, choice, created_at, is_created, overwrite_training) "
                    "VALUES(?,?,?,?,0)",
                    (ticker, choice, datetime.now().isoformat(timespec="seconds"),
                     1 if is_created else 0),
                )
                conn.commit()
                bot_id = cur.lastrowid
            except sqlite3.IntegrityError:
                raise ValueError(f"{ticker} already has a bot with that model.")
            finally:
                conn.close()
        return self.get_bot(bot_id)

    def set_bot_choice(self, bot_id: int, choice: str):
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT ticker FROM bots WHERE id=?", (int(bot_id),)
                ).fetchone()
                if not row:
                    return None
                ticker = row["ticker"]
                try:
                    conn.execute(
                        "UPDATE bots SET choice=? WHERE id=?", (choice, int(bot_id))
                    )
                except sqlite3.IntegrityError:
                    raise ValueError(f"{ticker} already has a bot with that model.")
                primary = conn.execute(
                    "SELECT id FROM bots WHERE ticker=? ORDER BY id LIMIT 1", (ticker,)
                ).fetchone()
                if primary and int(primary["id"]) == int(bot_id):
                    conn.execute(
                        "INSERT INTO model_choices(ticker, choice, updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(ticker) DO UPDATE SET choice=excluded.choice, updated_at=excluded.updated_at",
                        (ticker, choice, datetime.now().isoformat(timespec="seconds")),
                    )
                conn.commit()
            finally:
                conn.close()
        return self.get_bot(bot_id)

    def set_bot_overwrite(self, bot_id: int, enabled: bool):
        """Allow one user-added bot to overwrite its own saved training data."""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, is_created FROM bots WHERE id=?", (int(bot_id),)
                ).fetchone()
                if not row:
                    return None
                if not int(row["is_created"] or 0):
                    raise ValueError("Only added bots can overwrite their training data.")
                conn.execute(
                    "UPDATE bots SET overwrite_training=? WHERE id=?",
                    (1 if enabled else 0, int(bot_id)),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_bot(bot_id)

    def remove_bot(self, bot_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM bots WHERE id=?", (int(bot_id),))
                conn.execute("DELETE FROM bot_predictions WHERE bot_id=?", (int(bot_id),))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ---------- model choices (kept for the primary bot) ----------
    def get_model_choice(self, ticker: str) -> str:
        bot = self.get_primary_bot(ticker)
        if bot:
            return bot["choice"]
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT choice FROM model_choices WHERE ticker=?", (ticker.upper(),)
            ).fetchone()
            return row["choice"] if row else DEFAULT_MODEL_CHOICE
        finally:
            conn.close()

    def set_model_choice(self, ticker: str, choice: str) -> None:
        bot = self.get_primary_bot(ticker)
        if bot:
            self.set_bot_choice(bot["id"], choice)
            return
        self.add_bot(ticker, choice, is_created=False)

    def get_all_model_choices(self) -> dict:
        conn = self._connect()
        try:
            rows = conn.execute("SELECT ticker, choice FROM bots ORDER BY id").fetchall()
        finally:
            conn.close()
        out = {}
        for r in rows:
            if r["ticker"] not in out:
                out[r["ticker"]] = r["choice"]
        return out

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

    # ---------- predictions (one history per bot) ----------
    def save_bot_prediction(self, bot_id: int, pred: dict) -> None:
        """Insert or update one bot's prediction for an as_of_date. Outcome fields stay."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO bot_predictions(bot_id, ticker, created_at, as_of_date, prob_up, raw_prob_up, signal, "
                    "conviction, price, model_name, metrics, top_drivers, features) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(bot_id, as_of_date) DO UPDATE SET "
                    "ticker=excluded.ticker, created_at=excluded.created_at, prob_up=excluded.prob_up, "
                    "raw_prob_up=excluded.raw_prob_up, "
                    "signal=excluded.signal, conviction=excluded.conviction, price=excluded.price, "
                    "model_name=excluded.model_name, metrics=excluded.metrics, "
                    "top_drivers=excluded.top_drivers, features=excluded.features",
                    (
                        int(bot_id),
                        pred["ticker"].upper(),
                        pred.get("created_at"),
                        pred["as_of_date"],
                        pred.get("prob_up"),
                        pred.get("raw_prob_up"),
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

    def save_prediction(self, pred: dict) -> None:
        """Save a prediction for a bot, or for the stock's main bot when bot_id is absent."""
        bot_id = pred.get("bot_id")
        if bot_id is None:
            bot = self.get_primary_bot(pred["ticker"])
            if not bot:
                return
            bot_id = bot["id"]
        self.save_bot_prediction(int(bot_id), pred)

    def get_predictions(self, ticker: str | None = None, limit: int = 12,
                        bot_id: int | None = None) -> list[dict]:
        if bot_id is None and ticker:
            bot = self.get_primary_bot(ticker)
            if not bot:
                return []
            bot_id = bot["id"]
        if bot_id is None:
            return []
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM bot_predictions WHERE bot_id=? ORDER BY as_of_date DESC LIMIT ?",
                (int(bot_id), limit),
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

    def get_latest_prediction(self, ticker: str, bot_id: int | None = None):
        rows = self.get_predictions(ticker, limit=1, bot_id=bot_id)
        return rows[0] if rows else None

    def unresolved_predictions(self) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT * FROM bot_predictions WHERE actual_direction IS NULL ORDER BY as_of_date"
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
                    "UPDATE bot_predictions SET actual_return=?, actual_direction=?, correct=?, resolved_at=? "
                    "WHERE id=?",
                    (actual_return, actual_direction, correct, resolved_at, pred_id),
                )
                conn.commit()
            finally:
                conn.close()

    def get_resolved_predictions_for_bot(self, bot_id: int, limit: int = 240) -> list[dict]:
        """Resolved predictions for one bot, newest first, for its own self-calibration."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT bot_id, ticker, as_of_date, prob_up, raw_prob_up, signal, actual_return, actual_direction, correct "
                "FROM bot_predictions WHERE bot_id=? AND actual_direction IS NOT NULL "
                "ORDER BY as_of_date DESC LIMIT ?",
                (int(bot_id), int(limit)),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def get_resolved_predictions(self, ticker: str, limit: int = 240) -> list[dict]:
        """Compatibility: resolved predictions for the stock's main bot."""
        bot = self.get_primary_bot(ticker)
        if not bot:
            return []
        return self.get_resolved_predictions_for_bot(bot["id"], limit)

    def bot_outcome_counts(self) -> dict[int, dict]:
        """Resolved outcomes per bot: all resolved rows and directional (UP/DOWN) rows."""
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT bot_id, COUNT(*) AS resolved, "
                "SUM(CASE WHEN actual_direction IN ('UP','DOWN') THEN 1 ELSE 0 END) AS directional "
                "FROM bot_predictions WHERE actual_direction IS NOT NULL GROUP BY bot_id"
            ).fetchall()
        finally:
            conn.close()
        return {
            int(r["bot_id"]): {
                "resolved": int(r["resolved"] or 0),
                "directional": int(r["directional"] or 0),
            }
            for r in rows
        }

    def prediction_hit_stats(self) -> tuple[int, int, int]:
        """Return (resolved_count, directional_calls, correct_calls) across all bots."""
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT COUNT(*) AS resolved, "
                "SUM(CASE WHEN correct IS NOT NULL THEN 1 ELSE 0 END) AS calls, "
                "SUM(CASE WHEN correct = 1 THEN 1 ELSE 0 END) AS hits "
                "FROM bot_predictions WHERE actual_direction IS NOT NULL"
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

    def save_model_history(self, ticker: str, data: dict) -> None:
        """Keep a compact record of each learning cycle for one stock."""
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO model_history(ticker, trained_at, data) VALUES(?,?,?)",
                    (ticker.upper(), data.get("trained_at"), json.dumps(data)),
                )
                conn.commit()
            finally:
                conn.close()

    def get_model_history(self, ticker: str, limit: int = 20) -> list[dict]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT data FROM model_history WHERE ticker=? ORDER BY id DESC LIMIT ?",
                (ticker.upper(), int(limit)),
            ).fetchall()
        finally:
            conn.close()
        out = []
        for r in rows:
            try:
                out.append(json.loads(r["data"]))
            except Exception:
                continue
        return out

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
