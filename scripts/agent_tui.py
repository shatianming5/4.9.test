#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import time
from collections import Counter
from pathlib import Path


def _read_json(path):
    if not path or not Path(path).exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _read_jsonl(path, max_lines):
    if not path or not Path(path).exists():
        return []
    out = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f.readlines() if ln.strip()]
        for row in lines[-max_lines:]:
            try:
                out.append(json.loads(row))
            except Exception:
                continue
    except Exception:
        pass
    return out


def _safe_path(path):
    return str(path) if path else "-"


def _fmt(v, nd=6):
    if v is None:
        return "-"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return "nan"
        if abs(v) >= 1e6:
            return f"{v:.3e}"
        return f"{v:.{nd}g}"
    return str(v)


def _shorten(text, limit=48):
    value = str(text or "-")
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _collect_statistics(logs):
    totals = Counter()
    source_counts = Counter()
    llm_round = {}
    llm_model_counts = Counter()
    llm_source_rounds = set()

    for row in logs:
        phase = str(row.get("phase", ""))
        source = str(row.get("source", ""))
        totals[phase] += 1
        if source:
            source_counts[source] += 1
        if source == "llm" and row.get("iter") is not None:
            llm_source_rounds.add(row.get("iter"))

        advisor_model = row.get("advisorModel")
        if advisor_model:
            llm_model_counts[str(advisor_model)] += 1

        if phase == "acq":
            iter_no = row.get("iter")
            if iter_no is None:
                continue
            try:
                iter_key = int(iter_no)
            except Exception:
                continue
            advisor_ok = row.get("advisorOk")
            if isinstance(advisor_ok, bool):
                llm_round.setdefault(iter_no, {
                    "ok": advisor_ok,
                    "reason": row.get("advisorReason"),
                    "model": row.get("advisorModel"),
                    "iter": iter_key,
                })

    if llm_round:
        rounds = sorted(llm_round.values(), key=lambda item: item["iter"])
        last_round = rounds[-1]
        llm_ok = sum(1 for x in llm_round.values() if x["ok"])
        llm_fail = len(llm_round) - llm_ok
        last_ok = last_round["ok"]
        last_reason = last_round["reason"]
        last_model = last_round["model"]
        last_iter = last_round["iter"]
    else:
        llm_ok = 0
        llm_fail = 0
        last_ok = None
        last_reason = None
        last_model = None
        last_iter = None

    llm_effect = source_counts.get("llm", 0)
    llm_calls = llm_ok + llm_fail
    all_points = sum(source_counts.values())

    return {
        "total_points": len(logs),
        "phase_counts": dict(totals),
        "source_counts": dict(source_counts),
        "llm_calls": llm_calls,
        "llm_ok": llm_ok,
        "llm_fail": llm_fail,
        "llm_effect": llm_effect,
        "llm_source_rounds": len(llm_source_rounds),
        "llm_hit_ratio": (llm_effect / all_points * 100.0) if all_points else 0.0,
        "llm_last_ok": last_ok,
        "llm_last_reason": last_reason,
        "llm_last_model": last_model,
        "llm_last_iter": last_iter,
        "llm_primary_model": llm_model_counts.most_common(1)[0][0] if llm_model_counts else None,
    }


def _progress_text(current, total):
    if not total:
        return "n/a"
    rate = max(0.0, min(1.0, float(current) / float(total)))
    width = 24
    filled = int(rate * width)
    return f"{rate*100:.1f}% [{'#' * filled}{'.' * (width - filled)}]"


def _advisor_label(row):
    phase = str(row.get("phase", ""))
    reason = str(row.get("advisorReason", "") or "").strip().lower()
    advisor_ok = row.get("advisorOk")

    if phase == "init" or reason == "init":
        return "INIT"
    if reason == "skip":
        return "SKIP"
    if advisor_ok is True:
        return "OK"
    if advisor_ok is False:
        return "FAIL"
    return "-"


