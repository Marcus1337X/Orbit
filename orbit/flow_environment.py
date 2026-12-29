import asyncio
from dataclasses import replace

from .environments import suggested_name


ENV_ACTIONS = ("创建环境", "使用已有环境", "启动环境", "停止环境", "重置环境", "销毁环境")


def environment_fields(values):
    action = values["action"]
    keys = {"action"}
    if action == "创建环境":
        keys.update({"name", "mode"})
    if action == "使用已有环境":
        keys.add("match")
    if action == "启动环境":
        keys.add("launch")
    return keys


async def environment_action(run, **params):
    # 等待浏览器启动或磁盘操作收尾，避免取消时留下无人管理的进程。
    task = asyncio.create_task(run.environment.apply(**params))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task, return_exceptions=True)
        raise


class FlowEnvironment:
    def __init__(self, run, browsers, store, notify):
        self.run = run
        self.browsers = browsers
        self.store = store
        self.notify = notify
        self.selected = None
        self.created = set()

    async def stop(self):
        env = self.selected
        if env and env.id in self.browsers.contexts:
            await self.browsers.stop(env.id)
        self.run.page = None
        self.run.dialogs.clear()

    async def apply(self, action, name="", mode="", match="", launch=""):
        store = self.store
        env = self.selected
        if action in ("创建环境", "使用已有环境"):
            if env and env.id in self.browsers.contexts:
                raise ValueError("请先停止当前环境")
            existing = store.list()
            if action == "创建环境":
                key = store.create(name or suggested_name(existing), mode == "无头")
                self.created.add(key)
                env = next(item for item in store.list() if item.id == key)
                self.selected = env
                self.notify(key)
                try:
                    values = await self.browsers.start(env, generate=True)
                    store.save_fingerprint(key, values)
                finally:
                    await self.stop()
            else:
                matches = [e for e in existing if e.number == match or e.name == match]
                if len(matches) != 1:
                    raise ValueError("未找到唯一匹配的环境")
                self.selected = env = matches[0]
        elif not env:
            raise ValueError("请先添加创建环境或使用已有环境步骤")
        elif action == "启动环境":
            target = env if launch == "跟随环境" else replace(env, headless=launch == "无头")
            values = await self.browsers.start(target, workflow=True)
            store.save_fingerprint(env.id, values)
            self.run.page = self.browsers.contexts[env.id].pages[0]
            self.run.pointer = (0, 0)
        elif action == "停止环境":
            await self.stop()
        elif action in ("销毁环境", "重置环境"):
            if env.id not in self.created:
                raise ValueError("只能重置或销毁本次创建的环境")
            await self.stop()
            if action == "销毁环境":
                await asyncio.to_thread(store.delete, env.id)
                self.created.remove(env.id)
                self.selected = None
            else:
                await asyncio.to_thread(store.reset, env.id)
        self.notify(self.selected.id if self.selected else 0)
        return env.number
