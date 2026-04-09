# Python 分支 Final Checklist（MCP 黑盒 Agent）

更新时间：2026-04-09  
适用范围：仅覆盖 Python 分支，不覆盖 Node/JS 分支。  
覆盖文件：`python_agent/*`、`scripts/agent_tui.py`、`scripts/run_with_opencode.py`。

## 1. 判定口径

本清单统一使用 4 类状态：

| 状态 | 含义 |
|---|---|
| `已实现` | 代码路径存在，逻辑闭环在代码层面完整。 |
| `静态已验证` | 已通过 `--help`、`py_compile`、依赖探测、读代码交叉核对。 |
| `运行已验证` | 已在当前环境实际运行并得到可接受结果。 |
| `当前阻塞` | 代码可能已实现，但当前外部依赖或运行条件导致无法验证通过。 |

本轮已完成的静态/轻量验证：

- `python3 python_agent/main.py --help` 通过。
- `python3 scripts/run_with_opencode.py --help` 通过。
- `python3 scripts/agent_tui.py --help` 通过。
- `python3 -m py_compile` 覆盖 Python 主链路文件通过。
- `rich` 已安装，可进入 Rich 模式 TUI。
- Python `BlackBoxClient.init()` 当前对公网 MCP 的 live 检查失败，返回 `HTTP 503 Service Unavailable`。
- 当前目录下不存在 `agent_state.json`、`agent_run_log.jsonl`、`agent_result.json`，说明 Python 分支尚无本轮真实运行产物可供回放。

## 2. 当前总评

结论先行：

1. Python 分支的**代码闭环已经基本齐全**，包括 CLI、MCP client、采样 loop、状态持久化、resume、LLM advisor、TUI、opencode 启动器。
2. Python 分支里 **hardcoded 策略是主稳定路径**；`auto` 当前会选中 `optuna(auto)`；`ax/smac/nevergrad/skopt` 仍处于 fallback 级别。
3. 目前**不能把“可完整连接 MCP”标记为通过**，因为当前 live endpoint 对 Python 客户端返回 `503`，Node/curl 侧也出现过 `503`/`ECONNREFUSED`。
4. 目前**不能把“loop 已完成持续黑盒任务验证”标记为通过**，因为缺少一轮真实在线运行产物；但代码层已经具备持续执行、保存状态、恢复继续的机制。
5. TUI 的代码形态是可用的，但**只能做静态 UX 评估**，不能做运行级体验结论。

## 3. 功能与调用能力 Final Checklist

### 3.1 Python 主入口与配置

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| `python_agent/main.py` 主入口 | `静态已验证` | 可作为 Python agent 统一入口。 | `--help` 通过；`py_compile` 通过。 |
| `python_agent/cli.py` 参数解析 | `静态已验证` | 参数集完整，包含 `mcp`、`llm`、`strategy`、`resume`、持久化路径。 | `RuntimeConfig.normalize()` 完整；CLI 帮助正常。 |
| 默认配置归一化 | `已实现` | 非法区间、采样数、超时、策略名会被回退到安全默认值。 | `RuntimeConfig.normalize()` 已覆盖关键数值项。 |

### 3.2 MCP 链路与工具调用

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| `python_agent/clients/mcp_client.py` 握手链路 | `已实现` | 已实现 `initialize -> notifications/initialized -> tools/list -> tools/call`。 | `McpHttpAdapterClient.initialize/list_tools/call_tool` 完整。 |
| `BlackBoxClient.init()` 工具可用性校验 | `静态已验证` | 会在启动时校验目标 tool 是否存在。 | `init()` 会 `list_tools()` 并验证 `calc`。 |
| `BlackBoxClient.evaluate_at()` 单点评估 | `静态已验证` | 支持重试、耗时统计、数值提取、错误回传。 | `evaluate_at()` 逻辑完整；`extract_y()` 被调用。 |
| Python 分支当前可连通 MCP | `当前阻塞` | 当前不能标记为通过。 | live 检查结果：`RuntimeError('HTTP 503 Service Unavailable: ')`。 |
| Python 分支当前可真实调用 `calc` | `当前阻塞` | 代码已实现，但本轮无法在线验证。 | 因初始化阶段已被 `503` 阻塞，未进入 `tools/call`。 |

