# 数仓分析型 Data Agent 技术方案设计

> NL → 数据洞察(Natural Language → Insight)
> 版本 v0.1 · 2026

---

## 0. TL;DR

一句话:**这不是 prompt engineering 问题,是 grounding 工程问题。** 决定成败的不是模型多强,而是模型拿到的上下文有多准、口径是否唯一、能否在执行前被验证。

行业基线锚定:同一个模型在学术 benchmark(Spider 1.0)上能到 86%+,搬到模拟真实数仓的 Spider 2.0(3000+ 列、多方言、口径不统一)上断崖跌到个位数 ~ 40%。这条"性能悬崖"就是本方案存在的理由——所有设计都围绕**把高自由度的"裸 SQL 生成"降维成"在受控语义空间里做选择 + 验证"**。

核心设计原则(贯穿全文):

1. **语义层是 single source of truth**,不是可选项。
2. **双轨查询**:能用治理过的 metric 回答的,绝不让模型自由生成 SQL;只有 exploratory 需求才走受控的 SQL 生成路径。
3. **执行前必须可验证**:parse → schema check → dry-run → sandbox 执行 → 结果合理性,每一关都是闸门。
4. **闭环自修复**(generate → validate → execute → repair)比换更强的模型更能提升准确率。
5. **权限继承用户身份**,compile-time 强制,agent 永远不是超级账号。
6. **没有 eval set 不上线**:execution accuracy 回归是一切优化的前提。

---

## 1. 整体架构

```mermaid
flowchart TB
    User([用户自然语言提问])

    subgraph Agent["Agent 编排层 (LangGraph 状态机)"]
        direction TB
        Intent[意图分类 / 路由]
        Clarify[歧义澄清]
        Plan[查询规划]
        Gen[生成: metric-select 或 SQL]
        Repair[反思 / 修复]
    end

    subgraph Context["上下文 / Grounding 层"]
        direction TB
        SchemaR[Schema Linking 检索]
        ValueR[Value / Cell 检索]
        ExemplarR[Few-shot 范例检索]
        GlossaryR[术语 / 本体检索]
    end

    subgraph Semantic["语义层 (Source of Truth)"]
        direction TB
        Metrics[Metric / Dimension 定义]
        Entity[Entity / 关系 / Join]
        Ontology[本体 / 消歧 / Glossary]
    end

    subgraph Exec["验证 / 执行层"]
        direction TB
        Parse[静态校验: sqlglot parse + lint]
        DryRun[Dry-run / EXPLAIN]
        Sandbox[Sandbox 执行: LIMIT/timeout/cost]
        Sanity[结果合理性检查]
    end

    subgraph Gov["治理 / 可观测层"]
        direction TB
        RBAC[RBAC / ABAC / 行列级权限]
        Audit[Trace / Audit / 反馈采集]
    end

    MCP{{MCP 协议层}}
    WH[(数据仓库 / Lakehouse)]
    Out([洞察: 数据 + 解释 + 可视化])

    User --> Intent --> Clarify --> Plan --> Gen
    Plan -.调用.-> Context
    Context -.读取.-> Semantic
    Gen --> Parse --> DryRun --> Sandbox --> Sanity
    Sanity -- 失败 --> Repair --> Gen
    Sanity -- 成功 --> Out
    Exec <--> MCP <--> WH
    Semantic <--> MCP
    Gov -. 横切 .-> Agent
    Gov -. 横切 .-> Exec
    Out -.成功范例回写.-> ExemplarR
```

分层职责一句话总结:

| 层 | 职责 | 失败时的后果 |
|---|---|---|
| 语义层 | 定义 metric/dimension/entity,口径唯一 | metric drift,同一问题不同答案 |
| 本体/消歧层 | 业务术语 → 物理实体的映射,处理同名不同义 | schema linking 选错表 |
| 检索层 | 召回相关 schema / 范例 / 字面值 | 上下文噪声大,模型"猜" |
| Agent 编排层 | 多步推理 + 状态控制 + 修复 | 流程失控,无法 self-correct |
| 验证/执行层 | 执行前的安全闸门 | 跑出"看起来对但实际错"的结果 |
| MCP 协议层 | 数据源/工具的统一接口 | agent 与数据耦合,换栈成本高 |
| 治理/可观测层 | 权限 + 审计 + 调优依据 | 数据泄露 + 无法调优 |

