from __future__ import annotations

import importlib
import threading
from typing import Any, Dict, Optional

from python_agent.strategy.adapters.hardcoded import generate_candidates, stopping as stopping_h


_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "signature": None,
    "optimizer": None,
    "pending": {},  # key -> [candidate, ...]
    "seen": set(),
}


def _signature(cfg) -> tuple:
    return (
        float(cfg.x_min),
        float(cfg.x_max),
        int(getattr(cfg, "max_evals", 0)),
        int(getattr(cfg, "batch_size", 0)),
    )


def _to_float(v: Any) -> Optional[float]:
    try:
        n = float(v)
    except Exception:
        return None
    if n != n or n == float("inf") or n == -float("inf"):
        return None
    return n


def _x_key(x: float) -> str:
    return f"{float(x):.12f}"


def _ensure_state(cfg) -> None:
    if _STATE["signature"] == _signature(cfg) and _STATE["optimizer"] is not None:
        return
    _STATE["signature"] = _signature(cfg)
    _STATE["optimizer"] = None
    _STATE["pending"] = {}
    _STATE["seen"] = set()


def _build_optimizer(cfg):
    if _STATE["signature"] != _signature(cfg) or _STATE["optimizer"] is None:
        _ensure_state(cfg)
        importlib.import_module("nevergrad")  # fail fast for unsupported environment

    if _STATE["optimizer"] is not None:
        return _STATE["optimizer"]

    ng = importlib.import_module("nevergrad")
    p = getattr(ng, "p", None)
    if p is None or not hasattr(p, "Scalar"):
        raise RuntimeError("nevergrad scalar parameterization unavailable")

    try:
        budget = max(64, int(cfg.max_evals) * 2)
    except Exception:
        budget = 64
    budget = min(4096, budget)

    scalar = p.Scalar(lower=cfg.x_min, upper=cfg.x_max).set_name("x")
    optimizers = getattr(ng, "optimizers", None)
    if optimizers is None:
        raise RuntimeError("nevergrad optimizers module missing")

    ctor_names = ["NGOpt", "OnePlusOne", "CMA", "TwoPointsDE", "DE"]
    last_err = None

    for name in ctor_names:
        OptimizerCls = getattr(optimizers, name, None)
        if OptimizerCls is None:
            continue
        try:
            # common style: OptimizerCls(parametrization, budget=..., num_workers=1)
            opt = OptimizerCls(parametrization=scalar, budget=budget, num_workers=1)
        except TypeError:
            try:
                opt = OptimizerCls(scalar, budget=budget, num_workers=1)
            except TypeError:
                try:
                    opt = OptimizerCls(parametrization=scalar, budget=budget)
                except TypeError:
                    try:
                        opt = OptimizerCls(scalar, budget=budget)
                    except Exception as exc:
                        last_err = exc
                        continue
        except Exception as exc:
            last_err = exc
            continue

        _STATE["optimizer"] = opt
        return opt

    raise RuntimeError(f"unsupported nevergrad optimizer API: {last_err}") from last_err


def _extract_x(candidate: Any) -> Optional[float]:
    if hasattr(candidate, "value"):
        value = getattr(candidate, "value")
        if isinstance(value, dict):
            return _to_float(value.get("x"))
        if isinstance(value, (list, tuple)) and value:
            return _to_float(value[0])
        return _to_float(value)

    if isinstance(candidate, dict):
        return _to_float(candidate.get("x"))

    return _to_float(candidate)


def _ask(cfg):
    optimizer = _build_optimizer(cfg)
    return optimizer.ask()


def _history_tell(x: float, neg_y: float) -> None:
    opt = _STATE.get("optimizer")
    if opt is None:
        return
    for payload in (
        {"x": x},
        [x],
        (x,),
        [x],
    ):
        for tell_call in (lambda: opt.tell(payload, neg_y),):
            try:
                tell_call()
                return
            except Exception:
                continue
    return


def _sync_history(points_sorted, cfg) -> None:
    opt = _build_optimizer(cfg)
    for p in points_sorted:
        if not isinstance(p, dict):
            continue
        x = _to_float(p.get("x"))
        y = _to_float(p.get("y"))
        y_ok = bool(p.get("yOk"))
        if x is None or y is None or not y_ok:
            continue
        key = _x_key(x)
        if key in _STATE["seen"]:
            continue
        _STATE["seen"].add(key)
        try:
            _history_tell(x, -y)
        except Exception:
            continue


def supported() -> bool:
    try:
        importlib.import_module("nevergrad")
        return True
    except Exception:
        return False


def generate(model, points_sorted, cfg):
    if not supported():
        return generate_candidates(model, points_sorted, cfg)

    with _LOCK:
        try:
            _ensure_state(cfg)
            _sync_history(points_sorted, cfg)
        except Exception:
            return generate_candidates(model, points_sorted, cfg)

        candidates = []
        request_n = max(1, min(6, cfg.batch_size * 3))
        for _ in range(request_n):
            try:
                cand = _ask(cfg)
            except Exception:
                break

            x = _extract_x(cand)
            if x is None:
                continue
            x = max(cfg.x_min, min(cfg.x_max, x))
            key = _x_key(x)
            if key in _STATE["seen"]:
                continue

            _STATE["seen"].add(key)
            _STATE["pending"].setdefault(key, []).append(cand)
            score = float(model["predict"](x))
            candidates.append({"x": x, "pred": score, "sigma": 0.0, "score": score, "source": "nevergrad"})
            if len(candidates) >= cfg.batch_size:
                break

        if not candidates:
            return generate_candidates(model, points_sorted, cfg)

        candidates.sort(key=lambda c: c.get("score", 0.0), reverse=True)
        return candidates[: cfg.batch_size]


def on_result(x, y, ok, cfg, candidate=None):
    if _STATE.get("optimizer") is None:
        return

    value = _to_float(y)
    if value is None or not ok:
        return
    target = -value

    bucket = None
    try:
        key = _x_key(float(x))
        bucket = _STATE["pending"].get(key, [])
    except Exception:
        bucket = []

    if bucket:
        candidates = bucket
        _STATE["pending"].pop(_x_key(float(x)), None)
    elif candidate is not None:
        candidates = [candidate]
    else:
        candidates = []

    for cand in candidates:
        try:
            _STATE["optimizer"].tell(cand, target)
        except Exception:
            continue


def stopping(state, cfg, model, points_sorted):
    return stopping_h(state, cfg, model, points_sorted)
