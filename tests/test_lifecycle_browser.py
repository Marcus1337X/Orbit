from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowStore, Step
from orbit.window import MainWindow


def test_no_environment_required(qtbot, kernel, tmp_path):
    store = EnvironmentStore(tmp_path)
    steps = []
    for action in ("创建环境", "启动环境", "停止环境", "重置环境", "销毁环境"):
        step = Step.new("environment")
        step.inputs.update(action=action, mode="无头")
        steps.append(step)
    FlowStore(store).save(Flow("通用流程", steps))
    window = MainWindow(kernel, store)
    try:
        view = window.flows
        assert view.run_button.isEnabled()
        view.start()
        qtbot.waitUntil(lambda: not view.phase, timeout=150000)
        assert view.summary.text() == "完成", view.logs.toPlainText()
        assert not store.list() and not window.worker.browsers.contexts
        assert not window.environments and window.browser_available()
    finally:
        window.close()
        qtbot.waitUntil(lambda: not window.worker.isRunning(), timeout=40000)