---

## 2. 最关键的设计决策:双轨查询

不要让 LLM 对着 physical schema 自由写 SQL。真正的 fork 在这里:

```mermaid
flowchart TD
    Q[用户问题] --> C{意图分类}
    C -->|可由已定义 metric 回答| M[Metric 路径]
    C -->|需 ad-hoc 探查| S[SQL 路径]

    M --> M1[在语义层选择 metric + dimension + filter]
    M1 --> M2[语义层编译成确定性 SQL]
    M2 --> R[结果]

    S --> S1[语义层 grounding 下生成 SQL]
    S1 --> S2[强制验证 + 修复闭环]
    S2 --> R

    style M fill:#1a4d3a,color:#fff
    style S fill:#5a3a1a,color:#fff
```

**Metric 路径(优先,确定性)**:用户问"上季度 GMV 多少",模型不写 SQL,而是从语义层挑 `metric=gmv, time_grain=quarter, filter=last_quarter`,由语义层(MetricFlow / Cube / Wren MDL)编译成 SQL。同一问题永远同一计算——deterministic。口径、权限、缓存全部收敛到语义层一处。

**SQL 路径(兜底,exploratory)**:只有当问题超出预定义 metric(临时下钻、字段组合探查)时才走。即便走这条,SQL 也是对着**语义层暴露的逻辑模型**(model/view,而非裸物理表)生成,并强制走完整验证闭环。

路由的意义:把准确率最高、风险最低的那类问题(80% 的日常分析)全部锁进确定性路径,只把剩下的长尾交给概率性的 SQL 生成。这是把"性能悬崖"绕过去的工程手段。

---

## 3. 模块详细设计

### 3.1 语义层(Semantic Layer)

**地位**:整套系统的地基。它把"业务概念"和"物理表"解耦——模型只跟逻辑层打交道。

**核心抽象**(以 Wren MDL / dbt MetricFlow 通用概念为准):

- **Model / Entity**:逻辑表,包裹物理表,只暴露需要的列,可做预处理。`Customer`、`Order` 这类高层概念。
- **Metric**:标准化口径的指标。`gmv = sum(order_amount) where status not in ('refunded','cancelled')`——退款/汇率/口径一次定义,全局复用。
- **Dimension**:metric 的切片维度(time、region、category)。
- **Relationship**:model 间的 join 路径(外键关系),让模型不用猜怎么 join。
- **Calculated Field**:查询时计算的业务逻辑表达式。
- **Filter 语义**:把"上季度""欧洲区"这类自然语言时间/区域过滤,映射成确定的谓词。

**MDL 片段示例**(JSON,人类可读、Git-friendly):

```json
{
  "models": [
    {
      "name": "Order",
      "tableReference": { "schema": "dwd", "table": "dwd_order_detail" },
      "columns": [
        { "name": "order_id", "type": "varchar" },
        { "name": "customer_id", "type": "varchar" },
        { "name": "amount", "type": "decimal" },
        { "name": "status", "type": "varchar" },
        { "name": "created_at", "type": "timestamp" }
      ],
      "primaryKey": "order_id"
    }
  ],
  "relationships": [
    { "name": "OrderCustomer", "models": ["Order","Customer"],
      "joinType": "MANY_TO_ONE", "condition": "Order.customer_id = Customer.id" }
  ],
  "metrics": [
    {
      "name": "gmv",
      "displayName": "GMV(成交额)",
      "baseModel": "Order",
      "expression": "SUM(amount)",
      "filter": "status NOT IN ('refunded','cancelled')",
      "dimensions": ["created_at__quarter", "Customer.region", "Customer.tier"]
    }
  ]
}
```

