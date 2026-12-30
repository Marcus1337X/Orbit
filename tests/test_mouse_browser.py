import asyncio

import pytest

from conftest import exercise_page
from orbit.browser import Browsers
from orbit.environments import EnvironmentStore
from orbit.flows import Flow, FlowRun, Step
from orbit.picker import inspect_element, verify_element
from orbit.mouse import AFTER_CLICK, initial_pointer


@pytest.mark.parametrize("headless", [True, False])
def test_mouse_browser(headless, kernel, tmp_path, monkeypatch):
    async def exercise(page):
        await page.set_content("""<style>button {width:100px;height:50px;font:24px Arial}</style>
            <button id="source">Start</button><button id="end">End</button>
            <script>window.events=[];for (const name of ['mousedown','mouseup','dblclick','click','contextmenu','wheel'])
              document.addEventListener(name, e => {
                events.push(name+':'+e.target.id);
                if (!e.target.closest('#region')) e.preventDefault();
              }, {passive:false})
            </script>""")

        async def events():
            return await page.evaluate("window.events", isolated_context=False)

        async def pick(cancel=False, text=False, x=40, y=25):
            ready = asyncio.Event()
            task = asyncio.create_task(inspect_element(page, ready, text=text))
            await asyncio.wait_for(ready.wait(), 5)
            await page.mouse.move(x, y)
            if cancel:
                await page.keyboard.press("Escape")
            else:
                await page.mouse.click(x, y)
            return await asyncio.wait_for(task, 15)

        assert await pick(True) == ""
        assert await pick(text=True) == "Start"
        rule = await pick()
        assert rule == "#source"
        for _ in range(2):
            await verify_element(page, rule, actionable=False)
            assert await pick() == rule
        await page.locator(rule).evaluate("el => el.disabled = true")
        await verify_element(page, rule, actionable=False)
        with pytest.raises(ValueError, match="不可操作"):
            await verify_element(page, rule)
        await page.locator(rule).evaluate("el => el.disabled = false")
        assert not await events()
        await verify_element(page, rule)
        run = FlowRun(Flow("初始位置"), lambda _: None)
        run.page = page
        await page.set_viewport_size({"width": 100, "height": 80})
        await initial_pointer(run)
        assert 25 <= run.pointer[0] <= 75 and 20 <= run.pointer[1] <= 60
        await page.set_viewport_size({"width": 960, "height": 640})
        await initial_pointer(run)
        assert 60 <= run.pointer[0] <= 900 and 60 <= run.pointer[1] <= 580
        for _, x, y in await page.evaluate(AFTER_CLICK, [12, 12]):
            assert 0 <= x < 960 and 0 <= y < 640
            assert (x - 12) ** 2 + (y - 12) ** 2 <= 48 ** 2 + 1e-6
        scroll = Step.new("mouse")
        scroll.inputs.update(action="滚动", amount="120")
        await page.evaluate("document.body.style.height='1800px'")
        assert await FlowRun(Flow("滚动", [scroll]), lambda _: None).execute(page) == "完成"
        assert await page.evaluate("scrollY") == 120
        await page.evaluate("""() => {
            window.scrollTo(0, 0);
            document.body.insertAdjacentHTML('beforeend',
                '<div id="region" style="height:130px; width:200px; overflow:auto">' +
                '<div style="height:640px">Scrollable area</div></div>');
        }""")
        scroll.inputs["selector"] = "#region"
        assert await FlowRun(Flow("局部滚动", [scroll]), lambda _: None).execute(page) == "完成"
        await page.wait_for_function("document.querySelector('#region').scrollTop > 0", timeout=3000)
        assert await page.evaluate("scrollY") == 0
        await page.evaluate("document.querySelector('#region').remove()")
        await page.evaluate("window.events=[]", isolated_context=False)
        await page.evaluate("document.body.style.marginLeft='32px'")

        async def act(action, **options):
            step = Step.new("mouse")
            step.inputs.update(action=action, selector=rule, target="#end", **options)
            step.timeout = 2
            logs = []
            result = await FlowRun(Flow("操作", [step]), logs.append).execute(page)
            return result, logs[-1].message

        for action in ("悬停", "左键", "双击", "右键", "滚动", "拖拽"):
            status, message = await act(action)
            assert status == "完成", message
        received = await events()
        assert await page.evaluate("scrollY") == 0, received
        assert {"click:source", "dblclick:source", "contextmenu:source", "wheel:source", "mouseup:end"} <= set(received), received
        # 以固定的识别结果验证命中、拖拽及悬停后的安全检查。实际 OCR 另测。
        calls = []

        async def locate(page, texts):
            calls.append(texts)
            return [{"Start": (50, 25), "End": (160, 25)}[text] for text in texts]

        monkeypatch.setattr("orbit.visual.visual_points", locate)
        visual = dict(mode="视觉", visual="Start")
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

        # 指针移动期间让同一个按钮移位，随后以同名新按钮替换，分别检查修正与拒绝。
        await page.set_content("""
            <button id="source" style="position:absolute;left:400px;top:230px;width:96px;height:40px">Start</button>
            <script>
            window.events = [];
            document.addEventListener('click', e => events.push(e.target.id));
            document.addEventListener('mousemove', () => {
                document.querySelector('#source').style.left = '520px';
            }, {once:true});
            </script>
        """)
        moving = Step.new("mouse")
        moving.inputs.update(selector="#source", action="悬停")
        runner = FlowRun(Flow("移位", [moving]), lambda _: None)
        assert await runner.execute(page) == "完成"
        assert runner.pointer == pytest.approx((568, 250), abs=1)
        await page.evaluate("""document.addEventListener('mousemove', () => {
            const target = document.querySelector('#source');
            target.replaceWith(target.cloneNode(true));
        }, {once:true})""")
        assert (await act("左键"))[0] == "失败"
        assert not await events()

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


