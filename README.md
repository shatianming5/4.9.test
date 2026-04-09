# MCP 黑盒最大值搜索 Agent（Python 主链路）

本仓库目标是：给定黑盒 MCP 工具 `calc(x)`，在区间 `[x_min, x_max]` 上寻找使输出 `y` 最大的 `x`，并且不使用高并发暴力扫描，而是走“采样-代理拟合-自适应采样”的数学闭环；支持断点恢复、可观测 TUI、策略切换与 LLM 建议器（LLM 失败时自动降级到硬编码候选，不会中断主循环）。

当前主链路统一使用 Python，`scripts/run_with_opencode.py` 为统一启动器（可选启动 opencode，并自动兜底到可用版本）。

审计快照时间：**2026-04-09 UTC+8**，见 `AUDIT_REPORT.md` 与 `docs/final_checklist.md`。

---

## MCP 接口约束（已验证）

黑盒 endpoint：`http://8.153.64.29:2333/`

- `Accept` 必须包含 `application/json, text/event-stream`，否则返回 `HTTP 406`。
- `initialize` 成功后返回 `Mcp-Session-Id`，后续请求建议复用。
- `initialize` 请求可不带 `sessionId` query，但后续非初始化请求需有效会话头。
- `tools/list` 在有效会话头下，`sessionId` query 可省略/可不匹配（已测）。
- `x` 的边界与异常：
  - `±1.7976931348623157e308` 可返回正常响应
  - `x=1e309`、`x=1.7976931348623158e308`、`x=NaN` 会触发错误
  - 非数值参数（`"1"`、`null`、`{}`、`[]`、缺参）返回 JSON-RPC `-32602`

---

## 代码与文件清单（可落地链路）

- [python_agent/main.py](/Users/shatianming/Downloads/4.9.test/python_agent/main.py)
  - 程序入口，构建 `BlackBoxClient` 并进入运行闭环。
- [python_agent/cli.py](/Users/shatianming/Downloads/4.9.test/python_agent/cli.py)
  - CLI 参数解析、默认值、规范化。
- [python_agent/clients/mcp_client.py](/Users/shatianming/Downloads/4.9.test/python_agent/clients/mcp_client.py)
  - MCP `initialize -> initialized -> tools/list -> tools/call` 封装，含重试和 `503/5xx` 退避。
- [python_agent/runtime/extract.py](/Users/shatianming/Downloads/4.9.test/python_agent/runtime/extract.py)
  - 解析 MCP 返回中的 `y`。
- [python_agent/runtime/math.py](/Users/shatianming/Downloads/4.9.test/python_agent/runtime/math.py)
  - 数值辅助与点排序/去重。
- [python_agent/surrogate/model.py](/Users/shatianming/Downloads/4.9.test/python_agent/surrogate/model.py)
  - 代理模型与预测函数。
- [python_agent/surrogate/uncertainty.py](/Users/shatianming/Downloads/4.9.test/python_agent/surrogate/uncertainty.py)
  - 不确定性估计。
- [python_agent/orchestrator/runner.py](/Users/shatianming/Downloads/4.9.test/python_agent/orchestrator/runner.py)
  - 主优化闭环（初始采样、候选生成、更新、停止、持久化）。
- [python_agent/state/store.py](/Users/shatianming/Downloads/4.9.test/python_agent/state/store.py)
  - `state/log/result` 的持久化和 resume。
- [python_agent/advisors/llm.py](/Users/shatianming/Downloads/4.9.test/python_agent/advisors/llm.py)
  - LLM 建议器（可失败降级，主循环不阻塞）。
- [python_agent/strategy/hardcoded.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/hardcoded.py)
  - 默认主策略（数学化 hardcoded）。
- [python_agent/strategy/adapters/hardcoded.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/hardcoded.py)
  - adapter 兼容层，确保回退行为。
