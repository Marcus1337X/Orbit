import re
from contextlib import asynccontextmanager
from random import Random
from time import monotonic


ACTIONS = ("左键", "右键", "双击", "悬停", "滚动", "拖拽")
LOCATIONS = ("元素", "视觉")
PATHS = ("直线", "贝塞尔", "轨迹回放")
EASING = ("匀速", "加速", "减速", "先加后减")
OPTIONS = ("path", "track", "easing", "move_ms", "initial", "start_x", "start_y",
           "aim", "offset_x", "offset_y", "hold_ms", "interval_ms", "seed")


def mouse_fields(inputs):
    action = inputs["action"]
    element = inputs["mode"] == "元素"
    keys = {"action", "mode", "move_ms", "path", "easing", "initial", "interval_ms", "seed"}
    if inputs["path"] == "轨迹回放":
        keys.add("track")
    if inputs["initial"] == "指定":
        keys.update({"start_x", "start_y"})
    if element:
        keys.add("aim")
        if inputs["aim"] == "偏移":
            keys.update({"offset_x", "offset_y"})
    keys.add("selector" if element else "visual")
    if action == "拖拽":
        keys.add("target" if element else "visual_target")
    if action == "滚动":
        keys.update({"dx", "dy"})
    if action in ("左键", "右键", "双击", "拖拽"):
        keys.add("hold_ms")
    return keys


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


def optional_time(value):
    return (0, 0) if value == "关闭" else timing(value)


def trajectory(value):
    points = []
    for line in value.splitlines():
        parts = line.strip().split(",")
        if len(parts) != 3:
            raise ValueError("轨迹格式为 X,Y,秒")
        x, y = (coordinate(part.strip()) for part in parts[:2])
        if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,3})?", parts[2].strip()):
            raise ValueError("轨迹时间应为秒数")
        ms = round(float(parts[2]) * 1000)
        if (not points and ms != 0) or (points and ms <= points[-1][2]):
            raise ValueError("轨迹时间须从 0 开始递增")
        points.append((x, y, ms))
    if len(points) < 2:
        raise ValueError("轨迹至少需要两个点")
    return points


def motion(start, end, path, easing, duration, track=None):
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    if track:
        duration = duration or track[-1][2]
        samples = ((ms / track[-1][2], px, py) for px, py, ms in track)
    else:
        count = max(1, min(6000, (duration + 15) // 16))
        samples = ((i / count, 0, 0) for i in range(1, count + 1))
    for t, px, py in samples:
        # 用反函数安排等距离采样点的发出时间，轨迹回放仍保留原始转折点。
        at = t
        if easing == "加速":
            at = t ** 0.5
        elif easing == "减速":
            at = 1 - (1 - t) ** 0.5
        elif easing == "先加后减":
            at = (t / 2) ** 0.5 if t < 0.5 else 1 - ((1 - t) / 2) ** 0.5
        if track:
            a = px + (x - track[0][0]) * (1 - t) + (end[0] - track[-1][0]) * t
            b = py + (y - track[0][1]) * (1 - t) + (end[1] - track[-1][1]) * t
        else:
            bend = 0.32 * t * (1 - t) if path == "贝塞尔" else 0
            a, b = x + dx * t - dy * bend, y + dy * t + dx * bend
        yield at * duration / 1000, (a, b) if t < 1 else end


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


async def element_point(page, rule, point=None, *, scroll=True, offset=(0, 0)):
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
    if result and offset != (0, 0):
        adjusted = [result[0] + offset[0], result[1] + offset[1]]
        result = await locator.evaluate(HIT_TEST, adjusted, timeout=1000)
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
        offset = (values.get("offset_x", 0), values.get("offset_y", 0))
        source = await element_point(page, values["selector"], offset=offset)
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


async def move_pointer(run, samples):
    start = monotonic()
    for at, pos in samples:
        remaining = at - (monotonic() - start)
        if remaining > 0:
            await run.delay(remaining * 1000)
        await run.page.mouse.move(*pos)
        run.pointer = pos


async def mouse_action(run, action, mode, move_ms, interval_ms, seed, path, easing,
                       initial, hold_ms=(0, 0), **values):
    page = run.page
    mouse = page.mouse
    drag = action == "拖拽"
    rng = Random(f"{seed}:{run.current.id}")
    duration, hold, interval = (rng.randint(*pair) for pair in (move_ms, hold_ms, interval_ms))
    start = (values["start_x"], values["start_y"]) if initial == "指定" else run.pointer
    async with mouse_targets(page, mode, drag, values) as (source, end, verify):
        width, height = await page.evaluate("[innerWidth, innerHeight]")
        samples = list(motion(source if drag else start, end, path, easing, duration, values.get("track")))
        if any(not (0 <= x < width and 0 <= y < height) for _, (x, y) in [(0, source), (0, start), *samples]):
            raise ValueError("坐标超出网页视口")
        if initial == "指定":
            await move_pointer(run, [(0, start)])
        await move_pointer(run, [(0, source)] if drag else samples)
        await verify()
        if action == "滚动":
            await mouse.wheel(values["dx"], values["dy"])
        elif action != "悬停":
            button = "right" if action == "右键" else "left"
            for count in range(1, 3 if action == "双击" else 2):
                if drag:
                    await verify(target=True)
                if count == 2:
                    await verify()
                try:
                    await mouse.down(button=button, click_count=count)
                    if hold:
                        await run.delay(hold)
                    if drag:
                        await verify(target=True)
                        await move_pointer(run, samples)
                        # HTML5 拖放要求目标收到 dragover 后才能释放。
                        await mouse.move(*end)
                        try:
                            await verify(target=True)
                        except Exception:
                            await page.keyboard.press("Escape")
                            await mouse.move(*source)
                            run.pointer = source
                            raise
                finally:
                    await mouse.up(button=button, click_count=count)
    if interval:
        await run.delay(interval)
    return f"{action} · 种子 {seed} · 移动 {samples[-1][0]:g} 秒 · 按住 {hold/1000:g} 秒 · 间隔 {interval/1000:g} 秒"
