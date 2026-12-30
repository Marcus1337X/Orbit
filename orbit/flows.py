import asyncio
import json
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from random import Random
from time import monotonic, perf_counter
from typing import Awaitable, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from .branches import COMPARE, TESTS, branch_fields, condition, loop, loop_control, loop_fields
from .data_nodes import READ_TYPES, WAIT_TYPES, read_data, read_fields, wait_fields, wait_for
from .environments import EnvironmentStore
from .flow_environment import ENV_ACTIONS, environment_action, environment_fields
from .keyboard import key_action, key_fields, required, validate_key
from .pages import OPERATIONS, browser_action, page_fields
from .mouse import (
    ACTIONS, DIRECTIONS, LOCATIONS, coordinate, initial_pointer, mouse_action, mouse_fields,
    scroll_amount, seconds, selector, timing,
)


@dataclass(frozen=True)
class Parameter:
    label: str
    default: str
    parse: Callable[[str], object]
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Node:
    title: str
    icon: str
    inputs: dict[str, Parameter]
    execute: Callable[..., Awaitable[object]]
    base_fields: Callable[[dict], set] = set

    def fields(self, inputs):
        active = self.base_fields(inputs)
        if "selector" in active:
            active.add("mode")
            if inputs["mode"] == "视觉":
                active.remove("selector")
                active.add("visual")
        return active


def visual_text(value):
    if not value:
        raise ValueError("请填写画面中的文字")
    return value


def web_url(value):
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname or url.port == 0
            or any(c.isspace() for c in value)):
        raise ValueError("请输入完整的 HTTP 或 HTTPS 网址")
    return value


async def open_url(run, url):
    await initial_pointer(run)
    response = await run.page.goto(url, wait_until="domcontentloaded", timeout=0)
    if response and response.status >= 400:
        raise RuntimeError(f"HTTP {response.status}")
    return run.page.url


LOCATION = {
    "mode": Parameter("定位方式", "元素", str, LOCATIONS),
    "selector": Parameter("目标元素", "", selector),
    "visual": Parameter("目标文字", "", visual_text),
}


NODES = {
    "environment": Node("环境操作", "orbit", {
        "action": Parameter("操作", "创建环境", str, ENV_ACTIONS),
        "name": Parameter("环境名称", "", str),
        "mode": Parameter("运行方式", "有头", str, ("有头", "无头")),
        "launch": Parameter("运行方式", "跟随环境", str, ("跟随环境", "有头", "无头")),
    }, environment_action, environment_fields),
    "open": Node("打开网页", "globe", {"url": Parameter("网页地址", "https://www.google.com/", web_url)}, open_url),
    "wait": Node("等待", "clock", {
        "condition": Parameter("等待方式", "固定时间", str, WAIT_TYPES),
        "duration": Parameter("等待时间", "1", seconds),
        "period": Parameter("秒数范围", "0.5-1.5", timing),
        **LOCATION,
    }, wait_for, wait_fields),
    "data": Node("获取数据", "layers", {
        "read": Parameter("获取", "元素文本", str, READ_TYPES),
        **LOCATION,
        "attribute": Parameter("属性名称", "", required),
    }, read_data, read_fields),
    "browser": Node("浏览器操作", "app-window", {
        "action": Parameter("操作", "新建标签页", str, OPERATIONS),
        "url": Parameter("网页地址", "", lambda value: web_url(value) if value else ""),
        "by": Parameter("查找方式", "序号", str, ("序号", "标题", "网址")),
        "match": Parameter("匹配内容", "1", required),
        **LOCATION,
        "file": Parameter("文件路径", "", required),
        "reply": Parameter("处理方式", "确定", str, ("确定", "取消")),
        "prompt": Parameter("输入内容", "", str),
    }, browser_action, page_fields),
    "if": Node("条件判断", "git-branch", {
        "test": Parameter("条件", "元素存在", str, TESTS),
        **LOCATION,
        "left": Parameter("选择变量", "", required),
        "op": Parameter("比较方式", "等于", str, tuple(COMPARE)),
        "right": Parameter("比较内容", "", str),
    }, condition, branch_fields),
    "loop": Node("循环", "repeat", {
        "mode": Parameter("方式", "指定次数", str, ("指定次数", "遍历列表")),
        "count": Parameter("循环次数", "2", coordinate),
        "items": Parameter("选择变量", "", required),
    }, loop, loop_fields),
    "control": Node("循环控制", "step-forward", {
        "action": Parameter("操作", "跳出循环", str, ("跳出循环", "跳过本次")),
    }, loop_control),
    "mouse": Node("鼠标操作", "mouse-pointer-2", {
        "action": Parameter("操作", "左键", str, ACTIONS),
        **LOCATION,
        "target": Parameter("终点元素", "", selector),
        "visual_target": Parameter("终点文字", "", visual_text),
        "direction": Parameter("滚动方向", "向下滚动", str, DIRECTIONS),
        "amount": Parameter("滚动距离", "500", scroll_amount),
    }, mouse_action, mouse_fields),
    "keyboard": Node("键盘操作", "keyboard", {
        "action": Parameter("操作", "输入文本", str, ("输入文本", "按键")),
        "key": Parameter("按键名称", "Enter", validate_key),
        "text": Parameter("文本内容", "", required),
        "script": Parameter("选择脚本", "", required),
        "source": Parameter("输入来源", "固定文本", str, ("固定文本", "脚本输出")),
        "clear": Parameter("清空原文", "否", str, ("否", "是")),
    }, key_action, key_fields),
}

