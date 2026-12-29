import asyncio
from pathlib import Path

import pytest

from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowStore, Step
from orbit.keyboard import run_script
from orbit.script_view import Scripts
from orbit.window import MainWindow


def test_script_process():
    async def test():
        logs = []
        assert await run_script("def main():\n print('调试')\n return '中文 123!'", logs.append) == "中文 123!"
        assert logs == ["调试"]
        with pytest.raises(ValueError):
            await run_script("def main(): raise RuntimeError('错误')", logs.append)
        assert "错误" in logs[-1]
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(run_script("import time\ndef main(): time.sleep(10)", logs.append), .25)
    asyncio.run(test())


def test_script_manager(qtbot, tmp_path):
    store = EnvironmentStore(tmp_path)
    flows = FlowStore(store)
    step = Step.new("keyboard")
    flows.save(Flow("输入", [step]))
    window = MainWindow(Path("unused"), store)
    try:
        view = window.flows
        dlg = Scripts(view)
        dlg.name.setText("输入脚本")
        dlg.save()
        key = dlg.list.currentData()
        dlg.new(True)
        dlg.save()
        assert len(flows.scripts()) == 2
        flows.delete_script(dlg.list.currentData())
        dlg.execute()
        qtbot.waitUntil(lambda: dlg.task is None)
        assert dlg.result.text() == "Orbit" and dlg.log.toPlainText() == "测试"
        dlg.code.setPlainText("import time\ndef main(): time.sleep(60)")
        dlg.execute()
        qtbot.wait(150)
        dlg.execute()
        qtbot.waitUntil(lambda: dlg.task is None)
        assert "已停止" in dlg.log.toPlainText()
        step.inputs.update(source="脚本输出", script=key)
        other = flows.save(Flow("复用", [step]))
        assert flows.load(other).steps[0].parameters()["script"] == key
    finally:
        window.close()
        assert window.worker.wait(5000)