**选型**(详见 §6):dbt 栈已有 → dbt Semantic Layer + MetricFlow;多 BI / 要独立于仓库 → Cube;要 agent-native + 多源 + 想直接复用 context primitive → Wren MDL。OSI 标准刚出 v1.0,可作为跨工具迁移的保险,但现阶段别依赖它做核心。

### 3.2 本体 / 消歧层(Ontology & Glossary)

text-to-SQL grounding 里最难的是**实体消歧**。"客户"到底是 `dim_customer` 还是 `dim_user`?"活跃"是哪个口径?这层专门解决。

**内容**:

- **Business Glossary**:业务术语 → 语义层 entity/metric 的显式映射,带同义词(synonym)。"客户/用户/买家" → `Customer`。
- **Entity Resolution 规则**:同名不同义的消歧(`account` 在财务域 vs 在风控域)。用域(domain/namespace)隔离。
- **关系本体**:实体间业务关系(不止 FK,还有"客户-所属销售-所属大区"这类业务链路)。
- **歧义检测**:当一个 NL 词能映射到多个 entity/metric 时,触发澄清(见 §3.4 Clarify 节点),而不是默默选第一个。

**实现**:轻量可以是结构化 YAML/JSON glossary + 向量检索(同义词召回);重一点接图谱(实体-关系存图,消歧时做子图检索)。起步建议前者,有规模后再上图。

### 3.3 检索 / 上下文层(Retrieval)

三类检索缺一不可,这层直接决定模型上下文质量:

**(a) Schema Linking 检索** — 从几千张表里召回与问题相关的少数表/列。
- 分层召回:DB → table → column,逐级缩小。
- 信号融合:列名/注释的 embedding 相似度 + 关键词匹配 + 历史共现。
- 中文场景 embedding 用 **BGE-zh**(你本地已在用),对中文表名/注释召回更准。
- 目标:把上下文从"几千列"压到"几十列",且 recall 不能掉(漏召回 = 必错)。

**(b) Value / Cell 检索** — 过滤条件里的字面值。问题里说"已退款",得知道 `status` 列里对应的实际枚举值是 `'refunded'` 还是 `'已退款'` 还是 `'R'`。
- 离线构建 value index:对低基数 categorical 列抽取 distinct values,建倒排 + embedding 索引。
- 高基数列(如商品名)用 MinHash LSH / 模糊匹配召回候选。
- 这步常被忽略,但 enterprise 场景里"字面值对不上"是错误的高频来源。

**(c) Few-shot 范例检索** — 召回相似历史 (NL, SQL) 对作为 in-context 范例。
- 向量库存 `(问题 embedding, 验证通过的 SQL, 用到的 metric/table)`。
- 成功执行的查询自动回写(见 §3.4 末节),形成正反馈——agent 越用越准。

**向量库选型**:中文 + 多模态以后扩展考虑 Milvus(成熟、规模化);轻量/嵌入式或与 lakehouse 贴近用 LanceDB;若直接用 WrenAI 则其内置 Qdrant(db_schema / table_descriptions collection)。

### 3.4 Agent 编排层(LangGraph 状态机)

为什么是状态机而不是裸 ReAct 链:data agent 需要在 validate/repair 节点做**强控制**(限制修复次数、强制澄清、卡 cost),graph + 显式 state 比自由链可控一个量级。

```mermaid
stateDiagram-v2
    [*] --> IntentClassify
    IntentClassify --> Clarify: 检测到歧义
    IntentClassify --> Retrieve: 意图明确
    Clarify --> Retrieve: 用户澄清后
    Retrieve --> Plan
    Plan --> Generate
    Generate --> StaticValidate
    StaticValidate --> Generate: parse/schema 失败 (n<max)
    StaticValidate --> DryRun: 通过
    DryRun --> Generate: EXPLAIN 失败 (n<max)
    DryRun --> Execute: 通过
    Execute --> SanityCheck
    SanityCheck --> Repair: 结果异常 (n<max)
    Repair --> Generate
    SanityCheck --> Summarize: 合理
    Generate --> Failed: 超过 max 重试
    Summarize --> StoreExemplar
    StoreExemplar --> [*]
    Failed --> [*]
```

