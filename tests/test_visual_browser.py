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


def test_visual_targets(kernel, tmp_path):
    async def exercise(page):
        await page.set_viewport_size({"width": 960, "height": 640})
        await page.set_content("""
            <style>
            body {margin:50px; font:32px Arial}
            a,label,p {display:block; margin:28px 0; color:black; text-decoration:none}
            </style>
            <p>Order confirmed</p><p>Order pending</p>
            <a href="https://example.org/details" title="item"><span>Details</span></a>
            <label for="upload">Upload</label><input type=file hidden id="upload">
            <a download="sample.txt" href="data:text/plain,downloaded">Download</a>
            <div style="height:1500px"></div>
        """)
        source = tmp_path / "source.txt"
        source.write_text("sample")
        destination = tmp_path / "result.txt"
        flow = Flow("视觉目标", variables={"target": "Details"})

        def add(kind, text, output="", **values):
            step = Step.new(kind)
            step.inputs.update(mode="视觉", visual=text, selector="#unused", **values)
            step.output = output
            flow.steps.append(step)

        add("wait", "{{target}}", condition="元素出现")
        add("wait", "Absent", condition="元素消失")
        add("if", "Details", "clickable", test="元素可点击")
        add("if", "Order", "contains", test="元素包含文字", right="pending")
        add("if", "Absent", "missing", test="元素不存在")
        add("data", "Order", "count", read="数量")
        add("data", "Order", "items", read="元素列表")
        add("data", "Details", "text", read="元素文本")
        add("data", "Details", "link", read="链接")
        add("data", "Details", "title", read="属性", attribute="title")
        add("browser", "Upload", action="上传文件", file=str(source))
        add("browser", "Download", action="下载文件", file=str(destination))
        add("mouse", "Details", action="滚动")
        events = []
        run = FlowRun(flow, events.append)
        assert await run.execute(page) == "完成", events[-5:]
        values = run.variables
        assert values["clickable"] and values["contains"] and values["missing"]
        assert values["count"] == len(values["items"]) == 2
        assert values["text"] == "Details" and values["title"] == "item"
        assert values["link"] == "https://example.org/details"
        assert await page.locator("#upload").evaluate("el => el.files[0].name") == source.name
        assert destination.read_text() == "downloaded"
        await page.wait_for_function("scrollY > 0", timeout=3000)

    exercise_page(kernel, tmp_path, exercise)
