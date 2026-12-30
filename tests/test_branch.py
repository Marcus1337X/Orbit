import asyncio

import pytest
from PySide6.QtCore import Qt, QTimer, QPoint
from PySide6.QtWidgets import QApplication

from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, FlowStore, NODES, Node, Step
from orbit.window import MainWindow


def test_branch_groups(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    branch = Step.new("if")
    branch.inputs["test"] = "上一步成功"
    db = FlowStore(store)
    key = db.save(Flow("判断", [branch]))
    window = MainWindow(tmp_path / "unused", store)
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        tree = view.tree
        root = view.items[branch.id]
        assert [root.child(i).text(0) for i in range(2)] == ["是", "否"]
        left, right = (tree.visualItemRect(root.child(i)) for i in range(2))
        assert left.top() == right.top() and left.right() < right.left()

        def add_wait():
            menu = QApplication.activePopupWidget()
            menu.actions()[2].menu().actions()[0].trigger()
            menu.close()

        QTimer.singleShot(0, add_wait)
        qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                         pos=tree.visualItemRect(root.child(1)).center())
        assert db.load(key).steps[0].children[0].otherwise
        view.copy_selected()
        root = view.items[branch.id]
        yes, no = root.child(0), root.child(1)
        yes.addChild(no.takeChild(0))
        view.sync_tree()
        tree.setCurrentItem(view.items[branch.id].child(0).child(0))
        view.paste_selected()
        assert [s.otherwise for s in db.load(key).steps[0].children] == [False, False]
        tree.setCurrentItem(view.items[branch.id])
        view.add_step("wait", "else", {"duration": "0.1"})
        root = view.items[branch.id]
        left, right = (tree.visualItemRect(root.child(i).child(0)) for i in range(2))
        assert left.top() == right.top() and left.right() < right.left()
        qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton, pos=right.center())
        assert view.current_step().otherwise
        rect = tree.visualItemRect(root)
        for enabled in (False, True):
            qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                             pos=QPoint(rect.left() + 33, rect.center().y()))
            assert view.steps[branch.id].enabled is enabled
        for expanded in (False, True):
            qtbot.mouseClick(tree.viewport(), Qt.MouseButton.LeftButton,
                             pos=QPoint(rect.left() + 12, rect.center().y()))
            assert root.isExpanded() is expanded
            assert tree.visualItemRect(root.child(1)).isEmpty() != expanded
        view.start()
        qtbot.waitUntil(lambda: not view.phase)
        root = view.items[branch.id]
        assert root.child(1).text(0) == "否 · 已进入"
        assert root.child(0).child(0).text(1) == "跳过"
        assert root.child(1).child(0).text(1) == "成功"
    finally:
        window.close()
        assert window.worker.wait(5000)


def test_nested_branch_geometry(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    root = Step.new("if")
    nested = Step.new("if")
    nested.children = [Step.new("wait") for _ in range(12)]
    root.children = [nested, Step.new("wait")]
    root.children[-1].otherwise = True
    after = Step.new("mouse")
    FlowStore(store).save(Flow("嵌套判断", [root, after]))
    window = MainWindow(tmp_path / "unused", store)
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        tree = view.tree
        inner = view.items[nested.id]
        right = view.items[root.children[-1].id]
        assert tree.visualItemRect(inner.child(1)).right() < tree.visualItemRect(right).left()
        assert tree.visualItemRect(view.items[nested.children[-1].id]).bottom() < tree.visualItemRect(view.items[after.id]).top()
        for item in (right, view.items[nested.children[-1].id], inner):
            tree.scrollToItem(item)
            point = tree.visualItemRect(item).center()
            assert tree.viewport().rect().contains(point)
            assert tree.itemAt(point) is item
    finally:
        window.close()
        assert window.worker.wait(5000)


def test_previous_success():
    first = Step.new("if")
    first.inputs["test"] = "上一步成功"
    first.output = "首次"
    second = first.duplicate()
    second.output = "判断后"
    failed = Step.new("if")
    failed.inputs.update(test="变量比较", left="文字", op="大于", right="2")
    failed.on_error = "continue"
    last = first.duplicate()
    last.output = "失败后"
    run = FlowRun(Flow("判断", [first, second, failed, last]), lambda _: None)
    assert asyncio.run(run.execute(None)) == "部分失败"
    assert run.variables == {"首次": False, "判断后": True, "失败后": False}


@pytest.mark.parametrize("test", ["页面包含文字", "元素包含文字", "网址包含内容"])
def test_contains_requires_text(test):
    branch = Step.new("if")
    branch.inputs.update(test=test, selector="button", right="{{关键词}}")
    with pytest.raises(ValueError, match="请填写匹配内容"):
        branch.parameters({"关键词": ""})
    params = branch.parameters({"关键词": "下一页"})
    assert params["right"] == "下一页"
    assert ("selector" in params) == (test == "元素包含文字")


def test_nested(monkeypatch, tmp_path):
    history = []

    async def record(run):
        history.append((run.variables["循环序号"], run.variables["循环项"]))
        return "完成"

    monkeypatch.setitem(NODES, "record", Node("记录", "clock", {}, record))
    outer = Step.new("loop")
    outer.inputs.update(mode="遍历列表", items='["一","二","三","四"]')
    inner = Step.new("loop")
    inner.children = [Step.new("record"), Step.new("control")]
    skip = Step.new("if")
    skip.inputs.update(test="变量比较", left="{{循环序号}}", right="2")
    skip.children = [Step.new("control"), inner]
    skip.children[0].inputs["action"] = "跳过本次"
    inner.otherwise = True
    leave = Step.new("if")
    leave.inputs.update(test="变量比较", left="{{循环项}}", right="三")
    leave.children = [Step.new("control")]
    outer.children = [skip, Step.new("record"), leave]
    flow = Flow("嵌套", [outer], {"循环项": "原值"})
    db = FlowStore(EnvironmentStore(tmp_path))
    loaded = db.load(db.save(flow))
    assert flow == loaded
    events = []
    runner = FlowRun(loaded, events.append)
    assert asyncio.run(runner.execute(None)) == "完成", events
    assert history == [(1, 1), (1, "一"), (1, 1), (3, "三")]
    assert runner.variables == {"循环项": "原值"}
    outer.inputs.update(mode="指定次数", count="10001")
    assert asyncio.run(FlowRun(flow, events.append).execute(None)) == "失败"
    assert "10000" in events[-1].message


def test_loop_single_and_stop():
    async def exercise():
        loop = Step.new("loop")
        wait = Step.new("wait")
        wait.inputs.update(duration="0.1")
        loop.children.append(wait)
        events = []
        runner = FlowRun(Flow("单步", [loop]), events.append, single=True)
        task = asyncio.create_task(runner.execute(None))
        await runner.paused.wait()
        assert runner.variables["循环序号"] == 1
        runner.resume(single=True)
        await runner.paused.wait()
        assert runner.variables["循环序号"] == 2
        runner.stop()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and not runner.variables
    asyncio.run(asyncio.wait_for(exercise(), 2))
