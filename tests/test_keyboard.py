import asyncio
from pathlib import Path
from random import Random
from types import SimpleNamespace

import pytest

from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowStore, Step
from orbit.keyboard import _press, _timeline, run_script, validate_key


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
    from orbit.script_view import Scripts
    from orbit.window import MainWindow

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


def test_key_sequence_cleanup():
    class Keyboard:
        def __init__(self):
            self.events = []

        async def down(self, key):
            self.events.append(("down", key))

        async def up(self, key):
            self.events.append(("up", key))

    async def exercise(cancel):
        kb = Keyboard()

        async def delay(ms):
            assert 12 <= ms <= 210
            if cancel and len(kb.events) == 3:
                raise asyncio.CancelledError()

        run = SimpleNamespace(page=SimpleNamespace(keyboard=kb), delay=delay)
        action = _press(run, "Ctrl+Shift+A", Random(4))
        if cancel:
            with pytest.raises(asyncio.CancelledError):
                await action
        else:
            await action
        assert kb.events == [
            ("down", "Control"), ("down", "Shift"), ("down", "a"),
            ("up", "a"), ("up", "Shift"), ("up", "Control"),
        ]

    asyncio.run(exercise(False))
    asyncio.run(exercise(True))
    for key in ("Ctrl++", "Shift+Tab", "Enter", "Meta+Alt+F2", "+"):
        assert validate_key(key) == key
    for key in ("Ctrl+", "Ctrl+Control+A", "a+b", "", "Ctrl+Shift", "Unknown"):
        with pytest.raises(ValueError):
            validate_key(key)


def test_text_timeline():
    clusters = ["e\u0301", "👩🏽‍💻", "\u200b", "\t", "\n", "\x00", " "]
    clusters += list("abcaAabbb") * 30
    events = _timeline(clusters, Random(9))
    assert [s for _, op, s in events if op != "up"] == clusters
    held = set()
    for _, op, key in events:
        if op == "down":
            assert key.lower() not in held
            held.add(key.lower())
        elif op == "up":
            held.remove(key.lower())
        assert len(held) <= 2
    assert not held
