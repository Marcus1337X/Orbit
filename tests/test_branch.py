import asyncio

from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, FlowStore, NODES, Node, Step


def test_nested(monkeypatch, tmp_path):
    history = []

    async def record(run):
        history.append((run.variables["循环序号"], run.variables["循环项"]))
        return "完成"

    monkeypatch.setitem(NODES, "record", Node("记录", "clock", {}, record))
    outer = Step.new("loop")
    outer.inputs.update(mode="遍历列表", items='["一","二","三","四"]')
    inner = Step.new("loop")
    inner.children = [Step.new("record"), Step.new("control")]
    skip = Step.new("if")
    skip.inputs.update(test="变量比较", left="{{循环序号}}", right="2")
    skip.children = [Step.new("control"), inner]
    skip.children[0].inputs["action"] = "跳过本次"
    inner.otherwise = True
    leave = Step.new("if")
    leave.inputs.update(test="变量比较", left="{{循环项}}", right="三")
    leave.children = [Step.new("control")]
    outer.children = [skip, Step.new("record"), leave]
    flow = Flow("嵌套", [outer], {"循环项": "原值"})
    db = FlowStore(EnvironmentStore(tmp_path))
    loaded = db.load(db.save(flow))
    assert flow == loaded
    events = []
    runner = FlowRun(loaded, events.append)
    assert asyncio.run(runner.execute(None)) == "完成", events
    assert history == [(1, 1), (1, "一"), (1, 1), (3, "三")]
    assert runner.variables == {"循环项": "原值"}
    outer.inputs.update(mode="指定次数", count="10001")
    assert asyncio.run(FlowRun(flow, events.append).execute(None)) == "失败"
    assert "10000" in events[-1].message


def test_loop_single_and_stop():
    async def exercise():
        loop = Step.new("loop")
        wait = Step.new("wait")
        wait.inputs.update(duration="0.1")
        loop.children.append(wait)
        events = []
        runner = FlowRun(Flow("单步", [loop]), events.append, single=True)
        task = asyncio.create_task(runner.execute(None))
        await runner.paused.wait()
        assert runner.variables["循环序号"] == 1
        runner.resume(single=True)
        await runner.paused.wait()
        assert runner.variables["循环序号"] == 2
        runner.stop()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled() and not runner.variables
    asyncio.run(asyncio.wait_for(exercise(), 2))
