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
    step = Step.new("keyboard")
    step.inputs.update(source="脚本输出", script="src", clear="是")
    step.interval, step.breakpoint, step.retries = 0.5, True, 2
    loop = Step.new("loop")
    loop.children.append(step)
    flow = Flow("导出", [loop], {"名称": "值"}, 0.1, interval_max=0.8, timeout=15,
                retries=1, screenshot=False, on_error="continue")
    path = tmp_path / "flow.json"
    export_flow(original, flow, path)
    assert read_flow(path)[0] == flow
    key = import_flow(target, *read_flow(path))
    loaded = target.load(key)
    child = loaded.steps[0].children[0]
    assert target.scripts()[child.inputs["script"]][1] == original.scripts()["src"][1]
    assert child.inputs["clear"] == "是" and child.breakpoint and child.retries == 2
    assert loaded.variables == flow.variables
    assert (loaded.interval, loaded.interval_max, loaded.retries, loaded.screenshot) == (0.1, 0.8, 1, False)
    assert import_flow(target, *read_flow(path)) != key
    invalid = json.loads(path.read_text(encoding="utf8"))
    invalid["flow"]["steps"][0]["timeout"] = -1
    path.write_text(json.dumps(invalid), encoding="utf8")
    with pytest.raises(ValueError):
        read_flow(path)


def test_flow_interval_and_overrides(monkeypatch):
    async def record(run):
        if run.current.name == "失败":
            raise ValueError("失败")

    monkeypatch.setitem(NODES, "record", Node("记录", "clock", {}, record))
    steps = [Step.new("record") for _ in range(6)]
    steps[2].interval = 0
    steps[3].interval = 0.4
    steps[4].name = "失败"
    steps[5].interval, steps[5].interval_max = 0.6, 0.8
    flow = Flow("间隔", steps, interval=0.1, interval_max=0.2, retries=1, on_error="continue")

    async def exercise():
        delays, events = [], []
        run = FlowRun(flow, events.append)

        async def delay(ms):
            delays.append(ms)

        run.delay = delay
        assert await run.execute(None) == "部分失败"
        assert sum(e.state == "重试" for e in events) == 1
        first, fixed, second, own = delays
        assert 100 <= first <= 200 and 100 <= second <= 200
        assert fixed == 400 and 600 <= own <= 800
        return delays

    assert asyncio.run(exercise()) == asyncio.run(exercise())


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
