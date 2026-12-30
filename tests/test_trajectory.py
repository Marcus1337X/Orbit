import asyncio
from random import Random

import pytest

from orbit.flows import Flow, FlowRun
from orbit.mouse import move_pointer
from orbit.trajectory import LIMITS, Motion, plan


VIEW = (960, 640)


@pytest.mark.parametrize("start,end", [
    (0j, 951+639j), (959+4j, 959+609j), (700+320j, 0j),
    (30+45j, 30.01+45j), (50+50j, 50+50j),
])
def test_continuous_path(start, end):
    motion = plan(start, end, (42, 18), VIEW, Random(17))
    assert motion.state(0) == [start, 0, 0, 0]
    assert motion.state(motion.duration) == [end, 0, 0, 0]
    for i in range(401):
        point, *derivatives = motion.state(i * motion.duration / 400)
        assert 0 <= point.real < VIEW[0] and 0 <= point.imag < VIEW[1]
        for value, limit in zip(derivatives, LIMITS):
            assert abs(value) <= limit * 1.000001
    for left, right in zip(motion.parts, motion.parts[1:]):
        a = Motion([left], motion.step).state(motion.step)
        b = Motion([right], motion.step).state(0)
        assert a == pytest.approx(b, abs=.0001, rel=1e-7)


def test_replan_matches_in_flight_derivatives():
    rng = Random(9)
    old = plan(80+120j, 520+280j, (80, 24), VIEW, rng)
    elapsed = old.duration * .35
    at = old.state(elapsed)
    assert abs(at[1]) > 10
    new = old.redirect(elapsed, 540+260j, (80, 24), VIEW, rng)
    assert new is not None
    assert new.state(0) == pytest.approx(at, rel=1e-7)
    assert new.state(new.duration) == [540+260j, 0, 0, 0]
    for i in range(101):
        for value, limit in zip(new.state(i * new.duration / 100)[1:], LIMITS):
            assert abs(value) <= limit * 1.000001


def test_seed_and_width():
    def sample(seed, width):
        return plan(40+30j, 200+50j, (width, width), VIEW, Random(seed))

    first = sample(11, 100)
    assert first == sample(11, 100)
    assert first.parts != sample(12, 100).parts
    assert first.duration < sample(11, 1).duration


def test_pause_resume_and_stop():
    async def exercise():
        class Page:
            async def move(self, x, y):
                points.append((x, y))
                if len(points) == 2:
                    run.pause()

        async def target(point=None):
            return (320, 85), (60, 30), VIEW

        run = FlowRun(Flow("移动"), lambda _: None)
        run.page = Page()
        run.page.mouse = run.page
        points = []
        task = asyncio.create_task(move_pointer(run, target))
        await run.paused.wait()
        await asyncio.sleep(.08)
        assert len(points) == 2
        run.resume()
        await task
        assert len(points) > 10
        assert points[-1] == (320, 85)
        points.clear()
        run.pointer = (0, 0)
        run.task = asyncio.create_task(move_pointer(run, target))
        await run.paused.wait()
        run.stop()
        with pytest.raises(asyncio.CancelledError):
            await run.task
        assert len(points) == 2

    asyncio.run(asyncio.wait_for(exercise(), 4))
