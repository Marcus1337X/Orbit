import asyncio

from .mouse import element_point
from .selector_rules import RULE
from .visual import picked_text


async def inspect_element(page, ready=None, *, text=False):
    if text:
        return await inspect_visual_text(page, ready)
    session = await page.context.new_cdp_session(page)
    result = asyncio.get_running_loop().create_future()

    def finish(node=None):
        if not result.done():
            result.set_result(node)

    def closed(*_):
        finish()

    page.on("close", closed)
    def navigated(frame):
        if frame == page.main_frame:
            finish()

    page.on("framenavigated", navigated)
    session.on("Overlay.inspectNodeRequested", lambda event: finish(event["backendNodeId"]))
    session.on("Overlay.inspectModeCanceled", closed)
    try:
        await session.send("DOM.enable")
        await session.send("Overlay.enable")
        await session.send("Overlay.setInspectMode", {
            "mode": "searchForNode",
            "highlightConfig": {
                "contentColor": {"r": 49, "g": 130, "b": 206, "a": 0.22},
                "borderColor": {"r": 30, "g": 110, "b": 190, "a": 0.95},
            },
        })
        if ready:
            ready.set()
        node = await result
        if node is None:
            return ""
        frame = (await session.send("Page.getFrameTree"))["frameTree"]["frame"]
        world = await session.send("Page.createIsolatedWorld", {"frameId": frame["id"]})
        obj = await session.send("DOM.resolveNode", {
            "backendNodeId": node, "executionContextId": world["executionContextId"],
        })
        response = await session.send("Runtime.callFunctionOn", {
            "objectId": obj["object"]["objectId"],
            "functionDeclaration": RULE,
            "returnByValue": True,
        })
        if "exceptionDetails" in response:
            raise ValueError(response["result"]["description"].splitlines()[0])
        return response["result"]["value"]
    finally:
        page.remove_listener("close", closed)
        page.remove_listener("framenavigated", navigated)
        if not page.is_closed():
            await session.detach()


async def inspect_visual_text(page, ready=None):
    overlay = await page.evaluate_handle("""() => {
        const dialog = document.createElement('dialog');
        dialog.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;max-width:none;max-height:none;' +
            'padding:0;margin:0;border:0;background:transparent;cursor:crosshair;outline:none';
        const style = document.createElement('style');
        style.textContent = 'dialog[data-orbit-picker]::backdrop {background:transparent}';
        dialog.dataset.orbitPicker = '';
        dialog.append(style);
        let resolve;
        const promise = new Promise(done => resolve = done);
        const finish = point => {
            dialog.close();
            dialog.remove();
            resolve(point);
        };
        const block = event => {
            event.preventDefault();
            event.stopImmediatePropagation();
        };
        for (const type of ['pointerdown','pointerup','mousedown','mouseup','contextmenu','wheel'])
            dialog.addEventListener(type, block);
        dialog.addEventListener('click', event => {
            block(event);
            if (event.button === 0) finish([event.clientX, event.clientY]);
        });
        dialog.addEventListener('cancel', event => {
            block(event);
            finish(null);
        });
        document.documentElement.append(dialog);
        dialog.showModal();
        return {promise, cancel: () => { if (dialog.isConnected) finish(null); }};
    }""")
    try:
        if ready:
            ready.set()
        point = await overlay.evaluate("picker => picker.promise")
        return await picked_text(page, point) if point else ""
    finally:
        if not page.is_closed():
            await overlay.evaluate("picker => picker.cancel()")
        await overlay.dispose()


async def verify_element(page, rule, *, actionable=True):
    async with asyncio.timeout(5):
        locator = page.locator(rule)
        if actionable:
            await element_point(page, rule)
        else:
            if await locator.count() != 1:
                raise ValueError("目标不存在或定位不唯一")
            await locator.wait_for(state="visible", timeout=0)
        await locator.evaluate("""el => {
            el.animate([{outline:'3px solid #1976d2'}, {outline:'3px solid transparent'}], {duration:1200});
        }""")
