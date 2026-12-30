import asyncio

import pytest

from orbit import visual


def word(text, x, score=0.99):
    return text, score, [(x, 5), (x + 20, 5), (x + 20, 25), (x, 25)]


def test_word_boxes():
    lines = ["Save changes", "点击下一页"]
    words = [[word("Save", 10), word("changes", 35)], [word(ch, i*20) for i, ch in enumerate(lines[1])]]
    assert visual._match(lines, words, "CHANGES") == (35, 5, 55, 25)
    assert visual._match(lines, words, "Save changes") == (10, 5, 55, 25)
    assert visual._match(lines, words, "下一页") == (40, 5, 100, 25)
    with pytest.raises(ValueError, match="未找到"):
        visual._match(lines, words, "change")
    with pytest.raises(ValueError, match="出现多次"):
        visual._match(["Save Save"], [], "Save")
    with pytest.raises(ValueError, match="出现多次"):
        visual._match(["人人人"], [], "人人")
    with pytest.raises(ValueError, match="无法准确"):
        visual._match(["Save"], [[word("Save", 0, 0.3)]], "Save")
    with pytest.raises(ValueError, match="无法确认"):
        visual._match(["Save"], [], "Save")


def test_stale_page(monkeypatch):
    class Session:
        detached = False

        async def new_cdp_session(self, page):
            return self

        async def send(self, command, options):
            assert command == "Page.captureScreenshot" and not options["captureBeyondViewport"]
            return {"data": "png"}

        async def detach(self):
            self.detached = True

        async def evaluate(self, expr):
            return next(views)

    views = iter([["a", 1, 0, 0, 800, 600], ["a", 1, 0, 10, 800, 600]])
    page = Session()
    page.context = page
    monkeypatch.setattr(visual, "_recognize", lambda data, texts: (None, []))
    with pytest.raises(ValueError, match="滚动"):
        asyncio.run(visual.visual_points(page, ["Save"]))
    assert page.detached


def test_screen_wait_rechecks_until_all_matches_disappear(monkeypatch):
    from orbit.flows import Flow, FlowRun, Step

    frames = iter([(), ("Save Save",), ("Save",), ("Saved",)])
    delays = []

    async def lines(page):
        return next(frames)

    async def delay(ms):
        delays.append(ms)

    monkeypatch.setattr(visual, "screen_lines", lines)
    steps = [Step.new("wait"), Step.new("wait")]
    for step, condition in zip(steps, ("文字出现", "文字消失")):
        step.inputs.update(condition=condition, visual="{{目标}}")
    run = FlowRun(Flow("识别", steps, {"目标": "save"}), lambda _: None)
    run.delay = delay
    assert asyncio.run(run.execute(object())) == "完成"
    assert len(delays) == 2 and all(ms > 0 for ms in delays)
