"""Stock Lens Python backend: local HTTP API + static web UI server.

Started automatically by the Stock Lens desktop app (C# WPF shell).
Can also be run by hand:
    python -m backend.server --port 8765 --web-root wwwroot --db data/stock_lens.db
"""

from __future__ import annotations

import argparse
import math
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import service
from .model import MODEL_AUTO, normalize_model_choice
from .storage import Database

TICKER_RE = re.compile(r"^[A-Z0-9.\-^]{1,10}$")
POOLED = "POOLED"
DEFAULT_WATCHLIST = ["AAPL", "MSFT", "NVDA", "AMZN", "TSLA", "SPY"]


def _fin(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _clean(value: Any) -> Any:
    """Make a value safe for JSON (replace NaN/Inf, convert numpy scalars)."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, int):
        return value
    if hasattr(value, "item"):
        try:
            return _clean(value.item())
        except Exception:
            return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _bot_view(stats: dict | None, choice: str, bot_id: int | None = None) -> dict | None:
    """Return the saved result for one bot from a stock's model stats."""
    if not stats:
        return None
    outputs = stats.get("bot_outputs") or {}
    entry = None
    if bot_id is not None:
        entry = outputs.get(str(bot_id))
        if entry is None:
            entry = outputs.get(bot_id)
    if entry:
        return entry
    # Older saved stats key bot_outputs by model name.
    fixed = stats.get("auto_model") if choice == MODEL_AUTO else choice
    out = outputs.get(fixed) if fixed else None
    if out:
        return out
    # Older saved stats hold one model result at the top level.
    if stats.get("model_choice") == choice and stats.get("model_name"):
        return {
            "model_name": stats.get("model_name"),
            "metrics": stats.get("metrics") or {},
            "folds": stats.get("folds") or [],
            "prob_up": stats.get("prob_up"),
            "signal": stats.get("signal"),
            "conviction": stats.get("conviction"),
            "calibration": stats.get("calibration"),
            "label": stats.get("label"),
            "drivers": stats.get("drivers") or [],
        }
    # Older stats still hold validation metrics for every model in comparison.
    comp = (stats.get("comparison") or {}).get(fixed) if fixed else None
    if comp:
        metrics = dict(comp)
        acc = metrics.get("accuracy")
        base = metrics.get("baseline_accuracy")
        metrics["accuracy_change"] = (acc - base) if (acc is not None and base is not None) else None
        return {
            "model_name": fixed,
            "metrics": metrics,
            "folds": [],
            "prob_up": None,
            "signal": None,
            "conviction": None,
            "calibration": None,
            "label": None,
            "drivers": [],
        }
    return None


def _bot_payload(bot: dict, stats: dict | None, name: str, latest_pred: dict | None = None,
                 outcome_counts: dict | None = None) -> dict:
    choice = bot["choice"]
    view = _bot_view(stats, choice, bot.get("id"))
    pred = latest_pred or {}
    model_name = (view or {}).get("model_name") or pred.get("model_name") or (stats or {}).get("model_name")
    signal = (view or {}).get("signal") if view and view.get("signal") is not None else pred.get("signal")
    prob_up = (view or {}).get("prob_up") if view and view.get("prob_up") is not None else pred.get("prob_up")
    conviction = (view or {}).get("conviction") if view and view.get("conviction") is not None else pred.get("conviction")
    counts = outcome_counts or {}
    calibration = (view or {}).get("calibration") if view else None
    return {
        "id": bot["id"],
        "ticker": bot["ticker"],
        "name": name or bot["ticker"],
        "model_choice": choice,
        "selection_mode": "auto" if choice == MODEL_AUTO else "manual",
        "model_name": model_name,
        "auto_model": (stats or {}).get("auto_model"),
        "metrics": (view or {}).get("metrics") or pred.get("metrics") or {},
        "rows": (stats or {}).get("rows"),
        "history_start": (stats or {}).get("history_start"),
        "trained_at": (view or {}).get("trained_at") or (stats or {}).get("trained_at"),
        "signal": signal,
        "prob_up": prob_up,
        "conviction": conviction,
        "is_created": bool(int(bot.get("is_created") or 0)),
        "overwrite_training": bool(int(bot.get("overwrite_training") or 0)),
        "resolved_count": int(counts.get("resolved") or 0),
        "directional_count": int(counts.get("directional") or 0),
        "calibration": calibration,
        "calibration_applied": bool(calibration and calibration.get("applied")),
        "calibration_n": int(calibration.get("directional_n") or 0) if calibration else None,
        "has_stats": view is not None or bool(latest_pred),
        "has_prediction": signal is not None,
    }


class AppState:
    def __init__(self, db_path: Path, web_root: Path):
        self.db = Database(db_path)
        self.web_root = Path(web_root)
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._live_lock = threading.Lock()
        self._live_cache: dict[str, dict] = {}
        self._logs: list[dict] = []
        self._log_seq = 0
        self.busy = False
        self.task_name: str | None = None
        self.status = "Starting..."
        self.last_refresh = 0.0
        self.session_cycles = 0
        self._stop = threading.Event()
        self._bootstrap()
        self.add_log("Stock Lens engine ready.")
        threading.Thread(target=self._background_loop, daemon=True).start()

    # ---------------- logging ----------------
    def add_log(self, message: str) -> None:
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        try:
            print(line, flush=True)
        except Exception:
            pass
        with self._log_lock:
            self._log_seq += 1
            self._logs.append({"seq": self._log_seq, "line": line})
            if len(self._logs) > 400:
                self._logs = self._logs[-300:]

    def logs_since(self, since: int):
        with self._log_lock:
            return [entry for entry in self._logs if entry["seq"] > since]

    def current_log_seq(self) -> int:
        with self._log_lock:
            return self._log_seq

    def clear_logs(self) -> None:
        with self._log_lock:
            self._logs = []

    # ---------------- bootstrap ----------------
    def _bootstrap(self) -> None:
        db = self.db
        if not db.list_watchlist():
            for ticker in DEFAULT_WATCHLIST:
                db.add_ticker(ticker)
        if db.get_setting("always_learn") is None:
            legacy = db.get_setting("auto_watch")
            db.set_setting("always_learn", legacy if legacy is not None else "1")
        if db.get_setting("auto_watch") is None:
            db.set_setting("auto_watch", db.get_setting("always_learn", "1"))
        if db.get_setting("interval_min") is None:
            db.set_setting("interval_min", "15")
        last = db.get_setting("last_refresh")
        if last:
            try:
                self.last_refresh = datetime.fromisoformat(last).timestamp()
            except Exception:
                self.last_refresh = 0.0

    def interval_minutes(self) -> int:
        try:
            return max(1, int(self.db.get_setting("interval_min", "15")))
        except Exception:
            return 15

    def always_learning(self) -> bool:
        value = self.db.get_setting("always_learn")
        if value is None:
            value = self.db.get_setting("auto_watch", "1")
        return value == "1"

    def next_learn_at(self) -> float | None:
        if not self.always_learning():
            return None
        if self.last_refresh and self.last_refresh > 0:
            return self.last_refresh + self.interval_minutes() * 60.0
        return None

    # ---------------- tasks ----------------
    def start_task(self, name: str, fn) -> bool:
        with self._lock:
            if self.busy:
                return False
            self.busy = True
            self.task_name = name
            self.status = f"{name}..."
        self.add_log(f"{name} started")

        def runner():
            try:
                res = fn()
            except Exception as exc:
                self.add_log(f"{name} failed: {exc}")
                with self._lock:
                    self.busy = False
                    self.task_name = None
                    self.status = f"Last job failed: {exc}"
                self._mark_attempt()
                return
            with self._lock:
                self.busy = False
                self.task_name = None
                self.status = f"Ready - {name} finished at {datetime.now().strftime('%H:%M:%S')}"
            summary = ""
            if isinstance(res, dict):
                if "fetched" in res:
                    summary = f"{res.get('fetched', 0)} stock(s) updated, {res.get('learned', 0)} learned"
                elif "learned" in res:
                    summary = f"{res.get('learned', 0)} stock(s) learned"
            self.add_log(f"{name} finished" + (f": {summary}" if summary else "."))
            self._mark_attempt()

        threading.Thread(target=runner, daemon=True).start()
        return True

    def _mark_attempt(self) -> None:
        with self._lock:
            self.last_refresh = time.time()
        try:
            self.db.set_setting("last_refresh", datetime.now().isoformat(timespec="seconds"))
        except Exception:
            pass

    def start_refresh(self) -> bool:
        watch = self.db.list_watchlist()
        if not watch:
            raise HTTPException(status_code=400, detail="Watchlist is empty. Add a stock first.")

        def work():
            return service.refresh_all(self.db, watch, log=self.add_log)

        return self.start_task("Refresh data & learn", work)

    def start_learn(self) -> bool:
        if self.db.get_setting("has_data", "0") != "1":
            raise HTTPException(status_code=400, detail="No data yet. Click Refresh Data first.")
        watch = self.db.list_watchlist()
        if not watch:
            raise HTTPException(status_code=400, detail="Watchlist is empty. Add a stock first.")

        def work():
            return service.learn_all(self.db, watch, log=self.add_log)

        return self.start_task("Learn & predict", work)

    def start_learn_one(self, ticker: str) -> bool:
        ticker = ticker.strip().upper()
        watch = self.db.list_watchlist()
        if ticker not in watch:
            raise HTTPException(status_code=400, detail=f"{ticker} is not on the watchlist.")
        if self.db.get_setting("has_data", "0") != "1":
            return False
        if self.db.get_prices(ticker).empty:
            return False

        def work():
            return service.learn_all(self.db, [ticker], log=self.add_log)

        return self.start_task(f"Learn & predict - {ticker}", work)

    def _background_loop(self) -> None:
        first = True
        while not self._stop.wait(1.5 if first else 5.0):
            first = False
            try:
                if self.busy:
                    continue
                if not self.db.list_watchlist():
                    continue
                if self.db.get_setting("has_data", "0") != "1":
                    self.start_refresh()
                    continue
                if not self.always_learning():
                    continue
                mins = self.interval_minutes()
                if self.last_refresh <= 0 or time.time() - self.last_refresh >= mins * 60:
                    with self._lock:
                        self.session_cycles += 1
                    self.add_log(
                        f"Always learning: fetch prices, check outcomes and retrain "
                        f"(every {mins} minute(s))"
                    )
                    self.start_refresh()
            except Exception as exc:
                self.add_log(f"Always learning error: {exc}")

    # ---------------- live Yahoo 1-minute data ----------------
    def yahoo_intraday(self, ticker: str, extended: bool = False) -> dict:
        now = time.time()
        key = f"{ticker}|{'ext' if extended else 'reg'}"
        with self._live_lock:
            hit = self._live_cache.get(key)
            if hit and now - hit["at"] < 8.0:
                return hit["data"]
        data = fetch_yahoo_intraday(ticker, extended)
        with self._live_lock:
            self._live_cache[key] = {"at": time.time(), "data": data}
        return data

    # ---------------- payloads ----------------
    def status_payload(self, since: int = 0) -> dict:
        with self._lock:
            payload = {
                "busy": self.busy,
                "task": self.task_name,
                "status": self.status,
                "last_refresh": self.last_refresh,
                "always_learn": self.always_learning(),
                "auto_watch": self.always_learning(),
                "interval_min": self.interval_minutes(),
                "next_learn_at": self.next_learn_at(),
                "session_cycles": self.session_cycles,
                "has_data": self.db.get_setting("has_data", "0") == "1",
                "log_seq": self.current_log_seq(),
            }
        payload["logs"] = self.logs_since(since)
        return payload

    def overview(self) -> dict:
        db = self.db
        watch = db.list_watchlist()
        choices = db.get_all_model_choices()
        items = []
        bots = []
        outcome_counts = db.bot_outcome_counts()
        for t in watch:
            prices = db.get_prices(t)
            last = prev = None
            as_of = None
            if not prices.empty:
                last = float(prices["close"].iloc[-1])
                prev = float(prices["close"].iloc[-2]) if len(prices) > 1 else last
                as_of = prices.index[-1].strftime("%Y-%m-%d")
            day_chg = (last / prev - 1.0) if (last and prev) else None
            pred = db.get_latest_prediction(t)
            stats = db.get_model_stats(t)
            fund, _ = db.get_fundamentals(t)
            metrics = (stats or {}).get("metrics") or {}
            items.append({
                "ticker": t,
                "name": (fund or {}).get("name") or t,
                "sector": (fund or {}).get("sector") or "",
                "price": last,
                "day_change": day_chg,
                "as_of": as_of,
                "has_prices": not prices.empty,
                "signal": (pred or {}).get("signal"),
                "prob_up": (pred or {}).get("prob_up"),
                "conviction": (pred or {}).get("conviction"),
                "pred_as_of": (pred or {}).get("as_of_date"),
                "model_name": (stats or {}).get("model_name") or (pred or {}).get("model_name"),
                "model_choice": choices.get(t, "AUTO"),
                "selection_mode": (stats or {}).get("selection_mode") or
                ("auto" if choices.get(t, "AUTO") == "AUTO" else "manual"),
                "auto_model": (stats or {}).get("auto_model"),
                "metrics": metrics,
                "rows": (stats or {}).get("rows"),
                "history_start": (stats or {}).get("history_start"),
                "trained_at": (stats or {}).get("trained_at"),
                "folds": (stats or {}).get("folds") or [],
                "patterns_count": len((db.get_patterns(t) or {}).get("patterns") or []),
                "has_stats": stats is not None,
                "has_prediction": pred is not None,
            })
            for bot in db.list_bots(t):
                latest_bot_pred = db.get_latest_prediction(t, bot_id=bot["id"])
                bots.append(_bot_payload(
                    bot, stats, (fund or {}).get("name") or t, latest_bot_pred,
                    outcome_counts.get(bot["id"]),
                ))
        resolved, calls, hits = db.prediction_hit_stats()
        with self._lock:
            settings = {
                "always_learn": self.always_learning(),
                "auto_watch": self.always_learning(),
                "interval_min": self.interval_minutes(),
                "next_learn_at": self.next_learn_at(),
                "session_cycles": self.session_cycles,
                "has_data": db.get_setting("has_data", "0") == "1",
                "busy": self.busy,
                "task": self.task_name,
                "status": self.status,
                "last_refresh": self.last_refresh,
            }
        return _clean({
            "watchlist": items,
            "bots": bots,
            "stats": {"resolved": resolved, "calls": calls, "hits": hits},
            "settings": settings,
        })

    def stock_detail(self, ticker: str, bot_id: int | None = None) -> dict:
        ticker = ticker.strip().upper()
        db = self.db
        prices = db.get_prices(ticker)
        fund, fund_updated = db.get_fundamentals(ticker)
        stats = db.get_model_stats(ticker)
        primary = db.get_primary_bot(ticker)
        selected_bot = None
        if bot_id is not None:
            try:
                candidate = db.get_bot(int(bot_id))
            except Exception:
                candidate = None
            if candidate and candidate["ticker"] == ticker:
                selected_bot = candidate
        if selected_bot is None:
            selected_bot = primary
        model_choice = selected_bot["choice"] if selected_bot else db.get_model_choice(ticker)
        preds = db.get_predictions(ticker, 12, bot_id=selected_bot["id"]) if selected_bot else []
        out = {
            "ticker": ticker,
            "has_prices": False,
            "bars": [],
            "price": None,
            "prev_close": None,
            "day_change": None,
            "as_of": None,
            "price_rows": 0,
            "first_date": None,
            "fundamentals": dict(fund or {}),
            "fundamentals_updated": fund_updated,
            "model_choice": model_choice,
            "bot_id": selected_bot["id"] if selected_bot else None,
            "prediction": None,
            "recent": [],
            "stats": stats,
        }
        if not prices.empty:
            full = prices.sort_index().copy()
            full["sma20"] = full["close"].rolling(20).mean()
            full["sma50"] = full["close"].rolling(50).mean()
            full["sma200"] = full["close"].rolling(200).mean()
            bars = []
            for idx, row in full.iterrows():
                bars.append({
                    "time": idx.strftime("%Y-%m-%d"),
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row["volume"]),
                    "sma20": _fin(row["sma20"]),
                    "sma50": _fin(row["sma50"]),
                    "sma200": _fin(row["sma200"]),
                })
            out["bars"] = bars
            out["has_prices"] = True
            out["price_rows"] = len(full)
            out["first_date"] = full.index[0].strftime("%Y-%m-%d")
            out["as_of"] = full.index[-1].strftime("%Y-%m-%d")
            out["price"] = float(full["close"].iloc[-1])
            out["prev_close"] = float(full["close"].iloc[-2]) if len(full) > 1 else None
            out["day_change"] = (out["price"] / out["prev_close"] - 1.0) if out["prev_close"] else None
            tail = full["close"].tail(252)
            f = out["fundamentals"]
            if f.get("fiftyTwoWeekHigh") is None:
                f["fiftyTwoWeekHigh"] = float(tail.max())
            if f.get("fiftyTwoWeekLow") is None:
                f["fiftyTwoWeekLow"] = float(tail.min())
            if not f.get("name"):
                f["name"] = ticker
        view = _bot_view(stats, model_choice, selected_bot["id"] if selected_bot else None) if stats else None
        if stats and view:
            stats_view = dict(stats)
            stats_view.update({
                "model_name": view.get("model_name"),
                "model_choice": model_choice,
                "selection_mode": "auto" if model_choice == MODEL_AUTO else "manual",
                "prob_up": view.get("prob_up"),
                "signal": view.get("signal"),
                "conviction": view.get("conviction"),
                "metrics": view.get("metrics") or {},
                "folds": view.get("folds") or [],
                "drivers": view.get("drivers") or [],
                "label": view.get("label") or stats.get("label"),
                "calibration": view.get("calibration") or stats.get("calibration"),
                "trained_at": view.get("trained_at") or stats.get("trained_at"),
            })
            out["stats"] = stats_view
        if preds:
            latest = preds[0]
            out["prediction"] = {
                "as_of_date": latest.get("as_of_date"),
                "created_at": latest.get("created_at"),
                "signal": latest.get("signal"),
                "prob_up": latest.get("prob_up"),
                "conviction": latest.get("conviction"),
                "price": latest.get("price"),
                "model_name": latest.get("model_name"),
                "metrics": latest.get("metrics") or {},
                "actual_return": latest.get("actual_return"),
                "actual_direction": latest.get("actual_direction"),
                "correct": latest.get("correct"),
            }
            out["recent"] = [
                {
                    "as_of_date": p.get("as_of_date"),
                    "signal": p.get("signal"),
                    "prob_up": p.get("prob_up"),
                    "price": p.get("price"),
                    "actual_return": p.get("actual_return"),
                    "actual_direction": p.get("actual_direction"),
                    "correct": p.get("correct"),
                }
                for p in preds
            ]
        elif view and view.get("signal") is not None:
            out["prediction"] = {
                "as_of_date": (stats or {}).get("as_of_date"),
                "created_at": (stats or {}).get("trained_at"),
                "signal": view.get("signal"),
                "prob_up": view.get("prob_up"),
                "conviction": view.get("conviction"),
                "price": (stats or {}).get("price"),
                "model_name": view.get("model_name"),
                "metrics": view.get("metrics") or {},
                "actual_return": None,
                "actual_direction": None,
                "correct": None,
            }
            out["recent"] = [{
                "as_of_date": (stats or {}).get("as_of_date"),
                "signal": view.get("signal"),
                "prob_up": view.get("prob_up"),
                "price": (stats or {}).get("price"),
                "actual_return": None,
                "actual_direction": None,
                "correct": None,
            }]
        else:
            out["recent"] = []
        return _clean(out)

    def pooled_patterns(self) -> list[dict]:
        allp = self.db.get_all_patterns()
        watch = self.db.list_watchlist()
        pool: dict = {}
        for ticker in watch:
            d = allp.get(ticker)
            if not d:
                continue
            for r in d.get("patterns", []):
                key = (r["name"], r.get("kind", "single"))
                if key not in pool:
                    pool[key] = {
                        "name": r["name"], "kind": key[1], "n": 0, "up": 0,
                        "base_sum": 0.0, "ret_sum": 0.0, "last_seen": r["last_seen"],
                        "active": False, "stocks": 0,
                    }
                p = pool[key]
                p["n"] += r["n"]
                p["up"] += r["up"]
                p["base_sum"] += r["baseline"] * r["n"]
                p["ret_sum"] += r["avg_next_ret"] * r["n"]
                p["last_seen"] = max(p["last_seen"], r["last_seen"])
                p["active"] = p["active"] or bool(r["active"])
                p["stocks"] += 1
        recs = []
        for p in pool.values():
            if p["n"] <= 0:
                continue
            up_rate = p["up"] / p["n"]
            baseline = p["base_sum"] / p["n"]
            edge = up_rate - baseline
            se = math.sqrt(max(baseline * (1.0 - baseline), 1e-6) / p["n"])
            z = edge / se if se > 0 else 0.0
            recs.append({
                "name": p["name"], "kind": p["kind"], "n": p["n"],
                "up_rate": up_rate, "baseline": baseline, "edge": edge,
                "avg_next_ret": p["ret_sum"] / p["n"], "last_seen": p["last_seen"],
                "active": p["active"], "stocks": p["stocks"], "z": z,
            })
        recs.sort(key=lambda r: abs(r["z"]) if r["kind"] == "single" else abs(r["z"]) * 0.6, reverse=True)
        for r in recs:
            r["z"] = round(r["z"], 2)
            for k in ("up_rate", "baseline", "edge", "avg_next_ret"):
                r[k] = round(float(r[k]), 5)
        return recs


