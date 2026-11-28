from dataquality_agent.cli import main


def test_init_and_detect(tmp_path, capsys):
    d = str(tmp_path)
    # init 生成样本数据 + 本地配置
    assert main(["init", "--dir", d]) == 0
    # 幂等：再次 init 不覆盖、不报错
    assert main(["init", "--dir", d]) == 0
    assert (tmp_path / "data" / "olist_orders_dataset.csv").exists()
    assert (tmp_path / ".env").exists()

    # detect 无 key 跑通
    assert main(["detect", "--dir", d]) == 0
    out = capsys.readouterr().out
    assert "anomalies" in out


def test_detect_no_data(tmp_path, capsys):
    assert main(["detect", "--dir", str(tmp_path)]) == 1  # 非零
    assert "init" in capsys.readouterr().err  # 提示先 init


def test_eval_runs_deterministic_eval(tmp_path, capsys):
    d = str(tmp_path)
    assert main(["init", "--dir", d]) == 0
    assert main(["eval", "--dir", d]) == 0
    out = capsys.readouterr().out
    assert "F1=" in out          # 真实输出 F1，而非空壳
    assert "待实现" not in out


def test_detect_passes_assertions_path(tmp_path, monkeypatch):
    d = str(tmp_path)
    assert main(["init", "--dir", d]) == 0
    yaml = tmp_path / "assertions.yaml"
    yaml.write_text("assertions:\n  - {name: x, type: not_null, table: orders, column: customer_id}\n",
                    encoding="utf-8")

    import dataquality_agent.detection.runner as runner
    captured = {}

    def fake(adapter, **kwargs):
        captured["assertions_path"] = kwargs.get("assertions_path")
        return runner.DetectionReport()

    monkeypatch.setattr(runner, "run_detection", fake)
    assert main(["detect", "--dir", d, "--assertions", str(yaml)]) == 0
    assert captured["assertions_path"] == str(yaml)


def test_run_prints_report(monkeypatch, capsys, tmp_path):
    import dataquality_agent.api.wiring as wiring
    from dataquality_agent import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "olist_orders_dataset.csv").write_text("")

    state = {
        "anomalies": [], "diagnoses": [], "remediations": [], "approvals": [],
        "report": {"summary": "patrol complete", "anomaly_count": 0, "remediation_count": 0},
    }

    class FakeRuntime:
        def trigger(self):
            return {"run_id": "abc12345", "status": "completed"}
        def get(self, run_id):
            return {"run_id": run_id, "status": "completed", "state": state}

    monkeypatch.setattr(wiring, "build_runtime", lambda settings: FakeRuntime())

    rc = cli._cmd_run(type("Args", (), {"dir": str(tmp_path)})())
    out = capsys.readouterr().out
    assert rc == 0
    assert "patrol complete" in out      # report.summary printed
    assert "run_id=abc12345" in out


def test_serve_no_key_hint(monkeypatch, capsys, tmp_path):
    import dataquality_agent.api.wiring as wiring
    import uvicorn
    from dataquality_agent import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "olist_orders_dataset.csv").write_text("")
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)

    captured = {}

    def fake_build_demo_runtime(settings, assertions_path=None):
        return object(), object(), object()

    def fake_uvicorn_run(app, host="0.0.0.0", port=8000, **kwargs):
        captured["host"] = host
        captured["port"] = port

    monkeypatch.setattr(wiring, "build_demo_runtime", fake_build_demo_runtime)
    monkeypatch.setattr(uvicorn, "run", fake_uvicorn_run)

    rc = cli.main(["serve", "--dir", str(tmp_path), "--host", "127.0.0.1",
                   "--port", "9000", "--no-scheduler"])
    out = capsys.readouterr()
    assert rc == 0
    assert "DEEPSEEK_API_KEY" in out.err  # 无 key 提示（stderr）
    assert captured["port"] == 9000


def test_serve_assertions_passed(monkeypatch, tmp_path):
    import dataquality_agent.api.wiring as wiring
    import uvicorn
    from dataquality_agent import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "olist_orders_dataset.csv").write_text("")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    captured = {}

    def fake_build_demo_runtime(settings, assertions_path=None):
        captured["assertions_path"] = assertions_path
        return object(), object(), object()

    def fake_uvicorn_run(app, host="0.0.0.0", port=8000, **kwargs):
        pass

    monkeypatch.setattr(wiring, "build_demo_runtime", fake_build_demo_runtime)
    monkeypatch.setattr(uvicorn, "run", fake_uvicorn_run)

    rc = cli.main(["serve", "--dir", str(tmp_path), "--assertions", "/tmp/a.yaml",
                   "--no-scheduler"])
    assert rc == 0
    assert captured["assertions_path"] == "/tmp/a.yaml"


def test_serve_no_demo(monkeypatch, tmp_path):
    import dataquality_agent.api.wiring as wiring
    import dataquality_agent.api.main as apimain
    import uvicorn
    from dataquality_agent import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "olist_orders_dataset.csv").write_text("")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    captured = {}

    def fake_build_demo_runtime(settings, assertions_path=None):
        return object(), object(), object()

    def fake_create_app(runtime, static_dir=None, demo=None, warehouse=None):
        captured["demo"] = demo
        captured["warehouse"] = warehouse
        return object()

    def fake_uvicorn_run(app, host="0.0.0.0", port=8000, **kwargs):
        pass

    monkeypatch.setattr(wiring, "build_demo_runtime", fake_build_demo_runtime)
    monkeypatch.setattr(apimain, "create_app", fake_create_app)
    monkeypatch.setattr(uvicorn, "run", fake_uvicorn_run)

    rc = cli.main(["serve", "--dir", str(tmp_path), "--no-demo", "--no-scheduler"])
    assert rc == 0
    assert captured["demo"] is None
    assert captured["warehouse"] is not None


def test_run_times_out_when_stuck(monkeypatch, capsys, tmp_path):
    import dataquality_agent.api.wiring as wiring
    from dataquality_agent import cli

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "olist_orders_dataset.csv").write_text("")

    class StuckRuntime:
        def trigger(self):
            return {"run_id": "x", "status": "running"}

        def get(self, run_id):
            return {"run_id": run_id, "status": "running", "state": {}}

    monkeypatch.setattr(wiring, "build_runtime", lambda settings: StuckRuntime())
    monkeypatch.setattr(cli, "_RUN_POLL_TIMEOUT", 0.05)  # 缩短超时便于测试
    rc = cli._cmd_run(type("Args", (), {"dir": str(tmp_path)})())
    assert rc == 1
    assert "超时" in capsys.readouterr().err
