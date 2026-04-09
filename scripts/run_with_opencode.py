#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
import re
from pathlib import Path
from typing import List, Optional, Sequence, Tuple
from urllib import request


CHECKLIST_COLUMNS = 28

PYTHON_DEPENDENCIES = [
    {"name": "optuna", "package": "optuna", "modules": ["optuna"]},
    {"name": "ax", "package": "ax-platform", "modules": ["ax"]},
    {"name": "smac", "package": "smac", "modules": ["smac"]},
    {"name": "nevergrad", "package": "nevergrad", "modules": ["nevergrad"]},
    {"name": "skopt", "package": "scikit-optimize", "modules": ["skopt"]},
    {"name": "configspace", "package": "ConfigSpace", "modules": ["ConfigSpace", "configspace"]},
    {"name": "rich", "package": "rich", "modules": ["rich"]},
]


def _run(
    cmd: List[str],
    cwd: Optional[str] = None,
    check: bool = False,
    capture_output: bool = False,
    timeout: Optional[int] = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=cwd,
        check=check,
        text=True,
        shell=False,
        stdout=subprocess.PIPE if capture_output else None,
        stderr=subprocess.STDOUT,
        timeout=timeout,
    )


def _resolve_python(project_dir: str, explicit_python: Optional[str]) -> str:
    if explicit_python:
        return explicit_python

    root = Path(project_dir).resolve()
    for rel in (".venv/bin/python", ".venv/bin/python3"):
        candidate = root / rel
        if _is_exec_file(str(candidate)):
            return str(candidate)
    return sys.executable


def _is_exec_file(path: Optional[str]) -> bool:
    if not path:
        return False
    p = Path(path).expanduser()
    return p.is_file() and os.access(p, os.X_OK)


def _parse_version_tuple(version_text: str) -> Optional[tuple[int, int, int]]:
    if not version_text:
        return None
    m = re.match(r"\s*(\d+)\.(\d+)(?:\.(\d+))?", str(version_text).strip())
    if not m:
        return None
    major = int(m.group(1))
    minor = int(m.group(2))
    patch = int(m.group(3) or 0)
    return major, minor, patch


def _need_reinstall(opencode_path: Optional[str], wanted: str) -> bool:
    if not opencode_path:
        return True
    proc = _run([opencode_path, "--version"], capture_output=True)
    version = (proc.stdout or "").strip()
    if not version:
        return True

    current = _parse_version_tuple(version)
    if current is None:
        return True

    curr_major, curr_minor, curr_patch = current
    # 当前实现将非降级风险控制为主：保持已安装 1.x 的兼容行为，不再因 minor 版本差异硬重装。
    if wanted.lower() in {"latest", "auto", "*"}:
        return False
    target = _parse_version_tuple(wanted)
    if target is None:
        # 没有可解析版本约束时，只校验主版本兼容。
        return curr_major < 1

    want_major, want_minor, want_patch = target
    if curr_major < want_major:
        return True
    if curr_major > want_major:
        return False
    # 若主版本一致，只有当前 minor/patch 明显更低才触发重装。
    if curr_minor < want_minor:
        return True
    if curr_minor == want_minor and curr_patch < want_patch:
        return True
    return False


def _check_http(url: str, timeout: int = 2) -> bool:
    try:
        req = request.Request(url, method="GET", headers={"Accept": "application/json, text/event-stream"})
        with request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 600
    except Exception:
        return False


def _wait_http(url: str, timeout_sec: int) -> bool:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        if _check_http(url):
            return True
        time.sleep(0.5)
    return False


