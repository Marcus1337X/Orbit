import asyncio
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from .browser import Browsers
from .environments import Environment, EnvironmentStore


class BrowserWorker(QThread):
    changed = Signal(int, str, object)
    failed = Signal(int, str, str)

    def __init__(self, kernel: Path, store: EnvironmentStore, parent=None):
        super().__init__(parent)
        self.store = store
        self.loop = asyncio.new_event_loop()
        self.shutdown_requested = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()
        self.browsers = Browsers(kernel, store, self.browser_exited)

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self.serve())
        finally:
            self.loop.run_until_complete(self.loop.shutdown_default_executor())
            self.loop.close()

    async def serve(self) -> None:
        await self.shutdown_requested.wait()
        await asyncio.gather(*self.tasks)
        try:
            await self.browsers.close()
        except Exception as error:
            self.failed.emit(0, "close", str(error))

    def submit(self, action: str, env: Environment) -> None:
        self.loop.call_soon_threadsafe(self.schedule, action, env)

    def shutdown(self) -> None:
        self.loop.call_soon_threadsafe(self.shutdown_requested.set)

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
        self.changed.emit(env_id, "exited", None)