REFERENCE = re.compile(r"\{\{(\w+)\}\}")


@dataclass
class Step:
    kind: str
    name: str
    inputs: dict[str, str]
    id: str = field(default_factory=lambda: uuid4().hex)
    note: str = ""
    enabled: bool = True
    output: str = ""
    timeout: float | None = None
    on_error: str | None = None
    breakpoint: bool = False
    interval: float | None = None
    interval_max: float | None = None
    retries: int | None = None
    screenshot: bool | None = None
    otherwise: bool = False
    children: list["Step"] = field(default_factory=list)

    @property
    def timed_wait(self):
        return self.kind == "wait" and self.inputs["condition"] in ("固定时间", "区间时间")

    @classmethod
    def new(cls, kind):
        node = NODES[kind]
        step = cls(kind, node.title, {k: p.default for k, p in node.inputs.items()})
        if kind in ("environment", "browser"):
            step.name = step.inputs["action"]
        return step

    @classmethod
    def load(cls, data):
        return cls(**{**data, "children": [cls.load(s) for s in data["children"]]})

    def duplicate(self):
        copy = deepcopy(self)
        for step, _ in walk([copy]):
            step.id = uuid4().hex
        return copy

    def parameters(self, variables=None):
        if self.output and not self.output.isidentifier():
            raise ValueError("输出变量名无效")
        result = {}
        node = NODES[self.kind]
        inputs = self.inputs
        active = node.fields(inputs)
        for key, spec in node.inputs.items():
            if key not in active:
                continue
            raw = inputs[key] if key == "text" else inputs[key].strip()
            if spec.choices and raw not in spec.choices:
                raise ValueError(f"{spec.label}选项无效")
            if "{{" in raw or "}}" in raw:
                plain = REFERENCE.sub("", raw)
                if "{{" in plain or "}}" in plain:
                    raise ValueError("变量格式应为 {{名称}}")
                if variables is None:
                    continue
                try:
                    def substitute(match):
                        value = variables[match[1]]
                        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                    raw = REFERENCE.sub(substitute, raw)
                except KeyError as error:
                    raise ValueError(f"变量未定义：{error.args[0]}") from error
            if key == "right" and inputs["test"] != "变量比较" and not raw.strip():
                raise ValueError("请填写匹配内容")
            if key == "selector" and self.kind == "mouse" and inputs["action"] == "滚动" and not raw:
                continue
            result[key] = spec.parse(raw)
        return result


def walk(steps, enabled=True):
    for step in steps:
        active = enabled and step.enabled
        yield step, active
        yield from walk(step.children, active)


@dataclass
class Flow:
    name: str
    steps: list[Step] = field(default_factory=list)
    variables: dict[str, str] = field(default_factory=dict)
    interval: float = 0
    interval_max: float | None = None
    timeout: float = 0
    on_error: str = "stop"
    retries: int = 0
    screenshot: bool = True

    def default_timeout(self, step):
        return self.timeout or (120 if step.kind == "environment" else 30)

    def timeout_for(self, step):
        return step.timeout or self.default_timeout(step)

    def plan(self, start=None):
        steps = list(walk(self.steps))
        index = 0 if start is None else next(i for i, (s, _) in enumerate(steps) if s.id == start)
        parents = {s.id for s, _ in steps[:index] if s.kind in ("if", "loop")
                   and any(child.id == start for child, _ in walk(s.children))}
        return [(s, active and (i >= index or s.id in parents)) for i, (s, active) in enumerate(steps)]


