"""生产运行时装配：把数据层/模型/工具/图接起来，返回 PatrolRuntime。"""
import os
import sqlite3
from pathlib import Path

from langgraph.checkpoint.sqlite import SqliteSaver

from dataquality_agent.adapters import DuckDBAdapter
from dataquality_agent.agents.diagnose import make_thin_diagnose_node
from dataquality_agent.agents.graph import build_graph
from dataquality_agent.agents.hitl import make_approve_node
from dataquality_agent.agents.inspect import make_inspect_node
from dataquality_agent.agents.recheck import make_recheck_node
from dataquality_agent.agents.remediate import make_remediate_node
from dataquality_agent.agents.report import make_report_node
from dataquality_agent.api.demo import DEMO_SPECS, DemoController, fault_summary
from dataquality_agent.api.runtime import PatrolRuntime, RunStore
from dataquality_agent.config import Settings
from dataquality_agent.data.injector import Injector
from dataquality_agent.data.lineage import Lineage
from dataquality_agent.data.warehouse import Warehouse, clone_warehouse
from dataquality_agent.llm import DeepSeekClient, LLMAdapter
from dataquality_agent.observability.tracing import LangfuseBackend, Tracer
from dataquality_agent.rag.cases import build_retriever


def _build_tracer_backend() -> LangfuseBackend:
    """按 env 配 Langfuse 上报后端；未配 key 时内部惰性导入 + no-op（不拖主流程）。"""
    return LangfuseBackend(
        public_key=os.environ.get("LANGFUSE_PUBLIC_KEY"),
        secret_key=os.environ.get("LANGFUSE_SECRET_KEY"),
        host=os.environ.get("LANGFUSE_HOST"),
    )


def build_demo_runtime(settings: Settings | None = None, assertions_path: str | None = None):
    """装配 demo 完整件，共享同一 DuckDB 连接，返回 (runtime, demo_controller, adapter)。

    - runtime：完整巡检图（巡检→薄归因→整改→审批→报告）。
    - demo_controller：reset（重建干净数仓）+ inject（现场注入 5 类故障）闭包，复用同一 warehouse 连接。
    - adapter：DuckDBAdapter（供 /warehouse 五层概览端点）。
    - assertions_path：声明式 L0 断言 YAML（透传给 make_inspect_node；缺省 None = 内置 Olist 默认目录）。

    归因走「确定性证据装配 + 单一 LLM 调用」的薄 Agent；模型走 DeepSeek function calling；
    HITL 用 SqliteSaver（审批状态跨进程重启不丢）。
    """
    settings = settings or Settings()
    warehouse = Warehouse(settings)
    warehouse.build()
    conn = warehouse.connect()
    wh = DuckDBAdapter(conn)

    adapter = LLMAdapter(DeepSeekClient(), tracer=Tracer(backend=_build_tracer_backend()))
    retriever = build_retriever()

    # HITL 持久化：审批暂停/恢复的状态落盘 SQLite，进程重启不丢（生产可换 Postgres）
    Path(settings.checkpoint_path).parent.mkdir(parents=True, exist_ok=True)
    checkpointer = SqliteSaver(sqlite3.connect(settings.checkpoint_path, check_same_thread=False, timeout=30))

    def _sandbox_fn(tables):
        """复检沙箱：把当前数仓（含注入故障）克隆到 temp DuckDB，返回独立 adapter。

        demo 里 DuckDB 太小，全仓克隆（忽略 tables）；生产接 Iceberg/分区时用 tables 部分抽取。
        """
        import tempfile

        import duckdb

        tmp = tempfile.mktemp(prefix="dqa_sandbox_", suffix=".duckdb")
        clone_warehouse(settings.db_path, tmp)
        return DuckDBAdapter(duckdb.connect(tmp))

    graph = build_graph(
        make_inspect_node(wh, adapter, assertions_path=assertions_path),
        make_thin_diagnose_node(adapter, wh, Lineage(), retriever),
        make_remediate_node(adapter, wh),
        make_approve_node(tracer=adapter.tracer),
        make_recheck_node(_sandbox_fn, tracer=adapter.tracer),
        make_report_node(adapter),
        checkpointer=checkpointer,
    )
    run_store = RunStore(str(Path(settings.checkpoint_path).with_name("runs.sqlite")))
    runtime = PatrolRuntime(graph, run_store, tracer=adapter.tracer, cost_ledger=adapter.cost_ledger)

    injector = Injector(settings)

    def _reset() -> None:
        warehouse.build()  # 复用同一 warehouse 连接，重建干净数仓（覆盖注入的故障）

    def _inject() -> dict:
        gt = injector.run(conn, DEMO_SPECS)  # 复用同一 conn，现场注入 5 类故障
        return {"injected": len(gt.injections), "faults": [fault_summary(s) for s in DEMO_SPECS]}

    demo = DemoController(reset_fn=_reset, inject_fn=_inject)
    return runtime, demo, wh


def build_runtime(settings: Settings | None = None, assertions_path: str | None = None) -> PatrolRuntime:
    """装配完整巡检图并返回 PatrolRuntime（demo 控制器/适配器留给 serve 命令用）。"""
    runtime, _, _ = build_demo_runtime(settings, assertions_path=assertions_path)
    return runtime
