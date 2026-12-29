import json
import operator
from decimal import Decimal, InvalidOperation


MAX_ITERATIONS = 10000
TESTS = ("元素存在", "元素不存在", "变量比较")
COMPARE = {"等于": operator.eq, "不等于": operator.ne, "大于": operator.gt, "小于": operator.lt,
           "大于等于": operator.ge, "小于等于": operator.le, "包含": operator.contains}


def branch_fields(values):
    return {"test", "left", "op", "right"} if values["test"] == "变量比较" else {"test", "selector"}


async def condition(run, test, **values):
    if test != "变量比较":
        exists = await run.page.locator(values["selector"]).count() > 0
        return exists if test == "元素存在" else not exists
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