class FlowStore:
    def __init__(self, store: EnvironmentStore):
        self.connect = store.connect
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS flows (id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS scripts (id TEXT PRIMARY KEY, name TEXT UNIQUE, code TEXT)")

    def scripts(self):
        with self.connect() as db:
            return {key: (name, code) for key, name, code in db.execute("SELECT id,name,code FROM scripts")}

    def save_script(self, key, name, code):
        with self.connect() as db:
            db.execute("INSERT INTO scripts VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "name=excluded.name, code=excluded.code", (key, name, code))

    def delete_script(self, key):
        with self.connect() as db:
            db.execute("DELETE FROM scripts WHERE id=?", (key,))

    def list(self):
        with self.connect() as db:
            return dict(db.execute("SELECT id, json_extract(document, '$.name') FROM flows ORDER BY id"))

    def load(self, key):
        with self.connect() as db:
            data = json.loads(db.execute("SELECT document FROM flows WHERE id = ?", (key,)).fetchone()[0])
        data["steps"] = [Step.load(s) for s in data["steps"]]
        return Flow(**data)

    def save(self, flow, key=None):
        document = json.dumps(asdict(flow), ensure_ascii=False)
        with self.connect() as db:
            if key is None:
                return db.execute("INSERT INTO flows(document) VALUES (?)", (document,)).lastrowid
            db.execute("UPDATE flows SET document = ? WHERE id = ?", (document, key))
            return key

    def delete(self, key):
        with self.connect() as db:
            db.execute("DELETE FROM flows WHERE id = ?", (key,))


@dataclass(frozen=True)
class RunEvent:
    state: str
    message: str = ""
    step_id: str = ""
    name: str = ""
    time: str = field(default_factory=lambda: datetime.now().strftime("%H:%M:%S.%f")[:-3])
    variables: dict | None = None
    branch: bool | None = None


class FlowRun:
    def __init__(self, flow, emit, start=None, single=False):
        self.flow = flow
        self.plan = flow.plan(start)
        self.variables = flow.variables.copy()
        self.emit = emit
        self.single = single
        self.gate = asyncio.Event()
        self.gate.set()
        self.paused = asyncio.Event()
        self._paused_at = None
        self._paused_duration = 0.
        self.deadline = None
        self.current = None
        self.page = None
        self.pointer = (0, 0)
        self.scripts = {}
        self.screenshots = None
        self.dialogs = {}
        self.stop_reason = ""
        self.task = None

    def stop(self, reason="已停止"):
        if not self.stop_reason:
            self.stop_reason = reason
            if self.task:
                self.task.cancel()

    def active_time(self):
        now = self._paused_at if self._paused_at is not None else perf_counter()
        return now - self._paused_duration

    def pause(self):
        if self._paused_at is None:
            self._paused_at = perf_counter()
        self.gate.clear()
        self.paused.set()
        self.emit(RunEvent("已暂停", variables=self.variables.copy()))

    def resume(self, single=False):
        if self._paused_at is not None:
            self._paused_duration += perf_counter() - self._paused_at
            self._paused_at = None
        self.single = single
        self.paused.clear()
        self.gate.set()
        self.emit(RunEvent("运行中"))

    async def delay(self, ms):
        if ms == 0:
            await asyncio.sleep(0)
            return
        remaining = ms / 1000
        while remaining > 0:
            if self.paused.is_set():
                deadline = self.deadline if self.deadline and self.deadline.when() is not None else None
                if deadline:
                    budget = deadline.when() - asyncio.get_running_loop().time()
                    deadline.reschedule(None)
                await self.gate.wait()
                if deadline:
                    deadline.reschedule(asyncio.get_running_loop().time() + budget)
            start = monotonic()
            try:
                await asyncio.wait_for(self.paused.wait(), remaining)
            except TimeoutError:
                return
            remaining -= monotonic() - start

    def debug(self, message):
        self.emit(RunEvent("调试", message))

    def report(self, step, state, message="", *, branch=None):
        snapshot = self.variables.copy() if state in ("执行中", "成功", "断点") else None
        self.emit(RunEvent(state, message, step.id, step.name, variables=snapshot, branch=branch))

    async def execute(self, page):
        self.page = page
        self.task = asyncio.current_task()
        self.emit(RunEvent("运行中"))
        self.active = {s.id for s, active in self.plan if active}
        self.failed = False
        self.previous_success = None
        self.iterations = self.depth = 0
        self.interval_rng = Random(self.plan[0][0].id if self.plan else 0)
        status = await self.sequence(self.flow.steps)
        if status == "停止":
            return "失败"
        return "部分失败" if self.failed else "完成"

    def skip(self, steps):
        for step, _ in walk(steps):
            self.report(step, "跳过")

    async def sequence(self, steps, branch=None):
        control = None
        for step in steps:
            if control or (branch is not None and step.otherwise == branch):
                self.skip([step])
                continue
            if step.id not in self.active:
                self.report(step, "跳过")
                control = await self.sequence(step.children)
                if control == "停止":
                    return control
                continue
            if step.breakpoint:
                self.report(step, "断点")
            if (step.breakpoint or (self.single and self.previous_success is not None)) and self.gate.is_set():
                self.pause()
            await self.gate.wait()
            settings = self.flow if step.interval is None else step
            if self.previous_success is not None and settings.interval:
                delay = round(settings.interval * 1000)
                if settings.interval_max is not None:
                    delay = self.interval_rng.randint(delay, round(settings.interval_max * 1000))
                await self.delay(delay)
            await self.gate.wait()
            self.current = step
            self.report(step, "执行中")
            ok, value = await self.attempt(step)
            self.previous_success = ok
            self.current = None
            if not ok:
                if (step.on_error or self.flow.on_error) == "stop":
                    return "停止"
                self.skip(step.children)
                continue
            if step.kind == "control":
                control = value
            elif step.kind == "loop":
                control = await self.repeat(step.children, value)
            else:
                control = await self.sequence(step.children, value if step.kind == "if" else None)
            if control == "停止":
                return control
        return control

    async def attempt(self, step):
        retries = self.flow.retries if step.retries is None else step.retries
        screenshot = self.flow.screenshot if step.screenshot is None else step.screenshot
        timeout = self.flow.timeout_for(step)
        for attempt in range(retries + 1):
            started = monotonic()
            try:
                if self.page is None and step.kind in ("mouse", "browser", "data", "keyboard", "open"):
                    raise ValueError("请先添加启动环境步骤")
                params = step.parameters(self.variables)
                async with asyncio.timeout(None if step.timed_wait else timeout) as self.deadline:
                    value = await NODES[step.kind].execute(self, **params)
                output = len(value) if step.kind == "loop" else value
                if step.output:
                    self.variables[step.output] = output
                elapsed = monotonic() - started
                summary = str(output)[:500]
                if step.kind == "keyboard" and params["action"] == "输入文本":
                    summary = f"已输入 {len(output)} 个字符"
                branch = value if step.kind == "if" else None
                if branch is not None:
                    summary = "条件成立" if branch else "条件不成立"
                self.report(step, "成功", f"{elapsed:.3f} 秒 · {summary}", branch=branch)
                return True, value
            except Exception as error:
                reason = f"超时（{timeout:g} 秒）" if isinstance(error, TimeoutError) else str(error)
            finally:
                self.deadline = None
            if attempt < retries:
                self.report(step, "重试", f"{attempt + 1}/{retries} · {reason}")
                await self.gate.wait()
                continue
            self.failed = True
            if screenshot and self.screenshots and self.page and not self.page.is_closed():
                path = self.screenshots / (datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".png")
                try:
                    path.parent.mkdir(exist_ok=True, parents=True)
                    await self.page.screenshot(path=path, timeout=5000)
                    reason += f" · 截图 {path}"
                except Exception as error:
                    reason += f" · 截图失败 {error}"
            self.report(step, "失败", reason)
            return False, None

    async def repeat(self, children, values):
        keys = ("循环序号", "循环项")
        saved = {k: self.variables[k] for k in keys if k in self.variables}
        self.depth += 1
        try:
            if not values:
                self.skip(children)
            for index, item in enumerate(values, 1):
                self.variables.update(循环序号=index, 循环项=item)
                await asyncio.sleep(0)
                result = await self.sequence(children)
                if result == "停止":
                    return result
                if result == "跳出循环":
                    break
        finally:
            self.depth -= 1
            for key in keys:
                self.variables.pop(key, None)
            self.variables.update(saved)
            self.emit(RunEvent("变量更新", variables=self.variables.copy()))
