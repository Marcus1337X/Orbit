import asyncio
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .browser import Browsers
from .environments import Environment, EnvironmentStore
from .flows import FlowRun, FlowStore, RunEvent
from .picker import inspect_element, record_motion, verify_element


class BrowserWorker(QThread):
    changed = Signal(int, str, object)
    failed = Signal(int, str, str)
    progress = Signal(object)
    flow_finished = Signal(str)
    picked = Signal(str, str)

    def __init__(self, kernel: Path, store: EnvironmentStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.loop = asyncio.new_event_loop()
        self.shutdown_requested = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.browsers = Browsers(kernel, store, self.browser_exited)
        self.flow = None
        self.flow_env = None
        self.picker = None

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.serve())
        finally:
            self.loop.run_until_complete(self.loop.shutdown_default_executor())
            self.loop.close()

    async def serve(self) -> None:
        await self.shutdown_requested.wait()
        self.control_flow("stop")
        if self.picker:
            self.picker.cancel()
            await asyncio.wait([self.picker])
        await asyncio.gather(*self.tasks)
        try:
            await self.browsers.close()
        except Exception as error:
            self.failed.emit(0, "close", str(error))

    def submit(self, action: str, env: Environment) -> None:
        self.loop.call_soon_threadsafe(self.schedule, action, env)

    def shutdown(self) -> None:
        self.loop.call_soon_threadsafe(self.shutdown_requested.set)

    def request_picker(self, env_id, action, rule=""):
        self.loop.call_soon_threadsafe(self.schedule_picker, env_id, action, rule)

    def schedule_picker(self, env_id, action, rule):
        if action == "取消":
            if self.picker:
                self.picker.cancel()
            return
        self.picker = self.loop.create_task(self.pick(env_id, action, rule))
        self.picker.add_done_callback(self.picker_done)

    def picker_done(self, task):
        self.picker = None
        try:
            value, status = task.result()
        except asyncio.CancelledError:
            value, status = "", "已取消"
        except TimeoutError:
            value, status = "", "未找到可操作元素"
        except Exception as error:
            value, status = "", str(error).splitlines()[0]
        self.picked.emit(value, status)

    async def pick(self, env_id, action, rule):
        context = self.browsers.contexts.get(env_id)
        if not context:
            raise ValueError("环境已关闭")
        pages = [p for p in context.pages if await p.evaluate("document.visibilityState === 'visible'")]
        if len(pages) != 1:
            raise ValueError("请仅保留一个可见的浏览器窗口")
        page = pages[0]
        await page.bring_to_front()
        if action == "录制":
            value = await record_motion(page)
            return value, "已录制" if value else "已取消"
        if action == "拾取":
            rule = await inspect_element(page)
            if not rule:
                return "", "已取消"
        await verify_element(page, rule)
        return rule if action == "拾取" else "", "已拾取" if action == "拾取" else "验证通过"

    def start_flow(self, env, flow, start=None, single=False):
        self.loop.call_soon_threadsafe(self.schedule_flow, env, flow, start, single)

    def schedule_flow(self, env, flow, start, single):
        if self.flow or self.shutdown_requested.is_set():
            return
        self.flow = FlowRun(flow, self.progress.emit, start, single)
        self.flow_env = env.id
        task = self.loop.create_task(self.run_flow(env, self.flow))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def submit_control(self, action):
        self.loop.call_soon_threadsafe(self.control_flow, action)

    def control_flow(self, action):
        run = self.flow
        if not run or run.stop_reason:
            return
        if action == "stop":
            run.stop()
        elif action == "pause":
            run.pause()
        elif action in ("resume", "single"):
            run.resume(action == "single")

    async def run_flow(self, env, run):
        result = "失败"
        opened = False
        try:
            if run.stop_reason:
                raise asyncio.CancelledError
            values = await self.browsers.start(env, workflow=True)
            opened = True
            self.store.save_fingerprint(env.id, values)
            self.changed.emit(env.id, "workflow", values)
            if run.stop_reason:
                raise asyncio.CancelledError
            context = self.browsers.contexts[env.id]
            run.scripts = {k: code for k, (_, code) in FlowStore(self.store).scripts().items()}
            result = await run.execute(context.pages[0])
        except asyncio.CancelledError:
            result = run.stop_reason or "已停止"
            if run.current:
                run.report(run.current, "失败" if result == "浏览器异常退出" else "已停止", result)
        except Exception as error:
            self.progress.emit(RunEvent("失败", str(error)))
        finally:
            run.task = None
            if opened:
                try:
                    await self.browsers.stop(env.id)
                except Exception as error:
                    self.progress.emit(RunEvent("失败", str(error)))
                    result = "失败"
            self.flow = self.flow_env = None
            state = "running" if env.id in self.browsers.contexts else "stopped"
            self.changed.emit(env.id, state, None)
            self.flow_finished.emit(result)

    def schedule(self, action: str, env: Environment) -> None:
        task = self.loop.create_task(self.execute(action, env))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def execute(self, action: str, env: Environment) -> None:
        try:
            if action in ("generate", "start"):
                generate = action == "generate"
                values = await self.browsers.start(env, generate=generate)
                if generate:
                    await self.browsers.stop(env.id)
                try:
                    self.store.save_fingerprint(env.id, values)
                except Exception:
                    await self.browsers.stop(env.id)
                    raise
                self.changed.emit(env.id, "stopped" if generate else "running", values)
            elif action == "stop":
                await self.browsers.stop(env.id)
                self.changed.emit(env.id, "stopped", None)
            elif action == "reset":
                await asyncio.to_thread(self.store.reset, env.id)
                self.changed.emit(env.id, "stopped", None)
            elif action == "delete":
                await asyncio.to_thread(self.store.delete, env.id)
                self.changed.emit(env.id, "deleted", None)
        except Exception as error:
            state = "running" if env.id in self.browsers.contexts else "stopped"
            self.changed.emit(env.id, state, None)
            self.failed.emit(env.id, action, str(error))

    def browser_exited(self, env_id: int) -> None:
        if self.flow_env == env_id:
            self.flow.stop("浏览器异常退出")
            return
        self.changed.emit(env_id, "exited", None)
