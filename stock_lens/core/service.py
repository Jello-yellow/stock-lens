"""Service layer: watch (fetch), record (store), learn (train), predict, resolve outcomes."""

from __future__ import annotations

from datetime import datetime

import pandas as pd

from .features import build_frame
from .market import (
    INDEX_SYMBOLS,
    DataError,
    demo_fundamentals,
    demo_history,
    fetch_fundamentals,
    fetch_history,
)
from .model import train_and_predict
from .patterns import scan_patterns


def _pct(v) -> str:
    return f"{v * 100:.1f}%" if isinstance(v, (int, float)) else "—"


def _auc(v) -> str:
    return f"{v:.3f}" if isinstance(v, (int, float)) else "—"


def market_df_from_db(db):
    """Combine stored S&P 500 and VIX closes into one market context frame."""
    g = db.get_prices("^GSPC")
    v = db.get_prices("^VIX")
    if g.empty or v.empty:
        return None
    m = pd.DataFrame({"gspc": g["close"], "vix": v["close"]}).sort_index()
    m["gspc"] = m["gspc"].ffill()
    m["vix"] = m["vix"].ffill()
    m = m.dropna()
    return m if not m.empty else None


def resolve_predictions(db) -> list[dict]:
    """Compare old predictions with the next session's recorded close.

    A prediction made as of day T is resolved only after day T+1 is in the past,
    so the recorded close is final and not an intraday price.
    """
    today_str = datetime.now().date().strftime("%Y-%m-%d")
    pending = db.unresolved_predictions()
    cache: dict[str, pd.DataFrame] = {}
    resolved = []

    for pred in pending:
        ticker = pred["ticker"]
        as_of = pred["as_of_date"]
        if ticker not in cache:
            cache[ticker] = db.get_prices(ticker)
        df = cache[ticker]
        if df.empty:
            continue
        dates = df.index.strftime("%Y-%m-%d")
        next_idx = None
        for i, d in enumerate(dates):
            if d > as_of:
                next_idx = i
                break
        if next_idx is None:
            continue
        next_date = dates[next_idx]
        if next_date >= today_str:
            continue  # wait until that session is fully in the past

        base_close = pred.get("price")
        if not base_close or float(base_close) <= 0:
            try:
                base_close = float(df.loc[pd.Timestamp(as_of), "close"])
            except Exception:
                continue
        next_close = float(df.iloc[next_idx]["close"])
        ret = next_close / float(base_close) - 1.0
        direction = "UP" if ret > 0 else ("DOWN" if ret < 0 else "FLAT")

        sig = pred.get("signal")
        if sig == "UP":
            correct = 1 if direction == "UP" else 0
        elif sig == "DOWN":
            correct = 1 if direction == "DOWN" else 0
        else:
            correct = None  # neutral is not a directional call

        db.resolve_prediction(
            pred["id"], ret, direction, correct, datetime.now().isoformat(timespec="seconds")
        )
        resolved.append({
            "ticker": ticker,
            "as_of_date": as_of,
            "signal": sig,
            "actual_direction": direction,
            "correct": correct,
        })
    return resolved


def learn_ticker(db, ticker: str, market) -> tuple[dict, dict]:
    prices = db.get_prices(ticker)
    if prices.empty:
        raise DataError(f"{ticker}: no stored price history.")
    res = train_and_predict(ticker, prices, market)
    db.save_model_stats(ticker, res)
    db.save_prediction({
        "ticker": ticker,
        "created_at": res["trained_at"],
        "as_of_date": res["as_of_date"],
        "prob_up": res["prob_up"],
        "signal": res["signal"],
        "conviction": res["conviction"],
        "price": res["price"],
        "model_name": res["model_name"],
        "metrics": res["metrics"],
        "top_drivers": res["drivers"],
        "features": res["latest_features"],
    })
    pattern_result = scan_patterns(build_frame(prices, market))
    db.save_patterns(ticker, pattern_result)
    return res, pattern_result


