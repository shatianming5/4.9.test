# 1D 黑盒最大值 Agent 架构（Python）

## 目标
在 `calc(x)` 黑盒上寻找近似最大 `y`，避免并发暴力，采用“初始采样 + 代理拟合 + UCB 候选 + LLM 建议注入”的闭环。默认主流程是硬编码数学策略，LLM 负责提出补充点，不接管执行权。

## 分层结构

1. **CLI 层**
   - `python_agent/cli.py`
   - 负责参数解析、默认值、归一化和策略选择。

2. **状态与持久化层**
   - `python_agent/state/store.py`
   - 负责 `state/result` JSON 落盘、`log` JSONL 追加和 `resume` 合并。

3. **MCP 客户端层**
   - `python_agent/clients/mcp_client.py`
   - 封装 `initialize -> notifications/initialized -> tools/list -> tools/call`，并处理会话头和 5xx/503 重试。

4. **数值辅助层**
   - `python_agent/runtime/extract.py`
   - 从 MCP 返回中提取数值 `y`。
   - `python_agent/runtime/math.py`
   - 提供 clamp、排序、去重等基础运算。

5. **代理模型层**
   - `python_agent/surrogate/model.py`
   - 基于已有样本拟合代理模型，并提供 `predict(x)`。
   - `python_agent/surrogate/uncertainty.py`
   - 估计候选点不确定性 `sigma(x)`。

6. **策略层**
   - `python_agent/strategy/hardcoded.py`
   - 数学优先的默认策略：均匀初始采样、极值邻域扩展、网格补点、UCB 打分与停止判断。
   - `python_agent/strategy/adapters/*.py`
   - 对接 `optuna/ax/smac/nevergrad/skopt` 的 ask/tell 适配器；库缺失时自动回退到 hardcoded。

7. **LLM 建议层**
   - `python_agent/advisors/llm.py`
   - 调用本地 `4141` OpenAI 兼容接口，为当前轮返回 `x_suggestions`；失败时只记录原因，不打断闭环。

8. **编排层**
   - `python_agent/orchestrator/runner.py`
   - 负责初始化采样、候选融合、评估、状态更新、adaptive 切换、停止条件和最终结果写出。

9. **入口层**
   - `python_agent/main.py`
   - 装配配置和 `BlackBoxClient`，进入主循环。

10. **运行与观测层**
   - `scripts/run_with_opencode.py`
   - 启动前 checklist、依赖安装、可选 opencode 启动、agent/TUI 并发拉起。
   - `scripts/run_with_opencode.sh`
   - shell 包装入口。
   - `scripts/agent_tui.py`
   - 读取 `state/log/result`，用 Rich 或 plain 模式实时展示闭环状态。

## 注入点

- CLI 参数：统一经 `python_agent/cli.py` 归一化，约束数值范围和默认值。
- MCP 地址、会话 hint、工具名：传入 `BlackBoxClient`，限制在单个 endpoint 和单工具调用。
- LLM URL、API Key、Model：传入 `python_agent/advisors/llm.py`，只用于建议候选点。
- `state/log/result` 路径：由 `python_agent/state/store.py` 统一写入。
- `opencode` 命令与端口：由 `scripts/run_with_opencode.py` 显式参数化，避免命令拼接注入。

## 数据流

`CLI Args/Env -> RuntimeConfig.normalize() -> bootstrap_state() -> BlackBoxClient.init() -> initial sampling -> strategy generate + llm advice -> evaluate_at(x) -> log/state/result`