**节点职责**:

- **IntentClassify**:分类(metric 可答 / 需 SQL / 闲聊 / 拒答),并路由双轨。
- **Clarify**:歧义时反问,**不猜**。歧义来源 = 本体层的多重映射 + 缺失的时间范围/口径。
- **Retrieve**:并行调 §3.3 三类检索 + 本体 glossary,组装上下文。
- **Plan**:拆解问题(需要哪些 metric/table,几步,是否要多查询)。
- **Generate**:metric 路径输出结构化 metric-select;SQL 路径输出针对逻辑模型的 SQL。
- **Validate / DryRun / Execute / Sanity**:见 §3.5。
- **Repair**:把**具体错误信息**(parse error / EXPLAIN 报错 / 结果异常描述)喂回模型重生成。修复闭环是准确率的主要来源之一。**必须 bounded**(如 max 3 次),否则烧 token 还可能死循环。
- **StoreExemplar**:成功的 (NL, SQL, 结果) 回写范例库。

**模型策略(分层路由)**:
- 规划 + SQL 生成 → 强模型(Claude 系列,结构化生成 + tool calling 稳)。
- 简单/高频/已命中缓存的查询 → 走缓存或小模型,控成本。
- 检索 embedding → 专用检索模型(中文 BGE-zh)。

### 3.5 验证 / 执行层(安全闸门)

agent 与数据之间的硬隔离。**任何 SQL 在落到仓库前必须过完所有闸门。**

1. **静态校验**:`sqlglot` parse → 语法合法性 + schema 一致性(引用的表/列真实存在)+ lint(禁全表扫描、禁 `SELECT *`、强制 LIMIT)。`sqlglot` 同时负责**方言 transpile**(逻辑 SQL → BigQuery/Snowflake/Doris 等目标方言),这是多源场景的关键。
2. **Dry-run / EXPLAIN**:不取数,验证可执行性 + 估算 cost。cost 超阈值直接拦或降级。
3. **Sandbox 执行**:强制 `LIMIT` + query timeout + 资源/cost guardrail。只读连接,DDL/DML 一律禁。
4. **结果合理性检查**:行数(0 行 or 爆量都可疑)、空值率、量级(GMV 突然差 3 个数量级)、类型。异常 → 触发 Repair 而非直接返回。

> 关键认知:enterprise text-to-SQL 的错误大多不是"SQL 跑不通",而是"跑通了但答案是错的"(plausible but wrong)。Sanity check + execution-based eval 就是防这个。

### 3.6 MCP 协议层

用 MCP 把数据源和工具标准化成统一接口,agent 与数据访问解耦。

- **暴露什么**:语义层工具(`list_metrics` / `query_metrics` / `get_dimensions`)+ SQL 执行工具(`validate_sql` / `execute_sql`)+ schema discovery 工具。
- **怎么接**:
  - dbt 栈 → 直接用 **dbt MCP server**(已有 8 个 toolset,覆盖 Semantic Layer / Discovery API / CLI / text-to-SQL / SQL 执行)。
  - WrenAI → Wren Engine 自带 MCP 接口,agent 通过它读 context、planned SQL。
  - 自建 → **FastMCP** 包一层语义层 + 执行层。
- **为什么值得**:MCP 现已标准化(JSON-RPC 2.0,Linux Foundation 治理),把 M 个 agent 框架 × N 个数据源的集成问题收敛成 M+N。换 agent 框架 / 换数据源都不动核心逻辑。

### 3.7 治理 / 可观测层(横切)

