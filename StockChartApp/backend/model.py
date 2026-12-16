"""Learning and prediction: walk-forward validation, model choice, self-calibration, latest prediction."""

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
ENSEMBLE = "Ensemble"
MODEL_AUTO = "AUTO"
MODEL_NAMES = (LOGISTIC, BOOSTING, ENSEMBLE)


def normalize_model_choice(choice: str | None) -> str | None:
    """Return AUTO, a supported model name, or None for an unknown value."""
    if choice is None:
        return MODEL_AUTO
    text = str(choice).strip()
    if not text or text.upper() == MODEL_AUTO or text.lower() == "auto":
        return MODEL_AUTO
    for name in MODEL_NAMES:
        if text.lower() == name.lower():
            return name
    return None

# Three-class label for the next session, scaled by each stock's own recent noise:
#   UP   (2): next-day return > +threshold
#   FLAT (1): next-day return inside +/-threshold (mostly noise)
#   DOWN (0): next-day return < -threshold
# threshold = LABEL_VOL_MULT * one-day volatility (20-day), kept within min/max.
LABEL_DOWN = 0
LABEL_FLAT = 1
LABEL_UP = 2
LABEL_VOL_MULT = 0.25
LABEL_MIN_THRESHOLD = 0.0015
LABEL_MAX_THRESHOLD = 0.02
TRADING_DAYS = 252.0

# Call band on P(up) = P(UP) / (P(UP) + P(DOWN)).
SIGNAL_UP_AT = 0.55
SIGNAL_DOWN_AT = 0.45

# Live self-calibration: learn a small correction curve from resolved predictions.
CALIBRATION_MIN_SAMPLES = 30
CALIBRATION_MIN_CLASS = 8
CALIBRATION_WINDOW = 240
CALIBRATION_HALF_LIFE = 60.0


class ModelError(Exception):
    pass


def daily_sigma(vol_20: pd.Series) -> pd.Series:
    """One-day volatility from annualised 20-day volatility."""
    return vol_20.astype(float) / np.sqrt(TRADING_DAYS)


def move_cutoff(sigma: float) -> float:
    """Smallest next-day move, as a return, that counts as UP or DOWN."""
    return float(np.clip(sigma * LABEL_VOL_MULT, LABEL_MIN_THRESHOLD, LABEL_MAX_THRESHOLD))


def build_labels(labeled: pd.DataFrame) -> pd.Series:
    """Three-class label for the next session: UP (2), FLAT (1), DOWN (0)."""
    cutoffs = np.clip(
        daily_sigma(labeled["vol_20"]) * LABEL_VOL_MULT,
        LABEL_MIN_THRESHOLD,
        LABEL_MAX_THRESHOLD,
    )
    nxt = labeled["next_ret"].astype(float)
    labels = np.where(nxt > cutoffs, LABEL_UP, np.where(nxt < -cutoffs, LABEL_DOWN, LABEL_FLAT))
    return pd.Series(labels, index=labeled.index, dtype=int)


def _classes(model):
    if isinstance(model, Pipeline):
        return model.named_steps["clf"].classes_
    return model.classes_


def _class_probs(model, X) -> np.ndarray:
    """Predicted probabilities as columns [DOWN, FLAT, UP]."""
    proba = model.predict_proba(X)
    out = np.zeros((len(X), 3), dtype=float)
    for i, c in enumerate(_classes(model)):
        ci = int(c)
        if 0 <= ci <= 2:
            out[:, ci] = proba[:, i]
    sums = out.sum(axis=1, keepdims=True)
    sums[sums <= 0] = 1.0
    return out / sums


def map_signal(prob_up: float) -> str:
    if prob_up >= SIGNAL_UP_AT:
        return "UP"
    if prob_up <= SIGNAL_DOWN_AT:
        return "DOWN"
    return "NEUTRAL"


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-5, 1.0 - 1e-5)
    return np.log(p / (1.0 - p))


def _sigmoid(z):
    z = np.clip(np.asarray(z, dtype=float), -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-z))


