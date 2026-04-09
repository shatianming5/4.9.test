#!/usr/bin/env python3
from __future__ import annotations

import argparse
from dataclasses import dataclass


@dataclass
class RuntimeConfig:
    mcp_url: str = "http://8.153.64.29:2333/"
    mcp_session_hint: str = "agent-session"
    llm_url: str = "http://127.0.0.1:4141/v1"
    llm_model: str = "gpt-5.4"
    llm_api_key: str = "_"
    llm_temperature: float = 0.2
    llm_timeout_ms: int = 15000
    llm_every: int = 1
    llm_top_n: int = 3
    llm_enabled: bool = True
    x_min: float = -1000.0
    x_max: float = 1000.0
    max_evals: int = 1200
    initial_samples: int = 0
    tool: str = "calc"
    kappa: float = 2.0
    patience: int = 20
    improve_eps: float = 1e-8
    eps_x: float = 1e-4
    batch_size: int = 2
    interval_top: int = 8
    grid_samples: int = 80
    timeout_ms: int = 15000
    retries: int = 2
    state_path: str = "agent_state.json"
    log_path: str = "agent_run_log.jsonl"
    result_path: str = "agent_result.json"
    save_every: int = 8
    min_spacing_factor: float = 1e-4
    help: bool = False
    strategy: str = "auto"
    resume: bool = False
    force_resume: bool = False
    adaptive_patience: int = 0
    adaptive_explore_coef: float = 1.4
    adaptive_failure_penalty: float = 0.4
    span: float = 2000.0

    def normalize(self) -> "RuntimeConfig":
        if self.x_min >= self.x_max or not self._finite(self.x_min) or not self._finite(self.x_max):
            self.x_min = -1000.0
            self.x_max = 1000.0

        if self.initial_samples <= 0:
            span = self.x_max - self.x_min
            self.initial_samples = max(24, min(220, int(round(span * 0.002))))
        if self.initial_samples < 1:
            self.initial_samples = 24

        if self.max_evals < 10:
            self.max_evals = 1200
        if self.kappa <= 0 or not self._finite(self.kappa):
            self.kappa = 2.0
        if self.patience < 1:
            self.patience = 20
        if self.improve_eps <= 0 or not self._finite(self.improve_eps):
            self.improve_eps = 1e-8
        if self.adaptive_patience < 0:
            self.adaptive_patience = 0
        if self.adaptive_explore_coef <= 0 or not self._finite(self.adaptive_explore_coef):
            self.adaptive_explore_coef = 1.4
        if self.adaptive_failure_penalty < 0 or not self._finite(self.adaptive_failure_penalty):
            self.adaptive_failure_penalty = 0.4
        if self.batch_size < 1:
            self.batch_size = 2
        if self.interval_top < 1:
            self.interval_top = 8
        if self.grid_samples < 20:
            self.grid_samples = 80
        if self.retries < 0:
            self.retries = 2
        if self.timeout_ms < 500:
            self.timeout_ms = 15000
        if self.save_every < 1:
            self.save_every = 8
        if self.llm_timeout_ms < 500:
            self.llm_timeout_ms = 15000
        if self.llm_every < 1:
            self.llm_every = 1
        if self.llm_top_n < 1:
            self.llm_top_n = 3
        if self.llm_temperature < 0:
            self.llm_temperature = 0.2
        self.llm_enabled = bool((self.llm_url or "").strip()) and bool((self.llm_model or "").strip()) and self.llm_every > 0
        if self.eps_x <= 0 or not self._finite(self.eps_x):
            self.eps_x = (self.x_max - self.x_min) * self.min_spacing_factor

        strategy = self.strategy.lower() if self.strategy else "auto"
        allowed = {"hardcoded", "auto", "adaptive", "ax", "optuna", "smac", "nevergrad", "skopt"}
        if strategy not in allowed:
            strategy = "auto"
        self.strategy = strategy

        if self.adaptive_patience == 0:
            self.adaptive_patience = max(4, self.patience // 2)

        self.span = self.x_max - self.x_min
        return self

    @staticmethod
    def _finite(v: float) -> bool:
        return v is not None and v == v and v != float("inf") and v != -float("inf")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=True, prog="python_agent.main")
    parser.add_argument("--mcp-url", dest="mcp_url", default=RuntimeConfig.mcp_url)
    parser.add_argument("--mcp-session-hint", dest="mcp_session_hint", default=RuntimeConfig.mcp_session_hint)
    parser.add_argument("--llm-url", dest="llm_url", default=RuntimeConfig.llm_url)
    parser.add_argument("--llm-model", dest="llm_model", default=RuntimeConfig.llm_model)
    parser.add_argument("--llm-key", dest="llm_api_key", default=RuntimeConfig.llm_api_key)
    parser.add_argument("--llm-temp", dest="llm_temperature", type=float, default=RuntimeConfig.llm_temperature)
    parser.add_argument("--llm-timeout-ms", dest="llm_timeout_ms", type=int, default=RuntimeConfig.llm_timeout_ms)
    parser.add_argument("--llm-every", dest="llm_every", type=int, default=RuntimeConfig.llm_every)
    parser.add_argument("--llm-top", dest="llm_top_n", type=int, default=RuntimeConfig.llm_top_n)
    parser.add_argument(
        "--adaptive-patience",
        dest="adaptive_patience",
        type=int,
        default=RuntimeConfig.adaptive_patience,
        help="switch tools after this many non-improving rounds in --strategy adaptive",
    )
    parser.add_argument(
        "--adaptive-explore-coef",
        dest="adaptive_explore_coef",
        type=float,
        default=RuntimeConfig.adaptive_explore_coef,
        help="adaptive strategy score UCB exploration coefficient",
    )
    parser.add_argument(
        "--adaptive-failure-penalty",
        dest="adaptive_failure_penalty",
        type=float,
        default=RuntimeConfig.adaptive_failure_penalty,
        help="penalize unstable strategies in adaptive scoring",
    )
    parser.add_argument("--x-min", dest="x_min", type=float, default=RuntimeConfig.x_min)
    parser.add_argument("--x-max", dest="x_max", type=float, default=RuntimeConfig.x_max)
    parser.add_argument("--max-evals", dest="max_evals", type=int, default=RuntimeConfig.max_evals)
    parser.add_argument("--initial-samples", dest="initial_samples", type=int, default=RuntimeConfig.initial_samples)
    parser.add_argument("--tool", dest="tool", default=RuntimeConfig.tool)
    parser.add_argument("--kappa", dest="kappa", type=float, default=RuntimeConfig.kappa)
    parser.add_argument("--patience", dest="patience", type=int, default=RuntimeConfig.patience)
    parser.add_argument("--improve-eps", dest="improve_eps", type=float, default=RuntimeConfig.improve_eps)
    parser.add_argument("--eps-x", dest="eps_x", type=float, default=RuntimeConfig.eps_x)
    parser.add_argument("--batch", dest="batch_size", type=int, default=RuntimeConfig.batch_size)
    parser.add_argument("--interval-top", dest="interval_top", type=int, default=RuntimeConfig.interval_top)
    parser.add_argument("--grid-samples", dest="grid_samples", type=int, default=RuntimeConfig.grid_samples)
    parser.add_argument("--timeout-ms", dest="timeout_ms", type=int, default=RuntimeConfig.timeout_ms)
    parser.add_argument("--retries", dest="retries", type=int, default=RuntimeConfig.retries)
    parser.add_argument("--state", dest="state_path", default=RuntimeConfig.state_path)
    parser.add_argument("--log", dest="log_path", default=RuntimeConfig.log_path)
    parser.add_argument("--result", dest="result_path", default=RuntimeConfig.result_path)
    parser.add_argument("--save-every", dest="save_every", type=int, default=RuntimeConfig.save_every)
    parser.add_argument("--resume", action="store_true", dest="resume")
    parser.add_argument("--force-resume", action="store_true", dest="force_resume", help="resume even if previous state had stop reason")
    parser.add_argument("--strategy", dest="strategy", default=RuntimeConfig.strategy)
    parser.add_argument("--no-op", action="store_true", help="alias for --strategy hardcoded")
    return parser