**权限治理(硬约束)**:
- agent **必须继承调用用户的数据权限**(row-level / column-level security),绝不能用一个超级账号绕过 ACL——否则就是数据泄露通道。
- 最佳实践:权限在语义层 / 执行层 **compile-time 强制**——未授权的意图直接编译失败(SQL 根本不生成、数据根本不读),而非执行后过滤。Wren 的 access rules、Colrows 式的 compile-time RBAC+ABAC 都是这个思路。

**可观测性**:
- 每条 query 全链路 trace:retrieval 命中了哪些 schema/范例、生成的 SQL、用到的 metric、执行结果、repair 次数、最终 latency/cost。
- Audit log:谁、何时、问了什么、跑了什么 SQL、读了哪些数据(审计 + 合规)。
- 反馈采集:用户对答案的 👍/👎 + 纠正,喂回 eval set 和范例库。

---

## 4. 数据 / 接口约定

**Agent State(LangGraph 流转的核心对象)**:

```python
class AgentState(TypedDict):
    question: str                      # 原始问题
    user_identity: UserContext         # 身份 → 权限继承
    intent: Literal["metric","sql","chitchat","refuse"]
    clarification: Optional[str]       # 需澄清时的反问
    retrieved: RetrievedContext        # schema/value/exemplar/glossary
    plan: QueryPlan
    generated: GeneratedQuery          # metric-select 或 SQL
    validation: ValidationResult       # parse/explain/sanity 结果
    result: Optional[QueryResult]
    repair_count: int                  # bounded,防死循环
    trace_id: str                      # 全链路可观测
```

**MCP 工具签名(示意)**:

```
query_metrics(metrics: list[str], dimensions: list[str],
              filters: list[Filter], identity: UserContext) -> ResultSet
validate_sql(sql: str, dialect: str) -> ValidationResult
execute_sql(sql: str, identity: UserContext,
            limit: int, timeout_s: int) -> ResultSet
```

---

## 5. 评估体系(别省掉这一环)

> 大多数自建 data agent 失败的真正原因:没有 eval set,凭感觉调,上线才发现准确率不够。

**基线感知**:用公开 benchmark 建立"难度坐标"——
- **BIRD**:大规模真实库,带 value/口径噪声,贴近生产。
- **Spider 2.0**(尤其 **spider2-dbt** 这个 repo-level、68 任务的轻量 setting):模拟企业数仓,是检验"抗悬崖能力"的标尺。

**真正要做的**:构建**你自己业务的 eval set**——几十到几百条真实问题 + 标准答案(gold SQL / gold 结果),覆盖 metric 路径和 SQL 路径、覆盖已知的歧义陷阱。

**核心指标**:
- **Execution Accuracy(EX)**:执行结果对不对,比 SQL 字面匹配可信得多(同一问题有多种正确 SQL)。
- 辅助:metric 选择准确率、schema linking recall、repair 命中率、平均 cost/latency。
- 自然语言答案质量:LLM-as-judge + 数值正确性双重校验。
- 进阶:可参考 formal-verification 类方法(如 SpotIt)发现"测试通过但其实错"的 case。

**回归纪律**:每次改 prompt / 改检索 / 换模型 / 改语义层,**全量跑 eval 回归**。没有这个,后面所有优化都是盲调。eval 进 CI,准确率掉了就卡发布。

---

## 6. 技术选型矩阵

| 组件 | 候选 | 推荐 / 取舍 |
|---|---|---|
| **语义层** | dbt SL(MetricFlow) / Cube / Wren MDL | 已用 dbt → dbt SL;要独立于仓库 / 多 BI → Cube;要 agent-native + 多源 + 复用 context primitive → **Wren MDL**(Rust+DataFusion,带 MCP) |
| **Agent 框架** | LangGraph / Pydantic AI / Wren SDK | **LangGraph**(显式状态机,validate/repair 强控制;与你 Flink job agent 选型一致,迁移成本低) |
| **检索向量库** | Milvus / LanceDB / Qdrant | 规模化中文 → Milvus;轻量/贴 lakehouse → LanceDB;用 WrenAI 则内置 Qdrant |
| **Embedding** | BGE-zh / 通用多语 | **BGE-zh**(中文表名/注释召回更准,你本地已部署) |
| **SQL 解析/方言** | sqlglot | **sqlglot**(parse + lint + transpile,无悬念) |
| **MCP** | dbt MCP server / Wren MCP / FastMCP 自建 | 跟语义层选型走;自建用 FastMCP 包一层 |
| **规划/生成模型** | Claude 系列 | 强模型做 plan + SQL;简单查询走缓存/小模型分层控本 |
| **起步基座** | WrenAI / Vanna / DB-GPT | 架构蓝本取 **WrenAI**(语义层前置 + agent primitive);Vanna 适合快速验证 RAG text-to-SQL;DB-GPT 重、组件多 |

