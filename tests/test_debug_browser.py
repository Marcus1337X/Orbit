import asyncio
import gc
import tracemalloc

from conftest import exercise_page
from orbit.flows import Flow, FlowRun, Step


def test_failure_capture_and_soak(kernel, tmp_path):
    async def exercise(page):
        await page.set_content("<b>内容</b>")
        read = Step.new("data")
        read.inputs.update(selector="b")
        read.output = "结果"
        missing = Step.new("data")
        missing.inputs.update(selector="#missing")
        missing.timeout = 0.2
        missing.retries = 1
        missing.on_error = "continue"
        logs = []
        run = FlowRun(Flow("失败", [missing, read]), logs.append)
        run.screenshots = tmp_path
        assert await run.execute(page) == "部分失败"
        assert run.variables["结果"] == "内容"
        assert len(list(tmp_path.glob("*.png"))) == 1
        assert any(e.state == "失败" and e.step_id == missing.id for e in logs)
        loop = Step.new("loop")
        loop.inputs["count"] = "300"
        loop.children = [read]
        flow = Flow("循环", [loop])
        tracemalloc.start()
        try:
            for batch in range(5):
                session = FlowRun(flow, lambda _: None)
                assert await session.execute(page) == "完成"
                assert session.variables == {"结果": "内容"}
                await asyncio.sleep(.1)
                gc.collect()
                if batch == 0:
                    baseline = tracemalloc.get_traced_memory()[0]
            assert tracemalloc.get_traced_memory()[0] - baseline < 8 * 1024 * 1024
            assert len(page.context.pages) == 1
        finally:
            tracemalloc.stop()
    exercise_page(kernel, tmp_path, exercise)
