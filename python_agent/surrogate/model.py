from __future__ import annotations

from typing import List, Callable, Dict, Any
from math import sqrt

from python_agent.runtime.math import scale_x, unscale_z


def _gauss4(A: List[List[float]], b: List[float]):
    M = [
        [A[0][0], A[0][1], A[0][2], A[0][3], b[0]],
        [A[1][0], A[1][1], A[1][2], A[1][3], b[1]],
        [A[2][0], A[2][1], A[2][2], A[2][3], b[2]],
        [A[3][0], A[3][1], A[3][2], A[3][3], b[3]],
    ]

    for col in range(4):
        pivot = col
        pivot_abs = abs(M[col][col])
        for r in range(col + 1, 4):
            a = abs(M[r][col])
            if a > pivot_abs:
                pivot_abs = a
                pivot = r
        if pivot_abs < 1e-14:
            return [0.0, 0.0, 0.0, 0.0]

        if pivot != col:
            M[col], M[pivot] = M[pivot], M[col]

        pv = M[col][col]
        for c in range(col, 5):
            M[col][c] /= pv

        for r in range(4):
            if r == col:
                continue
            factor = M[r][col]
            if abs(factor) < 1e-16:
                continue
            for c in range(col, 5):
                M[r][c] -= factor * M[col][c]

    return [M[0][4], M[1][4], M[2][4], M[3][4]]


def _build_design(x: float, x_min: float, x_max: float):
    z = scale_x(x, x_min, x_max)
    return [1, z, z * z, z * z * z]


def _derivative_roots(coeffs, x_min: float, x_max: float):
    a0, a1, a2, a3 = coeffs
    A = 3 * a3
    B = 2 * a2
    C = a1
    if abs(A) < 1e-14:
        if abs(B) < 1e-14:
            return []
        z = -C / B
        x = unscale_z(z, x_min, x_max)
        return [x] if x == x and x_min <= x <= x_max else []
    disc = B * B - 4 * A * C
    if disc < 0:
        return []
    s = sqrt(disc)
    roots = []
    for z in [(-B - s) / (2 * A), (-B + s) / (2 * A)]:
        x = unscale_z(z, x_min, x_max)
        if x == x and x_min <= x <= x_max:
            roots.append(x)
    return roots


def _fit_poly(points: List[Dict[str, Any]], x_min: float, x_max: float):
    filtered = [p for p in points if isinstance(p, dict) and isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float))]
    A = [[1e-8 if i == j else 0.0 for j in range(4)] for i in range(4)]
    b = [0.0, 0.0, 0.0, 0.0]
    for p in filtered:
        phi = _build_design(p["x"], x_min, x_max)
        for i in range(4):
            for j in range(4):
                A[i][j] += phi[i] * phi[j]
            b[i] += phi[i] * p["y"]
    coeffs = _gauss4(A, b)

    def predict(x):
        phi = _build_design(x, x_min, x_max)
        return coeffs[0] * phi[0] + coeffs[1] * phi[1] + coeffs[2] * phi[2] + coeffs[3] * phi[3]

    residuals = [p["y"] - predict(p["x"]) for p in filtered]
    sigma_base = (sum(r * r for r in residuals) / max(1, len(residuals))) ** 0.5
    sigma_base = sigma_base if sigma_base > 0 else 1.0

    return {
        "coeffs": coeffs,
        "predict": predict,
        "sigmaBase": sigma_base,
        "pointsUsed": len(filtered),
        "derivative_roots": lambda: _derivative_roots(coeffs, x_min, x_max),
    }


def fit_model(points, x_min: float, x_max: float):
    return _fit_poly(points, x_min, x_max)
