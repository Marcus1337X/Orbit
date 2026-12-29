from random import Random

WAIT_TYPES = ("固定时间", "区间时间", "元素出现", "元素消失", "页面加载")
READ_TYPES = ("元素文本", "属性", "链接", "数量", "元素列表")


def wait_fields(values):
    return {"condition"} | {
        "固定时间": {"duration"}, "区间时间": {"period", "seed"},
        "元素出现": {"selector"}, "元素消失": {"selector"}, "页面加载": set(),
    }[values["condition"]]


async def wait_for(run, condition, **params):
    if condition == "页面加载":
        await run.page.wait_for_load_state("load", timeout=0)
    elif condition.startswith("元素"):
        state = "visible" if condition == "元素出现" else "hidden"
        await run.page.locator(params["selector"]).wait_for(state=state, timeout=0)
    else:
        if condition == "固定时间":
            duration = params["duration"]
        else:
            rng = Random(f"{params['seed']}:{run.current.id}")
            duration = rng.randint(*params["period"])
        await run.delay(duration)
        return f"{duration / 1000:g}"
    return condition


def read_fields(values):
    keys = {"selector", "read"}
    if values["read"] == "属性":
        keys.add("attribute")
    return keys


async def read_data(run, read, selector, attribute=None):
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
