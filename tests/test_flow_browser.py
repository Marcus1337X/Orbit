import asyncio
from pathlib import Path

import pytest

from conftest import browser_pids, local_origin
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowStore, Step
from orbit.window import MainWindow


def test_empty_list_preview(qtbot, kernel, tmp_path):
    from PySide6.QtWidgets import QLineEdit
    from orbit.environments import PREVIEW_ID

    store = EnvironmentStore(tmp_path)
    create = Step.new("environment")
    launch = Step.new("environment")
    launch.inputs["action"] = "启动环境"
    mouse = Step.new("mouse")
    FlowStore(store).save(Flow("预览", [create, launch, mouse]))
    window = MainWindow(kernel, store)
    worker = window.worker
    try:
        window.show()
        window.title_bar.tabs[1].click()
        view = window.flows
        view.tree.setCurrentItem(view.items[mouse.id])
        assert view.preview.isVisible() and view.preview.isEnabled()
        view.preview.click()
        qtbot.waitUntil(lambda: window.states.get(PREVIEW_ID) == "running", timeout=90000)
        assert not store.list() and not view.run_button.isEnabled()
        directory = worker.preview_dir.name
        page = worker.browsers.contexts[PREVIEW_ID].pages[0]
        with local_origin() as origin:
            async def prepare():
                await page.goto(origin)
                await page.set_content('<button id="save">Save</button>')

            ready = asyncio.run_coroutine_threadsafe(prepare(), worker.loop)
            qtbot.waitUntil(ready.done, timeout=20000)
            ready.result()
            field = view.params.findChild(QLineEdit, "input_selector")
            field.setText("#save")
            view.pick("验证", field)
            qtbot.waitUntil(lambda: not view.phase, timeout=10000)
            assert view.summary.text() == "验证通过"
            view.tree.setCurrentItem(view.items[create.id])
            assert view.preview.isVisible() and view.preview.text() == "关闭环境"
            view.preview.click()
            qtbot.waitUntil(window.browser_available, timeout=30000)
            assert not Path(directory).exists()
            assert not worker.browsers.contexts and not store.list()
            assert view.run_button.isEnabled()
    finally:
        window.close()
        qtbot.waitUntil(lambda: not worker.isRunning(), timeout=40000)


@pytest.mark.parametrize("headless", [False, True])
def test_flow_browser(qtbot, kernel, tmp_path, headless):
    before = browser_pids(kernel)
    store = EnvironmentStore(tmp_path)
    with local_origin() as origin:
        first = Step.new("open")
        first.inputs["url"] = "{{站点}}"
        first.output = "当前网址"
        wait = Step.new("wait")
        wait.inputs["duration"] = "0.1"
        last = Step.new("open")
        last.inputs["url"] = "{{当前网址}}next"
        create = Step.new("environment")
        create.inputs.update(mode="有头" if headless else "无头")
        launch = Step.new("environment")
        launch.inputs.update(action="启动环境", launch="无头" if headless else "有头")
        FlowStore(store).save(Flow("测试", [create, launch, first, wait, last], {"站点": origin}))
        window = MainWindow(kernel, store)
        view = window.flows
        worker = window.worker
        try:
            window.show()
            window.title_bar.tabs[1].click()
            view.single_button.click()
            assert not window.browser_available()
            qtbot.waitUntil(lambda: view.phase in ("已暂停", ""), timeout=90000)
            assert view.phase == "已暂停", view.logs.toPlainText()
            assert not worker.browsers.contexts
            for step in (launch, first):
                view.single_button.click()
                qtbot.waitUntil(lambda: view.items[step.id].text(1) == "成功" and view.phase == "已暂停"
                                or not view.phase, timeout=90000)
                assert view.phase == "已暂停", view.logs.toPlainText()
            assert view.items[first.id].text(1) == "成功"
            assert view.items[wait.id].text(1) == "等待中"
            view.single_button.click()
            qtbot.waitUntil(lambda: view.items[wait.id].text(1) == "成功" and view.phase == "已暂停")
            view.pause_button.click()
            qtbot.waitUntil(lambda: not view.phase, timeout=30000)
            assert view.summary.text() == "完成", view.logs.toPlainText()
            assert origin + "/next" in view.logs.toPlainText()
            env, = store.list()
            assert window.state(env) == "running"
            assert not window.browser_available() and not view.run_button.isEnabled()
            assert view.preview.isVisible() and view.preview.text() == "关闭环境"
            assert view.preview_target().headless == headless
            context = worker.browsers.contexts[env.id]
            assert context.pages[0].url == origin + "/next"
            view.preview.click()
            qtbot.waitUntil(window.browser_available, timeout=30000)
            assert not worker.browsers.contexts and view.run_button.isEnabled()
            assert bool(store.list()[0].headless) != headless

            view.flow.steps[2].enabled = False
            view.flow.steps[3].inputs["duration"] = "60"
            view.flow.steps[3].timeout = 90
            view.start(create.id)
            qtbot.waitUntil(lambda: view.items[wait.id].text(1) == "执行中" or not view.phase, timeout=90000)
            assert view.phase == "运行中", view.logs.toPlainText()
            assert view.items[first.id].text(1) == "跳过"
            view.pause_button.click()
            qtbot.waitUntil(lambda: view.phase == "已暂停")
            if headless:
                context, = worker.browsers.contexts.values()
                closed = asyncio.run_coroutine_threadsafe(context.close(), worker.loop)
                qtbot.waitUntil(closed.done, timeout=30000)
                closed.result()
                expected = "浏览器异常退出"
            else:
                view.stop_button.click()
                expected = "已停止"
            qtbot.waitUntil(lambda: not view.phase, timeout=30000)
            assert view.summary.text() == expected, view.logs.toPlainText()
            assert view.items[last.id].text(1) == "跳过"
            assert window.browser_available() and not worker.browsers.contexts
        finally:
            window.close()
            qtbot.waitUntil(lambda: not worker.isRunning(), timeout=40000)
    assert browser_pids(kernel) == before