def calibrate_probability(prob_up: float, resolved_history: list[dict] | None) -> tuple[float, dict]:
    """Learn from resolved predictions and adjust the raw P(up).

    The correction is a shrunken logistic curve fitted on the model's own past
    directional outcomes (UP/DOWN, recent outcomes weighted more). With fewer
    than CALIBRATION_MIN_SAMPLES outcomes it stays neutral, so early
    predictions are unchanged.
    """
    raw = float(np.clip(prob_up, 1e-5, 1.0 - 1e-5))
    info = {
        "applied": False,
        "directional_n": 0,
        "min_samples": CALIBRATION_MIN_SAMPLES,
        "slope": 1.0,
        "intercept": 0.0,
        "raw_prob_up": round(raw, 6),
        "prob_before": round(raw, 6),
        "prob_after": round(raw, 6),
    }

    obs = []
    for row in (resolved_history or []):
        # Use the raw model output when saved. Old rows only have prob_up.
        value = row.get("raw_prob_up")
        if value is None:
            value = row.get("prob_up")
        try:
            p = float(value)
        except (TypeError, ValueError):
            continue
        actual = str(row.get("actual_direction") or "").upper()
        if not np.isfinite(p) or actual not in ("UP", "DOWN"):
            continue
        obs.append((str(row.get("as_of_date") or ""), p, 1.0 if actual == "UP" else 0.0))

    obs.sort(key=lambda item: item[0])
    obs = obs[-CALIBRATION_WINDOW:]
    info["directional_n"] = len(obs)
    if len(obs) < CALIBRATION_MIN_SAMPLES:
        return raw, info

    y = np.array([item[2] for item in obs], dtype=float)
    if y.sum() < CALIBRATION_MIN_CLASS or (len(y) - y.sum()) < CALIBRATION_MIN_CLASS:
        return raw, info

    p_hist = np.array([item[1] for item in obs], dtype=float)
    x_hist = _logit(p_hist).reshape(-1, 1)
    ages = np.arange(len(obs) - 1, -1, -1, dtype=float)
    weights = 0.5 ** (ages / CALIBRATION_HALF_LIFE)

    try:
        try:
            lr = LogisticRegression(max_iter=1000, alpha=1.0, random_state=42)
        except TypeError:
            lr = LogisticRegression(max_iter=1000, C=1.0, random_state=42)
        lr.fit(x_hist, y, sample_weight=weights)
        raw_slope = float(lr.coef_[0][0])
        raw_intercept = float(lr.intercept_[0])
    except Exception:
        return raw, info

    # Shrink toward the identity map (slope 1, intercept 0). More resolved
    # outcomes mean less shrinkage; caps stop a noisy fit from overreacting.
    shrink = len(obs) / (len(obs) + 40.0)
    slope = float(np.clip(1.0 + shrink * (raw_slope - 1.0), 0.25, 2.5))
    intercept = float(np.clip(shrink * raw_intercept, -1.0, 1.0))
    z = float(_logit(raw))
    calibrated = float(np.clip(_sigmoid(slope * z + intercept), 1e-5, 1.0 - 1e-5))

    p_hist_cal = _sigmoid(slope * x_hist[:, 0] + intercept)
    info.update({
        "applied": True,
        "slope": round(slope, 4),
        "intercept": round(intercept, 4),
        "prob_before": round(raw, 6),
        "prob_after": round(calibrated, 6),
        "brier_before": round(float(np.average((p_hist - y) ** 2, weights=weights)), 5),
        "brier_after": round(float(np.average((p_hist_cal - y) ** 2, weights=weights)), 5),
    })
    return calibrated, info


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


def _fold_record(k: int, name: str, y_te: pd.Series, mat: np.ndarray,
                 base_acc: float, X_te: pd.DataFrame) -> dict:
    y_up_te = (y_te == LABEL_UP).astype(int)
    p_up_raw = mat[:, LABEL_UP]
    pred = mat.argmax(axis=1)
    pred_up = (pred == LABEL_UP)
    auc = _safe_auc(y_up_te, p_up_raw)
    try:
        ll = float(log_loss(y_te, np.clip(mat, 1e-6, 1.0), labels=[0, 1, 2]))
    except Exception:
        ll = None
    return {
        "fold": k,
        "model": name,
        "train_days": None,  # filled by caller
        "test_days": int(len(X_te)),
        "test_start": X_te.index[0].strftime("%Y-%m-%d"),
        "test_end": X_te.index[-1].strftime("%Y-%m-%d"),
        "accuracy": float(accuracy_score(y_te, pred)),
        "baseline_accuracy": base_acc,
        "auc": auc,
        "precision": float(precision_score(y_up_te, pred_up, zero_division=0)),
        "recall": float(recall_score(y_up_te, pred_up, zero_division=0)),
        "f1": float(f1_score(y_up_te, pred_up, zero_division=0)),
        "log_loss": ll,
    }


