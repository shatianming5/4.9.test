from __future__ import annotations

import importlib
import threading
from typing import Any, Dict, List

from python_agent.strategy.adapters.hardcoded import generate_candidates, stopping as stopping_h


_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "signature": None,
    "study": None,
    "distribution": None,
    "seen": set(),
    "pending": {},  # key -> [trial_no, ...]
}


def _signature(cfg) -> tuple:
    return (float(cfg.x_min), float(cfg.x_max), getattr(cfg, "seed", 2026))


def _dist_key(x: float) -> str:
    return f"{float(x):.12f}"


def _as_float(v: Any):
    try:
        n = float(v)
    except Exception:
        return None
    if n != n or n == float("inf") or n == -float("inf"):
        return None
    return n


def _ensure_state(cfg):
    if _STATE["signature"] == _signature(cfg) and _STATE["study"] is not None:
        return

    _STATE.update({"signature": _signature(cfg), "study": None, "seen": set(), "pending": {}})
    _STATE["distribution"] = None


def _build_study(cfg):
    _ensure_state(cfg)
    if _STATE["study"] is not None:
        return _STATE["study"]

    optuna = importlib.import_module("optuna")
    sampler = optuna.samplers.TPESampler(seed=2026)
    # Keep it in-memory per run; history is restored from bootstrap points each iteration.
    study = optuna.create_study(direction="maximize", sampler=sampler)
    distribution = optuna.distributions.FloatDistribution(cfg.x_min, cfg.x_max, log=False)

    _STATE["study"] = study
    _STATE["distribution"] = distribution
    _STATE["seen"] = set()
    return study


def _push_pending(trial_no: int, x: float) -> None:
    bucket = _STATE["pending"].setdefault(_dist_key(x), [])
    bucket.append(trial_no)


def _pop_pending(x: float):
    key = _dist_key(x)
    bucket = _STATE["pending"].get(key)
    if not bucket:
        return None
    return bucket.pop(0)


def _sync_history(points_sorted: List[Dict[str, Any]], cfg) -> None:
    study = _build_study(cfg)
    optuna = importlib.import_module("optuna")

    for p in points_sorted:
        x = _as_float(p.get("x"))
        if x is None:
            continue
        y = _as_float(p.get("y"))
        y_ok = bool(p.get("yOk"))

        key = _dist_key(x)
        if key in _STATE["seen"]:
            continue

        value = y if (y is not None and y_ok) else float("-1e30")
        if value == float("-inf") or value != value:
            value = float("-1e30")

        trial = optuna.trial.create_trial(
            state=optuna.trial.TrialState.COMPLETE,
            value=value,
            params={"x": x},
            distributions={"x": _STATE["distribution"]},
        )
        try:
            study.add_trial(trial)
        except Exception:
            # Keep state consistent on duplicates/conflicts.
            pass
        _STATE["seen"].add(key)


def supported() -> bool:
    try:
        importlib.import_module("optuna")
        return True
    except Exception:
        return False


def generate(model, points_sorted, cfg):
    if not supported():
        return generate_candidates(model, points_sorted, cfg)

    with _LOCK:
        study = _build_study(cfg)
        _sync_history(points_sorted, cfg)

        candidates = []
        request_n = max(1, min(6, cfg.batch_size * 3))
        for _ in range(request_n):
            trial = study.ask({"x": _STATE["distribution"]})
            x = _as_float(trial.params.get("x"))
            if x is None:
                continue

            x = max(cfg.x_min, min(cfg.x_max, x))
            key = _dist_key(x)
            if key in _STATE["seen"]:
                continue

            score = float(model["predict"](x))
            _STATE["seen"].add(key)
            _push_pending(trial.number, x)
            candidates.append(
                {
                    "x": x,
                    "pred": score,
                    "sigma": 0.0,
                    "score": score,
                    "source": "optuna",
                }
            )

        if not candidates:
            return generate_candidates(model, points_sorted, cfg)

        candidates.sort(key=lambda c: c.get("score", 0.0), reverse=True)
        return candidates[: cfg.batch_size]


def on_result(x, y, ok, cfg, candidate=None):
    if _STATE.get("study") is None:
        return

    trial_no = _pop_pending(x)
    if trial_no is None:
        return

    value = _as_float(y)
    if value is None or not ok:
        value = float("-1e30")
    try:
        _STATE["study"].tell(trial_no, value)
    except Exception:
        # Fallback path for any state mismatch.
        pass


def stopping(state, cfg, model, points_sorted):
    return stopping_h(state, cfg, model, points_sorted)
