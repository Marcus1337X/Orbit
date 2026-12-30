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
            second.inputs.update(source="脚本输出", script="sample")
            select.inputs.update(action="按键", key="Ctrl+a")
            erase.inputs.update(action="按键", key="Backspace")
            logs = []
            runner = FlowRun(Flow("输入", [first, second]), logs.append)
            runner.scripts = {"sample": "def main():\n print('调试')\n return '世界A!2+%'"}
            assert await runner.execute(page) == "完成", logs
            assert await field.input_value() == " 你好 Aa1!世界A!2+%"
            assert await FlowRun(Flow("按键", [select, erase]), logs.append).execute(page) == "完成"
            assert await field.input_value() == ""

            async def enter(text, clear="否"):
                step = Step.new("keyboard")
                step.inputs.update(text=text, clear=clear)
                return await FlowRun(Flow("校验", [step]), logs.append).execute(page)

            await field.fill("开头旧值结尾")
            await field.evaluate("el => el.setSelectionRange(2, 4)")
            text = " e\u0301👩🏽‍💻\u200b\n中文  "
            assert await enter(text) == "完成", logs
            assert await field.input_value() == "开头" + text + "结尾"

            await page.set_content('<input maxlength=2><input>')
            inputs = page.locator("input")
            await inputs.first.focus()
            assert await enter("a\nb", "是") == "失败"
            assert "单行输入框" in logs[-1].message and await inputs.first.input_value() == ""
            assert await enter("abc") == "失败"
            assert "不一致" in logs[-1].message
            await inputs.first.fill("")
            await inputs.first.evaluate("""el => el.addEventListener("input",
                () => el.nextElementSibling.focus(), {once:true})""")
            assert await enter("ab") == "失败"
            assert "焦点" in logs[-1].message
            assert await inputs.last.input_value() == ""
        finally:
            await browsers.close()
    asyncio.run(run())