def test_visual_text_picker(kernel, tmp_path):
    async def exercise(page):
        await page.set_viewport_size({"width": 960, "height": 640})
        await page.set_content("""
            <style>body {font:32px Arial} p {width:max-content;margin:18px 0}</style>
            <p id="first">First visible line</p><p id="second">Second visible line</p>
            <img id="poster" width="360" height="100" alt=""
              src="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='360' height='100'%3E%3Crect width='100%25' height='100%25' fill='white'/%3E%3Ctext x='24' y='66' font-size='40' font-family='Arial' fill='black'%3EImage label%3C/text%3E%3C/svg%3E">
            <canvas id="canvas" width="420" height="100" style="display:block;margin-top:24px"></canvas>
            <script>
              const canvas = document.querySelector('#canvas'), ctx = canvas.getContext('2d');
              ctx.fillStyle = 'white'; ctx.fillRect(0, 0, canvas.width, canvas.height);
              ctx.fillStyle = 'black'; ctx.font = '40px Arial'; ctx.fillText('Canvas label', 24, 66);
              window.events = [];
              document.addEventListener('click', () => events.push('page click'));
            </script>
        """)

        async def pick(point=None, cancel=False):
            ready = asyncio.Event()
            task = asyncio.create_task(inspect_element(page, ready, text=True))
            await asyncio.wait_for(ready.wait(), 5)
            if cancel:
                await page.keyboard.press("Escape")
            else:
                await page.mouse.move(*point)
                await page.mouse.click(*point)
            return await asyncio.wait_for(task, 15)

        async def center(selector):
            box = await page.locator(selector).bounding_box()
            return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

        assert await pick(cancel=True) == ""
        assert await pick(await center("#second")) == "Second visible line"
        assert await pick(await center("#poster")) == "Image label"
        assert await pick(await center("#canvas")) == "Canvas label"
        assert await page.evaluate("window.events", isolated_context=False) == []

    exercise_page(kernel, tmp_path, exercise)
