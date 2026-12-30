from conftest import exercise_page
from orbit.flows import Flow, FlowRun, Step


def test_element_conditions(kernel, tmp_path):
    async def exercise(page):
        await page.goto("about:blank#orbit-test")
        await page.set_content("""
            <button id="next" onclick="document.body.dataset.clicked='yes'">下一页</button>
            <button id="disabled" disabled>不可用</button>
            <div id="hidden" hidden>隐藏内容</div>
            <div style="position:relative">
                <button id="covered">被遮挡</button>
                <div style="position:absolute;inset:0"></div>
            </div>
            <button id="below" style="position:absolute;top:5000px">下面</button>
        """)
        branch = Step.new("if")
        branch.inputs["selector"] = "#hidden"
        for value in ("1", "2"):
            step = Step.new("wait")
            step.inputs["duration"] = value
            step.output = "分支"
            step.otherwise = value == "2"
            branch.children.append(step)
        for test, expected in (("元素存在", "1"), ("元素不存在", "2")):
            branch.inputs["test"] = test
            run = FlowRun(Flow("判断", [branch]), lambda _: None)
            assert await run.execute(page) == "完成"
            assert run.variables["分支"] == expected

        branch.children.clear()
        branch.output = "结果"
        for test, selector, right, expected in (
            ("元素可见", "#next", "", True),
            ("元素可见", "#hidden", "", False),
            ("元素可见", "#missing", "", False),
            ("元素可点击", "#next", "", True),
            ("元素可点击", "#disabled", "", False),
            ("元素可点击", "#covered", "", False),
            ("元素可点击", "#below", "", False),
            ("元素可点击", "button", "", False),
            ("元素可点击", "#missing", "", False),
            ("页面包含文字", "", "下一页", True),
            ("页面包含文字", "", "隐藏内容", False),
            ("元素包含文字", "#next", "下一", True),
            ("元素包含文字", "#hidden", "隐藏", False),
            ("元素包含文字", "#next", "不可用", False),
            ("网址包含内容", "", "#orbit-test", True),
            ("网址包含内容", "", "#missing", False),
        ):
            branch.inputs.update(test=test, selector=selector, right=right)
            events = []
            run = FlowRun(Flow("判断", [branch]), events.append)
            assert await run.execute(page) == "完成", events
            assert run.variables["结果"] is expected, (test, selector, right)
        assert await page.evaluate("!document.body.dataset.clicked && scrollY === 0")
    exercise_page(kernel, tmp_path, exercise)
