from __future__ import annotations

import importlib
import threading
from typing import Any, Dict

from python_agent.strategy.adapters.hardcoded import generate_candidates, stopping as stopping_h

_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "signature": None,
    "optimizer": None,
    "pending": {},
    "seen": set(),
}


def _signature(cfg) -> tuple:
    return (float(cfg.x_min), float(cfg.x_max), int(getattr(cfg, "max_evals", 0)), int(getattr(cfg, "batch_size", 0)))


def _to_float(v: Any):
    try:
        n = float(v)
    except Exception:
        return None
    if n != n or n == float("inf") or n == -float("inf"):
        return None
    return n


def _ensure_state(cfg):
    sig = _signature(cfg)
    if _STATE["signature"] == sig and _STATE["optimizer"] is not None:
        return

    _STATE["signature"] = sig
    _STATE["optimizer"] = None
    _STATE["pending"] = {}
    _STATE["seen"] = set()


def _build_optimizer(cfg):
    if _STATE["optimizer"] is not None:
        return _STATE["optimizer"]

    skopt = importlib.import_module("skopt")
    Optimizer = getattr(skopt, "Optimizer", None)
    dimensions_mod = getattr(importlib.import_module("skopt.space"), "Real", None)
    if Optimizer is None or dimensions_mod is None:
        raise RuntimeError("unsupported skopt API")

    space = [dimensions_mod(cfg.x_min, cfg.x_max, name="x")]
    dim = 1
    optimizer = Optimizer(
        dimensions=space,
        n_initial_points=max(10, dim * 5),
        acq_func="EI",
        random_state=2026,
    )

    _STATE["optimizer"] = optimizer
    return optimizer


def _normalize_candidates_from_point(point) -> float | None:
    if isinstance(point, (list, tuple)):
        if point:
            return _to_float(point[0])
    if isinstance(point, dict):
        return _to_float(point.get("x"))
    return _to_float(point)


def _sync_history(points_sorted, cfg):
    optimizer = _build_optimizer(cfg)
    if not points_sorted:
        return

    for p in points_sorted:
        x = _normalize_candidates_from_point(p.get("x")) if isinstance(p, dict) else None
        if x is None:
            continue
        y = _to_float(p.get("y")) if isinstance(p, dict) else None
        if y is None or not bool(p.get("yOk")):
            continue
        key = f"{x:.12f}"
        if key in _STATE["seen"]:
            continue
        # skopt minimizes by default; convert max problem to min by negating y.
        _STATE["seen"].add(key)
        try:
            optimizer.tell([x], [-y])
        except Exception:
            continue


def supported() -> bool:
    try:
        importlib.import_module("skopt")
        return True
    except Exception:
        return False


def generate(model, points_sorted, cfg):
    if not supported():
        return generate_candidates(model, points_sorted, cfg)

    with _LOCK:
        try:
            _ensure_state(cfg)
            optimizer = _build_optimizer(cfg)
            _sync_history(points_sorted, cfg)
        except Exception:
            return generate_candidates(model, points_sorted, cfg)

        candidates = []
        request_n = max(1, min(6, cfg.batch_size * 3))
        for _ in range(request_n):
            try:
                ask_points = optimizer.ask(n_points=1)
            except Exception:
                break

            if not ask_points:
                continue
            p = ask_points[0]
            x = _normalize_candidates_from_point(p)
            if x is None:
                continue
            x = max(cfg.x_min, min(cfg.x_max, x))
            key = f"{x:.12f}"
            if key in _STATE["seen"]:
                continue
            _STATE["seen"].add(key)
            _STATE["pending"][key] = [x]
            score = float(model["predict"](x))
            candidates.append(
                {
                    "x": x,
                    "pred": score,
                    "sigma": 0.0,
                    "score": score,
                    "source": "skopt",
                    "askPoints": ask_points,
                }
            )
            if len(candidates) >= cfg.batch_size:
                break

        if not candidates:
            return generate_candidates(model, points_sorted, cfg)

        candidates.sort(key=lambda c: c["score"], reverse=True)
        return candidates[: cfg.batch_size]


def on_result(x, y, ok, cfg, candidate=None):
    if _STATE.get("optimizer") is None:
        return

    key = f"{float(x):.12f}"
    xs = _STATE["pending"].pop(key, None)
    if not xs:
        # skopt can still handle direct tell
        xs = [[float(x)]]
        try:
            value = _to_float(y)
            if value is not None and ok:
                _STATE["optimizer"].tell(xs, [-value])
        except Exception:
            pass
        return

    value = _to_float(y)
    if value is None or not ok:
        return

    try:
        _STATE["optimizer"].tell(xs, [-value])
    except Exception:
        try:
            # fallback shape compatibility
            _STATE["optimizer"].tell([[_to_float(x)]], [-value])
        except Exception:
            pass


def stopping(state, cfg, model, points_sorted):
    return stopping_h(state, cfg, model, points_sorted)
