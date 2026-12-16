"""Learning and prediction: walk-forward validation, model choice, latest prediction."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, log_loss, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURES, FEATURE_LABELS, build_frame

LOGISTIC = "Logistic Regression"
BOOSTING = "Gradient Boosting"


class ModelError(Exception):
    pass


def map_signal(prob_up: float) -> str:
    if prob_up >= 0.55:
        return "UP"
    if prob_up <= 0.45:
        return "DOWN"
    return "NEUTRAL"


def _make_logistic():
    # Newer scikit-learn deprecates C in favor of alpha (alpha = 1 / C).
    try:
        return LogisticRegression(max_iter=2000, alpha=2.0, random_state=42)
    except TypeError:
        return LogisticRegression(max_iter=2000, C=0.5, random_state=42)


def _make_models() -> dict:
    return {
        LOGISTIC: Pipeline([
            ("scaler", StandardScaler()),
            ("clf", _make_logistic()),
        ]),
        BOOSTING: HistGradientBoostingClassifier(
            max_iter=200,
            learning_rate=0.05,
            max_depth=3,
            min_samples_leaf=20,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=42,
        ),
    }


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return float(np.mean(vals)) if vals else None


def _safe_auc(y_true: pd.Series, prob: np.ndarray):
    if y_true.nunique() < 2:
        return None
    return float(roc_auc_score(y_true, prob))


def evaluate_models(X: pd.DataFrame, y: pd.Series) -> dict:
    """Walk-forward evaluation (time-ordered folds, no shuffling)."""
    models = _make_models()
    splits = list(TimeSeriesSplit(n_splits=4, gap=1).split(X))
    folds_by_model = {name: [] for name in models}
    last_fitted = {}

    for k, (tr, te) in enumerate(splits, start=1):
        X_tr, X_te = X.iloc[tr].astype(float), X.iloc[te].astype(float)
        y_tr, y_te = y.iloc[tr].astype(int), y.iloc[te].astype(int)
        majority = int(y_tr.mean() >= 0.5)
        base_acc = float((y_te == majority).mean())

        for name, model in models.items():
            m = clone(model).fit(X_tr, y_tr)
            prob = m.predict_proba(X_te)[:, 1]
            pred = (prob >= 0.5).astype(int)
            auc = _safe_auc(y_te, prob)
            try:
                ll = float(log_loss(y_te, np.clip(prob, 1e-6, 1 - 1e-6), labels=[0, 1]))
            except Exception:
                ll = None
            rec = {
                "fold": k,
                "model": name,
                "train_days": int(len(tr)),
                "test_days": int(len(te)),
                "test_start": X_te.index[0].strftime("%Y-%m-%d"),
                "test_end": X_te.index[-1].strftime("%Y-%m-%d"),
                "accuracy": float(accuracy_score(y_te, pred)),
                "baseline_accuracy": base_acc,
                "auc": auc,
                "precision": float(precision_score(y_te, pred, zero_division=0)),
                "recall": float(recall_score(y_te, pred, zero_division=0)),
                "f1": float(f1_score(y_te, pred, zero_division=0)),
                "log_loss": ll,
            }
            folds_by_model[name].append(rec)
            if k == len(splits):
                last_fitted[name] = m

    comparison = {}
    for name, recs in folds_by_model.items():
        comparison[name] = {
            "auc": _mean([r["auc"] for r in recs]),
            "accuracy": _mean([r["accuracy"] for r in recs]),
            "baseline_accuracy": _mean([r["baseline_accuracy"] for r in recs]),
            "precision": _mean([r["precision"] for r in recs]),
            "recall": _mean([r["recall"] for r in recs]),
            "f1": _mean([r["f1"] for r in recs]),
            "log_loss": _mean([r["log_loss"] for r in recs]),
        }

    log_auc = comparison[LOGISTIC]["auc"] or 0.5
    gb_auc = comparison[BOOSTING]["auc"] or 0.5
    # Prefer the simpler model unless boosting is clearly better on AUC.
    best = BOOSTING if gb_auc > log_auc + 0.005 else LOGISTIC

    return {
        "models": models,
        "splits": splits,
        "folds_by_model": folds_by_model,
        "comparison": comparison,
        "best": best,
        "last_fitted": last_fitted,
    }


def _build_drivers(best: str, final_model, eval_info: dict, X: pd.DataFrame, y: pd.Series, latest_row: pd.Series) -> list[dict]:
    drivers = []
    if best == LOGISTIC:
        coefs = final_model.named_steps["clf"].coef_[0]
        raw = np.abs(coefs)
        total = float(raw.sum()) or 1.0
        for i, feat in enumerate(FEATURES):
            drivers.append({
                "feature": feat,
                "label": FEATURE_LABELS.get(feat, feat),
                "importance": float(raw[i] / total * 100.0),
                "direction": "Higher pushes UP" if coefs[i] >= 0 else "Higher pushes DOWN",
                "value": float(latest_row[feat]),
            })
    else:
        last_tr, last_te = eval_info["splits"][-1]
        fitted = eval_info["last_fitted"].get(best)
        raw = np.zeros(len(FEATURES))
        if fitted is not None and y.iloc[last_te].nunique() == 2:
            try:
                pi = permutation_importance(
                    fitted,
                    X.iloc[last_te].astype(float),
                    y.iloc[last_te].astype(int),
                    scoring="roc_auc",
                    n_repeats=5,
                    random_state=42,
                )
                raw = np.clip(pi.importances_mean, 0.0, None)
            except Exception:
                raw = np.zeros(len(FEATURES))
        total = float(raw.sum()) or 1.0
        for i, feat in enumerate(FEATURES):
            try:
                corr = float(np.corrcoef(X[feat].astype(float), y.astype(float))[0, 1])
                if not np.isfinite(corr):
                    corr = 0.0
            except Exception:
                corr = 0.0
            drivers.append({
                "feature": feat,
                "label": FEATURE_LABELS.get(feat, feat),
                "importance": float(raw[i] / total * 100.0),
                "direction": "Higher pushes UP" if corr >= 0 else "Higher pushes DOWN",
                "value": float(latest_row[feat]),
            })

    drivers.sort(key=lambda d: d["importance"], reverse=True)
    top = []
    for d in drivers[:8]:
        top.append({
            "feature": d["feature"],
            "label": d["label"],
            "importance": round(d["importance"], 2),
            "direction": d["direction"],
        })
    return top


def train_and_predict(ticker: str, price_df: pd.DataFrame, market_df: pd.DataFrame | None) -> dict:
    """Train on history, validate on later history, then predict the next session."""
    frame = build_frame(price_df, market_df)
    labeled = frame.dropna(subset=FEATURES + ["target"]).copy()
    if len(labeled) < 200:
        raise ModelError(
            f"{ticker}: only {len(labeled)} usable days. At least 200 days of history are needed to learn."
        )
    X = labeled[FEATURES].astype(float)
    y = labeled["target"].astype(int)
    if y.nunique() < 2:
        raise ModelError(f"{ticker}: all historical days moved the same way. Cannot learn a direction.")

    latest_candidates = frame.dropna(subset=FEATURES)
    if latest_candidates.empty:
        raise ModelError(f"{ticker}: no complete feature row for the latest day.")
    latest = latest_candidates.iloc[[-1]]
    latest_row = latest.iloc[0]
    latest_date = latest.index[0]
    last_close = float(frame.loc[latest_date, "close"])

    eval_info = evaluate_models(X, y)
    best = eval_info["best"]
    comparison = eval_info["comparison"]
    best_summary = comparison[best]

    final_model = clone(eval_info["models"][best]).fit(X, y)
    prob_up = float(final_model.predict_proba(latest[FEATURES].astype(float))[0, 1])
    signal = map_signal(prob_up)
    conviction = abs(prob_up - 0.5) * 2.0

    drivers = _build_drivers(best, final_model, eval_info, X, y, latest_row)

    acc = best_summary.get("accuracy")
    base_acc = best_summary.get("baseline_accuracy")
    metrics = {
        "accuracy": acc,
        "baseline_accuracy": base_acc,
        "accuracy_change": (acc - base_acc) if (acc is not None and base_acc is not None) else None,
        "auc": best_summary.get("auc"),
        "precision": best_summary.get("precision"),
        "recall": best_summary.get("recall"),
        "f1": best_summary.get("f1"),
        "log_loss": best_summary.get("log_loss"),
    }

    folds = eval_info["folds_by_model"][best]

    latest_features = {}
    for feat in FEATURES:
        val = float(latest_row[feat])
        latest_features[feat] = round(val, 6) if np.isfinite(val) else None

    return {
        "ticker": ticker.upper(),
        "trained_at": datetime.now().isoformat(timespec="seconds"),
        "as_of_date": latest_date.strftime("%Y-%m-%d"),
        "price": last_close,
        "rows": int(len(labeled)),
        "history_start": labeled.index[0].strftime("%Y-%m-%d"),
        "model_name": best,
        "prob_up": prob_up,
        "signal": signal,
        "conviction": float(conviction),
        "metrics": metrics,
        "folds": folds,
        "comparison": comparison,
        "drivers": drivers,
        "latest_features": latest_features,
    }
