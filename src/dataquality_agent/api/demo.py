"""演示编排：DemoController 持有 reset/inject 两个 callable，供 /demo/reset + /demo/inject 端点。

生产装配（run_api.py / cli）用真 `Warehouse.build()`（重建干净数仓）+ `Injector.run`（现场注入）；
测试注入假函数，不依赖真实数据。
"""

# 5 类真实故障（DuckDB 层注入，与 data.demo.inject_faults 的 CSV 层语义对齐）。
# null_rate 的 n 取 500：检测阈值 5%，demo 约 5000 单（~4850 已送达），500/4850≈10% 才越过阈值。
DEMO_SPECS = [
    {"type": "duplicate", "table": "orders", "key_cols": ["order_id"], "n": 3},
    {"type": "join_fanout", "table": "sellers", "key_cols": ["seller_id"], "n": 2},
    {"type": "orphan", "child_table": "order_items", "parent_table": "products",
     "parent_pk": "product_id", "child_fk": "product_id", "n": 20},
    {"type": "null_rate", "table": "orders", "column": "order_delivered_customer_date",
     "status_col": "order_status", "status_value": "delivered", "key_cols": ["order_id"], "n": 500},
    {"type": "value_range", "table": "products", "column": "product_weight_g",
     "key_cols": ["product_id"], "n": 3, "bad_value": -5.0},
]


class DemoController:
    """reset_fn() 重建干净数仓；inject_fn() -> int 现场注入并返回注入条数。"""

    def __init__(self, reset_fn, inject_fn):
        self.reset_fn = reset_fn
        self.inject_fn = inject_fn
