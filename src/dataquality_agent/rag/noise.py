"""合成噪声生成器 + 合成血缘 Provider（噪声放大评测的负样本源）。

为什么需要它：四层防噪的价值是「几十万条噪声下仍命中真相关」，但 Olist 只有 9 张表。若直接在这
9 张表上凑几万条噪声，抽屉原理会让每条正样本的 (table, column, type) 撞出几百条元数据全同的
假负样本，层2 预过滤无从区分——不是架构不行，是测试集造出了无法区分的克隆。

解法：按 n 扩展出跨业务域的虚拟多分层表（ods_*/dwd_*/dws_*/ads_*，marketing/finance/logistics
等域）+ 模拟血缘 DAG，让「跨业务域的无关表」在规模上真实存在。噪声只在虚拟表上生成，绝不落在
真实 schema 表名上，因此结构性不可能克隆真实正样本（正样本都住在真实表上）。

mode 语义：
- random：列名用合成 col_*，完全随机组合（测无关项抗干扰）。
- surface_similar：列名取自真实 schema 词表（如 order_id/price），与真实案例「表面相似」，
  但表名仍是虚拟表，仍保证不与正样本全同。
"""
from collections import OrderedDict

_DOMAINS = ["marketing", "finance", "logistics", "hr", "inventory", "sales", "support", "product"]
_LAYERS = ["ods", "dwd", "dws", "ads"]
_TYPES = ["duplicate", "orphan", "null_rate", "value_range", "freshness",
          "schema_drift", "amount_mismatch", "state_conflict"]
_ROOT_CAUSES = ["脏数据注入", "上游任务失败", "上游数据延迟", "schema变更", "ETL逻辑变更"]

# 对齐 prefilter._CLIFF_TYPES：L1 时序类异常 → cliff，其余 snapshot
_CLIFF_TYPES = {"volume", "freshness", "distribution", "lineage_break", "schema_drift"}


class SyntheticLineage:
    """合成血缘 Provider：对虚拟表回答模拟 DAG 的 upstream（dwd→ods、dws→dwd、ads→dws）。"""

    def __init__(self, dag: dict[str, list[str]]):
        self._dag = dag

    def upstream(self, table: str) -> list[str]:
        return self._dag.get(table, [])


def _synthesize_warehouse(n: int) -> tuple[list[dict], dict[str, list[str]]]:
    """按 n 扩展出足够多的虚拟表（n//10 + 1，保证每表最多 ~10 条噪声），并建模拟血缘 DAG。"""
    num_tables = max(len(_DOMAINS) * len(_LAYERS), n // 10 + 1)
    tables: list[dict] = []
    dag: dict[str, list[str]] = {}
    for i in range(num_tables):
        domain = _DOMAINS[i % len(_DOMAINS)]
        layer = _LAYERS[(i // len(_DOMAINS)) % len(_LAYERS)]
        run = i // (len(_DOMAINS) * len(_LAYERS))
        name = f"{layer}_{domain}" + (f"_{run}" if run else "")
        tables.append({"table": name, "columns": [f"col_{j}" for j in range(1 + (i % 5))]})
        # 血缘：dwd→ods、dws→dwd、ads→dws（同域、同 run）
        up_layer = {"dwd": "ods", "dws": "dwd", "ads": "dws"}.get(layer)
        if up_layer:
            dag[name] = [f"{up_layer}_{domain}" + (f"_{run}" if run else "")]
    return tables, dag


def generate_noise_cases(schema: dict, n: int, mode: str = "surface_similar") -> tuple[list[dict], SyntheticLineage]:
    """生成 n 条表面相似但不相关的负样本，返回 (cases, synthetic_lineage)。

    schema: {table: [columns]}，真实数仓 schema；仅取其列名词表（surface_similar 用），噪声表名
    只用虚拟表，故与真实正样本结构性不冲突。
    """
    column_vocab = list(OrderedDict.fromkeys(c for cols in schema.values() for c in cols))
    tables, dag = _synthesize_warehouse(n)
    lineage = SyntheticLineage(dag)

    cases: list[dict] = []
    for i in range(n):
        t = tables[i % len(tables)]
        if mode == "surface_similar" and column_vocab:
            col = column_vocab[i % len(column_vocab)]  # 真实列名词表 → 表面相似
        else:
            col = t["columns"][i % len(t["columns"])]
        typ = _TYPES[i % len(_TYPES)]
        rc = _ROOT_CAUSES[i % len(_ROOT_CAUSES)]
        dynamics = "cliff" if typ in _CLIFF_TYPES else "snapshot"
        cases.append({
            "id": f"noise_{i}",
            "text": f"{t['table']}.{col} {typ}，根因{rc}",
            "type": typ,
            "table": t["table"],
            "column": col,
            "root_cause": rc,
            "dynamics": dynamics,
        })
    return cases, lineage
