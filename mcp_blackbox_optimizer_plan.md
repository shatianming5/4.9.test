# 黑盒 MCP 最大值搜索 Agent 完整计划（数学化非并发暴力）

## 0) 真实部署栈（硬编码数学闭环优先）
1. 以 `mcp_optimizer_agent.mjs` 作为**硬编码控制层**，不需要外部 LLM 即可独立完成循环寻优。
2. MCP 工具执行层保持本地实现：`mcp_http_adapter.mjs` + `McpHttpAdapterClient`。
3. 可选增强：若需要可再接入 `opencode@1.2.x + 127.0.0.1:4141` 做策略提示，但不作为必需依赖。

## 0.1) 为什么先抛弃并发暴力
1. 并发暴力在黑盒无梯度时会把预算浪费在低价值区域，难以验证采样质量。
2. self-driven 的目标是 `预算可控 + 可解释 + 逐步收敛`，而不是吞吐量最大化。
3. 采样-拟合-决策闭环比并发遍历对未知函数更鲁棒，对异常点也更容易做重试和置信修正。

## 0.2) 可选：opencode 1.2.x 部署约束
1. 如果需要 LLM 协同（非必需），则约定使用 `opencode@1.2.x`（如 1.2.13）避免跨版本行为漂移。
2. 该模式下模型路由固定到本地 proxy：
   - provider: `openai`
   - baseURL: `http://127.0.0.1:4141/v1`
   - model 示例：`github-copilot/gpt-5.4` 或你希望的 copilot 子模型
3. 先验配置建议写入 `~/.opencode/config.json`（若需要可切到独立目录再挂载）：
   ```json
   {
     "provider": "openai",
     "model": "github-copilot/gpt-5.4",
     "providers": {
       "openai": {
         "apiKey": "_",
         "baseURL": "http://127.0.0.1:4141/v1"
       }
     }
   }
   ```

## 0.3) 运行与部署（具体化）
1. 默认主链路（硬编码循环）：直接运行 optimizer（推荐）
   ```bash
   node mcp_optimizer_agent.mjs \
     --mcp-url "http://8.153.64.29:2333/" \
     --mcp-session-hint agent-session \
     --x-min -1000 \
     --x-max 1000 \
     --max-evals 1200 \
     --initial-samples 120 \
     --tool calc \
     --state agent_state.json \
     --log agent_run_log.jsonl \
     --result agent_result.json
   ```

2. 可选 LLM 组合链路（如需）
   1. `opencode` 版本固定与运行
   ```bash
   npm i -g opencode@1.2.13
   opencode --version
   ```
   2. 健康检查（确保本地 4141 反代存活）
   ```bash
   curl -sS http://127.0.0.1:4141/health || true
   ```
   3. 启动自驱动会话（示例）
   ```bash
   opencode run "你是优化器控制器：按闭环策略输出下一步要评估的 1~3 个 x 值 JSON。"
   ```
   4. 计划执行器与 MCP 连接（以 1 个长期进程运行）
      - `opencode` 负责采样策略决策与边界收敛策略输出
      - `mcp_optimizer_agent` 负责具体 `calc(x)` 调用、拟合、收敛判定、状态持久化

## 0.4) 审计结果（2026-04-09）

`node mcp_audit.mjs` 现状：

- 总体 `33/33` 通过。
- `Accept` 必须包含 `application/json, text/event-stream`；缺失会返回 `HTTP 406`。
- `initialize` 可以不带 `sessionId` 查询参数；但非初始化接口需有效 `Mcp-Session-Id`。
- `tools/list` 在有效会话 header 下可不带或带错 `sessionId` query。
- `x` 数值边界：
  - `x = ±Number.MAX_VALUE` 可返回 `y`。
  - 超过 f64 边界（如 `1e309`）和 `x=NaN` Token 均返回 `HTTP 415`。
  - 非数值参数返回 JSON-RPC `-32602`。

## 1) 目标与约束
1. 输入：黑盒 MCP 工具 `calc(x)`，返回标量 `y`。
2. 目标：在区间 `[x_min, x_max]` 内找到近似使 `y` 最大的 `x*`。
3. 不使用“高并发全量暴力搜索”。
4. 使用可解释的数学策略：采样 + 函数近似 + 自适应优化（强调样本效率）。
5. 需要自主运行、可中断恢复、可重复审计。

## 2) 整体方法：两阶段 Agent
1. **探索阶段（coarse global）**
   - 先做低成本全局采样建立初始形状。
   - 采样策略：分层拉丁超立方/等距分层 + 少量随机打散。
2. **聚焦阶段（model-driven refinement）**
   - 用采样点拟合代理模型（surrogate）。
   - 用代理模型的不确定性和置信上界指导下一批点。
   - 在“有提升潜力”的区间局部细化，不做遍历全区间暴力评估。

## 3) 推荐数学建模路线（1D 情况）
1. **代理模型候选**
   1. 第一层：加权三次样条（Cubic Spline）拟合当前样本 `f̂(x)`，平滑并便于局部极值搜索。
   2. 第二层：局部高斯核加权线性回归（LOESS）或多项式核回归用于局部不确定性估计。
2. **不确定性近似**
   1. 为每个采样点计算局部残差 `r_i = |y_i - f̂(x_i)|`。
   2. 在候选点构造方差估计 `σ̂²(x) = kNN 残差方差 + 采样稀疏性惩罚`，其中稀疏性惩罚由邻点距离倒数构造。
