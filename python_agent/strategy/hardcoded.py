from __future__ import annotations

from typing import List, Dict, Any

from python_agent.runtime.math import clamp, build_uniform_grid, dedup_by_spacing, sort_points
from python_agent.surrogate.uncertainty import estimate_sigma


def _intervals(sorted_points: List[Dict[str, Any]], x_min: float, x_max: float):
    if len(sorted_points) < 2:
        return [{"l": x_min, "r": x_max, "width": x_max - x_min, "scoreSpan": 0.0, "mid": (x_min + x_max) / 2}]

    out = []
    for i in range(len(sorted_points) - 1):
        a = sorted_points[i]
        b = sorted_points[i + 1]
        out.append(
            {
                "l": a["x"],
                "r": b["x"],
                "width": b["x"] - a["x"],
                "scoreSpan": b["y"] - a["y"],
                "mid": (a["x"] + b["x"]) / 2,
            }
        )
    return out


def choose_initial_points(cfg) -> List[float]:
    return build_uniform_grid(cfg.initial_samples, cfg.x_min, cfg.x_max)


def _top_candidates(points_sorted, top_count, span, x_min, x_max):
    out = set()
    step = max(span * 0.03, 1e-12)
    for p in sorted(points_sorted, key=lambda it: it["y"], reverse=True)[:top_count]:
        out.add(clamp(p["x"], x_min, x_max))
        out.add(clamp(p["x"] - step, x_min, x_max))
        out.add(clamp(p["x"] + step, x_min, x_max))
        out.add(clamp((p["x"] + x_min) / 2, x_min, x_max))
        out.add(clamp((p["x"] + x_max) / 2, x_min, x_max))
    return out


def _interval_candidates(points_sorted, interval_top, span, x_min, x_max):
    out = set()
    intervals = sorted(
        _intervals(points_sorted, x_min, x_max),
        key=lambda i: (abs(i["scoreSpan"]) + i["width"] / span),
        reverse=True,
    )[:interval_top]

    for it in intervals:
        l = it["l"]
        r = it["r"]
        out.add(l)
        out.add(r)
        out.add((l + r) / 2)
        out.add(l * 0.618 + r * 0.382)
        out.add(l * 0.382 + r * 0.618)
    return out


def build_candidates(model, points_sorted, cfg) -> List[Dict[str, Any]]:
    span = cfg.x_max - cfg.x_min
    xs = set([cfg.x_min, cfg.x_max])
    xs.update(_top_candidates(points_sorted, min(6, len(points_sorted)), span, cfg.x_min, cfg.x_max))
    xs.update(model["derivative_roots"]())
    xs.update(_interval_candidates(points_sorted, cfg.interval_top, span, cfg.x_min, cfg.x_max))

    grid_step = span / max(8, cfg.grid_samples)
    xs.update(cfg.x_min + grid_step * i for i in range(1, 8))
    center = (cfg.x_min + cfg.x_max) / 2
    xs.update([center, center - span * 0.25, center + span * 0.25])

    candidates = []
    for x_raw in xs:
        x = clamp(x_raw, cfg.x_min, cfg.x_max)
        pred = model["predict"](x)
        sigma = estimate_sigma(x, points_sorted, model, span)
        candidates.append(
            {
                "x": x,
                "pred": pred,
                "sigma": sigma,
                "score": pred + cfg.kappa * sigma,
                "source": "hardcoded",
            }
        )
    candidates.sort(key=lambda c: c["score"], reverse=True)
    return dedup_by_spacing(candidates, points_sorted, span * 1e-6)


def stopping_reason(state, cfg, model, points_sorted):
    if state["evalsUsed"] >= cfg.max_evals:
        return f"max_evals_reached({state['evalsUsed']}/{cfg.max_evals})"

    if state["noImproveCount"] >= cfg.patience:
        return f"no_improve_for_{state['noImproveCount']}_rounds"

    if not points_sorted:
        return None

    best_idx = -1
    best = state.get("best")
    if best:
        for i, p in enumerate(points_sorted):
            if p["x"] == best.get("x") and p["y"] == best.get("y"):
                best_idx = i
                break
        if best_idx >= 1 and best_idx <= len(points_sorted) - 2:
            left_gap = points_sorted[best_idx]["x"] - points_sorted[best_idx - 1]["x"]
            right_gap = points_sorted[best_idx + 1]["x"] - points_sorted[best_idx]["x"]
            if min(left_gap, right_gap) <= cfg.eps_x:
                return f"local_gap_below_epsX({cfg.eps_x})"

    top = sorted(points_sorted, key=lambda p: p["y"], reverse=True)[: max(2, int(len(points_sorted) * 0.15))]
    if len(top) >= 2:
        best_p = top[0]
        ub = best_p["y"] + estimate_sigma(best_p["x"], points_sorted, model, cfg.span) * cfg.kappa
        if ub - best_p["y"] < cfg.improve_eps * 10:
            return f"saturation_ub_gap={((ub - best_p['y'])):.4e} < improveEps*10"
    return None
