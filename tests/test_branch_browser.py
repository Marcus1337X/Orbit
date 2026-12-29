from conftest import exercise_page
from orbit.flows import Flow, FlowRun, Step


def test_element_conditions(kernel, tmp_path):
    async def exercise(page):
        await page.set_content("<div>条件</div>")
        branch = Step.new("if")
        branch.inputs["selector"] = "div"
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
    exercise_page(kernel, tmp_path, exercise)
