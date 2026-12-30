import asyncio
import json
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from orbit.environments import EnvironmentStore
from orbit.flow_files import export_flow, import_flow, read_flow
from orbit.flows import Flow, FlowRun, FlowStore, NODES, Node, Step
from orbit.window import MainWindow


def test_transfer(tmp_path):
    original = FlowStore(EnvironmentStore(tmp_path / "original"))
    target = FlowStore(EnvironmentStore(tmp_path / "target"))
    original.save_script("src", "文字", "def main(): return 'A'")
    target.save_script("src", "文字", "def main(): return 'B'")
    defaults = original.defaults("keyboard")
    defaults["key_ms"] = "0.3"
    original.save_defaults("keyboard", defaults)
    step = Step.new("keyboard")
    step.inputs.update(source="脚本输出", script="src")
    step.interval, step.breakpoint, step.retries = 0.5, True, 2
    loop = Step.new("loop")
    loop.children.append(step)
    flow = Flow("导出", [loop], {"名称": "值"}, 0.1)
    path = tmp_path / "flow.json"
    export_flow(original, flow, path)
    assert read_flow(path)[0] == flow
    key = import_flow(target, *read_flow(path))
    loaded = target.load(key)
    child = loaded.steps[0].children[0]
    assert target.scripts()[child.inputs["script"]][1] == original.scripts()["src"][1]
    assert child.inputs["key_ms"] == "0.3" and child.breakpoint and child.retries == 2
    assert loaded.variables == flow.variables
    assert import_flow(target, *read_flow(path)) != key
    invalid = json.loads(path.read_text(encoding="utf8"))
    invalid["flow"]["steps"][0]["timeout"] = -1
    path.write_text(json.dumps(invalid), encoding="utf8")
    with pytest.raises(ValueError):
        read_flow(path)


def test_retry_and_breakpoint(monkeypatch):
    attempts = []

    async def flaky(run):
        attempts.append(run.variables["输入"])
        if len(attempts) == 1:
            raise RuntimeError("暂时不可用")
        return "已恢复"

    async def exercise():
        monkeypatch.setitem(NODES, "flaky", Node("重试", "clock", {}, flaky))
        step = Step.new("flaky")
        step.output = "结果"
        step.breakpoint = True
        step.retries = 1
        next_step = Step.new("wait")
        next_step.inputs["duration"] = "0.1"
        next_step.interval = 0
        events = []
        run = FlowRun(Flow("调试", [step, next_step], {"输入": "A"}, 100), events.append)
        task = asyncio.create_task(run.execute(None))
        await run.paused.wait()
        assert not attempts and events[-1].variables == {"输入": "A"}
        run.resume()
        assert await task == "完成"
        assert attempts == ["A", "A"] and any(e.state == "重试" for e in events)
        assert events[-1].variables["结果"] == "已恢复"
    asyncio.run(asyncio.wait_for(exercise(), 3))


def test_multi_edit_history(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    db = FlowStore(store)
    first, second = Step.new("loop"), Step.new("wait")
    first.children.append(Step.new("data"))
    db.save(Flow("流程", [first, second]))
    other = db.save(Flow("目标"))
    window = MainWindow(Path("unused"), store)
    try:
        view = window.flows
        window.show()
        window.title_bar.tabs[1].click()
        window.activateWindow()
        view.tree.setFocus()
        qtbot.waitUntil(lambda: view.tree.hasFocus())
        view.tree.selectAll()
        qtbot.keyClick(view.tree, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        assert len(view.copied) == 2
        view.names.setCurrentRow(1)
        qtbot.keyClick(view.tree, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        assert len(view.steps) == 3
        assert not set(view.steps).intersection({first.id, second.id})
        qtbot.keyClick(view.tree, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
        assert db.load(other).steps == []
        qtbot.keyClick(view.tree, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
        assert len(db.load(other).steps) == 2
        view.toggle_breakpoint()
        assert db.load(other).steps[0].breakpoint
        view.add_step("keyboard")
        qtbot.waitUntil(lambda: view.params.widget().height() >= view.params.widget().minimumSizeHint().height())
    finally:
        window.close()
        assert window.worker.wait(5000)