- [python_agent/strategy/adapters/ax.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/ax.py)
- [python_agent/strategy/adapters/optuna.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/optuna.py)
- [python_agent/strategy/adapters/smac.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/smac.py)
- [python_agent/strategy/adapters/nevergrad.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/nevergrad.py)
- [python_agent/strategy/adapters/skopt.py](/Users/shatianming/Downloads/4.9.test/python_agent/strategy/adapters/skopt.py)
- [scripts/run_with_opencode.py](/Users/shatianming/Downloads/4.9.test/scripts/run_with_opencode.py)
  - 启动前自检、可选自动安装、opencode 挂载、agent 与 TUI 并发拉起。
- [scripts/run_with_opencode.sh](/Users/shatianming/Downloads/4.9.test/scripts/run_with_opencode.sh)
  - shell wrapper，透传参数。
- [scripts/agent_tui.py](/Users/shatianming/Downloads/4.9.test/scripts/agent_tui.py)
  - TUI 监控（rich/plain）。
- [mcp_audit.mjs](/Users/shatianming/Downloads/4.9.test/mcp_audit.mjs)
  - MCP 协议与边界约束离线检查脚本（保留审计用途）。

---

## 一、启动前 checklist 与自动安装（强烈建议）

说明：统一启动器默认优先使用项目内的 `.venv/bin/python`；如果没传 `--python`，不会再落到 Homebrew 系统 Python 的包安装限制。

先跑一次：

```bash
python3 scripts/run_with_opencode.py --project "$(pwd)" --bootstrap-only
```

该命令会自动执行的项（不启动进程）：

1. 检查 Python 可执行、主文件存在性、路径可写。
2. 执行参数/策略归一化。
3. 检测 MCP 可达性、LLM 代理可达性（用于 LLM advisor）。
4. 检测并可自动安装可选 Python 依赖：  
   `optuna` / `ax-platform` / `smac` / `nevergrad` / `scikit-optimize` / `ConfigSpace` / `rich`。
5. 检查 opencode 命令、版本约束（默认 `auto`）与端口状态。

返回项含状态：

- `PASS`：继续
- `WARN`：不阻塞启动（常见于可选依赖缺失）
- `FAIL`：阻塞启动

常用补充参数：

- `--skip-python-deps`：跳过自动安装；
- `--skip-opencode-install`：跳过 opencode 安装；
- `--bootstrap-only`：只检查不启动；
- `--no-opencode`：不启动 opencode（改为纯 python 直接运行，仍按完整主流程执行）；
- `--no-tui`：仅跑主任务，不开 TUI。

---

## 二、启动方式

### 1) 直接 Python 运行（无 opencode）

```bash
python3 python_agent/main.py \
  --mcp-url "http://8.153.64.29:2333/" \
  --mcp-session-hint agent-session \
  --tool calc \
  --x-min -1000 \
  --x-max 1000 \
  --max-evals 1200 \
  --initial-samples 120 \
  --batch 2 \
  --state agent_state.json \
  --log agent_run_log.jsonl \
  --result agent_result.json \
  --strategy auto
```

如果 MCP 环境不稳定，建议先降负载验证：

```bash
--max-evals 40 --resume --force-resume
```

### 2) opencode 编排启动（推荐，一键挂后台）

```bash
./scripts/run_with_opencode.sh -p "$(pwd)" -- \
  --strategy auto \
  --copilot-base http://127.0.0.1:4141/v1 \
  --mcp-url "http://8.153.64.29:2333/" \
  --mcp-session-hint agent-session \
  --state agent_state.json \
  --log agent_run_log.jsonl \
  --result agent_result.json
```

等价 Python 启动器：

```bash
python3 scripts/run_with_opencode.py \
  --project "$(pwd)" \
  --strategy auto \
  --copilot-base http://127.0.0.1:4141/v1 \
  --mcp-url "http://8.153.64.29:2333/" \
  --mcp-session-hint agent-session
```

默认会：

1. `bootstrap-only` 风格检查；
2. 自动安装并校验 `opencode`（默认 `auto`，必要时兜底 `opencode-ai@latest`）；
3. 若端口未占用，启动 `opencode serve`;
4. 并行拉起 agent + TUI。

