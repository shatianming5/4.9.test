from __future__ import annotations

from python_agent.strategy.hardcoded import build_candidates, stopping_reason


def generate_candidates(model, points_sorted, cfg):
    return build_candidates(model, points_sorted, cfg)


def stopping(state, cfg, model, points_sorted):
    return stopping_reason(state, cfg, model, points_sorted)