def evaluate_models(X: pd.DataFrame, y: pd.Series) -> dict:
    """Walk-forward evaluation (time-ordered folds, no shuffling).

    Three candidates compete on the same blocks: Logistic Regression,
    Gradient Boosting, and an Ensemble that averages their probabilities.
    """
    base_models = _make_models()
    names = [LOGISTIC, BOOSTING, ENSEMBLE]
    splits = list(TimeSeriesSplit(n_splits=4, gap=1).split(X))
    folds_by_model = {name: [] for name in names}
    last_fitted = {}

    for k, (tr, te) in enumerate(splits, start=1):
        X_tr, X_te = X.iloc[tr].astype(float), X.iloc[te].astype(float)
        y_tr, y_te = y.iloc[tr].astype(int), y.iloc[te].astype(int)
        # Baseline: always guess the most common class seen in training.
        majority = int(y_tr.value_counts().idxmax())
        base_acc = float((y_te == majority).mean())
        fold_probs = {}

        for name, model in base_models.items():
            m = clone(model).fit(X_tr, y_tr)
            mat = _class_probs(m, X_te)
            fold_probs[name] = mat
            rec = _fold_record(k, name, y_te, mat, base_acc, X_te)
            rec["train_days"] = int(len(tr))
            folds_by_model[name].append(rec)
            if k == len(splits):
                last_fitted[name] = m

        ens_mat = (fold_probs[LOGISTIC] + fold_probs[BOOSTING]) / 2.0
        ens_rec = _fold_record(k, ENSEMBLE, y_te, ens_mat, base_acc, X_te)
        ens_rec["train_days"] = int(len(tr))
        folds_by_model[ENSEMBLE].append(ens_rec)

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

    def _auc(name: str) -> float:
        v = comparison[name]["auc"]
        return float(v) if v is not None else 0.5

    def _loss(name: str) -> float:
        v = comparison[name]["log_loss"]
        return float(v) if v is not None else 99.0

    # Conservative selection: start with the simplest model. Boosting must beat
    # Logistic clearly on AUC. The Ensemble must beat the current winner on AUC
    # and must not make log loss noticeably worse.
    best = LOGISTIC
    if _auc(BOOSTING) > _auc(best) + 0.005:
        best = BOOSTING
    if _auc(ENSEMBLE) > _auc(best) + 0.003 and _loss(ENSEMBLE) <= _loss(best) + 0.02:
        best = ENSEMBLE

    return {
        "base_models": base_models,
        "models": base_models,
        "splits": splits,
        "folds_by_model": folds_by_model,
        "comparison": comparison,
        "best": best,
        "last_fitted": last_fitted,
    }


def _build_drivers(best: str, final_model, eval_info: dict, X: pd.DataFrame, y: pd.Series, latest_row: pd.Series) -> list[dict]:
    """Top features for the chosen model.

    Logistic Regression (and the Logistic part of the Ensemble): the contrast is
    the UP coefficient minus the DOWN coefficient, so each feature shows which
    way it moves the odds toward UP instead of DOWN. Gradient Boosting: drop in
    UP-class AUC on the last validation block when a feature is shuffled.
    """
    drivers = []
    if best in (LOGISTIC, ENSEMBLE):
        clf = final_model.named_steps["clf"]
        coef = np.asarray(clf.coef_, dtype=float)
        classes = list(clf.classes_)
        if coef.shape[0] == len(classes) and LABEL_UP in classes:
            up_i = classes.index(LABEL_UP)
            dn_i = classes.index(LABEL_DOWN) if LABEL_DOWN in classes else None
            contrast = coef[up_i] - (coef[dn_i] if dn_i is not None else 0.0)
        else:
            contrast = coef[0]
        raw = np.abs(contrast)
        total = float(raw.sum()) or 1.0
        for i, feat in enumerate(FEATURES):
            drivers.append({
                "feature": feat,
                "label": FEATURE_LABELS.get(feat, feat),
                "importance": float(raw[i] / total * 100.0),
                "direction": "Higher pushes UP" if contrast[i] >= 0 else "Higher pushes DOWN",
                "value": float(latest_row[feat]),
            })
    else:
        last_tr, last_te = eval_info["splits"][-1]
        fitted = eval_info["last_fitted"].get(best)
        raw = np.zeros(len(FEATURES))
        y_te = y.iloc[last_te].astype(int)
        y_te_up = (y_te == LABEL_UP).astype(int)
        if fitted is not None and y_te_up.nunique() == 2:
            X_te = X.iloc[last_te].astype(float)

            def _up_auc_scorer(estimator, Xv, yv):
                yv = np.asarray(yv).astype(int)
                yv_up = (yv == LABEL_UP).astype(int)
                if yv_up.min() == yv_up.max():
                    return 0.5
                prob = _class_probs(estimator, Xv)[:, LABEL_UP]
                return float(roc_auc_score(yv_up, prob))

            try:
                pi = permutation_importance(
                    fitted, X_te, y_te, scoring=_up_auc_scorer, n_repeats=5, random_state=42,
                )
                raw = np.clip(pi.importances_mean, 0.0, None)
            except Exception:
                raw = np.zeros(len(FEATURES))
        total = float(raw.sum()) or 1.0
        move_score = np.where(y.to_numpy() == LABEL_UP, 1.0, np.where(y.to_numpy() == LABEL_DOWN, -1.0, 0.0))
        for i, feat in enumerate(FEATURES):
            try:
                corr = float(np.corrcoef(X[feat].astype(float), move_score)[0, 1])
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


