import asyncio
import re
from contextlib import AsyncExitStack, asynccontextmanager
from random import Random

from .trajectory import plan


SAMPLE_HZ = 90
ACTIONS = ("左键", "右键", "双击", "悬停", "滚动", "拖拽")
LOCATIONS = ("元素", "视觉")
DIRECTIONS = ("向下滚动", "向上滚动", "向左滚动", "向右滚动")


def mouse_fields(inputs):
    if inputs["action"] == "滚动":
        return {"action", "direction", "amount", "selector"}
    element = inputs["mode"] == "元素"
    keys = {"action", "mode", "selector" if element else "visual"}
    if inputs["action"] == "拖拽":
        keys.add("target" if element else "visual_target")
    return keys


def scroll_amount(value):
    if not re.fullmatch(r"[0-9]{1,7}", value) or not int(value):
        raise ValueError("滚动距离应为正整数")
    return int(value)


def selector(value):
    if not value:
        raise ValueError("请拾取元素或填写定位规则")
    return value


def distance(value):
    if not re.fullmatch(r"-?[0-9]{1,7}", value):
        raise ValueError("请输入整数像素值")
    return int(value)


def coordinate(value):
    number = distance(value)
    if number < 0:
        raise ValueError("坐标不能为负数")
    return number


def seconds(value):
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,3})?", value) or not 0.1 <= float(value) <= 86400:
        raise ValueError("请填写 0.1 至 86400 秒")
    return round(float(value) * 1000)


def timing(value):
    parts = value.split("-")
    bounds = list(map(seconds, parts))
    if len(parts) > 2 or bounds[0] > bounds[-1]:
        raise ValueError("时间区间无效")
    return bounds[0], bounds[-1]


async def initial_pointer(run):
    # 独立的 80% 和 20% 两段均匀采样叠加。小视窗保留一半宽高作为可用区域。
    point = await run.page.evaluate("""() => [innerWidth, innerHeight].map(size => {
        const span = size - 2 * Math.min(60, size / 4);
        return size / 2 + span * (0.8 * (Math.random() - 0.5) + 0.2 * (Math.random() - 0.5));
    })""")
    await run.page.mouse.move(*point)
    run.pointer = tuple(point)


# 点击可能使元素立即消失，所以在按下之前用当前尺寸计算之后的停留点。
# 每个停留点都相对于原点击位置，避免连续偏移累加后离开附近区域。
AFTER_CLICK = """([x, y]) => {
    const el = document.elementFromPoint(x, y);
    if (!el) return [];
    const rect = el.getBoundingClientRect();
    const rnd = Math.random;
    const choice = rnd();
    if (choice < 0.35) return [[100 + rnd() * 100, x, y]];
    const fine = choice < 0.8;
    const sigma = n => fine ? Math.min(3, Math.max(0.6, n * 0.04))
                            : Math.min(18, Math.max(4, n * 0.2));
    const limit = fine ? 8 : 48;
    const stages = fine ? 1 : 2 + Math.floor(2 * rnd());
    const result = [];
    for (let i = 0; i < stages; i++) {
        const radius = Math.sqrt(-2 * Math.log(1 - rnd()));
        const theta = 2 * Math.PI * rnd();
        const dx = radius * Math.cos(theta) * sigma(rect.width);
        const dy = radius * Math.sin(theta) * sigma(rect.height);
        const scale = limit / Math.max(limit, Math.hypot(dx, dy));
        const px = Math.min(innerWidth - 1, Math.max(0, x + dx * scale));
        const py = Math.min(innerHeight - 1, Math.max(0, y + dy * scale));
        result.push([100 + rnd() * 100, px, py]);
    }
    return result;
}"""


# 同一次页面求值内检查可见区域和实际命中对象，避免把遮挡层当成目标。
HIT_TEST = """(el, point) => {
    const rect = el.getBoundingClientRect();
    const left = Math.max(0, rect.left), right = Math.min(innerWidth, rect.right);
    const top = Math.max(0, rect.top), bottom = Math.min(innerHeight, rect.bottom);
    if (left >= right || top >= bottom || !el.checkVisibility({opacityProperty:true}) ||
        el.closest('[inert], [aria-disabled="true"], :disabled')) return null;
    const [x, y] = point || [(left + right) / 2, (top + bottom) / 2];
    const hit = el.getRootNode().elementFromPoint(x, y);
    return hit && el.contains(hit) ? [x, y] : null;
}"""