def parse_args(argv=None) -> RuntimeConfig:
    args = build_parser().parse_args(argv)
    cfg = RuntimeConfig(
        mcp_url=args.mcp_url,
        mcp_session_hint=args.mcp_session_hint,
        llm_url=args.llm_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        llm_temperature=args.llm_temperature,
        llm_timeout_ms=args.llm_timeout_ms,
        llm_every=args.llm_every,
        llm_top_n=args.llm_top_n,
        x_min=args.x_min,
        x_max=args.x_max,
        max_evals=args.max_evals,
        initial_samples=args.initial_samples,
        tool=args.tool,
        kappa=args.kappa,
        patience=args.patience,
        improve_eps=args.improve_eps,
        eps_x=args.eps_x,
        batch_size=args.batch_size,
        interval_top=args.interval_top,
        grid_samples=args.grid_samples,
        timeout_ms=args.timeout_ms,
        retries=args.retries,
        state_path=args.state_path,
        log_path=args.log_path,
        result_path=args.result_path,
        save_every=args.save_every,
        strategy="hardcoded" if args.no_op else args.strategy,
        adaptive_patience=args.adaptive_patience,
        adaptive_explore_coef=args.adaptive_explore_coef,
        adaptive_failure_penalty=args.adaptive_failure_penalty,
        resume=args.resume,
        force_resume=args.force_resume,
    )
    return cfg.normalize()