def _fit_and_predict(name: str, base_models: dict, X: pd.DataFrame, y: pd.Series,
                     latest_X: pd.DataFrame) -> dict:
    """Fit one model on all history and predict the next session before calibration."""
    if name == ENSEMBLE:
        final_lr = clone(base_models[LOGISTIC]).fit(X, y)
        final_gb = clone(base_models[BOOSTING]).fit(X, y)
        latest_probs = (_class_probs(final_lr, latest_X) + _class_probs(final_gb, latest_X)) / 2.0
        driver_model = final_lr
    else:
        final_model = clone(base_models[name]).fit(X, y)
        latest_probs = _class_probs(final_model, latest_X)
        driver_model = final_model

    latest_probs = latest_probs[0]
    raw_down = float(latest_probs[LABEL_DOWN])
    raw_flat = float(latest_probs[LABEL_FLAT])
    raw_up = float(latest_probs[LABEL_UP])
    # P(up) = chance the next real move is up: P(UP) vs P(DOWN), FLAT set aside.
    direction_mass = raw_up + raw_down
    raw_prob_up = float(raw_up / direction_mass) if direction_mass > 0 else 0.5
    return {
        "driver_model": driver_model,
        "raw_down": raw_down,
        "raw_flat": raw_flat,
        "raw_up": raw_up,
        "raw_prob_up": raw_prob_up,
    }


def _calibrated_fields(raw_prob_up: float, resolved_history: list[dict] | None) -> dict:
    prob_up, calibration = calibrate_probability(raw_prob_up, resolved_history)
    return {
        "prob_up": prob_up,
        "calibration": calibration,
        "signal": map_signal(prob_up),
        "conviction": abs(prob_up - 0.5) * 2.0,
    }


