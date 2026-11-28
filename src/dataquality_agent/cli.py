"""dqagent CLI：开箱即用的命令行入口（init / detect / run / eval / serve）。"""
import argparse
import sys
import time
from pathlib import Path

from dataquality_agent.config import Settings
from dataquality_agent.data.sample import write_sample_data


# `run` 命令轮询巡检结果的超时（秒）；无 key/网络时 LLM 失败会让图卡在 running，须给可读错误而非无限等
_RUN_POLL_TIMEOUT = 600.0


def _data_dir(args) -> Path:
    return Path(args.dir) / "data"


def _cmd_init(args) -> int:
    data_dir = _data_dir(args)
    if (data_dir / "olist_orders_dataset.csv").exists():
        print(f"Sample data already exists: {data_dir} (idempotent, not overwritten)")
    else:
        write_sample_data(data_dir)
        print(f"Sample data generated: {data_dir}")
    env = Path(args.dir) / ".env"
    if not env.exists():
        env.write_text(f"DATA_DIR={data_dir}\nDB_PATH={data_dir / 'warehouse.duckdb'}\n", encoding="utf-8")
    print(f"Next: dqagent detect --dir {args.dir}")
    return 0


def _cmd_detect(args) -> int:
    data_dir = _data_dir(args)
    if not (data_dir / "olist_orders_dataset.csv").exists():
        print(f"Sample data not found ({data_dir}), run first: dqagent init --dir {args.dir}", file=sys.stderr)
        return 1
    from dataquality_agent.adapters import DuckDBAdapter
    from dataquality_agent.data.warehouse import Warehouse
    from dataquality_agent.detection.runner import run_detection

    settings = Settings(data_dir=str(data_dir), db_path=str(data_dir / "warehouse.duckdb"))
    Warehouse(settings).build()
    report = run_detection(DuckDBAdapter(settings.db_path), assertions_path=args.assertions_path)  # 无 semantic_model → 无 LLM
    if report.anomalies:
        for a in report.anomalies:
            print(f"[{a.type}] {a.table}.{a.column or ''} {a.summary}")
    else:
        print("No anomalies detected")
    print(f"{len(report.anomalies)} anomalies total")
    return 0


def _cmd_run(args) -> int:
    data_dir = _data_dir(args)
    if not (data_dir / "olist_orders_dataset.csv").exists():
        print(f"Sample data not found ({data_dir}), run first: dqagent init --dir {args.dir}", file=sys.stderr)
        return 1
    from dataquality_agent.api.wiring import build_runtime
    from dataquality_agent.report_text import format_run_report

    settings = Settings(data_dir=str(data_dir), db_path=str(data_dir / "warehouse.duckdb"),
                        checkpoint_path=str(Path(args.dir) / "checkpoints.sqlite"))
    print("Building warehouse + assembling patrol graph...", flush=True)
    runtime = build_runtime(settings)
    print("Running patrol (detect -> diagnose -> remediate -> approve)...", flush=True)
    result = runtime.trigger()
    # 异步触发：轮询到图跑完（completed）或停在高危审批（awaiting_approval）；超时给可读错误
    deadline = time.time() + _RUN_POLL_TIMEOUT
    while True:
        got = runtime.get(result["run_id"])
        if got["status"] != "running":
            break
        if time.time() > deadline:
            print("巡检超时：LLM 调用可能失败（检查 DEEPSEEK_API_KEY + 网络）。", file=sys.stderr)
            return 1
        time.sleep(0.2)
    state = got["state"]
    print(format_run_report(state))
    print(f"run_id={result['run_id']} status={got['status']}")
    return 0


def _cmd_eval(args) -> int:
    data_dir = _data_dir(args)
    if not (data_dir / "olist_orders_dataset.csv").exists():
        print(f"Sample data not found ({data_dir}), run first: dqagent init --dir {args.dir}", file=sys.stderr)
        return 1
    from dataquality_agent.eval.deterministic import run_deterministic_eval

    settings = Settings(data_dir=str(data_dir), db_path=str(data_dir / "warehouse.duckdb"))
    report = run_deterministic_eval(settings)
    d = report.detection
    print(f"Detection P/R/F1: P={d.precision:.3f} R={d.recall:.3f} F1={d.f1:.3f}")
    return 0


def _cmd_serve(args) -> int:
    """起 FastAPI + 静态 dashboard（现场可交互 demo）。"""
    import os

    from dataquality_agent.api.main import create_app
    from dataquality_agent.api.wiring import build_demo_runtime
    from dataquality_agent.config import load_env

    data_dir = _data_dir(args)
    if not (data_dir / "olist_orders_dataset.csv").exists():
        print(f"Sample data not found ({data_dir}), run first: dqagent init --dir {args.dir}", file=sys.stderr)
        return 1

    load_env(Path(args.dir) / ".env")
    if not os.environ.get("DEEPSEEK_API_KEY"):
        print("提示：未配置 DEEPSEEK_API_KEY。检测层（L0/L1）可离线运行；归因/整改/报告需 key。",
              file=sys.stderr)

    settings = Settings(data_dir=str(data_dir), db_path=str(data_dir / "warehouse.duckdb"),
                        checkpoint_path=str(Path(args.dir) / "checkpoints.sqlite"))
    runtime, demo, wh = build_demo_runtime(settings, assertions_path=args.assertions_path)

    static_dir = str(Path(__file__).resolve().parents[2] / "app")
    app = create_app(runtime, static_dir=static_dir,
                     demo=None if args.no_demo else demo, warehouse=wh)

    import uvicorn

    if not args.no_scheduler:
        from dataquality_agent.api.scheduler import create_scheduler
        scheduler = create_scheduler(runtime, interval_minutes=60)
        scheduler.start()
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="dqagent", description="Data quality patrol agent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", help="Generate sample data + local config")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=_cmd_init)

    p = sub.add_parser("detect", help="No-LLM detection (L0/L1)")
    p.add_argument("--dir", required=True)
    p.add_argument("--assertions", dest="assertions_path", default=None,
                   help="Declarative L0 assertion catalog YAML path (default: built-in Olist catalog)")
    p.set_defaults(func=_cmd_detect)

    p = sub.add_parser("run", help="Full patrol (needs LLM key)")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=_cmd_run)

    p = sub.add_parser("eval", help="Deterministic eval")
    p.add_argument("--dir", required=True)
    p.set_defaults(func=_cmd_eval)

    p = sub.add_parser("serve", help="Start the FastAPI + dashboard demo server")
    p.add_argument("--dir", required=True)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--assertions", dest="assertions_path", default=None,
                   help="Declarative L0 assertion catalog YAML path (default: built-in Olist catalog)")
    p.add_argument("--no-demo", action="store_true",
                   help="do not register /demo/reset + /demo/inject endpoints (production mode)")
    p.add_argument("--no-scheduler", action="store_true", help="disable the periodic patrol scheduler")
    p.set_defaults(func=_cmd_serve)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
