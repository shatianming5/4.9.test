from __future__ import annotations

import importlib
import threading
from typing import Any, Dict, Optional

from python_agent.strategy.adapters.hardcoded import generate_candidates, stopping as stopping_h


_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "signature": None,
    "facade": None,
    "configspace": None,
    "pending": {},  # key -> [config, ...]
    "seen": set(),
}


def _signature(cfg) -> tuple:
    return (float(cfg.x_min), float(cfg.x_max), int(getattr(cfg, "max_evals", 0)), int(getattr(cfg, "batch_size", 0)))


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


def _extract_x(config: Any) -> Optional[float]:
    if config is None:
        return None

    if hasattr(config, "config"):
        return _extract_x(getattr(config, "config"))

    if isinstance(config, dict):
        return _to_float(config.get("x"))

    if isinstance(config, (list, tuple)) and len(config) == 1:
        return _to_float(config[0])

    for attr in ("get", "__iter__", "__dict__"):
        if attr == "get":
            try:
                if hasattr(config, "get"):
                    value = config.get("x")
                    if value is not None:
                        return _to_float(value)
            except Exception:
                pass
        if attr == "__iter__":
            try:
                if isinstance(config, (list, tuple)):
                    return _to_float(config[0])
            except Exception:
                pass
        if attr == "__dict__":
            try:
                value = getattr(config, "__dict__", {}).get("x")
                if value is not None:
                    return _to_float(value)
            except Exception:
                pass
    return None


def _import_config_space():
    cfg_mod = None
    for name in ("ConfigSpace", "configspace"):
        try:
            cfg_mod = importlib.import_module(name)
            break
        except Exception:
            continue
    if cfg_mod is None:
        raise RuntimeError("ConfigSpace dependency not found")

    ConfigurationSpace = getattr(cfg_mod, "ConfigurationSpace", None)
    if ConfigurationSpace is None:
        raise RuntimeError("ConfigSpace.ConfigurationSpace unavailable")

    UniformFloatHyperparameter = getattr(cfg_mod, "UniformFloatHyperparameter", None)
    if UniformFloatHyperparameter is None:
        try:
            hp_mod = importlib.import_module("ConfigSpace.hyperparameters")
            UniformFloatHyperparameter = getattr(hp_mod, "UniformFloatHyperparameter", None)
        except Exception:
            UniformFloatHyperparameter = None
    if UniformFloatHyperparameter is None:
        raise RuntimeError("ConfigSpace.UniformFloatHyperparameter unavailable")

    return ConfigurationSpace, UniformFloatHyperparameter


def _import_smac_components():
    Scenario = None
    Facade = None

    for mod_name in ("smac", "smac.facade"):
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        if Scenario is None:
            Scenario = getattr(mod, "Scenario", None)
        if Facade is None:
            for candidate in ("BlackBoxFacade", "SMAC4AC", "HyperparameterOptimizationFacade"):
                Facade = getattr(mod, candidate, None)
                if Facade is not None:
                    break
        if Scenario is not None and Facade is not None:
            return Scenario, Facade

    for mod_name in ("smac.facade.blackbox_facade", "smac.facade.smac4ac", "smac.facade.hyperparameter_optimization"):
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        if Scenario is None:
            Scenario = getattr(mod, "Scenario", None)
        for candidate in ("BlackBoxFacade", "SMAC4AC", "HyperparameterOptimizationFacade"):
            if Facade is None:
                Facade = getattr(mod, candidate, None)
            if Facade is not None:
                break
        if Scenario is not None and Facade is not None:
            return Scenario, Facade

    if Scenario is None:
        raise RuntimeError("SMAC Scenario class not found")
    if Facade is None:
        raise RuntimeError("SMAC facade class not found")
    return Scenario, Facade


