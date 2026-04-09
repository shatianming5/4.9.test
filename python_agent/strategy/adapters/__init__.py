from __future__ import annotations

from typing import Any, Callable, Dict

from python_agent.strategy.hardcoded import build_candidates, stopping_reason
from python_agent.strategy.adapters import ax as ax_adapter
from python_agent.strategy.adapters import optuna as optuna_adapter
from python_agent.strategy.adapters import smac as smac_adapter
from python_agent.strategy.adapters import nevergrad as nevergrad_adapter
from python_agent.strategy.adapters import skopt as skopt_adapter


def _import_error_info(name: str) -> str:
    return (
        f"{name} adapter is not active yet; keep hardcoded generation as fallback "
        "until optional dependency is installed."
    )


def _hardcoded_adapter() -> Dict[str, Any]:
    return {
        "name": "hardcoded",
        "supported": True,
        "generate": build_candidates,
        "stopping": stopping_reason,
        "note": "deterministic math-first candidate construction.",
    }


def _bridge_adapter(name: str, module) -> Dict[str, Any]:
    supported = module.supported()
    if not supported:
        return {
            "name": f"{name}(fallback)",
            "supported": False,
            "generate": module.generate,
            "stopping": module.stopping if hasattr(module, "stopping") else stopping_reason,
            "on_result": getattr(module, "on_result", None),
            "note": _import_error_info(name),
        }

    return {
        "name": name,
        "supported": supported,
        "generate": module.generate if hasattr(module, "generate") else build_candidates,
        "stopping": module.stopping if hasattr(module, "stopping") else stopping_reason,
        "on_result": getattr(module, "on_result", None),
        "note": module.__doc__.strip() if module.__doc__ else _import_error_info(name),
    }


def get_strategy_adapter(name: str) -> Dict[str, Any]:
    key = (name or "hardcoded").lower()
    if key == "hardcoded":
        return _hardcoded_adapter()
    if key == "ax":
        return _bridge_adapter("ax", ax_adapter)
    if key == "optuna":
        return _bridge_adapter("optuna", optuna_adapter)
    if key == "smac":
        return _bridge_adapter("smac", smac_adapter)
    if key == "nevergrad":
        return _bridge_adapter("nevergrad", nevergrad_adapter)
    if key == "skopt":
        return _bridge_adapter("skopt", skopt_adapter)
    if key == "auto":
        for auto_key, module in (
            ("optuna", optuna_adapter),
            ("ax", ax_adapter),
            ("smac", smac_adapter),
            ("nevergrad", nevergrad_adapter),
            ("skopt", skopt_adapter),
        ):
            candidate = _bridge_adapter(auto_key, module)
            if candidate["supported"]:
                candidate["name"] = f"{auto_key}(auto)"
                return candidate
        return _hardcoded_adapter()
    return _hardcoded_adapter()
