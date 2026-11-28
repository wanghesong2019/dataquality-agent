"""数仓五层概览：分层归类 + 行数 + 血缘边（供 dashboard「数仓全景」拍）。"""
from dataquality_agent.data.lineage import Lineage

# DWS 层表名是历史名（无 dws_ 前缀），白名单归类；其余无前缀 = ODS 源表
_DWS_TABLES = {"daily_metrics", "seller_metrics", "category_metrics", "payment_summary"}


def _layer_of(name: str) -> str:
    """按命名规范归类表所属层：dwd_/dim_/ads_ 前缀 + DWS 白名单 + 其余 ODS。"""
    if name.startswith("dwd_"):
        return "dwd"
    if name.startswith("dim_"):
        return "dim"
    if name.startswith("ads_"):
        return "ads"
    if name in _DWS_TABLES:
        return "dws"
    return "ods"


def build_warehouse_overview(adapter, lineage=None) -> dict:
    """五层概览：{layers, tables, edges}，供 /warehouse 端点返回。

    - layers: {层名: [表名]}（表名按字典序，稳定）
    - tables: [{name, layer, rows}]（含行数）
    - edges: [[parent, child]]（血缘边，过滤到实际存在的表）
    - lineage: 血缘 provider（缺省内置 Lineage；生产可换 dbt/OpenLineage 实现）
    """
    tables = sorted(adapter.list_tables())
    layers = {"ods": [], "dwd": [], "dim": [], "dws": [], "ads": []}
    table_rows = []
    for name in tables:
        layer = _layer_of(name)
        layers[layer].append(name)
        table_rows.append({"name": name, "layer": layer, "rows": adapter.row_count(name)})
    provider = lineage or Lineage()
    edges = [(p, c) for (p, c) in provider.all_edges() if p in tables and c in tables]
    return {"layers": layers, "tables": table_rows, "edges": edges}
