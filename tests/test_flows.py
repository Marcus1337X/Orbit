import asyncio
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit

from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, FlowStore, NODES, Node, Parameter, Step
from orbit.window import MainWindow


def test_nested_storage(tmp_path):
    store = FlowStore(EnvironmentStore(tmp_path))
    step = Step.new("open")
    step.children.append(Step.new("wait"))
    step.note = "首页"
    flow = Flow("原始", [step], {"地址": "https://example.org"}, 250)
    key = store.save(flow)
    copy = store.load(key)
    assert copy == flow
    copy.name = "副本"
    other = store.save(copy)
    copy.steps[0].children[0].enabled = False
    store.save(copy, other)
    assert store.load(key) == flow
    assert store.load(other) == copy
    store.delete(key)
    assert store.list() == {other: "副本"}


def test_registry_variables_and_start(monkeypatch):
    calls = []

    async def record(run, text):
        calls.append(text)
        return text.upper()

    monkeypatch.setitem(NODES, "record", Node("记录", "clock", {"text": Parameter("内容", "{{输入}}", str)}, record))
    first, disabled, start, end = [Step.new("record") for _ in range(4)]
    disabled.enabled = False
    disabled.children.append(Step.new("record"))
    start.output = "结果"
    end.inputs["text"] = "{{结果}}!"
    start.children.append(end)
    flow = Flow("顺序", [first, disabled, start], {"输入": "abc"}, 0.1)
    events = []
    run = FlowRun(flow, events.append, disabled.id)
    assert asyncio.run(run.execute(None)) == "完成"
    assert calls == ["abc", "ABC!"]
    assert "结果" not in flow.variables
    assert [e.state for e in events if e.step_id] == ["跳过"] * 3 + ["执行中", "成功"] * 2
    assert {s.id for s, _ in Flow("复制", [start.duplicate()]).plan()}.isdisjoint({start.id, end.id})


@pytest.mark.parametrize("policy, expected", [("stop", "失败"), ("continue", "部分失败")])
def test_timeout_and_failure(policy, expected):
    slow, next_step = Step.new("wait"), Step.new("wait")
    slow.timeout = 0.1
    slow.on_error = policy
    next_step.inputs["duration"] = "0.1"
    events = []
    run = FlowRun(Flow("超时", [slow, next_step]), events.append)
    assert asyncio.run(run.execute(None)) == expected
    assert "超时" in events[2].message
    assert any(e.state == "成功" for e in events) == (policy == "continue")
    slow.inputs["duration"] = "{{缺少}}"
    with pytest.raises(ValueError, match="未定义"):
        slow.parameters({})


def test_single_pause_resume_stop():
    async def exercise():
        steps = [Step.new("wait") for _ in range(3)]
        steps[0].inputs["duration"] = "0.1"
        steps[1].inputs["duration"] = "0.2"
        steps[1].timeout = 0.4
        events = []
        run = FlowRun(Flow("控制", steps), events.append, single=True)
        task = asyncio.create_task(run.execute(None))
        await run.paused.wait()
        assert events[-2].step_id == steps[0].id
        run.resume(single=True)
        await asyncio.sleep(0.01)
        run.pause()
        await asyncio.sleep(0.3)
        assert run.current is steps[1] and not task.done()
        run.resume(single=True)
        await run.paused.wait()
        assert events[-2].state == "成功" and events[-2].step_id == steps[1].id
        run.resume()
        await asyncio.sleep(0)
        assert run.current is steps[2]
        run.stop()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(exercise(), 3))


def test_editor(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    store.create("环境", False)
    window = MainWindow(Path("unused"), store)
    view = window.flows

    def edit(action, value):
        def accept():
            dialog = QApplication.activeModalWidget()
            if action == "变量":
                dialog.findChild(QPlainTextEdit).setPlainText(value)
            else:
                dialog.findChild(QLineEdit).setText(value)
            dialog.accept()

        QTimer.singleShot(0, accept)
        view.edit_flow(action)

    try:
        window.show()
        window.title_bar.tabs[1].click()
        assert view.isVisible() and not view.run_button.isEnabled()
        edit("新增", "抓取")
        key = view.key
        edit("重命名", "浏览")
        edit("变量", "域名=example.org")
        view.add_step("open")
        view.params.findChild(QLineEdit, "input_url").setText("无效")
        view.start()
        assert "网址" in view.logs.toPlainText() and not view.phase
        view.params.findChild(QLineEdit, "input_url").setText("https://{{域名}}")
        view.name_edit.setText("首页")
        view.interval.setValue(200)
        qtbot.waitUntil(lambda: view.store.load(key).interval == 200)
        view.add_step("wait", "before")
        view.params.findChild(QLineEdit, "input_duration").setText("50")
        view.duplicate_step()
        assert len(view.steps) == 3 and view.current_step().inputs["duration"] == "50"
        view.delete_step()
        tree = view.tree
        tree.topLevelItem(1).addChild(tree.takeTopLevelItem(0))
        view.sync_tree()
        assert tree.topLevelItem(0).text(0).startswith("01")
        assert tree.topLevelItem(0).child(0).text(0).startswith("02")
        tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Unchecked)
        assert tree.topLevelItem(0).child(0).text(1) == "跳过"
        edit("复制", "另一个流程")
        assert view.flow.variables == {"域名": "example.org"}
        view.name_edit.setText("新首页")
        view.search.setText("浏览")
        assert view.key == key and view.current_step().name == "首页"
        assert not view.current_step().enabled
        view.search.clear()
        view.names.setCurrentRow(1)
        assert view.current_step().name == "新首页"
    finally:
        window.close()
        assert window.worker.wait(5000)
