import asyncio

import pytest

from orbit.browser import Browsers
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, Step
from orbit.picker import inspect_element, verify_element, record_motion
from orbit.mouse import trajectory


@pytest.mark.parametrize("headless", [True, False])
def test_mouse_browser(headless, kernel, tmp_path):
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
            step.inputs.update(action=action, selector=rule, target="#end", move_ms="60", **options)
            step.timeout = 1500
            logs = []
            result = await FlowRun(Flow("操作", [step]), logs.append).execute(page)
            return result, logs[-1].message

        for action in ("移动", "悬停", "左键", "双击", "右键", "滚动", "拖拽"):
            status, message = await act(action)
            assert status == "完成", message
        received = await events()
        assert {"click:source", "dblclick:source", "contextmenu:source", "wheel:source", "mouseup:end"} <= set(received)
        assert (await act("左键", mode="坐标", x="50", y="25", path="贝塞尔"))[0] == "完成"
        assert (await act("左键", aim="偏移", offset_x="20"))[0] == "完成"
        before = await events()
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
