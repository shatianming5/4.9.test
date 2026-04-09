from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


def append_jsonl(path: str, payload: Dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False))
        f.write("\n")


def save_json(path: str, data: Dict[str, Any]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_json(path: str):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _config_snapshot(cfg) -> Dict[str, Any]:
    return {
        "mcpUrl": cfg.mcp_url,
        "mcpSessionHint": cfg.mcp_session_hint,
        "xMin": cfg.x_min,
        "xMax": cfg.x_max,
        "maxEvals": cfg.max_evals,
        "initialSamples": cfg.initial_samples,
        "tool": cfg.tool,
        "strategy": cfg.strategy,
        "kappa": cfg.kappa,
        "patience": cfg.patience,
        "improveEps": cfg.improve_eps,
        "epsX": cfg.eps_x,
        "batchSize": cfg.batch_size,
        "intervalTop": cfg.interval_top,
        "gridSamples": cfg.grid_samples,
        "llmEnabled": bool(getattr(cfg, "llm_enabled", False)),
        "llmUrl": cfg.llm_url,
        "llmModel": cfg.llm_model,
        "llmEvery": cfg.llm_every,
        "llmTopN": cfg.llm_top_n,
        "adaptivePatience": cfg.adaptive_patience,
        "adaptiveExploreCoef": cfg.adaptive_explore_coef,
        "adaptiveFailurePenalty": cfg.adaptive_failure_penalty,
    }


def _fresh_state(cfg) -> Dict[str, Any]:
    return {
        "runStartedAt": None,
        "runId": f"run-{__import__('time').time():.0f}",
        "config": _config_snapshot(cfg),
        "points": [],
        "evalsUsed": 0,
        "best": None,
        "iterations": 0,
        "noImproveCount": 0,
        "adaptive": {
            "enabled": cfg.strategy == "adaptive",
            "pool": [],
            "poolIndex": 0,
            "current": "hardcoded",
            "noImproveSinceSwitch": 0,
            "switches": 0,
            "lastSwitchIter": 0,
            "totalAdaptiveRounds": 0,
            "profiles": {},
            "lastSwitchReason": None,
            "transitions": [],
        },
        "history": [],
        "stopped": None,
    }


def validate_state(state: Dict[str, Any]) -> bool:
    return bool(state) and isinstance(state, dict) and isinstance(state.get("points"), list) and isinstance(state.get("config"), dict)


def bootstrap_state(cfg):
    base = _fresh_state(cfg)
    base["runStartedAt"] = __import__("datetime").datetime.utcnow().isoformat() + "Z"
    if not cfg.resume:
        return base

    try:
        loaded = load_json(cfg.state_path)
    except Exception:
        return base

    if not validate_state(loaded):
        return base

    base["runStartedAt"] = loaded.get("runStartedAt", base["runStartedAt"])
    base["runId"] = loaded.get("runId", base["runId"])
    base["points"] = loaded.get("points", [])
    base["evalsUsed"] = loaded.get("evalsUsed", 0)
    base["best"] = loaded.get("best", None)
    base["iterations"] = loaded.get("iterations", 0)
    base["noImproveCount"] = loaded.get("noImproveCount", 0)
    base["adaptive"] = loaded.get("adaptive", base["adaptive"])
    if not isinstance(base["adaptive"], dict):
        base["adaptive"] = {"enabled": False}
    base["adaptive"].setdefault("transitions", [])
    base["adaptive"].setdefault("pool", [])
    base["adaptive"].setdefault("poolIndex", 0)
    base["adaptive"].setdefault("current", "hardcoded")
    base["adaptive"].setdefault("noImproveSinceSwitch", 0)
    base["adaptive"].setdefault("switches", 0)
    base["adaptive"].setdefault("lastSwitchIter", 0)
    base["adaptive"].setdefault("totalAdaptiveRounds", 0)
    base["adaptive"].setdefault("profiles", {})
    base["adaptive"].setdefault("lastSwitchReason", None)
    base["history"] = loaded.get("history", [])
    base["stopped"] = loaded.get("stopped", None)
    merged = _config_snapshot(cfg)
    loaded_cfg = loaded.get("config") or {}
    merged.update(loaded_cfg)
    merged.update(_config_snapshot(cfg))
    base["config"] = merged
    return base
