"""演示编排：DemoController 持有 reset/inject 两个 callable，供 /demo/reset + /demo/inject 端点。

生产装配（run_api.py / cli）用真 `Warehouse.build()`（重建干净数仓）+ `Injector.run`（现场注入）；
测试注入假函数，不依赖真实数据。
"""

# 5 类真实故障（DuckDB 层注入，与 data.demo.inject_faults 的 CSV 层语义对齐）。
# null_rate 的 n 取 500：检测阈值 5%，demo 约 5000 单（~4850 已送达），500/4850≈10% 才越过阈值。
# desc 是「注入报告」面板的一句话说明（type/table/rows 由 fault_summary 从 spec 结构化抽取）。
DEMO_SPECS = [
    {"type": "duplicate", "table": "orders", "key_cols": ["order_id"], "n": 3,
     "desc": "3 行订单主键重复"},
    {"type": "join_fanout", "table": "sellers", "key_cols": ["seller_id"], "n": 2,
     "desc": "2 行卖家维度键重复（JOIN 膨胀根因）"},
    {"type": "orphan", "child_table": "order_items", "parent_table": "products",
     "parent_pk": "product_id", "child_fk": "product_id", "n": 20,
     "desc": "20 个商品被删，产生孤儿外键"},
    {"type": "null_rate", "table": "orders", "column": "order_delivered_customer_date",
     "status_col": "order_status", "status_value": "delivered", "key_cols": ["order_id"], "n": 500,
     "desc": "500 行送达日期置空，空值率越过 5%"},
    {"type": "value_range", "table": "products", "column": "product_weight_g",
     "key_cols": ["product_id"], "n": 3, "bad_value": -5.0,
     "desc": "3 个商品重量改为负值"},
]


def fault_summary(spec: dict) -> dict:
    """从一条 DEMO_SPECS 抽取「注入报告」明细 {type, table, rows, desc}。

    - type 用 spec 的声明类型（join_fanout/orphan 等人类可读口径，而非 Injector 内部映射的 duplicate）。
    - table 取 `table`，orphan 无 `table` 用 `child_table`（孤儿记录落在子表）。
    - rows = spec["n"]；desc 是注入后前端要展示的一句话说明。
    """
    return {
        "type": spec["type"],
        "table": spec.get("table") or spec.get("child_table"),
        "rows": spec["n"],
        "desc": spec["desc"],
    }


class DemoController:
    """reset_fn() 重建干净数仓；inject_fn() -> {"injected": int, "faults": [...]} 现场注入并返回明细。"""

    def __init__(self, reset_fn, inject_fn):
        self.reset_fn = reset_fn
        self.inject_fn = inject_fn