def learn_all(db, watch: list[str], log=None) -> dict:
    log = log or (lambda m: None)
    market = market_df_from_db(db)
    if market is None:
        raise DataError("Market data (S&P 500 and VIX) is not recorded yet. Click Refresh Data first.")
    learned = 0
    errors = []
    for ticker in watch:
        try:
            res, patterns = learn_ticker(db, ticker, market)
            learned += 1
            m = res["metrics"]
            log(
                f"{ticker} - {res['model_name']} | next session: {res['signal']} "
                f"({res['prob_up'] * 100:.1f}% up) | validation acc {_pct(m.get('accuracy'))} "
                f"vs baseline {_pct(m.get('baseline_accuracy'))} | AUC {_auc(m.get('auc'))} | "
                f"{len(patterns['patterns'])} patterns"
            )
        except Exception as exc:
            msg = f"{ticker}: {exc}"
            errors.append(msg)
            log(f"Learning skipped - {msg}")
    if learned == 0:
        detail = (" | ".join(errors[:3])) if errors else ""
        raise DataError("No stock could be learned yet. " + detail)
    db.set_setting("has_data", "1")
    return {"learned": learned, "errors": errors}


def refresh_all(db, demo: bool, watch: list[str], log=None) -> dict:
    log = log or (lambda m: None)

    log("Updating market context (S&P 500 and VIX)...")
    for sym in INDEX_SYMBOLS:
        try:
            df = demo_history(sym) if demo else fetch_history(sym)
            db.upsert_prices(sym, df)
            log(f"Market context {sym}: {len(df)} days recorded, last {df.index[-1].strftime('%Y-%m-%d')}")
        except Exception as exc:
            log(f"Warning: market context {sym} failed - {exc}")

    fetched = 0
    errors = []
    for ticker in watch:
        log(f"Fetching {ticker}...")
        try:
            df = demo_history(ticker) if demo else fetch_history(ticker)
            db.upsert_prices(ticker, df)
            fetched += 1
            log(f"{ticker}: {len(df)} days recorded, last {df.index[-1].strftime('%Y-%m-%d')}")
        except Exception as exc:
            errors.append(f"{ticker}: {exc}")
            log(f"Fetch failed - {ticker}: {exc}")
            continue

        try:
            if demo:
                db.save_fundamentals(ticker, demo_fundamentals(ticker))
            else:
                fund, updated_at = db.get_fundamentals(ticker)
                need = fund is None
                if not need and updated_at:
                    try:
                        age_h = (datetime.now() - datetime.fromisoformat(updated_at)).total_seconds() / 3600.0
                        need = age_h > 24.0
                    except Exception:
                        need = True
                if need:
                    fresh = fetch_fundamentals(ticker)
                    if fresh:
                        db.save_fundamentals(ticker, fresh)
        except Exception as exc:
            log(f"Fundamentals skipped for {ticker}: {exc}")

    if fetched == 0:
        raise DataError(
            "Could not download any stock data. Check your internet connection, or turn on Demo data."
        )

    log("Checking earlier predictions against recorded prices...")
    resolved = resolve_predictions(db)
    if resolved:
        calls = [r for r in resolved if r["correct"] is not None]
        hits = sum(1 for r in calls if r["correct"] == 1)
        log(
            f"Resolved {len(resolved)} earlier predictions: "
            f"{hits} of {len(calls)} directional calls were right."
        )

    market = market_df_from_db(db)
    if market is None:
        raise DataError("Market context data is missing (S&P 500 / VIX failed to download).")

    learned = 0
    log("Learning from recorded history...")
    for ticker in watch:
        prices = db.get_prices(ticker)
        if prices.empty:
            continue
        try:
            res, patterns = learn_ticker(db, ticker, market)
            learned += 1
            m = res["metrics"]
            log(
                f"{ticker} - {res['model_name']} | next session: {res['signal']} "
                f"({res['prob_up'] * 100:.1f}% up) | validation acc {_pct(m.get('accuracy'))} "
                f"vs baseline {_pct(m.get('baseline_accuracy'))} | AUC {_auc(m.get('auc'))} | "
                f"{len(patterns['patterns'])} patterns"
            )
        except Exception as exc:
            log(f"Learning skipped - {ticker}: {exc}")

    if learned == 0:
        raise DataError("Data was downloaded but no stock could be learned. Check the Activity Log.")

    db.set_setting("has_data", "1")
    db.set_setting("last_refresh", datetime.now().isoformat(timespec="seconds"))
    return {"fetched": fetched, "learned": learned, "errors": errors}


def rescan_patterns(db, tickers: list[str]) -> dict:
    market = market_df_from_db(db)
    if market is None:
        raise DataError("No market data yet. Click Refresh Data first.")
    done, errors = [], []
    for ticker in tickers:
        prices = db.get_prices(ticker)
        if prices.empty:
            continue
        try:
            result = scan_patterns(build_frame(prices, market))
            db.save_patterns(ticker, result)
            done.append(ticker)
        except Exception as exc:
            errors.append(f"{ticker}: {exc}")
    return {"done": done, "errors": errors}
