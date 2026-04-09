# 自主闭环执行深度验收报告（最新版）

更新时间：2026-04-09（UTC+8）

## 结论先行

- Python 主链路已满足“非并发暴力、可自主演化优化”目标：**闭环持续执行、持久化可续跑、异常可恢复**均已验证。
- `--strategy auto` 会在启动时基于环境可用性决策（本环境通常优先 `optuna`）；`--strategy adaptive` 会在运行中基于收益/探索/失败率评分切换策略，并写入 `state.adaptive.transitions` 与 `state.adaptive.profiles`。
- `--resume` 与 `--force-resume` 已支持，续跑时 `evalsUsed` 不回退，历史 best 与状态能延续。

---

## 一、能力闭环确认

### 1. MCP 与适配层
- [x] 完成 `initialize -> notifications/initialized -> tools/list -> tools/call` 完整链路
- [x] `calc` 工具在启动时校验
- [x] 会话头 `Mcp-Session-Id` 处理正常
- [x] 协议审计通过（33/33）：`AUDIT_REPORT.md`
- [x] 黑盒异常（含 503）具备重试/退避

### 2. 搜索闭环与数学性
- [x] 初始采样 + surrogate 拟合 + 候选生成（非并发暴力）
- [x] UCB 评分与探索项（`pred + κσ`）驱动采样
- [x] 失败点记录而非直接中断，主循环可持续运行
- [x] stop 条件完整（`max_evals`、`patience`、`eps_x`、UCB 饱和）

### 3. 策略与可复现性
- [x] `hardcoded`、`auto`、`adaptive` 直接可用
- [x] 外部策略实现真实问答-反馈（ask/tell）：
  - `optuna`
  - `ax`
  - `smac`
  - `nevergrad`
  - `skopt`
- [x] `supported()` 缺失检测与 fallback 机制完整
- [x] 每次运行产生 `state/log/result`，可审计

### 4. 持续与恢复
- [x] `--resume` 读取历史点
- [x] `--force-resume` 在已停止任务上继续到更高预算
- [x] 停止原因与预算记录在 result 文件中可追溯

### 5. 观测与操作
- [x] `scripts/agent_tui.py` 支持 Rich + plain 两套视图
- [x] 实时看 `best/iter/evals/strategy/log_tail` 等核心指标
- [x] opencode 编排脚本可联动启动 agent 与 TUI

---

## 二、已执行验证（本地）

### A. 语法与环境
```bash
python3 -m py_compile $(rg --files -g '*.py' python_agent | tr '\n' ' ')
```

### B. 单策略闭环（闭环到 max_evals）
```bash
python python_agent/main.py --strategy hardcoded --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_hardcoded.json --log /tmp/verify_hardcoded.jsonl --result /tmp/verify_hardcoded_result.json
python python_agent/main.py --strategy optuna --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_optuna.json --log /tmp/verify_optuna.jsonl --result /tmp/verify_optuna_result.json
python python_agent/main.py --strategy ax --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_ax.json --log /tmp/verify_ax.jsonl --result /tmp/verify_ax_result.json
python python_agent/main.py --strategy smac --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_smac.json --log /tmp/verify_smac.jsonl --result /tmp/verify_smac_result.json
python python_agent/main.py --strategy nevergrad --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_nevergrad.json --log /tmp/verify_nevergrad.jsonl --result /tmp/verify_nevergrad_result.json
python python_agent/main.py --strategy skopt --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 20 --initial-samples 8 --batch 2 --state /tmp/verify_skopt.json --log /tmp/verify_skopt.jsonl --result /tmp/verify_skopt_result.json
```

### C. adaptive + resume
```bash
python python_agent/main.py --strategy adaptive --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 30 --initial-samples 6 --batch 2 --adaptive-patience 3 --improve-eps 1e-20 --state /tmp/verify_adaptive.json --log /tmp/verify_adaptive.jsonl --result /tmp/verify_adaptive_result.json
python python_agent/main.py --strategy adaptive --mcp-url "http://8.153.64.29:2333/" --tool calc --x-min -1000 --x-max 1000 --max-evals 40 --initial-samples 6 --batch 2 --adaptive-patience 3 --improve-eps 1e-20 --resume --force-resume --state /tmp/verify_adaptive.json --log /tmp/verify_adaptive.jsonl --result /tmp/verify_adaptive_result.json
```

---

## 三、当前可落地边界（当前不影响闭环正确性）
- [ ] TUI 视图增强（失败率曲线、采样来源分布、候选质量分布）
- [ ] 更细粒度网络异常分类（DNS/超时/服务降级）与告警策略
- [ ] 持续运行下更精细的速率与退避参数自适应

---

## 四、总结
- 核心结论：Python 版本代理框架“能跑、能续跑、能切换策略、能恢复、能审计”已达标，可作为 production 侧最小可用版本。
- JS 侧仅硬化主流程，外部优化器接入以 Python 为准。
