from conftest import exercise_page
from orbit.flows import Flow, FlowRun, Step


def test_data_and_wait(kernel, tmp_path):
    async def exercise(page):
        await page.set_content('<a href="https://example.org/path" title="标题">网页</a><b>A</b><b>B</b>')
        flow = Flow("读取")

        def add(kind, output="", **options):
            step = Step.new(kind)
            step.inputs.update(options)
            step.output = output
            flow.steps.append(step)
            return step

        add("wait", condition="页面加载")
        add("wait", "间隔", condition="区间时间", period="0.1-0.2")
        add("wait", condition="元素出现", selector="i")
        add("wait", condition="元素消失", selector="i")
        add("data", "名称", selector="a")
        add("data", "链接", read="链接", selector="a")
        add("data", "属性", read="属性", selector="a", attribute="title")
        add("data", "列表", read="元素列表", selector="b")
        add("data", "数量", read="数量", selector="b")
        add("wait", "引用", duration="{{数量}}")
        await page.evaluate("""() => setTimeout(() => {
            let node = document.body.appendChild(document.createElement('i'));
            node.textContent = 'ready'; setTimeout(() => node.remove(), 500)
        }, 400)""")
        events = []
        run = FlowRun(flow, events.append)
        assert await run.execute(page) == "完成", events
        assert 0.1 <= float(run.variables.pop("间隔")) <= 0.2
        assert run.variables == {"名称": "网页", "链接": "https://example.org/path", "属性": "标题",
                                 "列表": ["A", "B"], "数量": 2, "引用": "2"}
        flow.steps.clear()
        add("wait", selector="i", condition="元素出现").timeout = 0.1
        another = FlowRun(flow, events.append)
        assert await another.execute(page) == "失败"
        assert not another.variables and "超时" in events[-1].message
    exercise_page(kernel, tmp_path, exercise)
