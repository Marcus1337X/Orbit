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
        points = await visual.visual_points(page, ["Save", "Download report"])
        assert await page.evaluate("([p, q]) => document.elementFromPoint(...p).id === 'save' && "
                                   "document.elementFromPoint(...q).tagName === 'P'", points)
        step = Step.new("mouse")
        step.inputs.update(mode="视觉", visual="Save", action="左键", move_ms="0.1")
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