def _build_config_space(cfg):
    ConfigurationSpace, UniformFloatHyperparameter = _import_config_space()
    cs = ConfigurationSpace()
    hp_default = (cfg.x_min + cfg.x_max) / 2
    try:
        hp = UniformFloatHyperparameter(name="x", lower=cfg.x_min, upper=cfg.x_max, default_value=hp_default)
    except TypeError:
        hp = UniformFloatHyperparameter("x", lower=cfg.x_min, upper=cfg.x_max, default_value=hp_default)
    except Exception:
        hp = UniformFloatHyperparameter("x", lower=cfg.x_min, upper=cfg.x_max)

    cs.add(hp)
    return cs


def _build_facade(cfg):
    sig = _signature(cfg)
    if _STATE["signature"] == sig and _STATE["facade"] is not None:
        return _STATE["facade"]

    Scenario, Facade = _import_smac_components()
    _STATE["signature"] = sig
    _STATE["facade"] = None
    _STATE["configspace"] = None
    _STATE["pending"] = {}
    _STATE["seen"] = set()

    cs = _build_config_space(cfg)
    _STATE["configspace"] = cs
    budget = max(1, int(getattr(cfg, "max_evals", 0)))

    scenario = None
    scenario_candidates = (
        {"configspace": cs, "n_trials": budget, "deterministic": True, "seed": 2026},
        {"configspace": cs, "n_trials": budget},
    )
    for candidate in scenario_candidates:
        try:
            scenario = Scenario(**candidate)
            break
        except Exception:
            continue

    if scenario is None:
        scenario_candidates = (
            {"run_obj": "quality", "runcount_limit": budget, "cs": cs},
            {"run_obj": "quality", "runcount-limit": budget, "cs": cs},
            {"runcount_limit": budget, "cs": cs},
            {"runcount-limit": budget, "cs": cs},
        )
        for candidate in scenario_candidates:
            try:
                scenario = Scenario(**candidate)
                break
            except Exception:
                try:
                    scenario = Scenario(candidate)  # some versions accept single dict
                    break
                except Exception:
                    continue
    if scenario is None:
        raise RuntimeError("SMAC Scenario construction failed")

    def objective(_x_dict, seed=None, budget=None, **kwargs):
        return 0.0

    facade = None
    facade_candidates = (
        {"scenario": scenario, "target_function": objective, "overwrite": True, "logging_level": False},
        {"scenario": scenario, "target_function": objective},
        {"scenario": scenario, "tae_runner": objective},
        {"scenario": scenario, "objective_function": objective},
        {"scenario": scenario, "f": objective},
    )
    for candidate in facade_candidates:
        try:
            facade = Facade(**candidate)
            break
        except Exception:
            continue

    if facade is None:
        for candidate in (
            lambda: Facade(scenario, objective),
            lambda: Facade(scenario=scenario, objective=objective),
            lambda: Facade(scenario, tae_runner=objective),
            lambda: Facade(scenario=scenario, tae_runner=objective),
        ):
            try:
                facade = candidate()
                break
            except Exception:
                continue

    if facade is None:
        raise RuntimeError("SMAC facade construction failed")

    _STATE["facade"] = facade
    return facade


def _sync_history(points_sorted, cfg) -> None:
    facade = _build_facade(cfg)
    if facade is None:
        return
    for p in points_sorted:
        if not isinstance(p, dict):
            continue
        x = _extract_x(p)
        y = _to_float(p.get("y"))
        y_ok = bool(p.get("yOk"))
        if x is None or y is None or not y_ok:
            continue
        key = _x_key(x)
        if key in _STATE["seen"]:
            continue
        _STATE["seen"].add(key)
        value = -y
        config = {"x": x}
        for method in ("register_result", "register_observation", "observe", "update", "add_result", "add_observation", "tell"):
            fn = getattr(facade, method, None)
            if fn is None:
                continue
            try:
                fn(config, value)
                break
            except Exception:
                continue


def _ask(facade):
    for method in ("ask", "ask_for_next_config"):
        fn = getattr(facade, method, None)
        if fn is None:
            continue
        return fn()
    raise RuntimeError("SMAC has no ask method")