若只想做校验不启动：

```bash
python3 scripts/run_with_opencode.py --project "$(pwd)" --bootstrap-only
```

### 3) 快速恢复（continue）

```bash
python3 python_agent/main.py \
  --resume --force-resume \
  --state agent_state.json \
  --result agent_result.json \
  --log agent_run_log.jsonl \
  --max-evals 1200
```

`--resume` 读取已存在 `state` 并继续采样；`--force-resume` 允许已结束任务继续追加预算。

---

## 三、TUI 与可观测性

```bash
python3 scripts/agent_tui.py \
  --state agent_state.json \
  --log agent_run_log.jsonl \
  --result agent_result.json \
  --interval 1.0
```

说明：

- 具备 Rich 模式（有 `rich` 依赖）和 plain 模式退化。
- 默认显示：
  - runId、evalsUsed、iterations、best(x,y)、策略、LLM 开关
  - 近期日志（最近 `phase/x/y/source/ok/durationMs`）与彩色字段（成功/失败、来源、LLM 状态）
  - LLM 参与统计：LLM 调用轮次、成功/失败、上轮状态、命中源点比例
  - result 快照
- 与主进程解耦读取文件，适合在同目录实时观察。

---

## 四、关键参数（精简速查）

### run_with_opencode.py（启动器）

参数 | 说明 | 默认
---|---|---
`--project/-p` | 项目目录 | 当前工作目录
`--strategy` | `hardcoded` / `auto` / `adaptive` / `optuna` / `ax` / `smac` / `nevergrad` / `skopt` | `auto`
`--tool` | MCP 工具名 | `calc`
`--x-min` `--x-max` | 搜索区间 | `-1000 / 1000`
`--max-evals` | 预算上限 | `1200`
`--initial-samples` | 初始采样点数 | `80`（按区间自动修正）
`--batch-size` | 每轮新点评估数量 | `2`
`--state` `--log` `--result` | 状态/日志/结果文件 | `agent_state.json` / `agent_run_log.jsonl` / `agent_result.json`
`--opencode-host` `--opencode-port` | opencode bind 地址 | `127.0.0.1:4096`
`--copilot-base` | 本地 LLM 反代 `v1` | `http://127.0.0.1:4141/v1`
`--opencode-version` | opencode 版本约束 | `auto`（优先复用当前版本，必要时兜底 `opencode-ai@latest`）
`--no-op` | 等价 `--strategy hardcoded` | `false`
`--no-opencode` | 不启动 opencode | `false`
`--bootstrap-only` | 仅做检查 | `false`
`--skip-python-deps` | 不自动装依赖 | `false`
`--skip-opencode-install` | 不自动装 opencode | `false`

### python_agent/main.py（核心参数）

参数 | 说明 | 默认
---|---|---
`--mcp-url` | MCP endpoint | `http://8.153.64.29:2333/`
`--mcp-session-hint` | 会话 hint | `agent-session`
`--tool` | MCP 调用工具名 | `calc`
`--llm-url` `--llm-key` `--llm-model` | LLM advisor 配置 | `http://127.0.0.1:4141/v1` / `_` / `gpt-5.4`
`--x-min` `--x-max` | 搜索区间 | `-1000 / 1000`
`--max-evals` | 总评估预算 | `1200`
`--initial-samples` | 初始样本数量 | `24`~`220` 自动裁剪
`--kappa` | UCB 探索系数 | `2.0`
`--patience` | 无提升轮次阈值 | `20`
`--improve-eps` | 改善阈值 | `1e-8`
`--eps-x` | 区间收敛阈值 | `span * 1e-4`
`--batch` | 每轮评估点数 | `2`
`--interval-top` | top 候选数比例 | `8`
`--grid-samples` | 网格补充候选 | `80`
`--timeout-ms` | MCP 超时 | `15000`
`--retries` | 每点调用重试 | `2`
`--llm-every` | LLM 触发周期 | `1`
`--llm-top` | LLM 建议注入数 | `3`
`--adaptive-patience` | 自适应策略切换窗口（仅 adaptive） | `~patience/2`
`--adaptive-explore-coef` | 自适应评分探索项 | `1.4`
`--adaptive-failure-penalty` | 失败惩罚项 | `0.4`
`--resume` | 恢复 state | `false`
`--force-resume` | 允许已停止任务继续 | `false`

