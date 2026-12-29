import asyncio
import json
import re
from copy import deepcopy
from dataclasses import asdict, dataclass, field
from datetime import datetime
from time import monotonic
from typing import Awaitable, Callable
from urllib.parse import urlsplit
from uuid import uuid4

from .environments import EnvironmentStore


@dataclass(frozen=True)
class Parameter:
    label: str
    default: str
    parse: Callable[[str], object]


@dataclass(frozen=True)
class Node:
    title: str
    icon: str
    inputs: dict[str, Parameter]
    execute: Callable[..., Awaitable[str]]


def web_url(value):
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname or url.port == 0
            or any(c.isspace() for c in value)):
        raise ValueError("请输入完整的 HTTP 或 HTTPS 网址")
    return value


def milliseconds(value):
    if not re.fullmatch(r"[0-9]{1,8}", value) or int(value) > 86400000:
        raise ValueError("等待时间须为 0 至 86400000 毫秒")
    return int(value)


async def open_url(run, url):
    response = await run.page.goto(url, wait_until="domcontentloaded", timeout=0)
    if response and response.status >= 400:
        raise RuntimeError(f"HTTP {response.status}")
    return run.page.url


async def wait_fixed(run, duration):
    await run.delay(duration)
    return str(duration)


NODES = {
    "open": Node("打开网页", "globe", {"url": Parameter("网址", "https://www.google.com/", web_url)}, open_url),
    "wait": Node("固定等待", "clock", {"duration": Parameter("等待（毫秒）", "1000", milliseconds)}, wait_fixed),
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
    timeout: int = 30000
    on_error: str = "stop"
    children: list["Step"] = field(default_factory=list)

    @classmethod
    def new(cls, kind):
        node = NODES[kind]
        return cls(kind, node.title, {k: p.default for k, p in node.inputs.items()})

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
        for key, spec in NODES[self.kind].inputs.items():
            raw = self.inputs[key].strip()
            if "{{" in raw or "}}" in raw:
                plain = REFERENCE.sub("", raw)
                if "{{" in plain or "}}" in plain:
                    raise ValueError("变量格式应为 {{名称}}")
                if variables is None:
                    continue
                try:
                    raw = REFERENCE.sub(lambda match: variables[match[1]], raw)
                except KeyError as error:
                    raise ValueError(f"变量未定义：{error.args[0]}") from error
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
    interval: int = 0

    def plan(self, start=None):
        steps = list(walk(self.steps))
        index = 0 if start is None else next(i for i, (s, _) in enumerate(steps) if s.id == start)
        return [(s, active and i >= index) for i, (s, active) in enumerate(steps)]


class FlowStore:
    def __init__(self, store: EnvironmentStore):
        self.connect = store.connect
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS flows (id INTEGER PRIMARY KEY, document TEXT NOT NULL)")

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
        self.deadline = None
        self.current = None
        self.page = None
        self.stop_reason = ""
        self.task = None

    def stop(self, reason="已停止"):
        if not self.stop_reason:
            self.stop_reason = reason
            if self.task:
                self.task.cancel()

    def pause(self):
        self.gate.clear()
        self.paused.set()
        self.emit(RunEvent("已暂停"))

    def resume(self, single=False):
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
                deadline = self.deadline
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

    def report(self, step, state, message=""):
        self.emit(RunEvent(state, message, step.id, step.name))

    async def execute(self, page):
        self.page = page
        self.task = asyncio.current_task()
        self.emit(RunEvent("运行中"))
        failed = False
        previous = False
        remaining = sum(active for _, active in self.plan)
        for step, active in self.plan:
            if not active:
                self.report(step, "跳过")
                continue
            await self.gate.wait()
            if previous and self.flow.interval:
                await self.delay(self.flow.interval)
            await self.gate.wait()
            self.current = step
            self.report(step, "执行中")
            started = monotonic()
            try:
                params = step.parameters(self.variables)
                async with asyncio.timeout(step.timeout / 1000) as self.deadline:
                    value = await NODES[step.kind].execute(self, **params)
                if step.output:
                    self.variables[step.output] = value
                elapsed = round((monotonic() - started) * 1000)
                self.report(step, "成功", f"{elapsed} ms · {value}")
            except Exception as error:
                failed = True
                reason = f"超时（{step.timeout} ms）" if isinstance(error, TimeoutError) else str(error)
                self.report(step, "失败", reason)
                if step.on_error == "stop":
                    return "失败"
            finally:
                self.deadline = None
            self.current = None
            previous = True
            remaining -= 1
            if self.single and remaining and self.gate.is_set():
                self.pause()
        return "部分失败" if failed else "完成"
