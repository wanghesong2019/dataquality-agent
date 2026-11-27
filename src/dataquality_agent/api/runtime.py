"""巡检运行时：触发巡检、查询结果、审批恢复；RunStore 持久化 run 元数据（跨进程重启恢复）。"""
import sqlite3
import threading
import uuid

from langgraph.types import Command

from dataquality_agent.observability.tracing import span_to_dict


def _serialize(value):
    """把 state 里的 Pydantic 模型递归转成 dict（供 JSON 返回）。"""
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return value


class RunStore:
    """持久 run 元数据（run_id -> status），跨进程重启后 list_runs/approve 仍可用。

    只存元数据不存 state——state 由 LangGraph checkpointer（SqliteSaver）持久化；
    这里存「有哪些 run、各自什么状态」，让重启后 list_runs/approve 能定位到 run 并 resume。
    """

    def __init__(self, path: str):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self._conn.execute("CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, status TEXT NOT NULL)")
        self._conn.commit()

    def save(self, run_id: str, status: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO runs (run_id, status) VALUES (?, ?)", (run_id, status))
            self._conn.commit()

    def load(self, run_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return {"status": row[0]} if row else None

    def list_ids(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._conn.execute("SELECT run_id FROM runs ORDER BY rowid").fetchall()]


class PatrolRuntime:
    """持有 LangGraph 图，提供 trigger / query / approve 三个操作。

    - trigger：异步起后台线程跑图（巡检→归因→整改→审批→报告），立即返回 running；
      高危时图停在审批节点（awaiting_approval）。
    - approve：resume 图（Command(resume=decision)），interrupt 返回决策。
    - run_store（可选）：持久 run 元数据；配了之后进程重启 list_runs/approve 仍可用。
    """

    def __init__(self, graph, run_store: RunStore | None = None,
                 tracer=None, cost_ledger=None):
        self.graph = graph
        self._runs: dict[str, dict] = {}  # 内存缓存 state（当前进程 get 用）
        self._lock = threading.Lock()     # 保护 _runs 并发读写（后台 _run 线程 + get/approve）
        self.run_store = run_store
        self.tracer = tracer            # 可观测 Trace（Tracer），None 则不追踪
        self.cost_ledger = cost_ledger  # 成本台账（CostLedger），None 则零值

    def _config(self, run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}}

    def trigger(self, run_id: str | None = None) -> dict:
        """异步触发：后台线程跑图，立即返回 running（避免长巡检阻塞 HTTP/调用方）。

        触发时重置 trace/成本台账，让本轮巡检的可观测数据独立（demo 顺序执行，不跨轮累积）。
        """
        run_id = run_id or uuid.uuid4().hex[:8]
        config = self._config(run_id)
        self._reset_observability()
        with self._lock:
            self._runs[run_id] = {"status": "running", "state": None, "config": config}
        if self.run_store:
            self.run_store.save(run_id, "running")
        threading.Thread(target=self._run, args=(run_id, config), daemon=True).start()
        return {"run_id": run_id, "status": "running"}

    def _reset_observability(self) -> None:
        """清空上一轮的 trace span 与成本台账（可观测数据按 run 隔离）。"""
        if self.tracer is not None:
            self.tracer.spans.clear()
        if self.cost_ledger is not None:
            self.cost_ledger.total_tokens = 0
            self.cost_ledger.total_cost = 0.0
            self.cost_ledger.llm_calls = 0

    def _run(self, run_id: str, config: dict) -> None:
        """后台线程体：跑图 → 判定状态 → 落内存 + run_store。

        高危时图在审批节点 interrupt，invoke 返回（report 未产出 → awaiting_approval）。
        图抛异常（如 LLM 无 key/网络）→ 状态落 failed + error，不让 run 永远卡在 running。
        """
        try:
            state = self.graph.invoke({}, config)
        except Exception as exc:
            with self._lock:
                self._runs[run_id] = {"status": "failed", "state": {}, "config": config,
                                      "error": str(exc)}
            if self.run_store:
                self.run_store.save(run_id, "failed")
            return
        status = "awaiting_approval" if state.get("report") is None else "completed"
        with self._lock:
            self._runs[run_id] = {"status": status, "state": state, "config": config}
        if self.run_store:
            self.run_store.save(run_id, status)

    def _trace_payload(self) -> list:
        """trace 载荷：Tracer 根 span 树 → 无环 JSON（可观测前端用）。"""
        if self.tracer is None:
            return []
        return [span_to_dict(r) for r in self.tracer.roots]

    def _cost_payload(self) -> dict:
        """成本载荷：CostLedger 累计值 + 按节点聚合（summary_by_name）。"""
        if self.cost_ledger is None:
            return {"total_tokens": 0, "total_cost": 0.0, "llm_calls": 0, "by_name": {}}
        by_name = self.tracer.summary_by_name() if self.tracer is not None else {}
        return {
            "total_tokens": self.cost_ledger.total_tokens,
            "total_cost": self.cost_ledger.total_cost,
            "llm_calls": self.cost_ledger.llm_calls,
            "by_name": by_name,
        }

    def get(self, run_id: str) -> dict:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            # 重启后：从 run_store 判存在，从 checkpointer 取 state
            if self.run_store is None or self.run_store.load(run_id) is None:
                raise KeyError(f"unknown run_id: {run_id}")
            state = self.graph.get_state(self._config(run_id)).values
            status = self.run_store.load(run_id)["status"]
            return {"run_id": run_id, "status": status, "state": _serialize(state),
                    "trace": self._trace_payload(), "cost": self._cost_payload()}
        if run["status"] == "running":
            # 图还在后台跑，state 尚未产出
            return {"run_id": run_id, "status": "running", "state": {},
                    "trace": self._trace_payload(), "cost": self._cost_payload()}
        if run["status"] == "failed":
            return {"run_id": run_id, "status": "failed", "state": {},
                    "error": run.get("error", ""),
                    "trace": self._trace_payload(), "cost": self._cost_payload()}
        return {"run_id": run_id, "status": run["status"], "state": _serialize(run["state"]),
                "trace": self._trace_payload(), "cost": self._cost_payload()}

    def approve(self, run_id: str, decision: dict) -> dict:
        with self._lock:
            run = self._runs.get(run_id)
        if run is None:
            if self.run_store is None or self.run_store.load(run_id) is None:
                raise KeyError(f"unknown run_id: {run_id}")
            config = self._config(run_id)
        else:
            if run["status"] != "awaiting_approval":
                raise KeyError(f"run {run_id} is {run['status']}, not awaiting approval")
            config = run["config"]
        state = self.graph.invoke(Command(resume=decision), config)
        with self._lock:
            self._runs[run_id] = {"status": "completed", "state": state, "config": config}
        if self.run_store:
            self.run_store.save(run_id, "completed")
        return {"run_id": run_id, "status": "completed", "state": _serialize(state)}

    def list_runs(self) -> list[str]:
        if self.run_store is not None:
            return self.run_store.list_ids()
        with self._lock:
            return list(self._runs.keys())
