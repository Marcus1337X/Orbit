import asyncio

import pytest

from conftest import browser_pids, local_origin
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowStore, Step
from orbit.window import MainWindow


@pytest.mark.parametrize("headless", [False, True])
def test_flow_browser(qtbot, kernel, tmp_path, headless):
    before = browser_pids(kernel)
    store = EnvironmentStore(tmp_path)
    env_id = store.create("浏览", not headless)
    with local_origin() as origin:
        first = Step.new("open")
        first.inputs["url"] = "{{站点}}"
        first.output = "当前网址"
        wait = Step.new("wait")
        wait.inputs["duration"] = "0.1"
        last = Step.new("open")
        last.inputs["url"] = "{{当前网址}}next"
        use = Step.new("environment")
        use.inputs.update(action="使用已有环境", match="浏览")
        launch = Step.new("environment")
        launch.inputs.update(action="启动环境", launch="无头" if headless else "有头")
        FlowStore(store).save(Flow("测试", [use, launch, first, wait, last], {"站点": origin}))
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
            assert window.browser_available() and not worker.browsers.contexts
            assert bool(store.list()[0].headless) != headless

            view.flow.steps[2].enabled = False
            view.flow.steps[3].inputs["duration"] = "60"
            view.flow.steps[3].timeout = 90
            view.start(use.id)
            qtbot.waitUntil(lambda: view.items[wait.id].text(1) == "执行中" or not view.phase, timeout=90000)
            assert view.phase == "运行中", view.logs.toPlainText()
            assert view.items[first.id].text(1) == "跳过"
            view.pause_button.click()
            qtbot.waitUntil(lambda: view.phase == "已暂停")
            if headless:
                context = worker.browsers.contexts[env_id]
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
