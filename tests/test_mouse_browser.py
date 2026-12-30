import asyncio

import pytest

from orbit.browser import Browsers
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, Step
from orbit.picker import inspect_element, verify_element, record_motion
from orbit.mouse import trajectory


@pytest.mark.parametrize("headless", [True, False])
def test_mouse_browser(headless, kernel, tmp_path, monkeypatch):
    async def exercise(page):
        await page.set_content("""<style>button {width:100px;height:50px}</style>
            <button id="source">Start</button><button id="end">End</button>
            <script>window.events=[];for (const name of ['mousedown','mouseup','dblclick','click','contextmenu','wheel'])
              document.addEventListener(name,e=>{events.push(name+':'+e.target.id);e.preventDefault()})
            </script>""")

        async def events():
            return await page.evaluate("window.events", isolated_context=False)

        async def pick(cancel=False):
            ready = asyncio.Event()
            task = asyncio.create_task(inspect_element(page, ready))
            await asyncio.wait_for(ready.wait(), 5)
            await page.mouse.move(40, 25)
            if cancel:
                await page.keyboard.press("Escape")
            else:
                await page.mouse.click(40, 25)
            return await asyncio.wait_for(task, 5)

        assert await pick(True) == ""
        rule = await pick()
        assert rule == "#source"
        assert not await events()
        await verify_element(page, rule)
        task = asyncio.create_task(record_motion(page))
        await page.wait_for_selector("dialog")
        await page.mouse.move(20, 21)
        await asyncio.sleep(.05)
        await page.mouse.click(60, 80)
        assert trajectory(await asyncio.wait_for(task, 3))[-1][:2] == (60, 80)
        await page.evaluate("window.events=[]", isolated_context=False)
        await page.evaluate("document.body.style.marginLeft='32px'")

        async def act(action, **options):
            step = Step.new("mouse")
            step.inputs.update(action=action, selector=rule, target="#end", move_ms="0.1", **options)
            step.timeout = 2
            logs = []
            result = await FlowRun(Flow("操作", [step]), logs.append).execute(page)
            return result, logs[-1].message

        for action in ("悬停", "左键", "双击", "右键", "滚动", "拖拽"):
            status, message = await act(action)
            assert status == "完成", message
        received = await events()
        assert {"click:source", "dblclick:source", "contextmenu:source", "wheel:source", "mouseup:end"} <= set(received)
        assert (await act("左键", aim="偏移", offset_x="20"))[0] == "完成"
        # 以固定的识别结果验证命中、拖拽及悬停后的安全检查。实际 OCR 另测。
        calls = []

        async def locate(page, texts):
            calls.append(texts)
            return [{"Start": (50, 25), "End": (160, 25)}[text] for text in texts]

        monkeypatch.setattr("orbit.visual.visual_points", locate)
        visual = dict(mode="视觉", visual="Start", path="贝塞尔")
        await page.evaluate("window.events=[]", isolated_context=False)
        assert (await act("左键", **visual))[0] == "完成"
        assert (await act("拖拽", visual_target="End", **visual))[0] == "完成"
        assert calls == [["Start"], ["Start", "End"]]
        assert {"click:source", "mouseup:end"} <= set(await events())
        await page.evaluate("""document.querySelector('#source').addEventListener('mouseenter', event => {
            event.target.textContent = 'Changed';
        }, {once:true})""")
        before = await events()
        assert (await act("左键", **visual))[0] == "失败"
        assert await events() == before
        for rule in ("button", "#missing"):
            assert (await act("左键"))[0] == "失败"
        rule = "#source"
        await page.evaluate("""document.body.insertAdjacentHTML('beforeend',
            '<div style="position:fixed;inset:0;background:white"></div>')""")
        assert (await act("左键"))[0] == "失败"
        assert await events() == before

    async def run():
        store = EnvironmentStore(tmp_path)
        key = store.create("鼠标", headless)
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            await browsers.start(store.list()[0], workflow=True)
            await exercise(browsers.contexts[key].pages[0])
        finally:
            await browsers.close()

    asyncio.run(run())