---

## 五、输出文件与恢复机制

### state（`--state`）

主要字段：`points`、`evalsUsed`、`iterations`、`best`、`adaptive`、`config`、`stopped`。  
`resume` 模式会先读取已有 `state` 并继续写入，不会重置 `best`。

### log（`--log`）

JSONL 格式，每行一条评估记录，包含 `iter/x/y/ok/source/phase/durationMs`。

### result（`--result`）

运行结束落盘一次，含 `best/stop reason/evalsUsed/config` 等关键信息。

---

## 六、已完成清单与可执行检查

### 6.1 已完成功能（当前仓库状态）

1. MCP full 链路客户端：`initialize -> initialized -> tools/list -> tools/call`（Python 封装）。
2. 非并发暴力闭环：初始采样 + 代理模型 + 不确定性 + 候选打分 + 停止条件。
3. 断点恢复：`state` 持久化、`--resume/--force-resume`。
4. 多策略：`hardcoded/auto/adaptive/optuna/ax/smac/nevergrad/skopt`，缺失时自动回退。
5. 启动器：启动前 checklist + 自动安装 + opencode + TUI 并行拉起。
6. TUI：Rich/Plain 两种展示。

### 6.2 运行前“必须通过”项

```bash
python3 -m py_compile $(rg --files -g "*.py" python_agent | tr '\n' ' ')
python3 scripts/run_with_opencode.py --project "$(pwd)" --bootstrap-only
```

若上述返回码为 0 且 `bootstrap-only` 仅有 PASS/WARN（无 FAIL），再启动正式任务。

---

## 七、故障排查

### 1) `HTTP 503 Service Unavailable`

这是 MCP 端服务级失败，常见于 transient 503 或限流。建议：

1. 先复测：
   - `python3 scripts/run_with_opencode.py --project "$(pwd)" --bootstrap-only`；
   - 观察 checklist 的 MCP 可达项是否 `PASS`。
2. 缩小负载复测：
   - 降低 `--max-evals`、提高重试间隔（`--retries`）；
   - 必要时减少 `--llm-every`，降低 LLM 干预频率后复测。
3. 短时重试主链路（自动重试已内置，见 `MAX_HTTP_RETRIES=8`）。

### 2) opencode 版本/端口问题

- 端口被占用：脚本会给出 WARN 并复用当前服务；
- 版本不匹配：默认尝试自动对齐；若指定版本不可用，会继续兜底 `latest`；
- 跳过安装：用 `--skip-opencode-install`（如在离线环境）。

### 3) 策略依赖缺失导致回退

缺失可选策略依赖时会自动回退到 `hardcoded`，属于正常可运行行为；若想启用策略需装包：

```bash
python3 -m pip install optuna ax-platform smac nevergrad scikit-optimize ConfigSpace
```

---

## 八、启动后验证（最小闭环）

```bash
python3 python_agent/main.py --strategy hardcoded --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/hardcoded_state.json --log /tmp/hardcoded_log.jsonl --result /tmp/hardcoded_result.json
cat /tmp/hardcoded_result.json
python3 scripts/agent_tui.py --state /tmp/hardcoded_state.json --log /tmp/hardcoded_log.jsonl --result /tmp/hardcoded_result.json
```

---

## 九、历史补充说明

- `mcp_audit.mjs`、`mcp_http_adapter.mjs` 等历史产物可作为审计参考；主运行与部署以 Python 链路为准。
- MCP 与任务报告结果请优先看：`AUDIT_REPORT.md`、`audit_results.json`、`docs/final_checklist.md`、`docs/full_autonomy_check_report.md`。
