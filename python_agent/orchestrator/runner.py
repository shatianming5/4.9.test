from __future__ import annotations

import math
import time
from typing import Any, Dict, List

from python_agent.advisors.llm import call_llm_advisor
from python_agent.runtime.extract import _to_number
from python_agent.runtime.math import clamp, sort_points
from python_agent.state.store import append_jsonl, bootstrap_state, save_json
from python_agent.surrogate.model import fit_model
from python_agent.surrogate.uncertainty import estimate_sigma
from python_agent.strategy.adapters import get_strategy_adapter

_ADAPTIVE_POOL = ("optuna", "ax", "smac", "nevergrad", "skopt", "hardcoded")


def _can_continue_after_resume(state: Dict[str, Any], cfg) -> bool:
    if not cfg.resume:
        return False
    if not state.get("stopped"):
        return True
    if not cfg.force_resume:
        return False
    if state.get("best") is None:
        return True
    return state.get("evalsUsed", 0) < cfg.max_evals


def _build_initial_xs(cfg) -> List[float]:
    if cfg.initial_samples <= 0:
        return []
    if cfg.initial_samples == 1:
        return [cfg.x_min]
    return [cfg.x_min + (cfg.span * i) / (cfg.initial_samples - 1) for i in range(cfg.initial_samples)]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _to_float_or_none(value: Any):
    return _to_number(value)


def _update_best(state: Dict[str, Any], x: float, y: float, iter_no: int) -> bool:
    best = state.get("best")
    if best is None or y > best["y"]:
        state["best"] = {"x": x, "y": y, "iter": iter_no}
        return True
    return False


def _log_payload(phase: str, point: Dict[str, Any], state: Dict[str, Any], advisor: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "ts": _now(),
        "phase": phase,
        "iter": point.get("iter", 0),
        "x": point["x"],
        "y": point["y"] if point.get("yOk") else None,
        "ok": bool(point.get("yOk")),
        "source": point.get("source"),
        "score": point.get("score"),
        "pred": point.get("pred"),
        "sigma": point.get("sigma"),
        "advisorOk": advisor.get("ok"),
        "advisorReason": advisor.get("reason"),
        "advisorModel": advisor.get("model"),
        "durationMs": point.get("durationMs"),
        "best": state.get("best"),
    }


def _normalize_candidates(candidates: Any, cfg) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(candidates, list):
        return out

    for item in candidates:
        if not isinstance(item, dict):
            continue

        x = _to_float_or_none(item.get("x"))
        if x is None:
            continue

        x = clamp(x, cfg.x_min, cfg.x_max)
        pred = _to_float_or_none(item.get("pred"))
        sigma = _to_float_or_none(item.get("sigma"))
        score = _to_float_or_none(item.get("score"))

        if pred is None:
            pred = 0.0
        if sigma is None:
            sigma = 0.0
        if score is None:
            score = pred

        out.append(
            {
                "x": x,
                "pred": pred,
                "sigma": sigma,
                "score": score,
                "source": item.get("source", "model"),
                "advisorReason": item.get("advisorReason"),
            }
        )
    return out


def _merge_with_llm(
    model_candidates: List[Dict[str, Any]],
    llm_advice: Dict[str, Any],
    model,
    points_sorted: List[Dict[str, Any]],
    cfg,
) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}

    for item in model_candidates:
        x = clamp(item["x"], cfg.x_min, cfg.x_max)
        merged[f"{x:.12f}"] = item

    if llm_advice.get("ok"):
        for x in llm_advice.get("xs", [])[: cfg.llm_top_n]:
            x = clamp(float(x), cfg.x_min, cfg.x_max)
            key = f"{x:.12f}"
            if key in merged:
                continue
            pred = model["predict"](x)
            sigma = estimate_sigma(x, points_sorted, model, cfg.span)
            merged[key] = {
                "x": x,
                "pred": pred,
                "sigma": sigma,
                "score": pred + cfg.kappa * sigma,
                "source": "llm",
                "advisorReason": llm_advice.get("reason"),
            }

    return list(merged.values())


