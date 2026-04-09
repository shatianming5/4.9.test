# Final Check List（最新版）— MCP 黑盒最大值任务

更新时间：2026-04-09（UTC+8）

## 交付范围
- 目标：在 `calc(x)` 黑盒 MCP 上，采用**非并发暴力、数学化闭环**寻找最大 `y`，并保证可持续运行、可恢复、可观测。
- 结论：Python 分支已形成完整自闭环；关键验证在公网 MCP 环境下完成。

---

## 0) 代码级交付清单

- `python_agent/main.py`
  - 入口启动与配置解析。
- `python_agent/cli.py`
  - 完整参数体系（strategy/adaptive/resume/llm/opencode）。
- `python_agent/clients/mcp_client.py`
  - MCP 会话管理（initialize、initialized、tools/list、tools/call）
  - HTTP 503/5xx 重试与退避（最大重试 8 次）
- `python_agent/orchestrator/runner.py`
  - 闭环主流程、停止判断、adaptive 切换与状态记录
- `python_agent/state/store.py`
  - state/log/result 三类持久化；resume 与 force-resume 合并逻辑
- `python_agent/surrogate/model.py`
  - 代理模型拟合与预测
- `python_agent/surrogate/uncertainty.py`
  - 不确定性估计与候选采样加权
- `python_agent/runtime/extract.py`
  - MCP 调用返回值解析，统一提取 y 与错误信息
- `python_agent/advisors/llm.py`
  - LLM 建议注入（固定参与主循环；若 LLM 失败则自动降级到硬编码候选）
- `python_agent/strategy/adapters/*.py`
  - hardcoded/optuna/ax/smac/nevergrad/skopt 的真实 ask/tell 桥接实现
- `python_agent/strategy/hardcoded.py`
  - 主导数学策略：初始采样 + 代理拟合 + 候选生成
- `scripts/agent_tui.py`
  - Rich/Plain 双路径监控界面
- `scripts/run_with_opencode.py`
  - 运行 python_agent 的编排器（含 TUI，opencode 自动版本兜底）
- `scripts/run_with_opencode.sh`
  - shell 启动脚本（本地编排）

---

## 1) 核心能力验收

### 1.1 MCP 会话与调用
- [x] 初始化链路完整：`initialize -> notifications/initialized -> tools/list -> tools/call`
- [x] 工具存在性检查：启动时对 `calc` 校验
- [x] 会话约束兼容：`Mcp-Session-Id` 注入与回传
- [x] 协议边界已通过审计：`AUDIT_REPORT.md`（33/33）
- [x] 异常恢复：HTTP 503 自动退避重试

### 1.2 数学化优化闭环（非并发暴力）
- [x] 均匀初始采样（可配置）
- [x] 代理模型 + UCB 评分（`pred + κσ`）
- [x] 失败容错：单点错误不打断主循环
- [x] 停止条件齐全：`max_evals`、`patience`、`eps_x`、UCB 饱和
- [x] 可持续执行：`while` 主循环 + 持续预算更新（`evalsUsed`）

### 1.3 持久化与恢复
- [x] state/log/result 三文件落盘
- [x] `--resume` 与 `--force-resume` 可续跑
- [x] 续跑时保持历史最佳值与计数不回退

### 1.4 可观测性（TUI）
- [x] 实时展示：`evalsUsed`、`iterations`、`best.x`、`best.y`、当前 strategy、最近日志
- [x] 数据源一致：TUI 直接读 state/log/result
- [ ] 待加强：失败率趋势线、采样来源占比、best 曲线/动图（不影响闭环可用性）

### 1.5 外部编排
- [x] opencode 启动路径可用（`run_with_opencode.py/.sh`，默认 `auto/latest` 兜底）
- [x] 可一键运行 python_agent + TUI 的组合流程

---

## 2) Strategy 可运行性（Python 主链路）

