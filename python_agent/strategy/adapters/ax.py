from __future__ import annotations

import importlib
import threading
from typing import Any, Dict, Optional, Tuple

from python_agent.strategy.adapters.hardcoded import generate_candidates, stopping as stopping_h


_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "signature": None,
    "client": None,
    "pending": {},  # key -> [trial_index, ...]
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


def _build_experiment(client, cfg) -> None:
    params = [{"name": "x", "type": "range", "bounds": [cfg.x_min, cfg.x_max], "value_type": "float"}]
    name = "blackbox-optimizer"

    ObjectiveProperties = None
    for module_name in ("ax.service.ax_client", "ax.service.utils.instantiation", "ax.core.objective"):
        try:
            ObjectiveProperties = getattr(importlib.import_module(module_name), "ObjectiveProperties", None)
        except Exception:
            ObjectiveProperties = None
        if ObjectiveProperties is not None:
            break

    create_calls = []
    if ObjectiveProperties is not None:
        create_calls.extend(
            [
                lambda: client.create_experiment(
                    name=name,
                    parameters=params,
                    objectives={"y": ObjectiveProperties(minimize=False)},
                    overwrite_existing_experiment=True,
                ),
                lambda: client.create_experiment(
                    name=name,
                    parameters=params,
                    objectives={"y": ObjectiveProperties(minimize=False)},
                ),
            ]
        )

    create_calls.extend(
        [
            lambda: client.create_experiment(name=name, parameters=params, objective_name="y", minimize=False, overwrite_existing_experiment=True),
            lambda: client.create_experiment(name=name, parameters=params, objective_name="y", minimize=False),
            lambda: client.create_experiment(name=name, parameters=params, objectives={"y": {"minimize": False}}, overwrite_existing_experiment=True),
            lambda: client.create_experiment(name=name, parameters=params, objectives={"y": {"minimize": False}}),
        ]
    )

    last_error = None
    for build in create_calls:
        try:
            build()
            return
        except Exception as exc:
            last_error = exc
            continue
    raise RuntimeError(f"unsupported ax create_experiment API: {last_error}") from last_error


def _coerce_trial_index(v: Any) -> Optional[int]:
    val = _to_float(v)
    if val is None:
        return None
    return int(val)


def _coerce_next_trial(resp) -> Tuple[Optional[int], Optional[dict]]:
    if resp is None:
        return None, None

    if isinstance(resp, tuple) and len(resp) >= 2:
        if isinstance(resp[0], dict):
            return _coerce_trial_index(resp[1]), _coerce_params(resp[0])
        return _coerce_trial_index(resp[0]), _coerce_params(resp[1])

    if isinstance(resp, dict):
        if "trial_index" in resp:
            return _coerce_trial_index(resp.get("trial_index")), _coerce_params(resp.get("parameters"))

        if "trial" in resp and isinstance(resp["trial"], dict):
            return _coerce_trial_index(resp["trial"].get("trial_index")), _coerce_params(resp["trial"].get("parameters"))

        if "arm" in resp and isinstance(resp["arm"], dict):
            return _coerce_trial_index(resp["arm"].get("trial_index")), _coerce_params(resp["arm"])

    if isinstance(resp, (list, tuple)) and resp:
        if len(resp) == 1:
            return None, _coerce_params(resp[0])
        if len(resp) >= 2:
            return _coerce_trial_index(resp[0]), _coerce_params(resp[1])

    return None, None


def _coerce_params(raw: Any) -> Optional[dict]:
    if isinstance(raw, dict):
        return raw
    if hasattr(raw, "get") and not isinstance(raw, (str, bytes)):
        try:
            return dict(raw)
        except Exception:
            return None
    return None


def _extract_x(params: Optional[dict]) -> Optional[float]:
    if not isinstance(params, dict):
        return None
    return _to_float(params.get("x"))


def _build_client(cfg):
    sig = _signature(cfg)
    if _STATE["signature"] == sig and _STATE["client"] is not None:
        return _STATE["client"]

    _STATE["signature"] = sig
    _STATE["client"] = None
    _STATE["pending"] = {}
    _STATE["seen"] = set()

    ax_client_mod = importlib.import_module("ax.service.ax_client")
    AxClient = getattr(ax_client_mod, "AxClient", None)
    if AxClient is None:
        raise RuntimeError("AxClient unavailable in installed ax version")

    try:
        client = AxClient(verbose_logging=False)
    except Exception:
        client = AxClient()

    _build_experiment(client, cfg)
    _STATE["client"] = client
    return client


