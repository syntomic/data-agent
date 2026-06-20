# 实现说明(Mini / PoC Profile)

本目录是 [`README.md`](./README.md) 设计方案的可运行实现,对应 README §7 的
**Mini / PoC Profile**:单数据源(DuckDB)、双轨查询、执行前验证闭环、权限继承、
execution-accuracy eval。

> 设计原则落地:**重依赖全部可选**。LangGraph / Anthropic / MCP / sentence-transformers
> 缺失时,核心闭环以确定性 fallback 运行(lexical 检索 + heuristic 选择器),
> 保证可离线、可测试、可进 CI。

---

## 快速开始

```bash
pip install -e .            # 仅核心依赖(duckdb/sqlglot/pydantic/pyyaml)
# 可选能力:pip install -e ".[all]"  或按需 .[agent] / .[llm] / .[mcp] / .[embeddings]

# 单次问答(默认确定性 heuristics;设了 ANTHROPIC_API_KEY 则用 Claude 选择器)
data-agent ask "2025年三季度各品类的成交额和订单数"

# 行级权限演示:analyst 只能看本大区
data-agent ask "各大区的GMV" --role analyst --attr region=EU

# 列出语义层 metric / 跑 eval 回归 / 交互式
data-agent metrics
data-agent eval            # 输出 Execution Accuracy,EX<阈值 退出码=1(可进 CI)
data-agent repl
```

未安装时也可直接 `PYTHONPATH=src python -m data_agent.cli ...`,`pytest` 跑全部测试。

---

## 设计 → 代码 映射

| README 章节 | 模块 | 说明 |
|---|---|---|
| §3.1 语义层 | `semantic/models.py`, `semantic/layer.py`, `semantic/compiler.py` | MDL(JSON)加载 + **确定性 metric→SQL 编译**(sqlglot AST,口径折叠进 `FILTER`,自动 join,跨方言 transpile) |
| §3.2 本体/消歧 | `ontology/glossary.py` | 术语+同义词映射,**最长匹配 span 抑制**,多映射 → 标记歧义触发澄清 |
| §3.3 检索 | `retrieval/` | (a) schema linking、(b) value/cell 检索(中文枚举映射)、(c) few-shot 范例 + 成功回写;embedding 可选,默认 lexical(中文 char n-gram) |
| §3.4 Agent 编排 | `agent/graph.py`, `agent/nodes.py`, `agent/heuristics.py`, `agent/llm*.py` | 显式状态机 runner + 等价 LangGraph `StateGraph`;意图路由、Clarify、Plan、Generate、**bounded Repair**、StoreExemplar |
| §3.5 验证/执行 | `validation/`, `execution/warehouse.py` | static(parse+lint+schema)→ dry-run(EXPLAIN+cost)→ sandbox(LIMIT+timeout)→ sanity(0行/空值率)四道闸门 |
| §3.6 MCP | `mcp/server.py` | FastMCP 暴露 `list_metrics`/`query_metrics`/`validate_sql`/`execute_sql`/`get_dimensions`(可选依赖) |
| §3.7 治理/可观测 | `governance/rbac.py`, `governance/audit.py` | **compile-time RBAC/ABAC**(行/列/表级)+ 全链路 trace + JSONL 审计 |
| §4 数据/接口约定 | `types.py` | `AgentState` / `UserContext` / `MetricSelect` / `ValidationResult` 等 pydantic 契约 |
| §5 评估体系 | `eval/harness.py`, `examples/eval/eval_set.json` | **Execution Accuracy**(结果集合相等 + 数值容差),覆盖 metric/RBAC/歧义/拒答 |

### 双轨查询(README §2)落地要点
- **Metric 路径(确定性)**:问题 → glossary 归一化的 `MetricSelect` → 语义层
  `MetricCompiler` 编译成唯一 SQL。同一问题永远同一 SQL,口径/join/权限收敛一处。
- **SQL 路径(探查兜底)**:仅 `明细/样例/看看` 等探查意图走;结果显式标注
  “探查性、需人工复核”,不进自动化决策。

### 权限继承(README §3.7)落地要点
- agent 继承调用 `UserContext`,**绝非超级账号**。
- **行级**:`analyst` 的 `region` 谓词在 **编译期** 注入 metric SQL 的 WHERE
  —— 越权数据根本不会被读取(非执行后过滤)。`examples/governance/access_policy.yaml`。
- **列/表级**:引用受限列/表即编译失败(`PermissionError`)。

---

## 与设计的差异 / PoC 边界

- **行级 RBAC 仅在 metric 路径强制**:metric 路径在编译期注入谓词;SQL 路径目前只做
  表/列级门禁,行级强制留待 Production Profile(README §9 已列为权衡)。
- **LLM 为可选增强**:metric 路径的 metric/dimension/filter 选择默认由确定性 heuristics
  完成(本身就是“在受控空间里做选择”);有 `ANTHROPIC_API_KEY` 时换 Claude 选择器,
  仍输出结构化选择交语义层编译,不让模型自由写 SQL。
- **检索为 lexical 默认**:装 `[embeddings]` 且能加载 BGE-zh 时自动切向量召回。
- **数据源 = DuckDB 单库**:换 BigQuery/Snowflake/Doris 只需替换 `execution/warehouse.py`
  + sqlglot transpile,上层不动(对应 Production Profile 的多源)。

---

## 测试

```bash
pytest -q          # 30+ 用例:语义编译 / 检索 / 验证闸门 / RBAC / 端到端 / eval 回归
```

`tests/test_eval.py` 把 EX 回归纳入测试 —— 对应 README §5「eval 进 CI,准确率掉了就卡发布」。
