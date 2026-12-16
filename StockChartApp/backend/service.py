"""Service layer: watch (fetch), record (store), learn (train), predict, resolve outcomes."""

from __future__ import annotations

import json
from datetime import datetime

import pandas as pd

from .features import build_frame
from .market import (
    INDEX_SYMBOLS,
    DataError,
    fetch_fundamentals,
    fetch_history,
)
from .model import train_and_predict
from .patterns import scan_patterns


def _pct(v) -> str:
    return f"{v * 100:.1f}%" if isinstance(v, (int, float)) else "—"


def _auc(v) -> str:
    return f"{v:.3f}" if isinstance(v, (int, float)) else "—"


def _delta(new, old):
    if isinstance(new, (int, float)) and isinstance(old, (int, float)):
        return float(new) - float(old)
    return None


def _learn_log_line(ticker: str, res: dict, patterns: dict) -> str:
    m = res["metrics"]
    cal = res.get("calibration") or {}
    imp = res.get("improvement") or {}
    extra = ""
    if cal.get("applied"):
        extra += f" | self-calibrated from {cal.get('directional_n')} outcomes"
    acc_delta = imp.get("accuracy_delta")
    if isinstance(acc_delta, (int, float)):
        extra += f" | acc vs last {acc_delta * 100:+.1f} pts"
    if res.get("selection_mode") == "manual":
        if res.get("auto_model") and res.get("auto_model") != res.get("model_name"):
            extra += f" | manual choice (auto pick: {res.get('auto_model')})"
        else:
            extra += " | manual choice"
    return (
        f"{ticker} - {res['model_name']} | next session: {res['signal']} "
        f"({res['prob_up'] * 100:.1f}% up, move cutoff +/-{res['label']['threshold_at'] * 100:.2f}%) | "
        f"validation acc {_pct(m.get('accuracy'))} "
        f"vs baseline {_pct(m.get('baseline_accuracy'))} | AUC {_auc(m.get('auc'))} | "
        f"{len(patterns['patterns'])} patterns{extra}"
    )


def _log_cycle_summary(results: list[dict], log) -> None:
    if not results:
        return
    accs = [r["metrics"].get("accuracy") for r in results
            if isinstance(r["metrics"].get("accuracy"), (int, float))]
    deltas = [r["improvement"].get("accuracy_delta") for r in results
              if isinstance((r.get("improvement") or {}).get("accuracy_delta"), (int, float))]
    improved = sum(1 for d in deltas if d > 0)
    calibrated = sum(1 for r in results if (r.get("calibration") or {}).get("applied"))
    parts = []
    if accs:
        parts.append(f"average validation accuracy {_pct(sum(accs) / len(accs))}")
    if deltas:
        parts.append(
            f"{improved} of {len(deltas)} model(s) improved versus the previous cycle "
            f"(avg {sum(deltas) / len(deltas) * 100:+.1f} pts)"
        )
    if calibrated:
        parts.append(f"self-calibration active on {calibrated} stock(s)")
    if parts:
        log("Self-improvement: " + " | ".join(parts))