def render_plain(state_path, log_path, result_path, interval):
    while True:
        os.system("clear")
        state = _read_json(state_path)
        result = _read_json(result_path)
        logs = _read_jsonl(log_path, 20)
        stats = _collect_statistics(logs)

        if not state:
            print("[waiting state] start agent first")
            print(f"state={_safe_path(state_path)}")
            print(f"refresh={interval:.1f}s  ({time.strftime('%H:%M:%S')})")
            time.sleep(interval)
            continue

        cfg = state.get("config", {})
        best = state.get("best") or {}
        latest = logs[-1] if logs else {}

        evals = state.get("evalsUsed", 0)
        max_evals = cfg.get("maxEvals", 0)
        stalled = state.get("stopped")

        print("=== MCP Black-Box Optimizer TUI (Python) ===")
        print(f"state   : {_safe_path(state_path)}")
        print(f"log     : {_safe_path(log_path)}")
        print(f"result  : {_safe_path(result_path)}")
        print(f"runId   : {state.get('runId', '-')}")
        print(f"evals   : {evals}/{max_evals} {_progress_text(evals, max_evals)}")
        print(f"iter    : {state.get('iterations', '-')}")
        print(f"best    : x={_fmt(best.get('x'))} y={_fmt(best.get('y'))}")
        print(f"status  : {'stopped' if stalled else 'running'}")
        print(f"strategy: {cfg.get('strategy', '-')}")
        print(f"resolved: {cfg.get('strategyResolved', '-')}")
        print(f"llm     : enabled={cfg.get('llmEnabled', False)} cycle={cfg.get('llmEvery', '-')}")
        print(f"llm cfg : model={cfg.get('llmModel', '-')} url={cfg.get('llmUrl', '-')}")
        if stats["llm_calls"]:
            print(
                f"llm-use : calls={stats['llm_calls']} ok={stats['llm_ok']} fail={stats['llm_fail']} "
                f"ratio={stats['llm_hit_ratio']:.1f}% llm-source={stats['llm_effect']} rounds={stats['llm_source_rounds']}"
            )
            print(
                f"llm-last: iter={stats['llm_last_iter']} ok={stats['llm_last_ok']} "
                f"model={stats['llm_last_model'] or stats['llm_primary_model'] or '-'} "
                f"reason={_shorten(stats['llm_last_reason'] or '-', 96)}"
            )
        else:
            print("llm-use : waiting...")

        source_line = ", ".join(f"{k}:{v}" for k, v in sorted(stats["source_counts"].items(), key=lambda kv: (-kv[1], kv[0])) if v)
        print(f"sources : {source_line or '-'}")
        print(f"x-range : [{cfg.get('xMin', '-')}, {cfg.get('xMax', '-')}]")
        if latest:
            print(
                "latest  : "
                f"i={latest.get('iter', '-')}, phase={latest.get('phase', '-')}, ok={latest.get('ok', '-')}, "
                f"x={_fmt(latest.get('x'))}, y={_fmt(latest.get('y'))}, source={latest.get('source', '-')}, "
                f"advisorOk={latest.get('advisorOk', '-')}, advisorModel={latest.get('advisorModel', '-')}"
            )
        print("--- recent logs ---")
        for row in logs[-12:]:
            source = row.get("source", "-")
            llm_flag = ""
            if row.get("advisorOk") is True and row.get("phase") == "acq":
                llm_flag = "[LLM-OK]"
            elif row.get("advisorOk") is False and row.get("phase") == "acq":
                llm_flag = "[LLM-FAIL]"
            elif str(row.get("advisorReason", "") or "").strip().lower() == "skip":
                llm_flag = "[LLM-SKIP]"
            elif row.get("phase") == "init":
                llm_flag = "[INIT]"
            elif source == "llm":
                llm_flag = "[LLM-USED]"

            print(
                f"i={row.get('iter', '-'):<4} "
                f"phase={row.get('phase', '-'):<8} "
                f"ok={str(row.get('ok', '-')):<5} "
                f"x={_fmt(row.get('x'),4):<15} "
                f"y={_fmt(row.get('y'),6):<15} "
                f"source={source:<10} model={_shorten(row.get('advisorModel', '-'), 18):<18} {llm_flag}"
            )

        if result:
            print("--- result ---")
            print(json.dumps(result, ensure_ascii=False))
        print(f"refresh={interval:.1f}s  ({time.strftime('%H:%M:%S')})")
        time.sleep(interval)