def fetch_yahoo_intraday(ticker: str, extended: bool = False) -> dict:
    """Download recent 1-minute candles from Yahoo Finance for the live chart."""
    import logging
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        logging.getLogger("yfinance").setLevel(logging.CRITICAL)
        import yfinance as yf

        raw = None
        used_period = "1d"
        for period in ("1d", "5d"):
            try:
                raw = yf.Ticker(ticker).history(
                    period=period, interval="1m", auto_adjust=False, prepost=extended, actions=False
                )
            except Exception:
                raw = None
            if raw is not None and not raw.empty:
                used_period = period
                break

    if raw is None or raw.empty:
        raise ValueError(
            f"No 1-minute bars returned for {ticker}. The market may be closed, "
            "or Yahoo has no intraday data for this symbol."
        )

    raw = raw.rename(columns=lambda c: str(c).lower())
    bars = []
    for idx, row in raw.iterrows():
        try:
            ts = idx.timestamp()
        except Exception:
            continue
        try:
            o = float(row["open"])
            h = float(row["high"])
            l = float(row["low"])
            c = float(row["close"])
            v = float(row["volume"]) if "volume" in row else 0.0
        except Exception:
            continue
        if not all(math.isfinite(x) for x in (o, h, l, c)):
            continue
        bars.append({
            "time": int(ts),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "volume": v if math.isfinite(v) else 0.0,
        })

    if not bars:
        raise ValueError(f"No usable 1-minute bars returned for {ticker}.")

    bars.sort(key=lambda b: b["time"])
    return {"bars": bars, "period": used_period, "count": len(bars)}