def _check_tcp(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except Exception:
        return False


def _write_opencode_config(copilot_base: str, model: str) -> str:
    cfg_dir = Path.home() / ".opencode"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg = {
        "provider": "openai",
        "model": model,
        "providers": {
            "openai": {
                "apiKey": "_",
                "baseURL": copilot_base,
            },
        },
    }
    path = cfg_dir / "config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def _resolve_agent_entry(project_dir: str, entry: str) -> str:
    p = Path(entry)
    if p.is_absolute():
        return str(p)
    candidate = Path(project_dir) / p
    return str(candidate)


def _coalesce_agent_llm_url(args) -> str:
    if args.llm_url:
        return args.llm_url
    return args.copilot_base


def _build_opencode_install_candidates(version: str) -> list[str]:
    candidates: list[str] = []
    packages = ["opencode-ai", "opencode"]
    if not version or version.lower() in {"latest", "auto", "*"}:
        parsed = None
        major_minor = None
    else:
        parsed = _parse_version_tuple(version)
        major_minor = f"{parsed[0]}.{parsed[1]}" if parsed else None

    for pkg in packages:
        if version and parsed:
            candidates.append(f"{pkg}@{version}")
            if major_minor:
                candidates.append(f"{pkg}@^{major_minor}")
            candidates.append(f"{pkg}@latest")
        elif version and not parsed:
            candidates.append(f"{pkg}@{version}")
            candidates.append(f"{pkg}@latest")
        else:
            candidates.append(f"{pkg}@latest")
    # 去重，避免重复尝试。
    uniq: list[str] = []
    for item in candidates:
        if item not in uniq:
            uniq.append(item)
    return uniq


def _build_agent_cmd(project_dir: str, args) -> List[str]:
    cfg = vars(args)
    llm_url = _coalesce_agent_llm_url(args)
    strategy = cfg["strategy"]
    if cfg.get("no_op"):
        strategy = "hardcoded"

    cmd = [
        args.python,
        _resolve_agent_entry(project_dir, args.agent_entry),
        "--mcp-url",
        args.mcp_url,
        "--mcp-session-hint",
        args.mcp_session_hint,
        "--state",
        str(Path(project_dir) / args.state),
        "--log",
        str(Path(project_dir) / args.log),
        "--result",
        str(Path(project_dir) / args.result),
        "--llm-url",
        llm_url,
        "--llm-key",
        args.llm_key,
        "--llm-model",
        args.llm_model,
        "--strategy",
        strategy,
        "--tool",
        cfg["tool"],
        "--x-min",
        str(cfg["x_min"]),
        "--x-max",
        str(cfg["x_max"]),
        "--max-evals",
        str(cfg["max_evals"]),
        "--initial-samples",
        str(cfg["initial_samples"]),
        "--batch",
        str(cfg["batch_size"]),
        "--interval-top",
        str(cfg["interval_top"]),
        "--grid-samples",
        str(cfg["grid_samples"]),
        "--adaptive-patience",
        str(cfg["adaptive_patience"]),
        "--adaptive-explore-coef",
        str(cfg["adaptive_explore_coef"]),
        "--adaptive-failure-penalty",
        str(cfg["adaptive_failure_penalty"]),
        "--patience",
        str(cfg["patience"]),
        "--improve-eps",
        str(cfg["improve_eps"]),
        "--llm-every",
        str(cfg["llm_every"]),
        "--llm-top",
        str(cfg["llm_top"]),
    ]
    if cfg["no_op"]:
        cmd.append("--no-op")
    if cfg["resume"]:
        cmd.append("--resume")
    if cfg["force_resume"]:
        cmd.append("--force-resume")
    if cfg["extra"]:
        cmd.extend(shlex.split(cfg["extra"]))
    return cmd


def _build_tui_cmd(project_dir: str, args) -> List[str]:
    cmd = [
        args.python,
        "scripts/agent_tui.py",
        "--state",
        str(Path(project_dir) / args.state),
        "--log",
        str(Path(project_dir) / args.log),
        "--result",
        str(Path(project_dir) / args.result),
        "--interval",
        str(args.tui_interval),
    ]
    if args.tui_no_rich:
        cmd.append("--no-rich")
    return cmd


def _install_opencode(version: str) -> str:
    if not shutil.which("npm"):
        raise RuntimeError("npm 不可用，无法自动安装 opencode；请先安装 npm")
    candidates = _build_opencode_install_candidates(version)
    last_err: Exception | None = None

    def _npm_install(pkg: str) -> None:
        _run(
            ["npm", "i", "-g", "--no-fund", "--no-audit", pkg],
            check=True,
            capture_output=True,
        )

    for pkg in candidates:
        try:
            _npm_install(pkg)
            installed = shutil.which("opencode")
            if installed:
                return installed
        except subprocess.CalledProcessError as exc:
            last_err = exc
            if __name__ == "__main__":
                print(f"[warn] npm install {pkg} 失败：{str(exc)}")
            continue
        except Exception as exc:
            # pragma: no cover - defensive for unusual npm invocation failures
            last_err = exc
            if __name__ == "__main__":
                print(f"[warn] npm install {pkg} 异常：{type(exc).__name__}: {exc}")
            continue

    raise RuntimeError("无法自动安装 opencode。已尝试候选包：" + ", ".join(candidates)) from last_err


def _install_opencode_with_fallback(version: str, prefer_existing: Optional[str]) -> Optional[str]:
    if prefer_existing:
        return prefer_existing

    try:
        return _install_opencode(version)
    except Exception:
        return None


def _python_version(python_exec: str) -> str:
    try:
        proc = _run([python_exec, "-V"], capture_output=True)
        return (proc.stdout or proc.stderr or "").strip()
    except Exception:
        return "unknown"


def _python_probe_import(python_exec: str, modules: Sequence[str]) -> Tuple[bool, str]:
    for module in modules:
        code = f"import importlib; importlib.import_module('{module}')\n"
        proc = _run([python_exec, "-c", code], capture_output=True)
        if proc.returncode == 0:
            return True, module
    return False, ""


def _pip_install(python_exec: str, package: str) -> Tuple[bool, str]:
    try:
        proc = _run(
            [
                python_exec,
                "-m",
                "pip",
                "install",
                "--upgrade",
                "--disable-pip-version-check",
                "--no-input",
                package,
            ],
            check=True,
            capture_output=True,
        )
        return True, proc.stdout or ""
    except subprocess.CalledProcessError as exc:
        return False, (exc.stdout or "") + (exc.stderr or "")


def _summarize_install_log(text: str) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return "no log"

    interesting = []
    for line in lines:
        lowered = line.lower()
        if any(token in lowered for token in ("error", "failed", "no matching distribution", "requires-python", "not find", "unsupported")):
            interesting.append(line)

    summary = interesting[-1] if interesting else lines[-1]
    return summary[:180]


def _required_dependency_names(strategy: str) -> set:
    explicit = {"ax", "optuna", "smac", "nevergrad", "skopt"}
    if strategy in explicit:
        if strategy == "smac":
            return {"smac", "configspace"}
        return {strategy}
    return set()


def _render_table_rows(rows):
    for idx, row in enumerate(rows, 1):
        status = row["status"]
        icon = {"pass": "[PASS]", "warn": "[WARN]", "fail": "[FAIL]"}[status]
        name = str(row["name"]).ljust(CHECKLIST_COLUMNS)
        detail = row["detail"]
        print(f"{idx:02d} {icon} {name} {detail}")


def _collect_checklist(args) -> Tuple[list, bool]:
    checks = []
    all_ok = True

    project_dir = Path(args.project_dir).resolve()
    python_exec = shutil.which(args.python)
    if not python_exec:
        alt = Path(args.python).expanduser()
        if alt.is_file():
            python_exec = str(alt)
    python_status = "pass" if _is_exec_file(python_exec) else "fail"
    checks.append(
        {
            "name": "Python 可执行文件",
            "status": python_status,
            "detail": f"{python_exec or args.python} | {_python_version(python_exec or args.python)}",
        }
    )
    all_ok = all_ok and checks[-1]["status"] != "fail"

    required_files = [
        ("python_agent/main.py", "python_agent entry"),
        ("python_agent/cli.py", "CLI 入口"),
        ("python_agent/orchestrator/runner.py", "runner"),
        ("python_agent/state/store.py", "持久化"),
        ("scripts/agent_tui.py", "TUI"),
        (args.agent_entry, "自定义 agent 脚本"),
    ]
    for rel, label in required_files:
        p = project_dir / rel
        status = "pass" if p.exists() else "fail"
        checks.append({"name": f"文件: {label}", "status": status, "detail": str(p)})
        all_ok = all_ok and status == "pass"

    state_parent = (project_dir / args.state).expanduser().resolve().parent
    log_parent = (project_dir / args.log).expanduser().resolve().parent
    result_parent = (project_dir / args.result).expanduser().resolve().parent
    for p in {state_parent, log_parent, result_parent}:
        try:
            p.mkdir(parents=True, exist_ok=True)
            writable = os.access(p, os.W_OK)
        except Exception:
            writable = False
        checks.append(
            {
                "name": "路径可写",
                "status": "pass" if writable else "fail",
                "detail": f"{p}",
            }
        )
        all_ok = all_ok and writable

    strategy = (args.strategy or "auto").lower()
    if getattr(args, "no_op", False):
        strategy = "hardcoded"
    checks.append(
        {
            "name": "策略配置",
            "status": "pass" if strategy else "warn",
            "detail": f"strategy={strategy}",
        }
    )

    checks.append(
        {
            "name": "MCP 服务器可达",
            "status": "pass" if _check_http(args.mcp_url) else "warn",
            "detail": args.mcp_url,
        }
    )

    llm_url = _coalesce_agent_llm_url(args)
    checks.append(
        {
            "name": "LLM 代理可达",
            "status": "pass" if _check_http(f"{llm_url}/models") or _check_http(f"{llm_url}/health") or _check_http(llm_url) else "warn",
            "detail": llm_url,
        }
    )

    required_deps = _required_dependency_names(strategy)
    for item in PYTHON_DEPENDENCIES:
        name = item["name"]
        installed, module = _python_probe_import(args.python, item["modules"])
        if installed:
            status = "pass"
            detail = f"已安装 ({module})"
        else:
            if name in required_deps:
                if args.skip_python_deps:
                    status = "fail"
                    detail = f"缺失({item['package']})（用户显式跳过自动安装）"
                    all_ok = False
                else:
                    ok, install_log = _pip_install(args.python, item["package"])
                    if ok:
                        # recheck immediately after install
                        installed, module = _python_probe_import(args.python, item["modules"])
                        if installed:
                            status = "pass"
                            detail = f"已自动安装 ({module})"
                        else:
                            status = "warn"
                            detail = f"安装后仍不可 import({item['package']})"
                    else:
                        status = "warn"
                        detail = f"自动安装失败: {item['package']} ({_summarize_install_log(install_log)})"
                        if args.debug_install:
                            print(f"[install-log] {item['package']}:\n{install_log}")
                # required dependencies use fail-fast on missing modules.
                if status == "warn":
                    all_ok = False
            elif args.skip_python_deps:
                status = "warn"
                detail = f"缺失 ({item['name']})（可选）"
            else:
                ok, _log = _pip_install(args.python, item["package"]) if not installed else (True, "")
                if ok:
                    installed, module = _python_probe_import(args.python, item["modules"])
                    if installed:
                        status = "pass"
                        detail = f"已安装 ({module})"
                    else:
                        status = "warn"
                        detail = f"自动安装后未生效 ({item['name']})"
                else:
                    status = "warn"
                    detail = f"自动安装失败 ({item['name']}: {_summarize_install_log(_log)})"
        checks.append({"name": f"Python 依赖: {item['name']}", "status": status, "detail": detail})

    if args.no_tui:
        checks.append({"name": "TUI 模式", "status": "warn", "detail": "已关闭 TUI"})
    else:
        checks.append({"name": "TUI 模式", "status": "pass", "detail": "启动时默认开启"})

    strategy = (args.strategy or "auto").lower()
    if getattr(args, "no_op", False):
        strategy = "hardcoded"
    required_deps = _required_dependency_names(strategy)

    need_opencode = not args.no_opencode
    if need_opencode:
        opencode_path = shutil.which(args.opencode_bin)
        if not opencode_path:
            checks.append({"name": "opencode 命令", "status": "warn", "detail": "未发现 opencode，可自动安装"})
        else:
            opencode_version = _run([opencode_path, "--version"], capture_output=True).stdout.strip()[:120]
            if _need_reinstall(opencode_path, args.opencode_version):
                checks.append(
                    {
                        "name": "opencode 版本",
                        "status": "warn",
                        "detail": f"当前版本可能不兼容: {opencode_version}",
                    }
                )
            else:
                checks.append({"name": "opencode 版本", "status": "pass", "detail": opencode_version})
        if _check_tcp(args.opencode_host, args.opencode_port):
            checks.append({"name": "opencode 端口", "status": "warn", "detail": f"端口 {args.opencode_host}:{args.opencode_port} 已被占用，复用现有服务"})
        else:
            checks.append({"name": "opencode 端口", "status": "pass", "detail": f"{args.opencode_host}:{args.opencode_port} 空闲"})
    else:
        checks.append({"name": "opencode", "status": "warn", "detail": "未启用（no-opencode）"})

    return checks, all_ok


def _install_signal_handlers(processes):
    def _handler(signum, frame):
        for p in processes:
            if p is None:
                continue
            if p.poll() is None:
                p.terminate()
        raise KeyboardInterrupt()

    signal.signal(signal.SIGINT, _handler)
    signal.signal(signal.SIGTERM, _handler)


def parse_args():
    p = argparse.ArgumentParser(description="Run python_agent with local opencode + startup 自动检查")
    p.add_argument("-p", "--project", dest="project_dir", default=os.getcwd(), help="仓库路径")
    p.add_argument("--opencode-bin", default="opencode", help="opencode 可执行文件名")
    p.add_argument("--opencode-version", default="auto", help="opencode 版本约束；auto 会优先复用现有版本并兜底 latest")
    p.add_argument("--opencode-host", default="127.0.0.1")
    p.add_argument("--opencode-port", type=int, default=4096)
    p.add_argument("--copilot-base", default="http://127.0.0.1:4141/v1", help="copilot proxy/v1 地址")
    p.add_argument("--python", default=None, help="用于启动 agent/tui 的 Python 解释器；默认优先使用项目 .venv")
    p.add_argument("--agent-entry", default="python_agent/main.py", help="agent 主入口")
    p.add_argument("--state", default="agent_state.json")
    p.add_argument("--log", default="agent_run_log.jsonl")
    p.add_argument("--result", default="agent_result.json")
    p.add_argument("--strategy", default="auto")
    p.add_argument("--tool", default="calc")
    p.add_argument("--x-min", type=float, default=-1000.0)
    p.add_argument("--x-max", type=float, default=1000.0)
    p.add_argument("--max-evals", type=int, default=1200)
    p.add_argument("--initial-samples", type=int, default=80)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--batch", dest="batch_size", type=int, help=argparse.SUPPRESS)
    p.add_argument("--interval-top", type=int, default=8)
    p.add_argument("--grid-samples", type=int, default=80)
    p.add_argument("--llm-every", type=int, default=1)
    p.add_argument("--llm-top", type=int, default=3)
    p.add_argument("--llm-url", default=os.getenv("LLM_URL"))
    p.add_argument("--llm-model", default="gpt-5.4")
    p.add_argument("--llm-key", default=os.getenv("LLM_KEY", "_"))
    p.add_argument("--no-op", action="store_true", help="alias for --strategy hardcoded")
    p.add_argument("--adaptive-patience", dest="adaptive_patience", type=int, default=0)
    p.add_argument("--adaptive-explore-coef", dest="adaptive_explore_coef", type=float, default=1.4)
    p.add_argument("--adaptive-failure-penalty", dest="adaptive_failure_penalty", type=float, default=0.4)
    p.add_argument("--patience", type=int, default=20)
    p.add_argument("--improve-eps", dest="improve_eps", type=float, default=1e-8)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--force-resume", action="store_true")
    p.add_argument("--mcp-url", default=os.getenv("MCP_URL", "http://8.153.64.29:2333/"))
    p.add_argument("--mcp-session-hint", default=os.getenv("MCP_SESSION_HINT", "agent-session"))
    p.add_argument("--no-opencode", action="store_true", help="不启动 opencode（改为纯 python 直接运行）")
    p.add_argument("--skip-opencode-install", action="store_true", help="跳过 opencode 自动安装")
    p.add_argument("--skip-python-deps", action="store_true", help="跳过依赖自动安装")
    p.add_argument("--bootstrap-only", action="store_true", help="仅执行启动前检查与安装，不启动进程")
    p.add_argument("--debug-install", action="store_true", help="安装失败时输出 pip 日志")
    p.add_argument("--no-tui", action="store_true", help="不启动 TUI")
    p.add_argument("--tui-interval", type=float, default=1.0)
    p.add_argument("--tui-no-rich", action="store_true")
    p.add_argument("--opencode-ready-timeout", type=int, default=30)
    p.add_argument("--extra", default="", help="透传给 python_agent/main.py 的额外参数")
    return p.parse_args()


def main():
    args = parse_args()
    project_dir = os.path.abspath(args.project_dir)
    if not os.path.isdir(project_dir):
        raise RuntimeError(f"project 不存在: {project_dir}")
    args.python = _resolve_python(project_dir, args.python)

    print("[checklist] 启动前自检开始")
    checks, all_ok = _collect_checklist(args)
    _render_table_rows(checks)
    stats = {"pass": 0, "warn": 0, "fail": 0}
    for c in checks:
        stats[c["status"]] = stats.get(c["status"], 0) + 1
    print(f"[checklist] summary: pass={stats['pass']} warn={stats['warn']} fail={stats['fail']}")
    if not all_ok:
        raise RuntimeError("启动前检查失败：请先修复 FAIL 项后重试")

    if args.bootstrap_only:
        print("[checklist] bootstrap-only 完成，未启动进程")
        return

    opencode_proc = None
    serve_log = None
    serve_log_file = None
    agent_proc = None
    tui_proc = None

    need_opencode = not args.no_opencode
    serve_url = f"http://{args.opencode_host}:{args.opencode_port}"
    opencode_reuse = False

    try:
        if need_opencode:
            opencode_reuse = _check_tcp(args.opencode_host, args.opencode_port)
            opencode_path = shutil.which(args.opencode_bin)
            if opencode_path is None:
                if args.skip_opencode_install:
                    raise RuntimeError("no opencode 可执行文件且未启用自动安装")
                installed = _install_opencode_with_fallback(args.opencode_version, opencode_path)
                if installed is None:
                    raise RuntimeError(
                        "opencode 自动安装失败；请手工安装可用版本（例如 npm i -g opencode-ai@latest），或改用 --no-opencode"
                    )
                opencode_path = installed
            elif _need_reinstall(opencode_path, args.opencode_version):
                print("[warn] opencode 版本与目标不一致，尝试先进行版本对齐安装")
                if args.skip_opencode_install:
                    print("[warn] 已跳过 opencode 重装，继续复用现有版本")
                else:
                    installed = _install_opencode_with_fallback(args.opencode_version, opencode_path)
                    if installed is None:
                        print("[warn] opencode 安装失败，继续复用现有可执行文件运行")
                        opencode_path = shutil.which(args.opencode_bin) or opencode_path

            cfg_path = _write_opencode_config(args.copilot_base, args.llm_model)
            print(f"[run] opencode config: {cfg_path}")

            if opencode_reuse:
                print(f"[run] 检测到已存在服务，复用 opencode {serve_url}")
            else:
                serve_log = Path(project_dir) / "opencode_serve.log"
                serve_log_file = open(serve_log, "a", encoding="utf-8")
                opencode_proc = subprocess.Popen(
                    [opencode_path, "serve", "--hostname", args.opencode_host, "--port", str(args.opencode_port), "--print-logs"],
                    cwd=project_dir,
                    stdout=serve_log_file,
                    stderr=subprocess.STDOUT,
                )
                if not _wait_http(serve_url, timeout_sec=args.opencode_ready_timeout):
                    raise RuntimeError("opencode 服务未在预期时间内启动")

                print(f"[run] opencode service started: {serve_url} (pid={opencode_proc.pid})")

        agent_cmd = _build_agent_cmd(project_dir, args)
        print(f"[run] start agent: {' '.join(shlex.quote(x) for x in agent_cmd)}")
        agent_proc = subprocess.Popen(agent_cmd, cwd=project_dir)

        if not args.no_tui and os.path.exists(Path(project_dir) / "scripts/agent_tui.py"):
            tui_cmd = _build_tui_cmd(project_dir, args)
            print(f"[run] start tui: {' '.join(shlex.quote(x) for x in tui_cmd)}")
            tui_proc = subprocess.Popen(tui_cmd, cwd=project_dir)

        _install_signal_handlers([agent_proc, tui_proc, opencode_proc])
        agent_proc.wait()
        if agent_proc.returncode != 0:
            raise RuntimeError(f"agent 退出码异常: {agent_proc.returncode}")

    except KeyboardInterrupt:
        pass
    finally:
        if tui_proc is not None and tui_proc.poll() is None:
            tui_proc.terminate()
            try:
                tui_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                tui_proc.kill()
        if agent_proc is not None and agent_proc.poll() is None:
            agent_proc.terminate()
            try:
                agent_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                agent_proc.kill()
        if opencode_proc is not None and opencode_proc.poll() is None:
            opencode_proc.terminate()
            try:
                opencode_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                opencode_proc.kill()
        if serve_log_file is not None:
            serve_log_file.close()


if __name__ == "__main__":
    main()
