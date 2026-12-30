import re
from contextlib import asynccontextmanager
from time import monotonic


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


# 保留识别时的命中对象，悬停触发遮挡、位置或文字变化时禁止继续点击。
VISUAL_CHECKS = f"""points => {{
    const hit = {HIT_TEST};
    return points.map(point => {{
        const el = document.elementFromPoint(...point);
        if (!el || !hit(el, point)) throw Error("目标文字所在位置不可操作");
        const rect = el.getBoundingClientRect(), text = el.textContent;
        return () => {{
            const now = el.getBoundingClientRect();
            return el.isConnected && el.textContent === text &&
                now.x === rect.x && now.y === rect.y && now.width === rect.width && now.height === rect.height &&
                document.elementFromPoint(...point) === el && !!hit(el, point);
        }};
    }});
}}"""


@asynccontextmanager
async def mouse_targets(page, mode, drag, values):
    if mode == "元素":
        source = await element_point(page, values["selector"])
        end = await element_point(page, values["target"], scroll=False) if drag else source

        async def verify(target=False):
            if target:
                await element_point(page, values["target"], end)
            else:
                await element_point(page, values["selector"], source)

        if drag:
            await verify()
        yield source, end, verify
        return

    from .visual import visual_points

    texts = [values["visual"]]
    if drag:
        texts.append(values["visual_target"])
    points = await visual_points(page, texts)
    checks = await page.evaluate_handle(VISUAL_CHECKS, points)

    async def verify(target=False):
        if not await checks.evaluate("(checks, index) => checks[index]()", int(target)):
            raise ValueError("目标文字所在位置已变化，请重新识别")

    try:
        yield points[0], points[-1], verify
    finally:
        await checks.dispose()


async def move_pointer(run, end, duration=300, cancelled=None):
    x, y = run.pointer
    dx, dy = end[0] - x, end[1] - y
    count = max(1, (duration + 15) // 16)
    started = monotonic()
    for index in range(1, count + 1):
        remaining = duration * index / count - (monotonic() - started) * 1000
        if remaining > 0:
            await run.delay(remaining)
        if cancelled and cancelled():
            return
        pos = end if index == count else (x + dx * index / count, y + dy * index / count)
        await run.page.mouse.move(*pos)
        run.pointer = pos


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
                await move_pointer(run, (x, y), 100, interrupted)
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
    async with mouse_targets(page, mode, drag, values) as (source, end, verify):
        if drag:
            await move_pointer(run, source, 0)
            await verify()
            await verify(target=True)
            try:
                await mouse.down()
                await verify(target=True)
                await move_pointer(run, end)
                # HTML5 拖放要求目标收到 dragover 后才能释放。
                await mouse.move(*end)
                await verify(target=True)
            except BaseException:
                if not page.is_closed():
                    await page.keyboard.press("Escape")
                    await move_pointer(run, source, 0)
                raise
            finally:
                if not page.is_closed():
                    await mouse.up()
        else:
            await move_pointer(run, source)
            if action in ("左键", "双击", "右键"):
                await click(run, action, source, verify)
            else:
                await verify()
                if action == "滚动":
                    await mouse.wheel(dx, dy)
    return action