def _source_color(source):
    if source == "llm":
        return "magenta"
    if source in {"hardcoded", "model", "ax", "optuna", "smac", "nevergrad", "skopt"}:
        return "blue"
    if source == "fallback":
        return "yellow"
    if source == "init":
        return "cyan"
    return "green"


def render_rich(state_path, log_path, result_path, interval):
    try:
        from rich.align import Align
        from rich.console import Console
        from rich.live import Live
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
    except Exception:
        return render_plain(state_path, log_path, result_path, interval)

    console = Console(force_terminal=True, color_system="truecolor")

    def build():
        state = _read_json(state_path)
        if not state:
            return Panel.fit("[yellow]Waiting for optimizer state...[/yellow]", title="BlackBox Optimizer")

        result = _read_json(result_path)
        logs = _read_jsonl(log_path, 80)
        cfg = state.get("config", {})
        best = state.get("best") or {}
        stats = _collect_statistics(logs)

        evals = state.get("evalsUsed", 0)
        max_evals = cfg.get("maxEvals", 0)
        stopped = state.get("stopped")

        overview = Table(show_header=False, box=None)
        overview.add_column("key", justify="right", ratio=1, style="bright_white")
        overview.add_column("value", justify="left", ratio=2)
        status_text = "[bold red]stopped[/bold red]" if stopped else "[bold green]running[/bold green]"
        overview.add_row("runId", f"{state.get('runId', '-')}")
        overview.add_row("status", status_text)
        overview.add_row("evalsUsed", f"[bold yellow]{evals}/{max_evals}[/bold yellow]")
        overview.add_row("progress", f"[cyan]{_progress_text(evals, max_evals)}[/cyan]")
        overview.add_row("iterations", f"{state.get('iterations', '-')}")
        overview.add_row("best.x", f"[bold green]{_fmt(best.get('x'))}[/]")
        overview.add_row("best.y", f"[bold green]{_fmt(best.get('y'))}[/]")
        overview.add_row("strategy", f"[bright_blue]{cfg.get('strategy', '-')}[/bright_blue]")
        overview.add_row("resolved", f"[bright_cyan]{cfg.get('strategyResolved', '-')}[/bright_cyan]")
        overview.add_row("llm", f"{'[bold green]enabled[/bold green]' if cfg.get('llmEnabled', False) else '[bold red]disabled[/bold red]'}")
        overview.add_row("llm cfg", _shorten(cfg.get("llmModel", "-"), 36))
        overview.add_row("llm cycle", f"every {cfg.get('llmEvery', '-')}")
        if stats["llm_calls"]:
            llm_ok = stats["llm_ok"]
            llm_fail = stats["llm_fail"]
            llm_color = "green" if llm_ok > 0 and llm_fail == 0 else ("yellow" if llm_ok > 0 else "red")
            llm_rate = (llm_ok / max(stats['llm_calls'], 1)) * 100.0
            overview.add_row(
                "llm use",
                f"calls={stats['llm_calls']} [{llm_color}]ok={llm_ok} fail={llm_fail}[/]",
            )
            overview.add_row("llm success", f"{llm_ok}/{stats['llm_calls']} ({llm_rate:.1f}%)")
            overview.add_row(
                "llm source",
                f"{stats['llm_effect']} points / {stats['llm_source_rounds']} rounds ({stats['llm_hit_ratio']:.1f}% hit ratio)",
            )
            overview.add_row("llm model", _shorten(stats["llm_last_model"] or stats["llm_primary_model"] or "-", 36))
            overview.add_row(
                "llm last",
                _shorten(
                    f"iter={stats['llm_last_iter']} ok={stats['llm_last_ok']} reason={stats['llm_last_reason'] or '-'}",
                    72,
                ),
            )
        else:
            overview.add_row("llm use", "waiting...")
            overview.add_row("llm source", "-")
            overview.add_row("llm model", "-")
            overview.add_row("llm last", "-")
        overview.add_row("x-range", f"[{cfg.get('xMin', '-')}, {cfg.get('xMax', '-')}]")
        overview.add_row("state", _safe_path(state_path))
        overview.add_row("log", _safe_path(log_path))
        overview.add_row("result", _safe_path(result_path))

        source_order = sorted(stats["source_counts"].items(), key=lambda kv: (-kv[1], kv[0]))
        source_parts = [f"{k}:{v}" for k, v in source_order]
        source_line = " | ".join(source_parts) if source_parts else "-"

        meta = Table(show_header=False, box=None)
        meta.add_column("key", style="bright_white", ratio=1)
        meta.add_column("value", ratio=4)
        meta.add_row("phase", f"{stats['phase_counts']}")
        meta.add_row("source", source_line)
        meta.add_row("state file", _safe_path(state_path))
        meta.add_row("stopped", f"{state.get('stopped', '-')}")
        if result:
            meta.add_row("result.best", f"{result.get('best', '-')}")
            meta.add_row("result.stopped", f"{result.get('stopped', '-')}")
        else:
            meta.add_row("result", "[dim]waiting...[/dim]")
        meta.add_row("refresh", f"{interval:.1f}s · {time.strftime('%H:%M:%S')}")

        log_table = Table(title="Latest Logs", show_header=True, expand=True)
        log_table.add_column("iter", width=6)
        log_table.add_column("phase", width=8)
        log_table.add_column("ok", width=5)
        log_table.add_column("source", width=11)
        log_table.add_column("x", width=13)
        log_table.add_column("y", width=13)
        log_table.add_column("llm", width=10)
        log_table.add_column("model", width=18)
        log_table.add_column("durationMs", width=10)

        for row in logs[-18:]:
            source = str(row.get("source", "-"))
            source_color = _source_color(source)
            ok = row.get("ok")
            if ok is True:
                ok_text = Text("Y", style="green")
            elif ok is False:
                ok_text = Text("N", style="red")
            else:
                ok_text = Text("-", style="yellow")

            advisor_ok = row.get("advisorOk")
            advisor_label = _advisor_label(row)
            if advisor_label == "OK":
                advisor_text = Text("OK", style="green")
            elif advisor_label == "FAIL":
                advisor_text = Text("FAIL", style="red")
            elif advisor_label == "SKIP":
                advisor_text = Text("SKIP", style="yellow")
            elif advisor_label == "INIT":
                advisor_text = Text("INIT", style="cyan")
            else:
                advisor_text = Text("-", style="yellow")

            log_table.add_row(
                Text(str(row.get("iter", "")), style="cyan"),
                Text(str(row.get("phase", ""))),
                ok_text,
                Text(str(source), style=source_color),
                Text(_fmt(row.get("x"), 6), style="white"),
                Text(_fmt(row.get("y"), 6), style="bright_green" if ok is True else "bright_red"),
                advisor_text,
                Text(_shorten(row.get("advisorModel", "-"), 18), style="magenta"),
                Text(_fmt(row.get("durationMs", "")), style="blue"),
            )

        footer_table = Table.grid(expand=True)
        footer_table.add_column(ratio=2)
        footer_table.add_column(ratio=1, justify="right")
        footer_table.add_row(
            f"[bright_white]source share[/bright_white]: {source_line}",
            f"[dim]llm-hit {stats['llm_hit_ratio']:.1f}% of all points[/dim]",
        )

        panel_body = Table.grid(expand=True)
        panel_body.add_row(Panel(overview, title="Overview", border_style="cyan", expand=True))
        panel_body.add_row(Panel(meta, title="Signals", border_style="magenta", expand=True))
        panel_body.add_row(log_table)
        panel_body.add_row(footer_table)

        return Panel(
            Align.center(panel_body),
            title="[bold cyan]BlackBox Optimizer[/bold cyan]",
            subtitle=f"refresh {interval:.1f}s",
            border_style="bright_blue",
        )

    with Live(build(), refresh_per_second=2, screen=True, console=console) as live:
        while True:
            live.update(build())
            time.sleep(interval)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", default="agent_state.json")
    parser.add_argument("--log", default="agent_run_log.jsonl")
    parser.add_argument("--result", default="agent_result.json")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--no-rich", action="store_true")
    args = parser.parse_args()

    if args.no_rich:
        render_plain(args.state, args.log, args.result, args.interval)
    else:
        render_rich(args.state, args.log, args.result, args.interval)


if __name__ == "__main__":
    main()