async def element_point(page, rule, point=None, *, scroll=True):
    locator = page.locator(rule)
    if await locator.count() > 1:
        raise ValueError("定位不唯一")
    if point is None:
        await locator.wait_for(state="visible", timeout=0)
        if scroll:
            await locator.scroll_into_view_if_needed(timeout=0)
    if await locator.count() != 1:
        raise ValueError("目标不存在或定位不唯一")
    result = await locator.evaluate(HIT_TEST, point, timeout=1000)
    if not result:
        raise ValueError("目标被遮挡、不可操作或已移出视口")
    return tuple(result)


# 反馈时同时检查原对象、实际命中点和视窗，避免重排后点击同名替代元素。
_GEOMETRY = f"""(el, point) => {{
    const pos = ({HIT_TEST})(el, point);
    if (!pos) return null;
    const r = el.getBoundingClientRect();
    return [pos, [Math.min(innerWidth, r.right) - Math.max(0, r.left),
                  Math.min(innerHeight, r.bottom) - Math.max(0, r.top)],
            [innerWidth, innerHeight]];
}}"""


@asynccontextmanager
async def element_target(page, rule, scroll):
    await element_point(page, rule, scroll=scroll)
    locator = page.locator(rule)
    original = await locator.element_handle(timeout=1000)

    async def read(point=None):
        result = await locator.evaluate_all(f"""(els, [original, point]) =>
            els.length === 1 && els[0] === original && ({_GEOMETRY})(original, point)""",
                                            [original, point])
        if not result:
            raise ValueError("目标已变化、被遮挡或定位不唯一")
        return result

    try:
        yield read
    finally:
        await original.dispose()


# 文字随原对象移动时才重新识别，静止期间仅核对目标位置和内容。
_VISUAL_TARGET = f"""point => {{
    const el = document.elementFromPoint(...point);
    if (!el) throw Error("未找到文字所在元素");
    const text = el.textContent;
    let rect = el.getBoundingClientRect();
    return ([check, replacement]) => {{
        if (!el.isConnected || el.textContent !== text) return null;
        const now = el.getBoundingClientRect();
        if (replacement) {{
            point = replacement;
            rect = now;
        }} else if (now.x !== rect.x || now.y !== rect.y ||
                   now.width !== rect.width || now.height !== rect.height) {{
            return check ? null : "moved";
        }}
        const p = check || point;
        if (document.elementFromPoint(...p) !== el) return null;
        return ({_GEOMETRY})(el, p);
    }};
}}"""


@asynccontextmanager
async def visual_target(page, text, point):
    from .visual import visual_points

    handle = await page.evaluate_handle(_VISUAL_TARGET, point)

    async def read(check=None):
        result = await handle.evaluate("(read, args) => read(args)", [check, None])
        if result == "moved":
            updated, = await visual_points(page, [text])
            result = await handle.evaluate("(read, args) => read(args)", [None, updated])
        if not result:
            raise ValueError("目标文字所在位置已变化或被遮挡")
        return result

    try:
        yield read
    finally:
        await handle.dispose()


@asynccontextmanager
async def mouse_targets(page, mode, drag, values):
    if mode == "元素":
        targets = [element_target(page, values["selector"], True)]
        if drag:
            targets.append(element_target(page, values["target"], False))
    else:
        from .visual import visual_points
        texts = [values["visual"]]
        if drag:
            texts.append(values["visual_target"])
        points = await visual_points(page, texts)
        targets = [visual_target(page, text, pt) for text, pt in zip(texts, points, strict=True)]
    async with AsyncExitStack() as stack:
        yield [await stack.enter_async_context(target) for target in targets]


