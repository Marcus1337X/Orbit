import base64

import pytest

from conftest import exercise_page
from orbit import visual
from orbit.flows import Flow, FlowRun, Step


def test_visual_click(kernel, tmp_path):
    async def exercise(page):
        await page.set_viewport_size({"width": 960, "height": 640})
        await page.set_content("""
            <style>
            body {margin:60px}
            button {background:white; color:black; padding:18px; font:28px Arial; border:1px solid #ccd4db}
            </style>
            <button onclick="this.dataset.clicked='yes'"><span id="save">Save</span> changes</button>
            <p style="font:28px Arial">Download report</p>
        """)
        steps = []
        for kind, params, output in [
            ("wait", {"condition": "文字出现", "visual": "Save"}, ""),
            ("wait", {"condition": "文字消失", "visual": "Absent"}, ""),
            ("if", {"test": "画面文字", "visual": "Download"}, "visible"),
            ("data", {"read": "识别文字"}, "text"),
            ("data", {"read": "文字计数", "visual": "Save"}, "count"),
        ]:
            node = Step.new(kind)
            node.inputs.update(params)
            node.output = output
            steps.append(node)
        events = []
        run = FlowRun(Flow("画面识别", steps), events.append)
        assert await run.execute(page) == "完成", events
        assert run.variables["visible"] is True
        assert run.variables["count"] == 1 and "Save" in run.variables["text"]

        points = await visual.visual_points(page, ["Save", "Download report"])
        assert await page.evaluate("([p, q]) => document.elementFromPoint(...p).id === 'save' && "
                                   "document.elementFromPoint(...q).tagName === 'P'", points)
        step = Step.new("mouse")
        step.inputs.update(mode="视觉", visual="Save", action="左键")
        events = []
        assert await FlowRun(Flow("视觉", [step]), events.append).execute(page) == "完成", events
        assert await page.locator("button").get_attribute("data-clicked") == "yes"

        # 用真实解码的截图验证像素至 CSS 的比例和定位期间变化的拒绝策略。
        data = base64.b64encode(await page.screenshot(scale="css"))
        image = visual._decode(data)
        assert visual._verify(image, [(60, 60, 160, 100)], data, 480, 320) == [(55, 40)]
        await page.evaluate("document.querySelector('button').style.background='black'")
        changed = base64.b64encode(await page.screenshot(scale="css"))
        with pytest.raises(ValueError, match="发生变化"):
            visual._verify(image, [(60, 60, 160, 100)], changed, 480, 320)

    exercise_page(kernel, tmp_path, exercise)
