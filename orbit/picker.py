import asyncio

from .mouse import element_point


# 浏览器检查模式负责高亮并拦截原始输入。返回规则时不保留 DOM 对象。
RULE = r"""function() {
    const el = this.nodeType === 1 ? this : this.parentElement;
    if (!el || el.ownerDocument !== document || el.getRootNode() !== document)
        throw Error("请在主文档中拾取元素");
    const unique = (rule, target) => {
        const matches = document.querySelectorAll(rule);
        return matches.length === 1 && matches[0] === target;
    };
    const candidates = node => {
        const tag = CSS.escape(node.localName);
        const options = [];
        for (const key of ["data-testid", "data-test", "data-qa", "id", "name",
                           "aria-label", "placeholder", "title", "alt", "href"]) {
            const value = node.getAttribute(key);
            if (!value || value.length > 160 || /[\r\n]/.test(value)) continue;
            if (key === "id") options.push("#" + CSS.escape(value));
            else options.push(tag + "[" + key + "=" + JSON.stringify(value) + "]");
        }
        return options;
    };
    const own = candidates(el);
    for (const rule of own) if (unique(rule, el)) return rule;
    const tag = CSS.escape(el.localName);
    const text = el.textContent.trim().replace(/\s+/g, " ");
    if (text && text.length < 100 && !el.childElementCount) {
        const matches = Array.from(document.querySelectorAll(tag))
            .filter(node => node.textContent.trim().replace(/\s+/g, " ") === text);
        if (matches.length === 1) return tag + ":text-is(" + JSON.stringify(text) + ")";
    }
    for (let parent = el.parentElement; parent; parent = parent.parentElement) {
        for (const scope of candidates(parent)) {
            if (!unique(scope, parent)) continue;
            for (const suffix of [...own, tag]) {
                const rule = scope + " " + suffix;
                if (unique(rule, el)) return rule;
            }
        }
    }
    for (const name of el.classList) {
        const rule = tag + "." + CSS.escape(name);
        if (unique(rule, el)) return rule;
    }
    throw Error("无法生成唯一规则，请手动填写");
}"""


async def inspect_element(page, ready=None):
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
            "objectId": obj["object"]["objectId"], "functionDeclaration": RULE,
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


async def verify_element(page, rule):
    async with asyncio.timeout(5):
        await element_point(page, rule)
        await page.locator(rule).evaluate("""el => { el.animate(
            [{outline:'3px solid #1976d2'}, {outline:'3px solid transparent'}],
            {duration:1200}); }""")


async def record_motion(page):
    try:
        return await page.evaluate(r"""() => new Promise(resolve => {
            const panel = document.createElement("dialog");
            panel.style.cssText = "position:fixed;inset:0;width:100vw;height:100vh;max-width:none;" +
                "max-height:none;background:transparent;padding:0;border:0;margin:0;cursor:crosshair";
            const tip = document.createElement("span");
            tip.textContent = "左键结束录制 · Esc 取消";
            tip.style.cssText = "position:fixed;top:12px;left:12px;padding:8px;background:#334155;color:white";
            panel.append(tip);
            document.documentElement.append(panel);
            const points = [];
            let start;
            function sample(e) {
                const now = Math.round(performance.now());
                start ??= now;
                const ms = (now - start) / 1000;
                if (!points.length || ms > points.at(-1)[2]) points.push([e.clientX, e.clientY, ms]);
            }
            function finish(value) {
                panel.close();
                panel.remove();
                delete globalThis.__orbitCancelMotion;
                resolve(value);
            }
            panel.onmousemove = sample;
            panel.onclick = e => {
                e.stopImmediatePropagation();
                sample(e);
                finish(points.map(p => p.join(",")).join("\n"));
            };
            panel.oncancel = globalThis.__orbitCancelMotion = () => finish("");
            panel.showModal();
        })""")
    finally:
        if not page.is_closed():
            await page.evaluate("globalThis.__orbitCancelMotion?.()")