def _dedup_and_limit(candidates: List[Dict[str, Any]], points_sorted: List[Dict[str, Any]], batch_size: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    known = {f"{p['x']:.12f}" for p in points_sorted if isinstance(p.get("x"), (int, float))}
    for item in sorted(candidates, key=lambda c: c.get("score", 0.0), reverse=True):
        key = f"{item['x']:.12f}"
        if key in known:
            continue
        known.add(key)
        out.append(item)
        if len(out) >= batch_size:
            break
    return out


def _evaluate_point(client, x: float, retries: int) -> Dict[str, Any]:
    return client.evaluate_at(x, retries=retries)


def _build_supported_strategy_pool(cfg) -> List[str]:
    out: List[str] = []
    for strategy in _ADAPTIVE_POOL:
        if strategy == "hardcoded":
            out.append(strategy)
            continue

        adapter = get_strategy_adapter(strategy)
        if adapter.get("supported"):
            out.append(strategy)

    if "hardcoded" not in out:
        out.append("hardcoded")
    return out


def _empty_strategy_profile() -> Dict[str, Any]:
    return {
        "usedRounds": 0,
        "evals": 0,
        "successes": 0,
        "failures": 0,
        "improveRounds": 0,
        "sumReward": 0.0,
        "lastReward": 0.0,
        "lastUsedIter": None,
    }


def _ensure_adaptive_profiles(adaptive: Dict[str, Any]) -> None:
    pool = adaptive.get("pool", [])
    profiles = adaptive.setdefault("profiles", {})
    if not isinstance(profiles, dict):
        profiles = {}
    for s in pool:
        p = profiles.get(s)
        if not isinstance(p, dict):
            profiles[s] = _empty_strategy_profile()
        else:
            p.setdefault("usedRounds", 0)
            p.setdefault("evals", 0)
            p.setdefault("successes", 0)
            p.setdefault("failures", 0)
            p.setdefault("improveRounds", 0)
            p.setdefault("sumReward", 0.0)
            p.setdefault("lastReward", 0.0)
            p.setdefault("lastUsedIter", None)
    adaptive["profiles"] = profiles


def _adaptive_global_reward_rate(adaptive: Dict[str, Any]) -> float:
    profiles = adaptive.get("profiles") or {}
    total_used = 0
    total_reward = 0.0
    for data in profiles.values():
        used = int(data.get("usedRounds", 0) or 0)
        reward = data.get("sumReward", 0.0)
        if used > 0:
            total_used += used
            total_reward += float(reward)

    if total_used <= 0:
        return 0.0
    return total_reward / total_used


def _score_strategy_for_adaptive(adaptive: Dict[str, Any], strategy: str, cfg) -> Dict[str, Any]:
    profile = adaptive.get("profiles", {}).get(strategy)
    if not isinstance(profile, dict):
        profile = _empty_strategy_profile()

    used = int(profile.get("usedRounds", 0) or 0)
    failures = int(profile.get("failures", 0) or 0)
    reward_sum = float(profile.get("sumReward", 0.0) or 0.0)

    total_rounds = max(1, int(adaptive.get("totalAdaptiveRounds", 0) or 0) + 1)
    avg_reward = reward_sum / used if used > 0 else _adaptive_global_reward_rate(adaptive)
    explore = cfg.adaptive_explore_coef * math.sqrt(2.0 * math.log(total_rounds) / (used + 1))
    fail_rate = (failures / used) if used > 0 else 0.0
    score = avg_reward + explore - cfg.adaptive_failure_penalty * fail_rate
    return {
        "strategy": strategy,
        "score": score,
        "used": used,
        "failRate": fail_rate,
        "avgReward": avg_reward,
        "explore": explore,
    }


def _pick_next_adaptive_strategy(adaptive: Dict[str, Any], cfg) -> str:
    pool = adaptive.get("pool") or []
    if len(pool) <= 1:
        return pool[0] if pool else "hardcoded"

    scored = [_score_strategy_for_adaptive(adaptive, s, cfg) for s in pool]
    scored.sort(key=lambda item: (item["score"], -item["used"], item["strategy"]), reverse=True)
    return scored[0]["strategy"]


def _activate_adaptive_strategy(adaptive: Dict[str, Any], target: str, reason: str, state: Dict[str, Any], cfg=None) -> bool:
    pool = adaptive.get("pool") or []
    if not pool:
        return False

    if target not in pool:
        return False

    before = adaptive.get("current", pool[0] if pool else "hardcoded")
    if before == target:
        return False

    adaptive["poolIndex"] = pool.index(target)
    adaptive["current"] = target
    adaptive["noImproveSinceSwitch"] = 0
    adaptive["switches"] = adaptive.get("switches", 0) + 1
    adaptive["lastSwitchIter"] = state.get("iterations", 0)
    adaptive.setdefault("transitions", []).append(
        {
            "t": int(time.time() * 1000),
            "from": before,
            "to": target,
            "reason": reason,
            "iter": state.get("iterations", 0),
            "evals": state.get("evalsUsed", 0),
        }
    )
    adaptive["lastSwitchReason"] = reason
    return True


def _init_adaptive_state(state: Dict[str, Any], cfg) -> Dict[str, Any]:
    adaptive = state.get("adaptive")
    if not isinstance(adaptive, dict):
        adaptive = {
            "enabled": False,
            "pool": [],
            "poolIndex": 0,
            "current": "hardcoded",
            "noImproveSinceSwitch": 0,
            "switches": 0,
            "lastSwitchIter": 0,
            "transitions": [],
            "profiles": {},
            "totalAdaptiveRounds": 0,
        }

    adaptive["enabled"] = cfg.strategy == "adaptive"
    adaptive["pool"] = _build_supported_strategy_pool(cfg) if adaptive["enabled"] else ["hardcoded"]

    if not adaptive["pool"]:
        adaptive["pool"] = ["hardcoded"]

    if adaptive["current"] not in adaptive["pool"]:
        adaptive["current"] = adaptive["pool"][0]

    if adaptive["poolIndex"] < 0 or adaptive["poolIndex"] >= len(adaptive["pool"]):
        adaptive["poolIndex"] = 0

    # Keep current aligned with pool index.
    if adaptive["pool"]:
        adaptive["poolIndex"] = adaptive["poolIndex"] % len(adaptive["pool"])
        adaptive["current"] = adaptive["pool"][adaptive["poolIndex"]]

    adaptive.setdefault("noImproveSinceSwitch", 0)
    adaptive.setdefault("switches", 0)
    adaptive.setdefault("lastSwitchIter", 0)
    adaptive.setdefault("transitions", [])
    adaptive.setdefault("lastSwitchReason", None)
    adaptive.setdefault("profiles", {})
    adaptive.setdefault("totalAdaptiveRounds", 0)
    _ensure_adaptive_profiles(adaptive)
    state["adaptive"] = adaptive
    return adaptive


def _adaptive_should_switch(adaptive: Dict[str, Any], state: Dict[str, Any], cfg) -> bool:
    if not adaptive.get("enabled"):
        return False
    if len(adaptive.get("pool", [])) <= 1:
        return False
    if adaptive.get("noImproveSinceSwitch", 0) < max(1, cfg.adaptive_patience):
        return False
    return state.get("iterations", 0) >= adaptive.get("lastSwitchIter", 0) + 1


def _resolve_adaptive_adapter(adaptive: Dict[str, Any], hardcoded) -> Dict[str, Any]:
    if not adaptive.get("enabled"):
        adapter = get_strategy_adapter(adaptive.get("current", "hardcoded"))
        if not adapter.get("supported", True):
            return hardcoded
        return adapter

    pool = adaptive.get("pool") or ["hardcoded"]
    if not pool:
        return hardcoded

    for _ in range(len(pool)):
        idx = adaptive.get("poolIndex", 0) % len(pool)
        adaptive["current"] = pool[idx]
        adapter = get_strategy_adapter(adaptive["current"])
        if adaptive["current"] == "hardcoded":
            return hardcoded
        if adapter.get("supported"):
            return adapter
        adaptive["poolIndex"] = (idx + 1) % len(pool)

    return hardcoded


def _register_adaptive_feedback(
    adaptive: Dict[str, Any],
    strategy: str,
    reward: float,
    used_evals: int,
    successes: int,
    failures: int,
    iter_no: int,
    improved: bool,
) -> None:
    if not strategy:
        return

    profiles = adaptive.setdefault("profiles", {})
    if not isinstance(profiles, dict):
        profiles = {}
        adaptive["profiles"] = profiles

    profile = profiles.get(strategy)
    if not isinstance(profile, dict):
        profile = _empty_strategy_profile()
        profiles[strategy] = profile
    else:
        profile.setdefault("usedRounds", 0)
        profile.setdefault("evals", 0)
        profile.setdefault("successes", 0)
        profile.setdefault("failures", 0)
        profile.setdefault("improveRounds", 0)
        profile.setdefault("sumReward", 0.0)
        profile.setdefault("lastReward", 0.0)
        profile.setdefault("lastUsedIter", None)

    profile["usedRounds"] = int(profile.get("usedRounds", 0)) + 1
    profile["evals"] = int(profile.get("evals", 0)) + int(used_evals)
    profile["successes"] = int(profile.get("successes", 0)) + int(successes)
    profile["failures"] = int(profile.get("failures", 0)) + int(failures)
    if improved:
        profile["improveRounds"] = int(profile.get("improveRounds", 0)) + 1
    profile["sumReward"] = float(profile.get("sumReward", 0.0)) + float(reward)
    profile["lastReward"] = float(reward)
    profile["lastUsedIter"] = int(iter_no)
    adaptive["totalAdaptiveRounds"] = int(adaptive.get("totalAdaptiveRounds", 0)) + 1


def _state_for_stopping(adapter_state: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
    if not adapter_state.get("enabled"):
        return state
    effective_state = dict(state)
    effective_state["noImproveCount"] = adapter_state.get("noImproveSinceSwitch", 0)
    return effective_state


def run_optimization(cfg, client, state: Dict[str, Any]) -> Dict[str, Any]:
    hardcoded = get_strategy_adapter("hardcoded")
    adaptive = _init_adaptive_state(state, cfg)
    adapter = _resolve_adaptive_adapter(adaptive, hardcoded) if adaptive["enabled"] else get_strategy_adapter(cfg.strategy)
    strategy_used = adapter["name"]
    on_result = adapter.get("on_result")

    if state.get("points") is None:
        state["points"] = []
    # record resolved strategy (especially for --strategy=auto/ adaptive)
    if isinstance(state.get("config"), dict):
        state["config"]["strategy"] = cfg.strategy
        state["config"]["strategyResolved"] = strategy_used
        state["adaptive"] = adaptive

    # If resuming an already finished run without force-resume, emit quick final result.
    if state.get("stopped") and state.get("best") is not None and not _can_continue_after_resume(state, cfg):
        result = {
            "best": state["best"],
            "evalsUsed": state["evalsUsed"],
            "maxEvals": cfg.max_evals,
            "iterations": state["iterations"],
            "stopped": state["stopped"],
            "config": state["config"],
            "timestamp": _now(),
            "strategy": cfg.strategy,
            "strategyResolved": strategy_used,
            "adaptive": state.get("adaptive", adaptive),
        }
        save_json(cfg.result_path, result)
        return result

    if state.get("stopped") and state.get("best") is not None and cfg.force_resume:
        print("[resume] force_resume enabled, continue with existing state")
        state["stopped"] = None
        if adaptive["enabled"]:
            adaptive["noImproveSinceSwitch"] = 0
            # restore profiles for legacy state.
            _ensure_adaptive_profiles(adaptive)

    if not state["points"]:
        initial_xs = _build_initial_xs(cfg)
        print(f"[init] uniform samples={len(initial_xs)}")

        for x in initial_xs:
            if state["evalsUsed"] >= cfg.max_evals:
                break

            out = _evaluate_point(client, x, cfg.retries)
            record = {
                "x": x,
                "y": out["y"] if out["ok"] else float("nan"),
                "yOk": out["ok"],
                "iter": 0,
                "source": "init" if out["ok"] else "init-failed",
                "pred": None,
                "sigma": None,
                "score": None,
                "durationMs": out["durationMs"],
                "updatedAt": _now(),
                "advisorOk": None,
                "advisorReason": "init",
            }

            if out["ok"]:
                if on_result:
                    try:
                        on_result(x, out["y"], True, cfg, {"phase": "init", "source": "init"})
                    except Exception:
                        pass
                _update_best(state, x, out["y"], 0)
                record["raw"] = out["raw"]
            else:
                if on_result:
                    try:
                        on_result(x, None, False, cfg, {"phase": "init", "source": "init-failed"})
                    except Exception:
                        pass
                record["error"] = out["error"]

            state["points"].append(record)
            state["evalsUsed"] += 1
            append_jsonl(cfg.log_path, _log_payload("init", record, state, {"ok": None, "reason": "init"}))

        state["history"] = state.get("history", [])
        state["history"].append(
            {"t": int(time.time() * 1000), "phase": "init", "evals": state["evalsUsed"], "best": state["best"], "noImproveCount": 0}
        )
        save_json(cfg.state_path, state)

    while not state.get("stopped"):
        points_sorted = sort_points(state["points"])
        model = fit_model(points_sorted, cfg.x_min, cfg.x_max)

        if adaptive.get("enabled") and _adaptive_should_switch(adaptive, state, cfg):
            next_strategy = _pick_next_adaptive_strategy(adaptive, cfg)
            switched = _activate_adaptive_strategy(adaptive, next_strategy, "no_improve", state)
            if switched:
                adapter = _resolve_adaptive_adapter(adaptive, hardcoded)
                strategy_used = adapter["name"]
                on_result = adapter.get("on_result")
                if isinstance(state.get("config"), dict):
                    state["config"]["strategyResolved"] = strategy_used
                save_json(cfg.state_path, state)

        stop_state = _state_for_stopping(adaptive, state) if adaptive.get("enabled") else state
        stop_now = adapter["stopping"](state=stop_state, cfg=cfg, model=model, points_sorted=points_sorted)
        if stop_now:
            state["stopped"] = stop_now
            break

        if state["evalsUsed"] >= cfg.max_evals:
            state["stopped"] = f"max_evals_reached({state['evalsUsed']}/{cfg.max_evals})"
            break

        advisor = {"ok": None, "reason": "skip", "xs": []}
        if cfg.llm_every > 0 and (state["iterations"] % cfg.llm_every == 0):
            advisor = call_llm_advisor(cfg, state, points_sorted)

        try:
            candidates = adapter["generate"](model=model, points_sorted=points_sorted, cfg=cfg)
        except Exception as err:
            print(f"[warn] strategy '{strategy_used}' failed: {err!r}, fallback to hardcoded")
            candidates = hardcoded["generate"](model=model, points_sorted=points_sorted, cfg=cfg)
            strategy_used = "hardcoded(fallback)"
            on_result = None
            if adaptive.get("enabled"):
                switched = _activate_adaptive_strategy(
                    adaptive,
                    "hardcoded",
                    f"strategy_error:{type(err).__name__}",
                    state,
                )
                if not switched:
                    # keep the current strategy if hardcoded is already running;
                    # ensure at least one decision trace exists when no switch.
                    adaptive.setdefault("transitions", []).append(
                        {
                            "t": int(time.time() * 1000),
                            "from": adaptive.get("current", "hardcoded"),
                            "to": "hardcoded",
                            "reason": f"strategy_error:{type(err).__name__}",
                            "iter": state["iterations"],
                            "evals": state["evalsUsed"],
                        }
                    )
                if isinstance(state.get("config"), dict):
                    state["config"]["strategyResolved"] = strategy_used
                save_json(cfg.state_path, state)
            adapter = hardcoded
            strategy_used = "hardcoded"
            on_result = None

        hardcoded_candidates = _normalize_candidates(candidates, cfg)
        merged_candidates = _merge_with_llm(hardcoded_candidates, advisor, model, points_sorted, cfg)
        selected = _dedup_and_limit(merged_candidates, points_sorted, cfg.batch_size)

        if not selected:
            center = (cfg.x_min + cfg.x_max) / 2
            selected = [
                {
                    "x": center,
                    "pred": model["predict"](center),
                    "sigma": estimate_sigma(center, points_sorted, model, cfg.span),
                    "score": 0.0,
                    "source": "fallback",
                }
            ]

        improved = False
        best_before = state.get("best", {}).get("y") if state.get("best") else None
        success_count = 0
        fail_count = 0
        for candidate in selected:
            if state["evalsUsed"] >= cfg.max_evals:
                break

            x = float(candidate["x"])
            out = _evaluate_point(client, x, cfg.retries)
            iter_no = state["iterations"] + 1
            record = {
                "x": x,
                "y": out["y"] if out["ok"] else float("nan"),
                "yOk": out["ok"],
                "iter": iter_no,
                "source": candidate.get("source", "acq"),
                "pred": candidate.get("pred"),
                "sigma": candidate.get("sigma"),
                "score": candidate.get("score"),
                "durationMs": out["durationMs"],
                "updatedAt": _now(),
                "advisorOk": advisor.get("ok"),
                "advisorReason": advisor.get("reason"),
            }

            if out["ok"]:
                success_count += 1
                if on_result:
                    try:
                        on_result(x, out["y"], True, cfg, candidate)
                    except Exception:
                        pass
                record["raw"] = out["raw"]
                if _update_best(state, x, out["y"], iter_no):
                    improved = True
            else:
                fail_count += 1
                if on_result:
                    try:
                        on_result(x, None, False, cfg, candidate)
                    except Exception:
                        pass
                record["error"] = out["error"]

            state["points"].append(record)
            state["evalsUsed"] += 1
            append_jsonl(cfg.log_path, _log_payload("acq", record, state, advisor))
        if adaptive.get("enabled"):
            best_after = state.get("best", {}).get("y") if state.get("best") else None
            if best_before is None and best_after is not None:
                reward = max(0.0, float(best_after))
            elif best_before is None or best_after is None:
                reward = 0.0
            else:
                reward = max(0.0, float(best_after) - float(best_before))
            _register_adaptive_feedback(
                adaptive=adaptive,
                strategy=adaptive.get("current"),
                reward=reward,
                used_evals=success_count + fail_count,
                successes=success_count,
                failures=fail_count,
                iter_no=state["iterations"] + 1,
                improved=improved,
            )

        state["iterations"] += 1
        state["noImproveCount"] = 0 if improved else state["noImproveCount"] + 1
        if adaptive.get("enabled"):
            adaptive["noImproveSinceSwitch"] = 0 if improved else adaptive.get("noImproveSinceSwitch", 0) + 1
        state["history"].append(
            {
                "t": int(time.time() * 1000),
                "phase": "iter",
                "iter": state["iterations"],
                "evals": state["evalsUsed"],
                "best": state["best"],
                "noImproveCount": state["noImproveCount"],
                "adaptive": {
                    "current": adaptive.get("current"),
                    "noImproveSinceSwitch": adaptive.get("noImproveSinceSwitch"),
                    "switches": adaptive.get("switches"),
                },
            }
        )

        if state["iterations"] % cfg.save_every == 0:
            save_json(cfg.state_path, state)

        best = state.get("best") or {"x": float("nan"), "y": float("nan")}
        print(
            f"[iter {state['iterations']}] evals={state['evalsUsed']}/{cfg.max_evals} "
            f"bestY={best['y']} bestX={best['x']} noImprove={state['noImproveCount']}"
        )

    if not state.get("stopped"):
        final_model = fit_model(sort_points(state["points"]), cfg.x_min, cfg.x_max)
        final_state = _state_for_stopping(adaptive, state) if adaptive.get("enabled") else state
        state["stopped"] = adapter["stopping"](
            state=final_state,
            cfg=cfg,
            model=final_model,
            points_sorted=sort_points(state["points"]),
        )

    result = {
        "best": state.get("best") or {"x": float("nan"), "y": float("nan")},
        "evalsUsed": state["evalsUsed"],
        "maxEvals": cfg.max_evals,
        "iterations": state["iterations"],
        "stopped": state["stopped"],
        "config": state["config"],
        "timestamp": _now(),
        "strategy": cfg.strategy,
        "strategyResolved": strategy_used,
        "adaptive": state.get("adaptive", adaptive),
    }

    save_json(cfg.result_path, result)
    state["finishedAt"] = result["timestamp"]
    save_json(cfg.state_path, state)
    return result


def run_with_resume(cfg, client) -> Dict[str, Any]:
    state = bootstrap_state(cfg)
    return run_optimization(cfg, client, state)