def supported() -> bool:
    try:
        importlib.import_module("smac")
        return True
    except Exception:
        return False


def generate(model, points_sorted, cfg):
    if not supported():
        return generate_candidates(model, points_sorted, cfg)

    with _LOCK:
        try:
            facade = _build_facade(cfg)
            _sync_history(points_sorted, cfg)
        except Exception:
            return generate_candidates(model, points_sorted, cfg)

        candidates = []
        request_n = max(1, min(6, cfg.batch_size * 3))
        for _ in range(request_n):
            try:
                config = _ask(facade)
            except Exception:
                break

            x = _extract_x(config)
            if x is None:
                continue
            x = max(cfg.x_min, min(cfg.x_max, x))
            key = _x_key(x)
            if key in _STATE["seen"]:
                continue

            _STATE["seen"].add(key)
            _STATE["pending"].setdefault(key, []).append(config)
            pred = float(model["predict"](x))
            candidates.append({"x": x, "pred": pred, "sigma": 0.0, "score": pred, "source": "smac"})
            if len(candidates) >= cfg.batch_size:
                break

        if not candidates:
            return generate_candidates(model, points_sorted, cfg)
        candidates.sort(key=lambda c: c.get("score", 0.0), reverse=True)
        return candidates[: cfg.batch_size]


def _mark_failed(config):
    facade = _STATE.get("facade")
    if facade is None:
        return
    if hasattr(facade, "tell") and hasattr(config, "config"):
        try:
            dataclasses_mod = importlib.import_module("smac.runhistory.dataclasses")
            TrialValue = getattr(dataclasses_mod, "TrialValue")
            StatusType = getattr(dataclasses_mod, "StatusType")
            facade.tell(
                config,
                TrialValue(
                    cost=float("inf"),
                    time=0.0,
                    cpu_time=0.0,
                    status=StatusType.CRASHED,
                    starttime=0.0,
                    endtime=0.0,
                    additional_info={},
                ),
            )
            return
        except Exception:
            pass
    for method in ("register_failure", "add_failed", "mark_trial_failed", "tell_failed"):
        fn = getattr(facade, method, None)
        if fn is None:
            continue
        try:
            fn(config)
            return
        except Exception:
            continue


def _tell(config, y: float):
    facade = _STATE.get("facade")
    if facade is None:
        return
    value = -y
    if hasattr(facade, "tell") and hasattr(config, "config"):
        try:
            dataclasses_mod = importlib.import_module("smac.runhistory.dataclasses")
            TrialValue = getattr(dataclasses_mod, "TrialValue")
            StatusType = getattr(dataclasses_mod, "StatusType")
            facade.tell(
                config,
                TrialValue(
                    cost=value,
                    time=0.0,
                    cpu_time=0.0,
                    status=StatusType.SUCCESS,
                    starttime=0.0,
                    endtime=0.0,
                    additional_info={},
                ),
            )
            return
        except Exception:
            pass
    for method in ("tell", "register_result", "observe", "update", "add_result", "add_observation"):
        fn = getattr(facade, method, None)
        if fn is None:
            continue
        try:
            fn(config, value)
            return
        except Exception:
            continue


def on_result(x, y, ok, cfg, candidate=None):
    if _STATE.get("facade") is None:
        return
    try:
        key = _x_key(float(x))
    except Exception:
        key = None

    config = None
    if key is not None and key in _STATE.get("pending", {}):
        bucket = _STATE["pending"].get(key, [])
        config = bucket.pop(0) if bucket else None
        if not bucket:
            _STATE["pending"].pop(key, None)
    if config is None and isinstance(candidate, dict):
        config = candidate
    if config is None:
        return

    value = _to_float(y)
    if value is None or not ok:
        _mark_failed(config)
        return
    _tell(config, value)


def stopping(state, cfg, model, points_sorted):
    return stopping_h(state, cfg, model, points_sorted)
