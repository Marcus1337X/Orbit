import json
import operator
from decimal import Decimal, InvalidOperation

from .mouse import HIT_TEST
from .visual import VisualMatchError, matching_lines, screen_count, visual_points


MAX_ITERATIONS = 10000
TEST_FIELDS = {
    "元素存在": ("selector",),
    "元素可见": ("selector",),
    "元素可点击": ("selector",),
    "页面包含文字": ("right",),
    "画面文字": ("visual",),
    "元素包含文字": ("selector", "right"),
    "网址包含内容": ("right",),
    "变量比较": ("left", "op", "right"),
    "上一步成功": (),
    "元素不存在": ("selector",),
}
TESTS = tuple(TEST_FIELDS)
COMPARE = {"等于": operator.eq, "不等于": operator.ne, "大于": operator.gt, "小于": operator.lt,
           "大于等于": operator.ge, "小于等于": operator.le, "包含": operator.contains}


def branch_fields(values):
    return {"test", *TEST_FIELDS.get(values["test"], ())}


async def condition(run, test, **values):
    if test == "上一步成功":
        return run.previous_success is True
    if test != "变量比较":
        if run.page is None:
            raise ValueError("请先添加启动环境步骤")
        if test == "网址包含内容":
            return values["right"] in run.page.url
        if "visual" in values:
            text = values["visual"]
            if test == "元素包含文字":
                return any(values["right"] in line for line in await matching_lines(run.page, text))
            if test == "元素可点击":
                try:
                    point, = await visual_points(run.page, [text])
                except VisualMatchError:
                    return False
                return await run.page.evaluate(f"""point => {{
                    const el = document.elementFromPoint(...point);
                    return !!el && !!({HIT_TEST})(el, point);
                }}""", point)
            exists = await screen_count(run.page, text) > 0
            return not exists if test == "元素不存在" else exists
        if test == "页面包含文字":
            return await run.page.evaluate(
                "text => !!document.body?.checkVisibility() && document.body.innerText.includes(text)",
                values["right"],
            )
        target = run.page.locator(values["selector"])
        if test in ("元素存在", "元素不存在"):
            exists = await target.count() > 0
            return exists if test == "元素存在" else not exists
        if test == "元素可点击":
            # 复用鼠标操作的命中检查，不移动鼠标、不滚动页面。
            return await target.evaluate_all(f"els => els.length === 1 && !!({HIT_TEST})(els[0])")
        return await target.evaluate_all("""(els, text) => els.some(el => {
            const box = el.getBoundingClientRect();
            return box.width > 0 && box.height > 0 &&
                el.checkVisibility({opacityProperty: true, visibilityProperty: true}) &&
                (text == null || (el.innerText ?? el.textContent).includes(text));
        })""", values.get("right"))

    a, b, op = values["left"], values["right"], values["op"]
    if op not in ("等于", "不等于", "包含"):
        try:
            a, b = Decimal(a), Decimal(b)
            if not a.is_finite() or not b.is_finite():
                raise InvalidOperation
        except InvalidOperation:
            raise ValueError("大小比较需要两个数字") from None
    return COMPARE[op](a, b)


def loop_fields(values):
    return {"mode", "count" if values["mode"] == "指定次数" else "items"}


async def loop(run, mode, count=None, items=None):
    if mode == "指定次数":
        result = range(1, count + 1)
    else:
        result = json.loads(items)
        if not isinstance(result, list):
            raise ValueError("请选择列表变量")
    if run.iterations + len(result) > MAX_ITERATIONS:
        raise ValueError(f"循环累计不能超过 {MAX_ITERATIONS} 次")
    run.iterations += len(result)
    return result


async def loop_control(run, action):
    if not run.depth:
        raise ValueError("请放在循环内使用")
    return action