def _prediction_cutoff(pred: dict) -> float:
    """Move cutoff stored with a prediction. Older predictions have none (0.0)."""
    raw = pred.get("metrics")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except Exception:
            raw = {}
    if not isinstance(raw, dict):
        return 0.0
    try:
        return float(raw.get("label_threshold") or 0.0)
    except (TypeError, ValueError):
        return 0.0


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
        # Classify the move with the same volatility-scaled cutoff the model was trained with.
        cutoff = _prediction_cutoff(pred)
        if ret > cutoff:
            direction = "UP"
        elif ret < -cutoff:
            direction = "DOWN"
        else:
            direction = "FLAT"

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
    prev = db.get_model_stats(ticker)
    bots = db.list_bots(ticker)
    if not bots:
        db.add_bot(ticker, db.get_model_choice(ticker), is_created=False)
        bots = db.list_bots(ticker)
    primary = bots[0]
    choice = primary["choice"]
    # User-added bots without overwrite permission keep the training data saved
    # on their first run. Each frozen bot keeps its own outputs only.
    prev_outputs = (prev or {}).get("bot_outputs") or {}
    frozen_ids: set[int] = set()
    for bot in bots:
        if not bot.get("is_created") or bot.get("overwrite_training"):
            continue
        bid = int(bot["id"])
        if bid == int(primary["id"]):
            continue
        prev_out = prev_outputs.get(str(bid))
        if not prev_out:
            continue
        # A model choice change is an explicit request for a fresh run.
        if prev_out.get("model_choice", bot["choice"]) != bot["choice"]:
            continue
        frozen_ids.add(bid)
    primary_history = db.get_resolved_predictions_for_bot(primary["id"], limit=240)
    bot_specs = []
    for bot in bots:
        history = primary_history if bot["id"] == primary["id"] else db.get_resolved_predictions_for_bot(bot["id"], limit=240)
        bot_specs.append({"id": bot["id"], "choice": bot["choice"], "resolved_history": history})
    res = train_and_predict(
        ticker, prices, market, resolved_history=primary_history,
        model_choice=choice, bot_specs=bot_specs,
    )
    new_m = res["metrics"]
    old_m = (prev or {}).get("metrics") or {}
    res["improvement"] = {
        "previous_trained_at": (prev or {}).get("trained_at"),
        "previous_model": (prev or {}).get("model_name"),
        "accuracy_delta": _delta(new_m.get("accuracy"), old_m.get("accuracy")),
        "auc_delta": _delta(new_m.get("auc"), old_m.get("auc")),
        "log_loss_delta": _delta(new_m.get("log_loss"), old_m.get("log_loss")),
        "rows_delta": (int(res["rows"]) - int(prev["rows"]))
        if prev and isinstance(prev.get("rows"), (int, float)) else None,
    }
    outputs = res.get("bot_outputs") or {}
    for out in outputs.values():
        out["trained_at"] = res["trained_at"]
    for bid in frozen_ids:
        prev_out = prev_outputs.get(str(bid))
        if prev_out:
            outputs[str(bid)] = prev_out
    res["bot_outputs"] = outputs
    db.save_model_stats(ticker, res)
    cal = res.get("calibration") or {}
    db.save_model_history(ticker, {
        "trained_at": res["trained_at"],
        "model_name": res["model_name"],
        "model_choice": res.get("model_choice"),
        "auto_model": res.get("auto_model"),
        "selection_mode": res.get("selection_mode"),
        "metrics": new_m,
        "rows": res["rows"],
        "calibration_applied": bool(cal.get("applied")),
        "calibration_n": cal.get("directional_n"),
        "accuracy_delta": res["improvement"].get("accuracy_delta"),
        "auc_delta": res["improvement"].get("auc_delta"),
        "log_loss_delta": res["improvement"].get("log_loss_delta"),
    })
    for bot in bots:
        if int(bot["id"]) in frozen_ids:
            continue
        out = outputs.get(str(bot["id"]))
        if not out:
            continue
        pred_metrics = dict(out["metrics"])
        pred_metrics["label_threshold"] = out["label"]["threshold_at"]
        db.save_bot_prediction(bot["id"], {
            "ticker": ticker,
            "created_at": res["trained_at"],
            "as_of_date": res["as_of_date"],
            "prob_up": out["prob_up"],
            "raw_prob_up": out.get("raw_prob_up"),
            "signal": out["signal"],
            "conviction": out["conviction"],
            "price": res["price"],
            "model_name": out["model_name"],
            "metrics": pred_metrics,
            "top_drivers": out["drivers"],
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
    results = []
    for ticker in watch:
        try:
            res, patterns = learn_ticker(db, ticker, market)
            learned += 1
            results.append(res)
            log(_learn_log_line(ticker, res, patterns))
        except Exception as exc:
            msg = f"{ticker}: {exc}"
            errors.append(msg)
            log(f"Learning skipped - {msg}")
    if learned == 0:
        detail = (" | ".join(errors[:3])) if errors else ""
        raise DataError("No stock could be learned yet. " + detail)
    _log_cycle_summary(results, log)
    db.set_setting("has_data", "1")
    return {"learned": learned, "errors": errors}


def refresh_all(db, watch: list[str], log=None) -> dict:
    log = log or (lambda m: None)

    log("Updating market context (S&P 500 and VIX)...")
    for sym in INDEX_SYMBOLS:
        try:
            df = fetch_history(sym)
            db.upsert_prices(sym, df)
            log(f"Market context {sym}: {len(df)} days recorded, last {df.index[-1].strftime('%Y-%m-%d')}")
        except Exception as exc:
            log(f"Warning: market context {sym} failed - {exc}")

    fetched = 0
    errors = []
    for ticker in watch:
        log(f"Fetching {ticker}...")
        try:
            df = fetch_history(ticker)
            db.upsert_prices(ticker, df)
            fetched += 1
            log(f"{ticker}: {len(df)} days recorded, last {df.index[-1].strftime('%Y-%m-%d')}")
        except Exception as exc:
            errors.append(f"{ticker}: {exc}")
            log(f"Fetch failed - {ticker}: {exc}")
            continue

        try:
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
            "Could not download any stock data. Check your internet connection and try again."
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
    results = []
    log("Learning from recorded history...")
    for ticker in watch:
        prices = db.get_prices(ticker)
        if prices.empty:
            continue
        try:
            res, patterns = learn_ticker(db, ticker, market)
            learned += 1
            results.append(res)
            log(_learn_log_line(ticker, res, patterns))
        except Exception as exc:
            log(f"Learning skipped - {ticker}: {exc}")

    if learned == 0:
        raise DataError("Data was downloaded but no stock could be learned. Check the Activity Log.")

    _log_cycle_summary(results, log)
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
