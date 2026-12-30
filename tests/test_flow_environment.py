import asyncio
from pathlib import Path

import pytest

from orbit.environments import EnvironmentStore
from orbit.flow_environment import FlowEnvironment
from orbit.flows import Flow, FlowRun, FlowStore, Step
from orbit.window import MainWindow


def test_existing_data_protected(tmp_path):
    store = EnvironmentStore(tmp_path)
    store.create("已有", False)
    flow = FlowRun(Flow("通用"), lambda _: None)
    session = FlowEnvironment(flow, None, store, lambda _: None)
    assert "match" not in Step.new("environment").inputs
    for act in ("启动环境", "停止环境", "重置环境", "销毁环境"):
        with pytest.raises(ValueError, match="请先创建环境"):
            asyncio.run(session.apply(act))
    assert store.list()[0].name == "已有"


def test_without_browser(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    wait = Step.new("wait")
    wait.inputs["duration"] = "0.1"
    FlowStore(store).save(Flow("通用", [wait]))
    window = MainWindow(Path("unused"), store)
    try:
        view = window.flows
        assert not hasattr(view, "env") and view.run_button.isEnabled()
        view.start()
        assert not window.new_button.isEnabled()
        qtbot.waitUntil(lambda: not view.phase)
        assert view.summary.text() == "完成" and not store.list()
        assert window.new_button.isEnabled()
    finally:
        window.close()
        assert window.worker.wait(5000)
