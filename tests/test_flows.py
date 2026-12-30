import asyncio
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton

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
    class Page:
        async def wait_for_load_state(self, state, timeout):
            await asyncio.sleep(1)

    slow.inputs["condition"] = "页面加载"
    slow.timeout = 0.1
    slow.on_error = policy
    next_step.inputs["duration"] = "0.1"
    events = []
    run = FlowRun(Flow("超时", [slow, next_step]), events.append)
    assert asyncio.run(run.execute(Page())) == expected
    assert "超时" in events[2].message
    assert any(e.state == "成功" for e in events) == (policy == "continue")
    slow.inputs.update(condition="固定时间", duration="{{缺少}}")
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
        assert not view.sidebar.findChildren(QLineEdit)
        files = sorted(view.sidebar.findChildren(QPushButton), key=lambda b: b.x())
        assert [b.text() for b in files] == ["新建", "导入", "导出"]
        grid = view.add.parentWidget().layout()
        for row, labels in enumerate((["运行", "单步", "暂停", "停止"], ["步骤", "脚本", "变量", "设置"])):
            controls = [grid.itemAtPosition(row, col).widget() for col in range(4)]
            assert [b.text() for b in controls] == labels
            assert max(b.width() for b in controls) - min(b.width() for b in controls) <= 1
        assert not view.save_file.isEnabled()
        edit("新建", "抓取")
        key = view.key
        edit("命名", "浏览")
        edit("变量", "域名=example.org")
        view.add_step("open")
        view.params.findChild(QLineEdit, "input_url").setText("无效")
        view.start()
        assert "网址" in view.logs.toPlainText() and not view.phase
        view.params.findChild(QLineEdit, "input_url").setText("https://{{域名}}")
        view.name_edit.setText("首页")
        def change_interval():
            dialog = QApplication.activeModalWidget()
            modes = dialog.findChildren(QPushButton, "option")
            assert modes[0].text() == "关闭" and modes[0].isChecked()
            modes[1].click()
            dialog.findChild(QDoubleSpinBox).setValue(200)
            timeout = dialog.findChild(QDoubleSpinBox, "timeout")
            assert not timeout.text()
            qtbot.mouseClick(timeout.lineEdit(), Qt.MouseButton.LeftButton)
            qtbot.keyClicks(timeout, "12.5")
            dialog.accept()

        QTimer.singleShot(0, change_interval)
        view.edit_settings()
        qtbot.waitUntil(lambda: view.store.load(key).interval == 200)
        assert view.store.load(key).timeout == 12.5
        view.add_step("wait", preset={"condition": "文字出现"})
        limit = view.params.findChild(QDoubleSpinBox, "timeout")
        assert "12.5" in limit.lineEdit().placeholderText()
        qtbot.keyClicks(limit, "0.1")
        assert view.current_step().timeout == 0.1
        limit.selectAll()
        qtbot.keyClick(limit, Qt.Key.Key_Backspace)
        assert view.current_step().timeout is None
        view.delete_step()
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
        view.names.setCurrentRow(0)
        assert view.key == key and view.current_step().name == "首页"
        assert not view.current_step().enabled
        view.names.setCurrentRow(1)
        assert view.current_step().name == "新首页"
        assert tree.visualItemRect(tree.topLevelItem(0)).height() >= 50
        for test, match, target in (("元素包含文字", True, True), ("页面包含文字", True, False),
                                    ("上一步成功", False, False)):
            view.add_step("if", preset={"test": test})
            panel = view.params.widget()
            assert not panel.findChild(QComboBox, "input_test")
            assert bool(panel.findChild(QLineEdit, "input_right")) == match
            assert bool(panel.findChild(QLineEdit, "input_selector")) == target
    finally:
        window.close()
        assert window.worker.wait(5000)


def test_step_catalog(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    FlowStore(store).save(Flow("步骤菜单"))
    window = MainWindow(Path("unused"), store)
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        menu = QMenu(view)
        view.node_actions(menu, "append")
        categories = menu.actions()
        assert [a.text() for a in categories] == [
            "环境管理", "网页操作", "等待控制", "鼠标操作", "键盘操作", "数据获取", "条件判断", "循环控制"]
        assert [a.text() for a in categories[0].menu().actions()] == [
            "创建环境", "启动环境", "停止环境", "重置环境", "销毁环境"]
        assert [len(a.menu().actions()) for a in categories[1:]] == [13, 7, 6, 3, 7, 9, 4]
        for category in categories:
            assert category.menu().toolTipsVisible()
            for action in category.menu().actions():
                title = action.text()
                assert len(title) == 4 and action.toolTip() != title
                action.trigger()
                assert view.current_step().name == title
                panel = view.params.widget()
                assert view.name_edit.isVisible() and not view.name_edit.isReadOnly()
                if title in ("固定时间", "区间时间"):
                    assert not panel.findChild(QLineEdit, "input_seed")
                    assert not any(label.isVisible() and label.text() in ("超时时间", "失败处理")
                                   for label in panel.findChildren(QLabel))
                if title in ("文字出现", "文字消失", "画面文字", "文字计数"):
                    field = panel.findChild(QLineEdit, "input_visual")
                    assert field.isVisible() and not panel.findChild(QLineEdit, "input_selector")
                    field.setText("Save")
                    assert view.current_step().parameters()["visual"] == "Save"
                assert not panel.findChild(QComboBox, "input_action")
                if title in ("组合按键", "单独按键"):
                    def choose_key():
                        picker = QApplication.activeModalWidget()
                        if title == "组合按键":
                            qtbot.keyClick(picker, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
                            picker.confirm.click()
                        else:
                            picker.keys["Tab"][0].click()
                    QTimer.singleShot(0, choose_key)
                    panel.findChild(QPushButton, "sideAction").click()
                    expected = "Ctrl+B" if title == "组合按键" else "Tab"
                    assert view.current_step().parameters()["key"] == expected
                if title == "输入文本":
                    assert not panel.findChild(QComboBox, "input_entry")
                    yes = next(b for b in panel.findChildren(QPushButton, "option") if b.text() == "是")
                    yes.click()
                    assert view.current_step().inputs["clear"] == "是"
                if title == "滚动页面":
                    assert not panel.findChild(QComboBox, "input_mode")
                    assert view.current_step().parameters()["amount"] == 500
                if title == "区间时间":
                    panel.findChild(QLineEdit, "input_minimum").setText("0.2")
                    panel.findChild(QLineEdit, "input_maximum").setText("0.8")
                    assert view.current_step().parameters()["period"] == (200, 800)
                panel = view.params.widget()
                if panel.findChild(QLineEdit, "input_selector"):
                    mode = [b for b in panel.findChildren(QPushButton, "option") if b.property("choice") == "mode"]
                    assert [b.text() for b in mode] == ["元素", "视觉"]
                    panel.findChild(QLineEdit, "input_selector").setText("#source")
                    mode[1].click()
                    panel = view.params.widget()
                    assert not panel.findChild(QLineEdit, "input_selector")
                    visual = panel.findChild(QLineEdit, "input_visual")
                    assert visual.isVisible() and visual.placeholderText()
                    visual.setText("Save")
                    next(b for b in panel.findChildren(QPushButton, "option") if b.text() == "元素").click()
                    assert view.params.widget().findChild(QLineEdit, "input_selector").text() == "#source"
                    assert view.current_step().inputs["visual"] == "Save"
        assert len(view.steps) == sum(len(a.menu().actions()) for a in categories)
    finally:
        window.close()
        assert window.worker.wait(5000)