### 3.3 Loop 与持续执行能力

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| 初始均匀采样 | `静态已验证` | 支持 `initial_samples` 初始点生成。 | `_build_initial_xs()` 已实现。 |
| 代理模型拟合 | `静态已验证` | 使用 4 项多项式拟合，提供 `predict()` 与导数根候选。 | `python_agent/surrogate/model.py` 完整。 |
| 不确定性估计 | `静态已验证` | 基于邻域残差与采样稀疏性估计 `sigma`。 | `python_agent/surrogate/uncertainty.py` 完整。 |
| 候选点生成与打分 | `静态已验证` | hardcoded 路径支持 top 点、区间、驻点、中心、网格混合候选。 | `python_agent/strategy/hardcoded.py` 完整。 |
| 主迭代 loop | `静态已验证` | 已具备 `fit -> generate -> merge llm -> evaluate -> persist -> stop` 完整循环。 | `python_agent/orchestrator/runner.py` 完整。 |
| 停止条件 | `静态已验证` | 覆盖 `max_evals`、`patience`、局部间隔、UCB 饱和。 | `stopping_reason()` 已覆盖主要分支。 |
| 状态持久化 | `静态已验证` | 每轮写 JSONL，周期性保存 `state`，结束时保存 `result`。 | `python_agent/state/store.py` + runner 中写入调用。 |
| `resume` 恢复执行 | `静态已验证` | 已支持从旧 state 恢复点集、best、history、配置。 | `bootstrap_state()` 已实现合并恢复。 |
| 持续执行黑盒任务 | `当前阻塞` | 机制具备，但当前不能标记为运行通过。 | 无 live run 产物；MCP 当前不可用。 |
| 中断后继续完成同一任务 | `当前阻塞` | 恢复机制存在，但尚未拿到真实 `state -> resume -> result` 运行证据。 | 目录中无 `agent_state.json` 等运行产物。 |

### 3.4 策略与 adapter 现状

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| `hardcoded` | `静态已验证` | 当前最可信、最完整的 Python 策略。 | adapter 探测显示 `supported=True`。 |
| `auto` | `静态已验证` | 当前会选到 `optuna(auto)`。 | `get_strategy_adapter('auto')` 返回 `optuna(auto)`。 |
| `optuna` | `静态已验证` | 当前环境下依赖可用，具备 ask/tell 状态桥接。 | `supported=True`；`optuna.py` 含 `_build_study/generate/on_result`。 |
| `ax` | `静态已验证` | 当前不是可运行主路径，会退回 fallback。 | adapter 探测为 `ax(fallback)`。 |
| `smac` | `静态已验证` | 当前不是可运行主路径，会退回 fallback。 | adapter 探测为 `smac(fallback)`。 |
| `nevergrad` | `静态已验证` | 当前不是可运行主路径，会退回 fallback。 | adapter 探测为 `nevergrad(fallback)`。 |
| `skopt` | `静态已验证` | 当前不是可运行主路径，会退回 fallback。 | adapter 探测为 `skopt(fallback)`。 |
| adapter 状态文案一致性 | `当前阻塞` | 代码能力与 note 文案不完全一致。 | `optuna(auto)` 已可用，但 note 仍像“未激活 fallback”提示。 |

### 3.5 LLM 辅助路径

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| LLM advisor 存在且可降级 | `静态已验证` | 失败时返回 `ok=False` 并降级到硬编码候选。 | `call_llm_advisor()` 与失败兜底逻辑完整。 |
| LLM 输出约束 | `静态已验证` | 会解析 JSON、归一化为区间内有限数值、去重截断。 | `_parse_json_from_text()`、`_normalize()` 完整。 |
| LLM 失败兜底 | `静态已验证` | LLM 失败不应阻断主 loop。 | advisor 默认 `ok=False`，候选仍来自 model/hardcoded。 |
| LLM 路径运行通过 | `当前阻塞` | 本轮未验证。 | 当前未启动 4141 代理，也无 live run 产物。 |

## 4. TUI 用户体验评估（仅 Python）

### 4.1 当前能力

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| `scripts/agent_tui.py` CLI | `静态已验证` | 启动参数完整，支持 `state/log/result/interval/no-rich`。 | `--help` 通过。 |
| Rich 模式 | `静态已验证` | 当前环境已安装 `rich`，默认可进入 Rich Live 模式。 | `import rich` 成功。 |
| Plain 模式 | `已实现` | 即使缺少 `rich`，仍可退回明文刷新模式。 | `render_rich()` 失败会回落到 `render_plain()`。 |
| 状态显示内容 | `静态已验证` | 能显示 `runId/evals/iterations/best/stopped/strategy/x-range/latest logs/result`。 | 代码已覆盖主要运行字段。 |

### 4.2 UX 结论

当前 TUI 的静态用户体验结论如下：

- 优点：
  - 信息密度足够，关键字段都在首屏。
  - 有 Rich 与 plain 双模式，兼容性较好。
  - 能同时观察 `state`、`log`、`result` 三类产物，不依赖单一文件。
- 缺口：
  - 没有趋势图、预算进度条、best 改善曲线、错误聚合区。
  - 没有把 `strategy fallback`、`LLM on/off`、`adapter source` 做成显眼状态提示。
  - 没有针对长时间运行的健康信号，如“多久没提升”“最近错误频率”“最近重试次数”。
- 当前最终判定：
  - `静态已验证`，但不是 `运行已验证`。
  - 原因是当前没有 live run 产物，无法评估刷新流畅度、字段更新时序、长时间运行观感。

## 5. Python 启动链路（只看 Python）

