import asyncio

from orbit.browser import Browsers
from orbit.environments import EnvironmentStore
from orbit.flows import Step, Flow, FlowRun


def test_keyboard(kernel, tmp_path):
    async def run():
        store = EnvironmentStore(tmp_path)
        key = store.create("键盘", True)
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            await browsers.start(store.list()[0], workflow=True)
            page = browsers.contexts[key].pages[0]
            await page.set_content('<textarea>旧值</textarea>')
            field = page.locator("textarea")
            await field.focus()
            first, second, select, erase = [Step.new("keyboard") for _ in range(4)]
            first.inputs.update(text=" 你好 Aa1!", clear="是")
            second.inputs.update(source="脚本输出", script="sample", entry="逐字符",
                                 char_ms="0.1-0.2", key_ms="0.1", pause_every="2", pause_ms="0.1")
            select.inputs.update(action="按键", key="Ctrl+a")
            erase.inputs.update(action="按键", key="Backspace")
            logs = []
            runner = FlowRun(Flow("输入", [first, second]), logs.append)
            runner.scripts = {"sample": "def main():\n print('调试')\n return '世界A!2+%'"}
            assert await runner.execute(page) == "完成", logs
            assert await field.input_value() == " 你好 Aa1!世界A!2+%"
            assert await FlowRun(Flow("按键", [select, erase]), logs.append).execute(page) == "完成"
            assert await field.input_value() == ""
        finally:
            await browsers.close()
    asyncio.run(run())
