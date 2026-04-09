from __future__ import annotations

import bisect
from typing import Iterable, List, Dict, Any


def clamp(x: float, lo: float, hi: float) -> float:
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x


def scale_x(x: float, x_min: float, x_max: float) -> float:
    return (2 * (x - x_min)) / (x_max - x_min) - 1


def unscale_z(z: float, x_min: float, x_max: float) -> float:
    return x_min + ((z + 1) * (x_max - x_min)) / 2


def build_uniform_grid(n: int, x_min: float, x_max: float) -> List[float]:
    if n <= 1:
        return [x_min]
    step = (x_max - x_min) / (n - 1)
    return [x_min + step * i for i in range(n)]


def sort_points(points: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return sorted(
        (
            {**p}
            for p in points
            if isinstance(p, dict)
            and isinstance(p.get("x"), (int, float))
            and isinstance(p.get("y"), (int, float))
            and p.get("x") == p.get("x")
            and p.get("y") == p.get("y")
        ),
        key=lambda item: item["x"],
    )


def nearest_distance(sorted_or_raw_points, x: float) -> float:
    xs = sorted([p["x"] for p in sorted_or_raw_points if isinstance(p, dict) and isinstance(p.get("x"), (int, float)) and p.get("x") == p.get("x")])
    if not xs:
        return float("inf")

    idx = bisect.bisect_left(xs, x)
    left = xs[idx - 1] if idx > 0 else None
    right = xs[idx] if idx < len(xs) else None
    dl = abs(x - left) if left is not None else float("inf")
    dr = abs(x - right) if right is not None else float("inf")
    return min(dl, dr)


def dedup_by_spacing(points: List[Dict[str, Any]], existing_points: List[Dict[str, Any]], min_gap: float) -> List[Dict[str, Any]]:
    used = []
    for item in points:
        if not isinstance(item, dict) or "x" not in item:
            continue
        d = nearest_distance(existing_points + used, item["x"])
        if d <= min_gap:
            continue
        used.append(item)
    return used
