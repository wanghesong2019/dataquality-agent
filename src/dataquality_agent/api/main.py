"""FastAPI 后端：触发巡检 / 查询结果 / 高危审批。"""
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from dataquality_agent.api.runtime import PatrolRuntime
from dataquality_agent.api.warehouse import build_warehouse_overview


class ApprovalRequest(BaseModel):
    decision: dict[str, str]  # {"0": "approved", "1": "rejected"}，下标对应待审批方案顺序


def create_app(runtime: PatrolRuntime, static_dir: str | None = None, demo=None, warehouse=None) -> FastAPI:
    """用注入的 runtime 创建 FastAPI 应用（可测试、可替换）。

    static_dir 不为空时，把该目录（前端 dashboard）静态挂到 /。
    demo（DemoController）不为空时，注册 /demo/reset + /demo/inject 演示编排端点。
    warehouse（WarehouseAdapter）不为空时，注册 /warehouse 五层概览端点。
    """
    app = FastAPI(title="DQAgent 数据质量巡检")

    @app.post("/patrol")
    def trigger_patrol():
        return runtime.trigger()

    @app.get("/patrols")
    def list_patrols():
        return {"run_ids": runtime.list_runs()}

    @app.get("/patrol/{run_id}")
    def get_patrol(run_id: str):
        try:
            return runtime.get(run_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"unknown run_id: {run_id}")

    @app.post("/patrol/{run_id}/approve")
    def approve_patrol(run_id: str, req: ApprovalRequest):
        try:
            return runtime.approve(run_id, req.decision)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"unknown run_id: {run_id}")

    @app.get("/health")
    def health():
        import os
        return {"status": "ok", "llm_configured": bool(os.environ.get("DEEPSEEK_API_KEY"))}

    if warehouse is not None:
        @app.get("/warehouse")
        def warehouse_overview():
            return build_warehouse_overview(warehouse)

    if demo is not None:
        @app.post("/demo/reset")
        def demo_reset():
            demo.reset_fn()
            return {"status": "reset"}

        @app.post("/demo/inject")
        def demo_inject():
            n = demo.inject_fn()
            return {"status": "injected", "injected": n}

    if static_dir:
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")

    return app