| 项目 | 状态 | 当前结论 | 证据 |
|---|---|---|---|
| `scripts/run_with_opencode.py` CLI | `静态已验证` | 参数完整，支持 project、opencode、TUI、extra args。 | `--help` 通过。 |
| 启动 opencode 服务 | `已实现` | 会检查/安装 opencode，默认优先复用当前版本并兜底到 `latest`，写本地 config，启动 `serve`。 | `main()` 实现完整。 |
| 启动 Python agent | `已实现` | 会用 `python_agent/main.py` 作为默认 agent 入口。 | `_build_agent_cmd()` 明确指定 Python 入口。 |
| 并发拉起 TUI | `已实现` | 默认可与 agent 并行启动 TUI。 | `main()` 中 `tui_proc = subprocess.Popen(...)`。 |
| 完整 opencode 链路运行通过 | `当前阻塞` | 本轮未验证。 | 未启动 4141 代理；MCP 当前不可用。 |

## 6. 关键问题结论

### 6.1 现在这个 Python 分支“需要做到的功能”有哪些

当前 Python 分支已经覆盖以下目标功能：

- 从 MCP 初始化并调用黑盒工具 `calc(x)`。
- 进行一维黑盒最大值搜索，而不是全量并发暴力。
- 通过代理模型、不确定性和候选点打分推进循环。
- 支持 `state/log/result` 持久化。
- 支持 `resume`。
- 支持可选的 LLM 辅助建议。
- 支持本地 TUI 观察。
- 支持通过 `run_with_opencode.py` 启动 Python agent + TUI。

### 6.2 每个工具 / agent 现在是否能完整调用

当前回答必须拆开：

- Python 代码链路：**可以说“已实现且静态已验证”**。
- Python 对公网 MCP 的当前 live 调用：**不能说“已经通过”**。
- 原因：当前 live MCP 检查在 Python 侧返回 `HTTP 503 Service Unavailable`。

### 6.3 Python 分支现在能不能完整链接到 MCP

当前结论：**不能标通过，只能标“当前阻塞”**。

理由：

- `McpHttpAdapterClient` 代码完整。
- `BlackBoxClient` 代码完整。
- 但本轮 live 检查失败，当前外部端点不可作为通过证据。

### 6.4 这个 loop 能不能持续进行，并持续完成 MCP 黑盒任务

当前结论必须分两层：

- 代码层：**能**。  
  已有初始化、采样、拟合、选点、评估、停止、保存、恢复等完整机制。
- 运行层：**尚不能证明**。  
  因 MCP 当前不可用，且没有真实运行产物，所以不能把“持续完成黑盒任务”写成运行通过。

## 7. 当前最终 Checklist

### 7.1 可以勾选通过的项

- [x] Python CLI 主入口存在并可解析参数。
- [x] Python MCP client 实现完整握手与工具调用代码路径。
- [x] Python hardcoded 优化 loop 代码闭环完整。
- [x] `state/log/result` 持久化机制存在。
- [x] `resume` 恢复机制存在。
- [x] `auto` 策略当前会选到 `optuna(auto)`。
- [x] `hardcoded` 与 `optuna` 路径已静态确认可进入。
- [x] Python TUI 支持 Rich/Plain 双模式。
- [x] Python opencode 启动脚本 CLI 正常。

### 7.2 现在不能勾选通过的项

- [ ] Python 分支当前可稳定连接公网 MCP。
- [ ] Python 分支当前可完成一次真实 `calc(x)` 在线调用。
- [ ] Python loop 当前已完成一轮真实在线黑盒闭环。
- [ ] Python `resume` 已在真实运行中验证通过。
- [ ] Python TUI 已在真实运行流中验证体验。
- [ ] `ax/smac/nevergrad/skopt` 已作为真实可用策略通过验证。
- [ ] Python opencode + 4141 + MCP 全链路已运行验证通过。

## 8. 最小复验步骤（MCP 恢复后执行）

按以下顺序复验，才能把阻塞项逐个转成通过：

1. 活性复验  
   `python_agent.clients.mcp_client.BlackBoxClient.init()` 成功，`calc(7)` 返回数值 `y`。
2. 纯数学闭环复验  
   运行 `python3 python_agent/main.py --strategy hardcoded --max-evals 20 ...`，生成 `agent_state.json`、`agent_run_log.jsonl`、`agent_result.json`。
3. 恢复复验  
   基于上一步 `--resume` 再跑一次，确认 `evalsUsed`、`iterations`、`best` 连续增长。
4. TUI 复验  
   用已有产物启动 `python3 scripts/agent_tui.py ...`，确认首屏字段与日志滚动正常。
5. opencode 链路复验  
   运行 `python3 scripts/run_with_opencode.py ...`，确认 agent 与 TUI 可并行启动，且 Python 主流程不被外层脚本阻断。

## 9. 下一步建议

若下一步要继续推进 Python 分支，优先级建议如下：

1. 先恢复/替换可用 MCP 端点，否则所有“运行已验证”都无法闭环。
2. 产出一轮最小真实运行结果文件，再回填 TUI 与 resume 的运行级结论。
3. 修正 adapter note 文案，让 `optuna(auto)` 的对外描述与真实能力一致。
4. 若要把 Python 分支作为主交付链路，再补长时间运行指标：最近提升、错误率、重试次数、耗时分位数。