def create_app(state: AppState) -> FastAPI:
    api = FastAPI(title="Stock Lens API", docs_url=None, redoc_url=None)

    @api.get("/api/health")
    def health():
        return {"ok": True}

    @api.get("/api/status")
    def status(since: int = 0):
        return _clean(state.status_payload(max(0, since)))

    @api.get("/api/overview")
    def overview():
        return state.overview()

    @api.get("/api/stock/{ticker}")
    def stock(ticker: str, bot_id: int | None = None):
        return state.stock_detail(ticker, bot_id)

    @api.get("/api/patterns")
    def patterns(ticker: str = POOLED):
        db = state.db
        if ticker.upper() == POOLED or ticker == "":
            recs = state.pooled_patterns()
            note = (
                "Pooled across all watched stocks. Rates are historical tendencies; "
                "small samples and many tests can mislead."
                if recs else
                "No pattern scans yet. Click Refresh Data first, or press Rescan Patterns."
            )
            return _clean({"mode": "pooled", "ticker": POOLED, "patterns": recs, "note": note, "meta": {}})
        t = ticker.strip().upper()
        d = db.get_patterns(t) or {}
        recs = d.get("patterns", [])
        base = d.get("baseline")
        meta = {
            "rows": d.get("rows"), "start": d.get("start"), "end": d.get("end"),
            "baseline": base, "scanned_at": d.get("scanned_at"),
        }
        if base is not None:
            note = (
                f"{t} - {d.get('rows', 0)} days ({d.get('start', '—')} to {d.get('end', '—')}) - "
                f"normal up rate {base * 100:.1f}% - * = small sample (under 30) - "
                "past tendencies are not guarantees."
            )
        else:
            note = f"No pattern scan yet for {t}. Press Rescan Patterns."
        return _clean({"mode": "single", "ticker": t, "patterns": recs, "note": note, "meta": meta})

    @api.get("/api/live/yahoo")
    def live_yahoo(ticker: str = Query("", max_length=12), ext: int = 0):
        t = ticker.strip().upper()
        if not TICKER_RE.fullmatch(t):
            raise HTTPException(status_code=400, detail="Invalid ticker. Use letters, numbers or . - ^ only.")
        try:
            data = state.yahoo_intraday(t, bool(ext))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return _clean({
            "symbol": t,
            "feed": "YAHOO",
            "bars": data["bars"],
            "period": data["period"],
            "count": data["count"],
            "extended": bool(ext),
        })

    @api.get("/api/search")
    def search(q: str = Query("", max_length=40)):
        q = q.strip()
        if not q:
            return {"results": []}
        try:
            import warnings

            warnings.filterwarnings("ignore")
            import yfinance as yf

            s = yf.Search(q, max_results=12)
            quotes = getattr(s, "quotes", None) or []
            out = []
            seen = set()
            for qt in quotes:
                sym = qt.get("symbol") or qt.get("Symbol")
                if not sym:
                    continue
                qtype = str(qt.get("quoteType") or "").upper()
                if qtype and qtype not in ("EQUITY", "ETF", "INDEX"):
                    continue
                sym = str(sym).upper()
                if sym.startswith("^") or sym in seen:
                    continue
                seen.add(sym)
                name = qt.get("shortname") or qt.get("longname") or qt.get("shortName") or sym
                out.append({
                    "ticker": sym,
                    "name": str(name),
                    "exchange": str(qt.get("exchange") or qt.get("exchDisp") or ""),
                })
                if len(out) >= 10:
                    break
            return {"results": out}
        except Exception as exc:
            return {"results": [], "error": str(exc)}

    @api.post("/api/refresh")
    def refresh():
        started = state.start_refresh()
        return _clean({"started": started, "status": state.status_payload(0)["status"]})

    @api.post("/api/learn")
    def learn():
        started = state.start_learn()
        return _clean({"started": started, "status": state.status_payload(0)["status"]})

    @api.post("/api/model-choice")
    def model_choice(payload: dict):
        ticker = str(payload.get("ticker") or "").strip().upper()
        if not TICKER_RE.fullmatch(ticker):
            raise HTTPException(status_code=400, detail="Invalid ticker.")
        if ticker not in state.db.list_watchlist():
            raise HTTPException(status_code=400, detail=f"{ticker} is not on the watchlist.")
        choice = normalize_model_choice(payload.get("choice"))
        if choice is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid model choice. Use AUTO, Logistic Regression, Gradient Boosting or Ensemble.",
            )
        with state._lock:
            if state.busy:
                raise HTTPException(
                    status_code=409,
                    detail="A job is running. Wait for it to finish, then change the model.",
                )
        bot = state.db.get_primary_bot(ticker)
        try:
            if bot:
                bot = state.db.set_bot_choice(bot["id"], choice)
            else:
                bot = state.db.add_bot(ticker, choice, is_created=False)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        label = "Auto (best model)" if choice == MODEL_AUTO else choice
        state.add_log(f"Model choice for {ticker} set to {label}")
        started = False
        if state.db.get_setting("has_data", "0") == "1":
            started = state.start_learn_one(ticker)
        return _clean({
            "ok": True, "ticker": ticker, "choice": choice,
            "bot_id": bot["id"] if bot else None, "started": started,
        })

    @api.post("/api/bot-choice")
    def bot_choice(payload: dict):
        try:
            bot_id = int(payload.get("bot_id"))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="Invalid bot.")
        bot = state.db.get_bot(bot_id)
        if not bot:
            raise HTTPException(status_code=404, detail="Bot not found.")
        ticker = bot["ticker"]
        if ticker not in state.db.list_watchlist():
            raise HTTPException(status_code=400, detail=f"{ticker} is not on the watchlist.")
        choice = normalize_model_choice(payload.get("choice"))
        if choice is None:
            raise HTTPException(
                status_code=400,
                detail="Invalid model choice. Use AUTO, Logistic Regression, Gradient Boosting or Ensemble.",
            )
        with state._lock:
            if state.busy:
                raise HTTPException(
                    status_code=409,
                    detail="A job is running. Wait for it to finish, then change the model.",
                )
        try:
            updated = state.db.set_bot_choice(bot_id, choice)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not updated:
            raise HTTPException(status_code=404, detail="Bot not found.")
        label = "Auto (best model)" if choice == MODEL_AUTO else choice
        state.add_log(f"Model for {ticker} bot #{bot_id} set to {label}")
        started = False
        if state.db.get_setting("has_data", "0") == "1":
            started = state.start_learn_one(ticker)
        return _clean({
            "ok": True, "bot_id": bot_id, "ticker": ticker,
            "choice": choice, "started": started,
        })

    @api.post("/api/bots")
    def bots(payload: dict):
        action = str(payload.get("action") or "").lower()
        if action == "add":
            ticker = str(payload.get("ticker") or "").strip().upper()
            if not TICKER_RE.fullmatch(ticker):
                raise HTTPException(status_code=400, detail="Invalid ticker.")
            if ticker not in state.db.list_watchlist():
                raise HTTPException(status_code=400, detail=f"{ticker} is not on the watchlist.")
            choice = normalize_model_choice(payload.get("choice"))
            if choice is None:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid model choice. Use AUTO, Logistic Regression, Gradient Boosting or Ensemble.",
                )
            with state._lock:
                if state.busy:
                    raise HTTPException(
                        status_code=409,
                        detail="A job is running. Wait for it to finish, then add a bot.",
                    )
            try:
                bot = state.db.add_bot(ticker, choice)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            label = "Auto (best model)" if choice == MODEL_AUTO else choice
            state.add_log(f"Added {ticker} bot with {label}")
            started = False
            if state.db.get_setting("has_data", "0") == "1":
                started = state.start_learn_one(ticker)
            return _clean({
                "ok": True, "bot": bot, "ticker": ticker,
                "choice": choice, "started": started,
            })
        if action == "set-overwrite":
            try:
                bot_id = int(payload.get("bot_id"))
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="Invalid bot.")
            bot = state.db.get_bot(bot_id)
            if not bot:
                raise HTTPException(status_code=404, detail="Bot not found.")
            ticker = bot["ticker"]
            enabled = bool(payload.get("enabled"))
            with state._lock:
                if state.busy:
                    raise HTTPException(
                        status_code=409,
                        detail="A job is running. Wait for it to finish, then change this bot.",
                    )
            try:
                updated = state.db.set_bot_overwrite(bot_id, enabled)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            if not updated:
                raise HTTPException(status_code=404, detail="Bot not found.")
            state.add_log(
                f"Training data overwrite for {ticker} bot #{bot_id} "
                f"{'enabled' if enabled else 'disabled'}"
            )
            started = False
            if enabled and state.db.get_setting("has_data", "0") == "1":
                started = state.start_learn_one(ticker)
            return _clean({
                "ok": True, "bot": updated, "bot_id": bot_id, "ticker": ticker,
                "enabled": enabled, "started": started,
            })
        if action == "remove":
            try:
                bot_id = int(payload.get("bot_id"))
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="Invalid bot.")
            bot = state.db.get_bot(bot_id)
            if not bot:
                raise HTTPException(status_code=404, detail="Bot not found.")
            ticker = bot["ticker"]
            if state.db.count_bots(ticker) <= 1:
                raise HTTPException(
                    status_code=400,
                    detail=f"{ticker} must keep at least one bot. Add another bot first.",
                )
            with state._lock:
                if state.busy:
                    raise HTTPException(
                        status_code=409,
                        detail="A job is running. Wait for it to finish, then remove a bot.",
                    )
            state.db.remove_bot(bot_id)
            label = "Auto (best model)" if bot.get("choice") == MODEL_AUTO else bot.get("choice")
            state.add_log(f"Removed {ticker} bot with {label}")
            return _clean({"ok": True, "bot_id": bot_id, "ticker": ticker})
        raise HTTPException(status_code=400, detail="Unknown action.")

    @api.post("/api/watchlist")
    def watchlist(payload: dict):
        action = str(payload.get("action") or "").lower()
        ticker = str(payload.get("ticker") or "").strip().upper()
        if action == "add":
            if not TICKER_RE.fullmatch(ticker):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid ticker. Use letters, numbers or . - ^ only (for example AAPL or BRK-B).",
                )
            if ticker in state.db.list_watchlist():
                return {"ok": True, "added": False, "started": False}
            with state._lock:
                busy = state.busy
            if busy:
                raise HTTPException(status_code=409, detail="A job is running. Wait for it to finish, then add the stock.")
            state.db.add_ticker(ticker)
            state.add_log(f"Added {ticker} to the watchlist")
            started = False
            try:
                started = state.start_refresh()
            except Exception as exc:
                state.add_log(f"Refresh after add failed: {exc}")
            return {"ok": True, "added": True, "started": started}
        if action == "remove":
            state.db.remove_ticker(ticker)
            state.add_log(f"Removed {ticker} from the watchlist")
            return {"ok": True}
        raise HTTPException(status_code=400, detail="Unknown action.")

    @api.post("/api/rescan")
    def rescan(payload: dict):
        with state._lock:
            if state.busy:
                raise HTTPException(status_code=409, detail="A job is running. Wait for it to finish.")
        if state.db.get_setting("has_data", "0") != "1":
            raise HTTPException(status_code=400, detail="No data yet. Click Refresh Data first.")
        ticker = str(payload.get("ticker") or POOLED).strip()
        tickers = state.db.list_watchlist() if ticker.upper() == POOLED else [ticker.upper()]
        try:
            result = service.rescan_patterns(state.db, tickers)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        state.add_log("Patterns rescanned for: " + (", ".join(result["done"]) or "none"))
        for err in result.get("errors", []):
            state.add_log("Pattern scan skipped - " + err)
        return result

    @api.post("/api/settings")
    def settings(payload: dict):
        db = state.db
        if "always_learn" in payload or "auto_watch" in payload:
            value = payload["always_learn"] if "always_learn" in payload else payload["auto_watch"]
            flag = "1" if bool(value) else "0"
            db.set_setting("always_learn", flag)
            db.set_setting("auto_watch", flag)
            state.add_log(
                "Always learning enabled - refreshes, checks outcomes and retrains while the app stays open"
                if flag == "1" else "Always learning disabled"
            )
        if "interval_min" in payload:
            try:
                mins = int(payload["interval_min"])
            except Exception:
                mins = 15
            mins = max(1, min(240, mins))
            db.set_setting("interval_min", str(mins))
            state.add_log(f"Always learning interval set to {mins} minute(s)")
        return {"ok": True}

    @api.post("/api/log/clear")
    def clear_log():
        state.clear_logs()
        return {"ok": True, "log_seq": state.current_log_seq()}

    if (state.web_root / "index.html").exists():
        api.mount("/", StaticFiles(directory=str(state.web_root), html=True), name="web")
    else:
        @api.get("/")
        def missing_ui():
            return JSONResponse({"error": f"Web UI files not found in {state.web_root}"}, status_code=500)

    return api


def main() -> None:
    parser = argparse.ArgumentParser(description="Stock Lens Python backend")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--db", required=True)
    parser.add_argument("--web-root", required=True)
    args = parser.parse_args()
    state = AppState(Path(args.db), Path(args.web_root))
    app = create_app(state)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
