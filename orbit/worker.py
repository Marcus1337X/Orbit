import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtCore import QThread, Signal

from .browser import Browsers
from .environments import PREVIEW_ID, Environment, EnvironmentStore
from .flow_environment import FlowEnvironment
from .flows import FlowRun, FlowStore, RunEvent
from .picker import inspect_element, verify_element


class BrowserWorker(QThread):
    changed = Signal(int, str, object)
    failed = Signal(int, str, str)
    progress = Signal(object)
    flow_finished = Signal(str, object)
    environment_changed = Signal(int)
    picked = Signal(str, str)

    def __init__(self, kernel: Path, store: EnvironmentStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.loop = asyncio.new_event_loop()
        self.shutdown_requested = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.browsers = Browsers(kernel, store, self.browser_exited)
        self.flow = None
        self.picker = None
        self.preview_dir = None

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
            try:
                await self.browsers.close()
            finally:
                await self.clear_preview()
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
        pages = context.pages
        if len(pages) > 1:
            pages = [p for p in pages if await p.evaluate("document.visibilityState === 'visible'")]
        if len(pages) != 1:
            raise ValueError("请仅保留一个可见的浏览器窗口")
        page = pages[0]
        await page.bring_to_front()
        if action.startswith("文字"):
            from .visual import screen_count
            if action == "文字拾取":
                rule = await inspect_element(page, text=True)
                if not rule:
                    return "", "已取消"
            count = await screen_count(page, rule)
            if not count:
                return "", "当前画面未识别到该文字"
            return rule if action == "文字拾取" else "", f"识别到 {count} 处"
        if action == "拾取":
            rule = await inspect_element(page)
            if not rule:
                return "", "已取消"
        await verify_element(page, rule)
        return rule if action == "拾取" else "", "已拾取" if action == "拾取" else "验证通过"

    def start_flow(self, flow, start=None, single=False):
        self.loop.call_soon_threadsafe(self.schedule_flow, flow, start, single)

    def schedule_flow(self, flow, start, single):
        if self.flow or self.shutdown_requested.is_set():
            return
        self.flow = FlowRun(flow, self.progress.emit, start, single)
        self.flow.environment = FlowEnvironment(self.flow, self.browsers, self.store, self.environment_changed.emit)
        task = self.loop.create_task(self.run_flow(self.flow))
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

    async def run_flow(self, run):
        result = "失败"
        try:
            if run.stop_reason:
                raise asyncio.CancelledError
            run.screenshots = self.store.database.parent / "screenshots"
            run.scripts = {k: code for k, (_, code) in FlowStore(self.store).scripts().items()}
            result = await run.execute(None)
        except asyncio.CancelledError:
            result = run.stop_reason or "已停止"
            if run.current:
                run.report(run.current, "失败" if result == "浏览器异常退出" else "已停止", result)
        except Exception as error:
            self.progress.emit(RunEvent("失败", str(error)))
        finally:
            run.task = None
            try:
                if result == "完成":
                    run.environment.detach()
                else:
                    await run.environment.stop()
            except Exception as error:
                self.progress.emit(RunEvent("失败", str(error)))
                result = "失败"
            self.flow = None
            self.environment_changed.emit(0)
            for key in self.browsers.contexts:
                self.changed.emit(key, "running", None)
            self.flow_finished.emit(result, run.environment.running)

    def schedule(self, action: str, env: Environment) -> None:
        task = self.loop.create_task(self.execute(action, env))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def clear_preview(self):
        if self.preview_dir is not None:
            directory, self.preview_dir = self.preview_dir, None
            await asyncio.to_thread(directory.cleanup)

    async def execute(self, action: str, env: Environment) -> None:
        try:
            if env.id == PREVIEW_ID and action == "start":
                self.preview_dir = TemporaryDirectory(prefix="Orbit-preview-")
                try:
                    await self.browsers.start(env, profile=Path(self.preview_dir.name) / "profile")
                except Exception:
                    await self.clear_preview()
                    raise
                self.changed.emit(env.id, "running", None)
            elif action in ("generate", "start"):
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
                if env.id == PREVIEW_ID:
                    await self.clear_preview()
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

    async def preview_exited(self):
        try:
            await self.clear_preview()
        except OSError as error:
            self.failed.emit(PREVIEW_ID, "close", str(error))
        finally:
            self.changed.emit(PREVIEW_ID, "exited", None)

    def browser_exited(self, env_id: int) -> None:
        if env_id == PREVIEW_ID:
            task = self.loop.create_task(self.preview_exited())
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)
            return
        if self.flow and self.flow.environment.selected and self.flow.environment.selected.id == env_id:
            self.flow.stop("浏览器异常退出")
            return
        self.changed.emit(env_id, "exited", None)
