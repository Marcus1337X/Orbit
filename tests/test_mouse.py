import asyncio
from pathlib import Path

import pytest
from PySide6.QtWidgets import QComboBox, QLineEdit, QPushButton, QStyle

from orbit.__main__ import OrbitStyle
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, FlowStore, Step
from orbit.mouse import motion, trajectory
from orbit.window import MainWindow


def test_motion_defaults(tmp_path):
    store = FlowStore(EnvironmentStore(tmp_path))
    values = store.defaults("mouse")
    values["move_ms"] = "0.1-0.2"
    store.save_defaults("mouse", values)
    step = Step.new("mouse")
    step.inputs.update(mode="坐标", action="移动")
    assert step.parameters(defaults=store.defaults("mouse"))["move_ms"] == (100, 200)
    step.inputs["move_ms"] = "0.4"
    assert step.parameters(defaults=values)["move_ms"] == (400, 400)
    step.inputs["move_ms"] = "0.05-0.2"
    with pytest.raises(ValueError):
        step.parameters()
    path = list(motion((0, 0), (100, 0), "贝塞尔", "加速", 160))
    assert path[4][1][1] > 0 and path[4][0] > 0.08 and path[-1] == (.16, (100, 0))
    track = trajectory("2,3,0\n5,6,0.015\n30,40,0.1")
    assert list(motion((2, 3), (30, 40), "轨迹回放", "匀速", 0, track))[1] == (.015, (5, 6))
    with pytest.raises(ValueError):
        trajectory("2,3,0\n5,6,0")


def test_mouse_form(tmp_path, qtbot):
    style = OrbitStyle("Fusion")
    assert style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay) == 3000
    store = EnvironmentStore(tmp_path)
    FlowStore(store).save(Flow("操作", [Step.new("mouse")]))
    window = MainWindow(Path("unused"), store)
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        panel = view.params.widget()
        panel.findChild(QComboBox, "input_action").setCurrentText("拖拽")
        assert panel.findChild(QLineEdit, "input_target").isVisible()
        panel.findChild(QComboBox, "input_mode").setCurrentText("坐标")
        assert not panel.findChild(QLineEdit, "input_selector").isVisible()
        assert panel.findChild(QLineEdit, "input_to_y").isVisible()
        more = next(b for b in panel.findChildren(QPushButton) if b.text() == "更多设置")
        more.click()
        panel.findChild(QLineEdit, "input_move_ms").setText("0.42")
        assert view.current_step().parameters()["move_ms"] == (420, 420)
        next(b for b in panel.findChildren(QPushButton) if b.text() == "恢复默认").click()
        assert "move_ms" not in view.current_step().inputs
    finally:
        window.close()
        assert window.worker.wait(5000)


def test_mouse_reproducible():
    class Page:
        async def evaluate(self, expression):
            return 500, 500

        async def move(self, x, y):
            self.last = x, y

    page = Page()
    page.mouse = page
    step = Step.new("mouse")
    step.inputs.update(mode="坐标", action="移动", x="142", y="32", move_ms="0.1-0.2")
    outputs = []
    for _ in range(2):
        events = []
        assert asyncio.run(FlowRun(Flow("轨迹", [step]), events.append).execute(page)) == "完成"
        outputs.append(events[-1].message.split(" · ", 1)[1])
        assert page.last == (142, 32)
    assert outputs[0] == outputs[1]