async def move_pointer(run, target, *, cancelled=None):
    """按计划时间推进，暂停或调度延迟后不补发积压的移动事件。"""
    end, size, viewport = await target()
    start = complex(*run.pointer)
    rng = Random()
    motion = await asyncio.to_thread(plan, start, complex(*end), size, viewport, rng)
    elapsed = 0.
    feedback = min(.12, motion.duration / 2)
    corrections = 0
    started = run.active_time()
    while True:
        if cancelled and cancelled():
            return
        # 取下一采样时刻。浏览器响应慢时直接按当前进度取点。
        next_tick = (int(elapsed * SAMPLE_HZ + .5) + 1) / SAMPLE_HZ
        wait = min(motion.duration, next_tick) - (run.active_time() - started)
        if wait > 0 or run.paused.is_set():
            await run.delay(max(.001, wait) * 1000)
        if cancelled and cancelled():
            return
        elapsed = min(motion.duration, run.active_time() - started)
        pos = motion.position(elapsed)
        await run.page.mouse.move(pos.real, pos.imag)
        run.pointer = (pos.real, pos.imag)
        finished = elapsed >= motion.duration
        if not finished and elapsed < feedback:
            continue
        if cancelled:
            if finished:
                return
            continue
        point, dimensions, current_view = await target()
        if current_view != viewport:
            raise ValueError("移动期间视窗尺寸发生变化")
        feedback = elapsed + .1
        # 容许小于目标短边 5% 的移动，最终仍按指针实际落点核验。
        tolerance = min(2., min(dimensions) * .05)
        if abs(complex(*point) - motion.end) <= tolerance:
            if finished:
                await target(run.pointer)
                return
            continue
        if corrections >= 3:
            raise ValueError("目标持续移动，请等待页面稳定")
        updated = await asyncio.to_thread(motion.redirect, elapsed, complex(*point), dimensions, viewport, rng)
        if updated is None:
            # 当前速度与边界不允许立即转向，沿原曲线到下一采样点再求解。
            feedback = elapsed
            continue
        motion = updated
        started = run.active_time()
        elapsed = 0.
        feedback = min(.1, motion.duration / 2)
        corrections += 1


async def click(run, action, source, verify):
    page = run.page
    plan = await page.evaluate(AFTER_CLICK, source)
    navigated = False

    def changed(frame):
        nonlocal navigated
        if frame == page.main_frame:
            navigated = True

    def interrupted():
        return navigated or page.is_closed() or run.page != page

    page.on("framenavigated", changed)
    try:
        button = "right" if action == "右键" else "left"
        for count in range(1, 3 if action == "双击" else 2):
            if interrupted():
                raise ValueError("点击期间页面已切换")
            await verify()
            try:
                await page.mouse.down(button=button, click_count=count)
            finally:
                if not page.is_closed():
                    await page.mouse.up(button=button, click_count=count)
        for wait, x, y in plan:
            if interrupted():
                break
            await run.delay(wait)
            if not interrupted() and (x, y) != source:
                async def nearby():
                    viewport = await page.evaluate("[innerWidth, innerHeight]")
                    return (x, y), (48, 48), viewport

                await move_pointer(run, nearby, cancelled=interrupted)
    finally:
        page.remove_listener("framenavigated", changed)


async def mouse_action(run, action, mode="元素", **values):
    page = run.page
    mouse = page.mouse
    drag = action == "拖拽"
    if action == "滚动":
        amount = values["amount"]
        dx, dy = {"向下滚动": (0, amount), "向上滚动": (0, -amount),
                  "向左滚动": (-amount, 0), "向右滚动": (amount, 0)}[values["direction"]]
        if not values.get("selector"):
            await page.evaluate("([x, y]) => window.scrollBy({left:x, top:y, behavior:'instant'})", [dx, dy])
            return action
    async with mouse_targets(page, mode, drag, values) as targets:
        await move_pointer(run, targets[0])
        source = run.pointer

        async def verify():
            await targets[0](source)

        if drag:
            await targets[1]()
            await verify()
            try:
                await mouse.down()
                await move_pointer(run, targets[1])
                # HTML5 拖放要求目标收到 dragover 后才能释放。
                await mouse.move(*run.pointer)
                await targets[1](run.pointer)
            except BaseException:
                if not page.is_closed():
                    await page.keyboard.press("Escape")
                    await mouse.move(*source)
                    run.pointer = source
                raise
            finally:
                if not page.is_closed():
                    await mouse.up()
        elif action in ("左键", "双击", "右键"):
            await click(run, action, source, verify)
        elif action == "滚动":
            await mouse.wheel(dx, dy)
    return action