def train_and_predict(ticker: str, price_df: pd.DataFrame, market_df: pd.DataFrame | None,
                      resolved_history: list[dict] | None = None,
                      model_choice: str | None = None,
                      bot_specs: list[dict] | None = None) -> dict:
    """Train on history, validate on later history, then predict the next session.

    model_choice: "AUTO" picks the best walk-forward model. A model name trains
    that model instead, while still evaluating all candidates for comparison.
    bot_specs: one item per bot with id, choice and its own resolved history.
    Each bot gets its own calibrated prediction in bot_outputs keyed by bot id.
    """
    frame = build_frame(price_df, market_df)
    labeled = frame.dropna(subset=FEATURES + ["next_ret", "vol_20"]).copy()
    if len(labeled) < 200:
        raise ModelError(
            f"{ticker}: only {len(labeled)} usable days. At least 200 days of history are needed to learn."
        )
    X = labeled[FEATURES].astype(float)
    y = build_labels(labeled)
    if y.nunique() < 2:
        raise ModelError(f"{ticker}: not enough different daily moves to learn from.")

    latest_candidates = frame.dropna(subset=FEATURES)
    if latest_candidates.empty:
        raise ModelError(f"{ticker}: no complete feature row for the latest day.")
    latest = latest_candidates.iloc[[-1]]
    latest_row = latest.iloc[0]
    latest_date = latest.index[0]
    last_close = float(frame.loc[latest_date, "close"])

    eval_info = evaluate_models(X, y)
    auto_best = eval_info["best"]
    choice = normalize_model_choice(model_choice) or MODEL_AUTO
    best = auto_best if choice == MODEL_AUTO else choice
    comparison = eval_info["comparison"]
    base_models = eval_info["base_models"]
    latest_X = latest[FEATURES].astype(float)

    latest_sigma = float(latest_row["vol_20"]) / np.sqrt(TRADING_DAYS)
    threshold_at = move_cutoff(latest_sigma)
    class_counts = y.value_counts()
    label_base = {
        "name": "3-class volatility-scaled move",
        "classes": ["DOWN", "FLAT", "UP"],
        "vol_mult": LABEL_VOL_MULT,
        "threshold_min": LABEL_MIN_THRESHOLD,
        "threshold_max": LABEL_MAX_THRESHOLD,
        "threshold_at": threshold_at,
        "daily_sigma_at": latest_sigma,
        "counts": {
            "UP": int(class_counts.get(LABEL_UP, 0)),
            "FLAT": int(class_counts.get(LABEL_FLAT, 0)),
            "DOWN": int(class_counts.get(LABEL_DOWN, 0)),
        },
    }

    model_bases: dict[str, dict] = {}

    def _get_model_base(name: str) -> dict:
        if name not in model_bases:
            raw = _fit_and_predict(name, base_models, X, y, latest_X)
            summary = comparison.get(name) or {}
            acc = summary.get("accuracy")
            base_acc = summary.get("baseline_accuracy")
            metrics = {
                "accuracy": acc,
                "baseline_accuracy": base_acc,
                "accuracy_change": (acc - base_acc) if (acc is not None and base_acc is not None) else None,
                "auc": summary.get("auc"),
                "precision": summary.get("precision"),
                "recall": summary.get("recall"),
                "f1": summary.get("f1"),
                "log_loss": summary.get("log_loss"),
            }
            label = dict(label_base)
            label["raw_probs"] = {
                "UP": raw["raw_up"],
                "FLAT": raw["raw_flat"],
                "DOWN": raw["raw_down"],
            }
            model_bases[name] = {
                "model_name": name,
                "metrics": metrics,
                "label": label,
                "raw_prob_up": raw["raw_prob_up"],
                "folds": eval_info["folds_by_model"][name],
                "drivers": _build_drivers(name, raw["driver_model"], eval_info, X, y, latest_row),
            }
        return model_bases[name]

    bot_outputs: dict[str, dict] = {}
    primary_out = None
    for spec in (bot_specs or []):
        bchoice = normalize_model_choice(spec.get("choice")) or MODEL_AUTO
        effective = auto_best if bchoice == MODEL_AUTO else bchoice
        base = _get_model_base(effective)
        calibrated = _calibrated_fields(base["raw_prob_up"], spec.get("resolved_history") or [])
        out = {
            "bot_id": spec.get("id"),
            "model_choice": bchoice,
            "model_name": effective,
            "raw_prob_up": base["raw_prob_up"],
            "prob_up": calibrated["prob_up"],
            "signal": calibrated["signal"],
            "conviction": float(calibrated["conviction"]),
            "calibration": calibrated["calibration"],
            "metrics": base["metrics"],
            "label": base["label"],
            "folds": base["folds"],
            "drivers": base["drivers"],
        }
        bot_outputs[str(spec.get("id"))] = out
        if primary_out is None:
            primary_out = out

    if primary_out is not None and primary_out["model_choice"] == choice:
        top_out = primary_out
    else:
        top_base = _get_model_base(best)
        calibrated = _calibrated_fields(top_base["raw_prob_up"], resolved_history or [])
        top_out = {
            "bot_id": None,
            "model_choice": choice,
            "model_name": best,
            "raw_prob_up": top_base["raw_prob_up"],
            "prob_up": calibrated["prob_up"],
            "signal": calibrated["signal"],
            "conviction": float(calibrated["conviction"]),
            "calibration": calibrated["calibration"],
            "metrics": top_base["metrics"],
            "label": top_base["label"],
            "folds": top_base["folds"],
            "drivers": top_base["drivers"],
        }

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
        "model_name": top_out["model_name"],
        "model_choice": choice,
        "selection_mode": "auto" if choice == MODEL_AUTO else "manual",
        "auto_model": auto_best,
        "prob_up": top_out["prob_up"],
        "signal": top_out["signal"],
        "conviction": top_out["conviction"],
        "metrics": top_out["metrics"],
        "label": top_out["label"],
        "calibration": top_out["calibration"],
        "folds": top_out["folds"],
        "comparison": comparison,
        "drivers": top_out["drivers"],
        "latest_features": latest_features,
        "bot_outputs": bot_outputs,
    }
