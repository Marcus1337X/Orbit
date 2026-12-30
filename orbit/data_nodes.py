from random import Random

from .visual import matching_lines, screen_count, screen_lines, visual_points

WAIT_TYPES = ("固定时间", "区间时间", "元素出现", "元素消失", "文字出现", "文字消失", "页面加载")
READ_TYPES = ("元素文本", "属性", "链接", "数量", "元素列表", "识别文字", "文字计数")


def wait_fields(values):
    return {"condition"} | {
        "固定时间": {"duration"}, "区间时间": {"period"},
        "元素出现": {"selector"}, "元素消失": {"selector"}, "页面加载": set(),
        "文字出现": {"visual"}, "文字消失": {"visual"},
    }[values["condition"]]


async def wait_for(run, condition, **params):
    if condition not in ("固定时间", "区间时间") and run.page is None:
        raise ValueError("请先添加启动环境步骤")
    if condition == "页面加载":
        await run.page.wait_for_load_state("load", timeout=0)
    elif "visual" in params:
        while True:
            await run.gate.wait()
            count = await screen_count(run.page, params["visual"])
            if bool(count) == condition.endswith("出现"):
                break
            await run.delay(500)
    elif condition.startswith("元素"):
        state = "visible" if condition == "元素出现" else "hidden"
        await run.page.locator(params["selector"]).wait_for(state=state, timeout=0)
    else:
        if condition == "固定时间":
            duration = params["duration"]
        else:
            rng = Random(run.current.id)
            duration = rng.randint(*params["period"])
        await run.delay(duration)
        return f"{duration / 1000:g}"
    return condition


def read_fields(values):
    if values["read"] == "识别文字":
        return {"read"}
    if values["read"] == "文字计数":
        return {"read", "visual"}
    keys = {"selector", "read"}
    if values["read"] == "属性":
        keys.add("attribute")
    return keys


async def read_data(run, read, selector=None, attribute=None, visual=None, mode="元素"):
    if read == "识别文字":
        return "\n".join(await screen_lines(run.page))
    if read == "文字计数" or (mode == "视觉" and read == "数量"):
        return await screen_count(run.page, visual)
    if mode == "视觉":
        if read in ("元素列表", "元素文本"):
            lines = await matching_lines(run.page, visual)
            if read == "元素列表":
                return lines
            if len(lines) != 1:
                raise ValueError("请指定能唯一匹配一行的文字")
            return lines[0]
        point, = await visual_points(run.page, [visual])
        result = await run.page.evaluate("""([point, name]) => {
            const el = document.elementFromPoint(...point);
            if (!el) return null;
            if (name === null) return el.closest('a[href], area[href]')?.href ?? null;
            const owner = el.closest('a,button,label,[role="button"]');
            return el.getAttribute(name) ?? owner?.getAttribute(name) ?? null;
        }""", [point, attribute])
        if result is None:
            raise ValueError("目标文字所在元素没有指定属性或链接")
        return result
    locator = run.page.locator(selector)
    if read == "数量":
        return await locator.count()
    if read == "元素列表":
        return await locator.all_inner_texts()
    if read == "元素文本":
        return await locator.inner_text(timeout=0)
    if read == "链接":
        result = await locator.evaluate("el => el.href || null", timeout=0)
    else:
        result = await locator.get_attribute(attribute, timeout=0)
    if result is None:
        raise ValueError("未找到指定属性或链接")
    return result