3. **采样决策规则（ACQ）**
   1. 使用 UCB：`a(x) = f̂(x) + κ * σ̂(x)`。
   2. 候选集合由两个来源组成  
      a) 代理模型峰值附近的若干点；  
      b) 不确定性高的稀疏区间中点。
   3. 每轮选择 top-K（一般 K=1~3）最大 ACQ 点并评估真实 `calc`。

## 4) 全局搜索+局部求精机制
1. 将 `[x_min, x_max]` 初始压成一个优先队列区间。
2. 每轮给每个区间计算“潜力上界”：`UB(interval) = max f̂ + κ*max σ̂`。
3. 取 UB 最大的 interval 细化：
   1. 在该区间端点和中点加上拟合函数的驻点候选（数值导数零点/拐点附近）。
   2. 取表现最好的两个点加新采样。
4. 如果区间长度 `< eps_x` 或潜力提升低于阈值则不再继续细化该区间。
5. 全局保持“探索-利用”平衡：每隔 `M` 轮插入 1 个随机点，防止局部陷阱。

## 5) 停止条件（hard stop + soft stop）
1. 达到总预算：`max_evals`（例如 1200）。
2. 连续 `patience` 次迭代，`best_y` 改善小于 `improve_eps`。
3. 当前候选 UB 与 `best_y` 差值在最优区间中持续 `< confidence_gap` 且区间长度小于 `eps_x`。

## 6) 代理误差修正
1. 对拟合不充分区域自动降阶/换核（避免过拟合）。
2. 若出现噪声突增点，降低该点权重并优先周边重采样。
3. 若出现单点异常值，可触发“重复评估保护”并取中位数。

## 7) 里程碑与执行脚本结构
1. `mcp_http_adapter.mjs` 保持不变，供统一会话管理与工具调用。
2. `mcp_optimizer_agent.mjs`（核心）：
   1. `BlackBoxClient`：封装 MCP 初始化与 `calc(x)` 调用。
   2. `Sampler`：负责采样策略（初始+新增）。
   3. `Surrogate`：拟合、计算 `f̂` 与 `σ̂`。
   4. `Acquisition`：计算 ACQ 分数和候选点。
   5. `Controller`：执行主循环与退出条件。
   6. `StateStore`：将 `x/y/fit/queue` 持久化到 JSON 以便中断恢复。
3. 输出：
   1. 终端实时打印每轮最优值。
   2. 最终写入 `--result` 指定文件：`best`, `evalsUsed`, `iterations`, `stopped`, `config`。

## 8) 推荐默认参数
1. 区间长度 `L = x_max - x_min`。
2. `initial_samples = max(30, ceil(0.002 * L))` 限定到 `[30, 200]`。
3. `max_evals = 1500`。
4. `kappa = 2.0`（平衡探索）。
5. `patience = 12`, `improve_eps = 1e-6 * max(1, |best_y|)`。
6. `eps_x = 1e-4 * L`。

## 9) 任务流程（可直接落地）
1. 初始化 MCP 会话。
2. 在 `[x_min, x_max]` 生成 `initial_samples` 并评估。
3. 拟合代理模型，进入迭代循环：
   1. 生成候选点。
   2. 计算 ACQ。
   3. 选择最优候选，调用 MCP 评估。
   4. 更新模型与区间优先队列。
   5. 更新最优值与停止条件。
4. 输出最终 `best_x, best_y`。

## 10) 日志与恢复
1. 每次查询后追加一行 JSONL：时间、x、y、来源轮次、当前 best。
2. 每 N 轮刷写快照文件 `state.json`（包含已评估样本和模型参数）。
3. 支持 `--resume state.json` 无缝继续。

## 11) 命令示例（目标不在并发暴力）
1. 运行（顺序主导，单线程）  
   ```bash
   node mcp_optimizer_agent.mjs --x-min -1000 --x-max 1000 --max-evals 1500 --seed 42 --tool calc --initial-samples 120
   ```
2. 继续执行  
   ```bash
   node mcp_optimizer_agent.mjs --resume state.json --max-evals 1500
   ```
3. 输出  
   ```bash
   cat agent_result.json
   ```

4. 并发基线对照（100w rand）
   ```bash
   ./mcp_100w_rand_scan.sh
   ```

## 12) 验收标准（你可直接验收）
1. `result.best.y` 在相同比例预算下显著超过全局等距 10w 暴力平均基线。
2. `result.evalsUsed` 远小于暴力方法总请求数。
3. 连续多轮复现（不同 `seed`）表现稳定。
4. 中断恢复后结果可追踪且连续无跳变。

## 13) Self-Driven 最小交付清单（对应本次部署）
1. `deploy_self_driven_agent.sh`
   - 校验 4141 通道。
   - 安装/调用 `opencode@1.2.x`。
   - 写入/校验 `~/.opencode/config.json` 的模型端点。
   - 传入统一参数启动 `mcp_optimizer_agent.mjs`。
2. `mcp_optimizer_agent.mjs`（核心）
   - 控制循环：初始化 -> 采样 -> 拟合 -> ACQ 选点 -> 调用 MCP -> 更新状态 -> 停止条件。
   - 接口：读写 `--state`、`--log`、`--result`，支持 `--resume`。
3. `SYSTEM` 监控
   - 周期打印 `best_y, best_x, evals, remaining_budget, gap_to_UCB`。
   - 运行异常（HTTP、会话失效、JSON 解析失败）自动降级到保守策略并记录告警。
