import asyncio
from pathlib import Path

import pytest
from PySide6.QtWidgets import QLineEdit, QPushButton, QStyle

from orbit.__main__ import OrbitStyle
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, FlowStore, Step
from orbit.mouse import click
from orbit.window import MainWindow


def test_scroll_fields():
    step = Step.new("mouse")
    step.inputs.update(action="滚动", direction="向左滚动", amount="36")
    assert step.parameters() == {"action": "滚动", "direction": "向左滚动", "amount": 36, "mode": "元素"}
    step.inputs["selector"] = "#list"
    assert step.parameters()["selector"] == "#list"
    for value in ("0", "-1", "0.1"):
        step.inputs["amount"] = value
        with pytest.raises(ValueError):
            step.parameters()


def test_click_stops_when_navigating():
    class Page:
        main_frame = object()

        def __init__(self):
            self.mouse = self
            self.events = []

        async def evaluate(self, expression, source):
            return [[100, 12, 12], [100, 24, 24]]

        def on(self, event, callback):
            self.callback = callback

        def remove_listener(self, event, callback):
            assert callback is self.callback
            self.callback = None

        def is_closed(self):
            return False

        async def down(self, **args):
            self.events.append("down")

        async def up(self, **args):
            self.events.append("up")
            self.callback(self.main_frame)

    async def verify():
        return

    run = FlowRun(Flow("导航"), lambda _: None)
    run.page = Page()
    asyncio.run(click(run, "左键", (10, 10), verify))
    assert run.page.events == ["down", "up"]
    assert run.page.callback is None


def test_mouse_form(tmp_path, qtbot):
    style = OrbitStyle("Fusion")
    assert style.styleHint(QStyle.StyleHint.SH_ToolTip_WakeUpDelay) == 1500
    store = EnvironmentStore(tmp_path)
    step = Step.new("mouse")
    step.inputs["action"] = "拖拽"
    FlowStore(store).save(Flow("操作", [step]))
    window = MainWindow(Path("unused"), store)
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        panel = view.params.widget()
        assert panel.findChild(QLineEdit, "input_target").isVisible()
        next(b for b in panel.findChildren(QPushButton, "option") if b.text() == "视觉").click()
        panel = view.params.widget()
        assert not panel.findChild(QLineEdit, "input_selector")
        assert panel.findChild(QLineEdit, "input_visual_target").isVisible()
        panel.findChild(QLineEdit, "input_visual").setText("文件")
        panel.findChild(QLineEdit, "input_visual_target").setText("回收站")
        view.name_edit.setText("拖动文件")
        next(b for b in panel.findChildren(QPushButton, "option") if b.text() == "左键").click()
        assert view.current_step().name == "拖动文件"
        assert view.current_step().parameters() == {"action": "左键", "mode": "视觉", "visual": "文件"}
        panel = view.params.widget()
        assert view.name_edit.isVisible()
        assert not panel.findChild(QLineEdit, "input_move_ms")
        assert not any(b.text() in ("更多设置", "恢复默认") for b in panel.findChildren(QPushButton))
    finally:
        window.close()
        assert window.worker.wait(5000)


def test_hover_stays_on_target(monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def locate(page, rule, scroll):
        assert rule == "#target"
        async def read(point=None):
            return (142, 32), (40, 20), (500, 500)
        yield read

    monkeypatch.setattr("orbit.mouse.element_target", locate)

    class Page:
        async def move(self, x, y):
            self.last = x, y

    page = Page()
    page.mouse = page
    step = Step.new("mouse")
    step.inputs.update(selector="#target", action="悬停")
    events = []
    run = FlowRun(Flow("悬停", [step]), events.append)
    assert asyncio.run(run.execute(page)) == "完成", events
    assert page.last == run.pointer == (142, 32)


def test_slow_mouse_skips_stale_points_and_excludes_pause(monkeypatch):
    from orbit.mouse import move_pointer

    clock = 0.
    points = []
    checked = []
    run = FlowRun(Flow("悬停"), lambda _: None)
    monkeypatch.setattr("orbit.flows.perf_counter", lambda: clock)

    class Motion:
        duration = .2
        end = 200 + 10j

        def position(self, elapsed):
            return elapsed * 1000 + 10j

    class Page:
        async def move(self, x, y):
            nonlocal clock
            points.append(x)
            clock += .075
            if len(points) == 1:
                run.pause()
                clock += 2
                run.resume()

    async def delay(ms):
        nonlocal clock
        clock += ms / 1000

    async def target(point=None):
        if point is not None:
            checked.append(point)
        return (200, 10), (40, 20), (500, 500)

    monkeypatch.setattr("orbit.mouse.plan", lambda *args: Motion())
    run.delay = delay
    run.page = Page()
    run.page.mouse = run.page
    asyncio.run(move_pointer(run, target))
    assert len(points) == 4
    assert points[1] - points[0] == pytest.approx(75)
    assert points[-1] == 200
    assert checked == [(200, 10)]