def _attach_complete_point(x: float, y: float) -> None:
    if _STATE["client"] is None:
        return
    trial = _STATE["client"].attach_trial({"x": x})
    trial_index = _coerce_trial_index(trial if isinstance(trial, (int, float, str)) else _coerce_next_trial(trial)[0])
    if trial_index is None:
        return
    for complete in (
        lambda: _STATE["client"].complete_trial(trial_index=trial_index, raw_data={"y": (y, 0.0)}),
        lambda: _STATE["client"].complete_trial(trial_index, raw_data={"y": (y, 0.0)}),
    ):
        try:
            complete()
            return
        except Exception:
            continue


def _sync_history(points_sorted, cfg) -> None:
    for p in points_sorted:
        if not isinstance(p, dict):
            continue
        x = _to_float(p.get("x"))
        if x is None:
            continue
        key = _x_key(x)
        if key in _STATE["seen"]:
            continue
        _STATE["seen"].add(key)


def supported() -> bool:
    try:
        importlib.import_module("ax")
        return True
    except Exception:
        return False


def generate(model, points_sorted, cfg):
    if not supported():
        return generate_candidates(model, points_sorted, cfg)

    with _LOCK:
        try:
            client = _build_client(cfg)
            _sync_history(points_sorted, cfg)
        except Exception:
            return generate_candidates(model, points_sorted, cfg)

        candidates = []
        request_n = max(1, min(6, cfg.batch_size * 3))
        for _ in range(request_n):
            try:
                trial_resp = client.get_next_trial()
            except Exception:
                break

            trial_idx, params = _coerce_next_trial(trial_resp)
            x = _extract_x(params)
            if x is None or trial_idx is None:
                continue

            x = max(cfg.x_min, min(cfg.x_max, x))
            key = _x_key(x)
            if key in _STATE["seen"]:
                continue

            _STATE["seen"].add(key)
            _STATE["pending"].setdefault(key, []).append(trial_idx)
            score = float(model["predict"](x))
            candidates.append(
                {
                    "x": x,
                    "pred": score,
                    "sigma": 0.0,
                    "score": score,
                    "source": "ax",
                }
            )
            if len(candidates) >= cfg.batch_size:
                break

        if not candidates:
            return generate_candidates(model, points_sorted, cfg)

        candidates.sort(key=lambda c: c.get("score", 0.0), reverse=True)
        return candidates[: cfg.batch_size]


def _complete_or_fail_trial(trial_index: int, y: Optional[float], ok: bool) -> None:
    if _STATE["client"] is None:
        return

    if not ok or y is None:
        for fail in (
            lambda: _STATE["client"].mark_trial_failed(trial_index=trial_index),
            lambda: _STATE["client"].mark_trial_failed(trial_index),
            lambda: _STATE["client"].fail_trial(trial_index=trial_index),
            lambda: _STATE["client"].fail_trial(trial_index),
        ):
            try:
                fail()
                return
            except Exception:
                continue
        return

    for complete in (
        lambda: _STATE["client"].complete_trial(trial_index=trial_index, raw_data={"y": (y, 0.0)}),
        lambda: _STATE["client"].complete_trial(trial_index=trial_index, raw_data={"y": y}),
        lambda: _STATE["client"].complete_trial(trial_index, {"y": (y, 0.0)}),
    ):
        try:
            complete()
            return
        except Exception:
            continue


def on_result(x, y, ok, cfg, candidate=None):
    if _STATE.get("client") is None:
        return
    try:
        key = _x_key(float(x))
    except Exception:
        return

    bucket = _STATE["pending"].get(key, [])
    if not bucket:
        return
    trial_index = int(bucket.pop(0))
    if not bucket:
        _STATE["pending"].pop(key, None)

    value = _to_float(y)
    _complete_or_fail_trial(trial_index, value, bool(ok and value is not None))


def stopping(state, cfg, model, points_sorted):
    return stopping_h(state, cfg, model, points_sorted)
