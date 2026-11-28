"""归因/专职 Agent 的工具构造（schema / lineage / cases / sql，全只读）。

§13 起把 4 个工具拆成 3 组，供专职 Agent 各自取用：
- 血缘归因 = lineage
- SQL 排查 = schema + sql
- 案例检索 = cases
`build_diagnose_tools` 保留，把 4 个工具合一（兼容单图版 diagnose）。
"""
from dataquality_agent.prompts import Tool
from dataquality_agent.rag.prefilter import prefilter
from dataquality_agent.rag.query import build_query
from dataquality_agent.tools.sql import SafeSQL


def build_schema_tool(adapter) -> Tool:
    """schema 工具：查某张表的列名与类型（DESCRIBE）。"""
    return Tool(name="schema", description="Query a table's column names and types (DESCRIBE); check schema to confirm column names before writing SQL",
                parameters={"type": "object", "properties": {"table": {"type": "string"}}, "required": ["table"]},
                func=lambda args: str(adapter.describe_table(args["table"])))


def build_lineage_tool(lineage) -> Tool:
    """lineage 工具：查某张表的上游血缘。"""
    return Tool(name="lineage", description="Query a table's upstream lineage (which upstream tables it depends on)",
                parameters={"type": "object", "properties": {"table": {"type": "string"}}, "required": ["table"]},
                func=lambda args: str(lineage.upstream(args["table"])))


def build_sql_tool(adapter, sql_whitelist=None) -> Tool:
    """sql 工具：执行只读诊断 SQL（仅 SELECT），护栏走 SafeSQL。"""
    whitelist = sql_whitelist or set(adapter.list_tables())
    safe_sql = SafeSQL(adapter, whitelist)
    return Tool(name="sql", description="Run a read-only diagnostic SQL (SELECT only)",
                parameters={"type": "object", "properties": {"sql": {"type": "string"}}, "required": ["sql"]},
                func=lambda args: str(safe_sql.run(args["sql"])))


def build_cases_tool(retriever, tracer=None, anomaly=None, lineage=None) -> Tool:
    """cases 工具：在历史案例库检索相似案例；命中 ID 累积在 tool.matched_case_ids（防模型自述幻觉）。

    anomaly 传入时，用 build_query(anomaly) 构造结构化 CaseQuery 走完整链路（prefilter 硬过滤
    + candidate_ids 掩码 + 原始 cosine 拒识）；未传时退化为裸 str（兼容让 LLM 自由写 query 的路径）。
    """
    matched_case_ids: list[str] = []

    def cases_func(args: dict) -> str:
        def _retrieve():
            if anomaly is not None:
                q = build_query(anomaly, text=args["query"])
                candidate_ids, tier = prefilter(retriever.docs, q, lineage, min_candidates=3)
                return retriever.search(q, k=3, candidate_ids=candidate_ids, min_raw_sim=0.0, filtered_by=tier)
            return retriever.search(args["query"], k=3)

        if tracer is not None:
            with tracer.span("retrieve", input=args["query"]):
                results = _retrieve()
        else:
            results = _retrieve()
        for r in results:
            if r.id not in matched_case_ids:
                matched_case_ids.append(r.id)
        return str(results)

    cases_tool = Tool(name="cases", description="Retrieve similar anomaly cases from the historical case store (returns case root cause + remediation)",
                      parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
                      func=cases_func)
    cases_tool.matched_case_ids = matched_case_ids
    return cases_tool


def build_lineage_tools(lineage) -> list[Tool]:
    """血缘归因专职 Agent 的工具集。"""
    return [build_lineage_tool(lineage)]


def build_sql_tools(adapter, sql_whitelist=None) -> list[Tool]:
    """SQL 排查专职 Agent 的工具集（schema + sql）。"""
    return [build_schema_tool(adapter), build_sql_tool(adapter, sql_whitelist)]


def build_cases_tools(retriever, tracer=None) -> list[Tool]:
    """案例检索专职 Agent 的工具集。"""
    return [build_cases_tool(retriever, tracer)]


def build_diagnose_tools(adapter, lineage, retriever, sql_whitelist=None, tracer=None) -> list[Tool]:
    """构造归因 Agent 的 4 工具合一：schema / lineage / cases / sql（只读）。

    sql 的只读护栏走 SafeSQL；表白名单缺省 = 当前数仓的全部表（从 adapter.list_tables() 派生）。
    tracer 用于给 cases 里的 RAG 检索埋 span（步骤级 Trace）。
    """
    return [
        build_schema_tool(adapter),
        build_lineage_tool(lineage),
        build_cases_tool(retriever, tracer, lineage=lineage),
        build_sql_tool(adapter, sql_whitelist),
    ]
