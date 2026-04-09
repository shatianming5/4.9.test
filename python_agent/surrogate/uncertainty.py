from __future__ import annotations

from typing import List, Dict, Any


def estimate_sigma(x: float, sorted_points: List[Dict[str, Any]], model: Dict[str, Any], span: float):
    if not sorted_points:
        return 1.0

    sample = []
    for p in sorted_points:
        sample.append({"x": p["x"], "d": abs(p["x"] - x), "y": p["y"]})
    sample.sort(key=lambda it: it["d"])

    k = min(10, len(sample))
    neighbors = sample[:k]
    l = max(span * 0.02, 1e-6)
    num = 0.0
    den = 0.0
    for it in neighbors:
        pred = model["predict"](it["x"])
        r = it["y"] - pred
        w = pow(2.718281828, -(it["d"] * it["d"]) / (2 * l * l))
        num += w * (r * r)
        den += w

    local_var = num / den if den > 0 else model["sigmaBase"] * model["sigmaBase"]
    gap = min(span, neighbors[0]["d"]) / l
    penalty = 1 + gap
    return (max(local_var, model["sigmaBase"] * model["sigmaBase"] * 0.1) ** 0.5) * penalty + model["sigmaBase"] * 0.05