- [x] `hardcoded`：完整闭环，默认数学主路线径
- [x] `auto`：按可用性降级/回退（当前环境通常优先 `optuna`）
- [x] `adaptive`：运行期动态切换策略并持久化 `state.adaptive.transitions` 与 `state.adaptive.profiles`
- [x] `optuna`：真实 ask/tell（`_build_study/sync_history/generate/on_result`）
- [x] `ax`：真实 ask/tell（`AxClient` 接口）
- [x] `smac`：真实 ask/tell（`Scenario + BlackBoxFacade`）
- [x] `nevergrad`：真实 ask/tell（`ask/tell`）
- [x] `skopt`：真实 ask/tell（`Optimizer.ask/tell`）

### 2.1 兼容说明
- [x] `supported()` 在库缺失时优雅降级，回退到 hardcoded
- [x] 当前环境下按依赖可用性启用；缺失库会在启动检查中尝试自动安装，否则继续回退到 hardcoded

---

## 3) 最新运行验证（可复现）

### 3.1 运行前置
```bash
(. .venv/bin/activate)
python3 -m py_compile $(rg --files -g '*.py' python_agent | tr '\n' ' ')
python3 scripts/run_with_opencode.py --project "$(pwd)" --bootstrap-only
```

### 3.2 预检与自动安装的关键校验
- `bootstrap-only` 命令要求：
  - 无 FAIL 时返回码为 0；
  - WARN 允许存在（如 MCP 短期不可达、可选依赖未安装）；
  - 缺失关键项（策略显式依赖、Python 解释器错误）会直接失败。
- 需要强制离线场景可用：
  - `--skip-python-deps`
  - `--skip-opencode-install`
  - `--no-opencode`

### 3.3 单策略（闭环到 max_evals）
```bash
python python_agent/main.py --strategy hardcoded --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_hardcoded.json --log /tmp/final_hardcoded.jsonl --result /tmp/final_hardcoded_result.json
python python_agent/main.py --strategy auto --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_auto.json --log /tmp/final_auto.jsonl --result /tmp/final_auto_result.json
python python_agent/main.py --strategy ax --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_ax.json --log /tmp/final_ax.jsonl --result /tmp/final_ax_result.json
python python_agent/main.py --strategy optuna --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_optuna.json --log /tmp/final_optuna.jsonl --result /tmp/final_optuna_result.json
python python_agent/main.py --strategy smac --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_smac.json --log /tmp/final_smac.jsonl --result /tmp/final_smac_result.json
python python_agent/main.py --strategy nevergrad --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_nevergrad.json --log /tmp/final_nevergrad.jsonl --result /tmp/final_nevergrad_result.json
python python_agent/main.py --strategy skopt --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/final_skopt.json --log /tmp/final_skopt.jsonl --result /tmp/final_skopt_result.json
```

### 3.4 adaptive + resume
```bash
python python_agent/main.py --strategy adaptive --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 30 --initial-samples 6 --batch 2 --adaptive-patience 3 --improve-eps 1e-20 --state /tmp/final_adaptive.json --log /tmp/final_adaptive.jsonl --result /tmp/final_adaptive_result.json

python python_agent/main.py --strategy adaptive --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 40 --initial-samples 6 --batch 2 --adaptive-patience 3 --improve-eps 1e-20 --resume --force-resume --state /tmp/final_adaptive.json --log /tmp/final_adaptive.jsonl --result /tmp/final_adaptive_result.json
```

### 3.5 结果口径（本地样本）
- 单次验证中各策略都已出现 `stopped=max_evals_reached(...)`
- 可复核文件：`agent_state.json`、`agent_result.json`、`agent_run_log.jsonl`（仓库中当前产物已可读）

---

## 4) 风险与待办（非阻断）
- [ ] TUI 视图增强（best 走势、失败率趋势、来源分布）
- [ ] HTTP 错误分类告警（可恢复/不可恢复）
- [ ] 长链路连接抖动下更细化网络恢复策略

---

## 5) 一句话结论
- Python 路径已具备自主闭环搜索、持久化、续跑、adaptive 切换、真实 ask/tell 外部优化器（ax/smac/nevergrad/skopt/optuna）能力，满足“非并发暴力”任务目标并可直接 run。
