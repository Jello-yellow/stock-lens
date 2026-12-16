"""Pattern scanner: measure how simple, named conditions behaved in the past.

Each pattern reports how often it happened, how often the NEXT day was up,
and how that compares with the stock's normal up rate. This is a historical
tendency, not a guarantee.
"""

from __future__ import annotations

import math
from datetime import datetime

import pandas as pd


def _safe(series: pd.Series) -> pd.Series:
    return series.fillna(False).astype(bool)


def _pair_score(edge: float, baseline: float, n: int) -> float:
    """Approximate z-score: edge divided by the standard error of the up rate."""
    if n <= 0:
        return 0.0
    se = math.sqrt(max(baseline * (1.0 - baseline), 1e-6) / n)
    return edge / se if se > 0 else 0.0


def scan_patterns(frame: pd.DataFrame) -> dict:
    if frame is None or frame.empty:
        return {"patterns": [], "baseline": None, "rows": 0, "scanned_at": datetime.now().isoformat(timespec="seconds")}

    close = frame["close"]
    ret = frame["ret_1d"]
    rsi = frame["rsi_14"]
    sma50 = frame["sma50"]
    sma200 = frame["sma200"]
    vr = frame["volume_ratio"]
    high_20 = frame["high_20"]
    low_20 = frame["low_20"]
    max_252 = frame["max_252"]

    # (display name, short name, condition on the full frame)
    singles = [
        ("RSI(14) below 30 (oversold)", "RSI < 30", _safe(rsi < 30)),
        ("RSI(14) above 70 (overbought)", "RSI > 70", _safe(rsi > 70)),
        ("Big down day (return under -2%)", "Day drop > 2%", _safe(ret < -0.02)),
        ("Big up day (return over +2%)", "Day gain > 2%", _safe(ret > 0.02)),
        ("Breakout: new 20-day high on high volume", "High-vol breakout", _safe(close > high_20) & _safe(vr > 1.3)),
        ("Breakdown: new 20-day low on high volume", "High-vol breakdown", _safe(close < low_20) & _safe(vr > 1.3)),
        ("Golden cross: 50-day average crossed above 200-day", "Golden cross",
         _safe(sma50 > sma200) & _safe(sma50.shift(5) <= sma200.shift(5))),
        ("Death cross: 50-day average crossed below 200-day", "Death cross",
         _safe(sma50 < sma200) & _safe(sma50.shift(5) >= sma200.shift(5))),
        ("Above the 200-day average (uptrend)", "Above 200-day", _safe(close > sma200)),
        ("Pullback in uptrend: above 200-day average, RSI under 40", "Pullback in uptrend",
         _safe(close > sma200) & _safe(rsi < 40)),
        ("Overextended: 20-day gain over 12%", "20-day gain > 12%", _safe(frame["ret_20d"] > 0.12)),
        ("Volume spike: 2x normal volume", "Volume > 2x", _safe(vr > 2.0)),
        ("3 up days in a row", "3 up days", _safe(ret > 0) & _safe(ret.shift(1) > 0) & _safe(ret.shift(2) > 0)),
        ("3 down days in a row", "3 down days", _safe(ret < 0) & _safe(ret.shift(1) < 0) & _safe(ret.shift(2) < 0)),
        ("Near 52-week high (within 2%)", "Near 52-week high", _safe(close >= 0.98 * max_252)),
        ("VIX spike: up over 20% in 5 days", "VIX spike", _safe(frame["vix_change_5d"] > 0.20)),
        ("S&P 500 down over 1% today", "S&P down > 1%", _safe(frame["mkt_ret_1d"] < -0.01)),
        ("Stock up on a down market day (S&P under -0.5%)", "Up on down market",
         _safe(ret > 0) & _safe(frame["mkt_ret_1d"] < -0.005)),
    ]

    target_all = frame["target"]
    next_ret_all = frame["next_ret"]
    valid = target_all.notna()
    if int(valid.sum()) < 30:
        return {"patterns": [], "baseline": None, "rows": int(valid.sum()), "scanned_at": datetime.now().isoformat(timespec="seconds")}

    baseline = float(target_all[valid].mean())
    n_total = int(valid.sum())

    def build_record(name: str, cond: pd.Series, kind: str) -> dict | None:
        hit = cond & valid
        n = int(hit.sum())
        if n == 0:
            return None
        up = int(target_all[hit].sum())
        up_rate = up / n
        edge = up_rate - baseline
        seen = hit[hit]
        return {
            "name": name,
            "kind": kind,
            "n": n,
            "up": up,
            "up_rate": float(up_rate),
            "baseline": baseline,
            "edge": float(edge),
            "avg_next_ret": float(next_ret_all[hit].mean()),
            "last_seen": seen.index[-1].strftime("%Y-%m-%d") if len(seen) else "—",
            "active": bool(cond.iloc[-1]),
            "z": float(_pair_score(edge, baseline, n)),
        }

    records = []
    stock_level = []
    for display, short, cond in singles:
        rec = build_record(display, cond, "single")
        if rec is not None and rec["n"] >= 8:
            records.append(rec)
        if short in {s[1] for s in singles[:15]}:
            stock_level.append((short, cond))

    # Two-condition combinations drawn from the stock-level conditions
    pair_candidates = []
    for i in range(len(stock_level)):
        for j in range(i + 1, len(stock_level)):
            short_a, cond_a = stock_level[i]
            short_b, cond_b = stock_level[j]
            rec = build_record(f"{short_a} + {short_b}", cond_a & cond_b, "pair")
            if rec is None:
                continue
            if rec["n"] >= 20 and abs(rec["edge"]) >= 0.04:
                pair_candidates.append(rec)
    pair_candidates.sort(key=lambda r: abs(r["z"]), reverse=True)
    records.extend(pair_candidates[:8])

    records.sort(key=lambda r: abs(r["z"]) if r["kind"] == "single" else abs(r["z"]) * 0.6, reverse=True)
    for r in records:
        r["z"] = round(r["z"], 2)
        for key in ("up_rate", "baseline", "edge", "avg_next_ret"):
            r[key] = round(float(r[key]), 5)

    return {
        "patterns": records,
        "baseline": round(baseline, 5),
        "rows": n_total,
        "start": frame.index[0].strftime("%Y-%m-%d"),
        "end": frame.index[-1].strftime("%Y-%m-%d"),
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
    }