---

## 7. 两种 Profile

**Mini / PoC Profile**(单仓库,验证闭环)
- 单数据源(PG / DuckDB / 单个 Doris 库)。
- 语义层:dbt SL 或 Wren MDL,先建 5~10 个核心 metric。
- LangGraph 跑通 generate→validate→execute→repair 最小闭环。
- 向量库 LanceDB / Qdrant,embedding BGE-zh。
- sqlglot 校验,FastMCP 包执行层。
- eval set ~50 条,跑通 EX 回归。
- 目标:证明双轨 + 验证闭环在你的数据上比裸 text-to-SQL 准。

**Production Profile**(多源,治理完整)
- 多数据源 + 方言 transpile。
- 完整 RBAC/ABAC,compile-time 权限,审计日志。
- 语义层 metric materialization(物化视图)控 cost——AI 高频查询直接打物化层,别每次扫原始数据(否则仓库账单爆炸)。
- 模型分层路由 + 缓存。
- 全链路 trace + 可观测 stack。
- eval 进 CI;新 metric / 新语义定义走 human-in-the-loop review。

---

## 8. 实施 Milestones

| # | 里程碑 | 交付 | 验收 |
|---|---|---|---|
| M1 | 语义层 + 本体底座 | 核心 metric/entity 的 MDL + glossary | metric 路径能确定性出数,口径唯一 |
| M2 | 检索层 | schema linking + value index + 范例库 | schema recall ≥ 阈值,字面值召回准 |
| M3 | Agent 闭环 | LangGraph: gen→validate→execute→repair | SQL 路径端到端跑通,repair 生效 |
| M4 | MCP + 治理 | MCP 工具 + RBAC + audit | 权限继承用户身份,越权编译失败 |
| M5 | Eval 体系 | 业务 eval set + EX 回归 + CI | 每次变更自动回归,基线可比 |
| M6 | 生产化 | materialization + 路由 + 可观测 + HITL | cost/latency 达标,新口径有 review |

---

## 9. 风险与权衡

- **语义层建模成本**:前期要把 metric/entity 建起来,投入不小。但这本就是数据团队该做的建模工作,且是绕过性能悬崖的唯一可靠手段——不能省。
- **SQL 路径的长尾**:再多验证也无法保证 exploratory SQL 100% 对。对策:这类结果显著标注"探查性、需人工复核",不进自动化决策链路。
- **检索 recall vs 上下文长度**:召回太少会漏、太多会引入噪声且涨 token。靠 eval 调平衡点,不靠拍脑袋。
- **修复闭环成本**:bounded retry 必须有硬上限,否则 token 烧穿。
- **口径演进**:业务口径会变,语义层要版本化(Git-friendly 的 MDL 正好),变更走 review + eval 回归。
- **OSI 标准未落地**:语义定义跨工具可移植性还在 roadmap,选型时预留迁移可能,但核心别押注未成熟标准。

---

## 附:与"数据工程型 agent"的边界

本方案面向**分析型**(NL → 洞察)。若是**数据工程型 agent**(Flink job 开发、ETL 编排),核心从"语义层 grounding"转向"代码生成 + 任务编排 + REST API/MCP 控制平面",评估方式(单测/集成测试 vs execution accuracy)也不同——是另一套设计。
