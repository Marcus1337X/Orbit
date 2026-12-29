import asyncio
import base64
import json
import os
from pathlib import Path
from typing import Callable

from patchright.async_api import BrowserContext, async_playwright

from .environments import Environment, EnvironmentStore
from .proxy import Proxy, check_exit


START_TIMEOUT_MS = 60_000
AUTH_EXTENSION = Path(__file__).with_name("proxy_auth").resolve()


def exit_region(proxy: Proxy | None = None) -> tuple[str, str]:
    result = check_exit(proxy)
    if result.status != "正常":
        if proxy:
            raise RuntimeError(f"代理{result.status}，请检查代理配置。")
        raise RuntimeError("无法识别出口 IP 地区，请检查网络后重试。")
    return result.locale, result.timezone


def proxy_options(proxy: Proxy | None):
    launch_env = dict(os.environ)
    launch_env.pop("CHROMIX_SOCKS5_AUTH", None)
    if proxy is None:
        return ["--no-proxy-server"], launch_env
    args = [f"--proxy-server={proxy.server}"]
    if proxy.username:
        if proxy.scheme == "socks5":
            launch_env["CHROMIX_SOCKS5_AUTH"] = json.dumps({
                "version": 1, "host": proxy.host, "port": proxy.port,
                "username": proxy.username, "password": proxy.password,
            }, separators=(",", ":"))
        else:
            args.append(f"--load-extension={AUTH_EXTENSION}")
    return args, launch_env


async def configure_http_auth(context: BrowserContext, proxy: Proxy) -> None:
    def matches(worker):
        return worker.url.startswith("chrome-extension://") and worker.url.endswith("/orbit_proxy.js")

    worker = next((w for w in context.service_workers if matches(w)), None)
    if worker is None:
        worker = await context.wait_for_event("serviceworker", predicate=matches, timeout=10_000)
    await worker.evaluate("proxy => chrome.storage.session.set({proxy})", {
        "host": proxy.host, "port": proxy.port, "username": proxy.username, "password": proxy.password,
    }, isolated_context=False)


PROBE_SCRIPT = """() => {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    const debug = gl?.getExtension('WEBGL_debug_renderer_info');
    return {
        os: navigator.userAgentData?.platform ?? null,
        userAgent: navigator.userAgent,
        platform: navigator.platform,
        screen: `${screen.width} × ${screen.height}`,
        available: `${screen.availWidth} × ${screen.availHeight}`,
        cores: navigator.hardwareConcurrency,
        memory: navigator.deviceMemory ?? null,
        gpuVendor: debug ? gl.getParameter(debug.UNMASKED_VENDOR_WEBGL) : null,
        gpuRenderer: debug ? gl.getParameter(debug.UNMASKED_RENDERER_WEBGL) : null,
        region: new Intl.Locale(navigator.language).region ?? null,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        language: navigator.language,
    };
}"""


def uses_default_name(profile: Path) -> bool:
    state = profile / "Local State"
    if not state.is_file():
        return True
    data = json.loads(state.read_text(encoding="utf-8"))
    entry = data.get("profile", {}).get("info_cache", {}).get("Default", {})
    return entry.get("is_using_default_name", not entry)


def needs_search_setup(profile: Path) -> bool:
    preferences = profile / "Default" / "Secure Preferences"
    if not preferences.is_file():
        return True
    data = json.loads(preferences.read_text(encoding="utf-8"))
    provider = data.get("default_search_provider_data", {}).get("template_url_data", {})
    return provider.get("keyword") in (None, "", "nosearch")


# 使用随包 Chromix 设置页的接口，让浏览器自行保存搜索引擎。
SETUP_SEARCH = """async () => {
    const {SearchEnginesBrowserProxyImpl, ChoiceMadeLocation} = await import('chrome://settings/settings.js');
    const settings = SearchEnginesBrowserProxyImpl.getInstance();
    const {addWebUiListener} = await import('chrome://resources/js/cr.js');
    const list = async () => Object.values(await settings.getSearchEnginesList()).flat();
    // 服务尚未就绪时，内核只发送更新事件，不会回复首次列表请求。
    const ready = new Promise(resolve => addWebUiListener('search-engines-changed', resolve));
    const engines = await Promise.race([list(), ready.then(list)]);
    const current = engines.find(engine => engine.default);
    if (current && current.keyword !== 'nosearch') return;

    const url = 'https://www.google.com/search?q=%s';
    let google = engines.find(engine => engine.url === url);
    if (!google) {
        const keyword = engines.some(engine => engine.keyword === 'google.com') ? 'google.com/search' : 'google.com';
        settings.searchEngineEditStarted(null);
        settings.searchEngineEditCompleted('Google', keyword, url, '');
        google = (await list()).find(engine => engine.url === url);
    }
    if (!google) throw new Error('添加 Google 搜索失败');
    settings.setDefaultSearchEngine(google.id, ChoiceMadeLocation.SEARCH_ENGINE_SETTINGS, null);
    if (!(await list()).some(engine => engine.id === google.id && engine.default)) {
        throw new Error('设置默认搜索引擎失败');
    }
}"""


async def read_fingerprint(context: BrowserContext, setup_search: bool, rename: bool = False) -> dict:
    if setup_search or rename:
        page = await context.new_page()
        try:
            async with asyncio.timeout(25):
                # 等内核设置页完成初始化，再调用其搜索引擎接口。
                await page.goto("chrome://settings/searchEngines", wait_until="load")
                if rename:
                    await page.evaluate("chrome.send('setProfileName', ['Chromium'])", isolated_context=False)
                if setup_search:
                    await page.evaluate(SETUP_SEARCH, isolated_context=False)
        finally:
            await page.close()

    # 内部页和文件页使用界面语言包。用浏览器内存中的普通网页测量实际网页值。
    session = await context.browser.new_browser_cdp_session()
    try:
        target = await session.send("Target.createTarget", {
            "url": "about:blank", "hidden": True, "background": True,
        })
        attached = await session.send("Target.attachToTarget", {"targetId": target["targetId"]})
        session_id = attached["sessionId"]
        replies = {}
        loop = asyncio.get_running_loop()
        request = loop.create_future()
        loaded = asyncio.Event()

        def receive(event):
            if event["sessionId"] != session_id:
                return
            message = json.loads(event["message"])
            if message.get("method") == "Fetch.requestPaused" and not request.done():
                request.set_result(message["params"]["requestId"])
            elif message.get("method") == "Page.loadEventFired":
                loaded.set()
            elif message.get("id") in replies:
                replies[message["id"]].set_result(message)

        async def send(method, **params):
            key = len(replies) + 1
            replies[key] = loop.create_future()
            await session.send("Target.sendMessageToTarget", {
                "sessionId": session_id,
                "message": json.dumps({"id": key, "method": method, "params": params}),
            })
            message = await replies[key]
            if "error" in message:
                raise RuntimeError(message["error"]["message"])
            return message["result"]

        session.on("Target.receivedMessageFromTarget", receive)
        async with asyncio.timeout(25):
            await send("Page.enable")
            url = "https://orbit.invalid/"
            await send("Fetch.enable", patterns=[{"urlPattern": url}])
            loaded.clear()
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(send("Page.navigate", url=url))
                await send("Fetch.fulfillRequest", requestId=await request, responseCode=200,
                           responseHeaders=[{"name": "Content-Type", "value": "text/html"}],
                           body=base64.b64encode(b'<!doctype html><link rel="icon" href="data:,">').decode())
            await loaded.wait()
            result = await send("Runtime.evaluate", expression=f"({PROBE_SCRIPT})()", returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["result"]["description"])
        values = result["result"]["value"]
        version = await session.send("Browser.getVersion")
        values["version"] = version["product"].split("/", 1)[1]
        return values
    finally:
        await session.detach()


class Browsers:
    def __init__(self, kernel: Path, store: EnvironmentStore, exited: Callable[[int], None]):
        self.kernel = kernel
        self.store = store
        self.exited = exited
        self.driver = None
        self.contexts: dict[int, BrowserContext] = {}
        self.starting: set[int] = set()
        self.stopping: set[int] = set()

    async def start(self, env: Environment, *, generate: bool = False, workflow: bool = False) -> dict:
        if env.id in self.contexts or env.id in self.starting:
            raise RuntimeError("该环境已启动或正在启动。")
        if self.contexts or self.starting or self.stopping:
            raise RuntimeError("同时只能运行一个环境。")
        self.starting.add(env.id)
        try:
            proxy = await asyncio.to_thread(self.store.proxy, env.id)
            locale, timezone = await asyncio.to_thread(exit_region, proxy)
            proxy_args, launch_env = proxy_options(proxy)
            profile = self.store.profile(env.id)
            # 首次设置搜索引擎会重载新标签页，可能打断紧随其后的首次导航。
            startup = "--restore-last-session" if profile.exists() else "about:blank"
            setup_search = await asyncio.to_thread(needs_search_setup, profile)
            rename = await asyncio.to_thread(uses_default_name, profile)
            if self.driver is None:
                self.driver = await async_playwright().start()
            headless = generate or bool(env.headless)
            # Patchright 1.64 默认等待首个恢复页的 load，慢资源会卡住整个环境。
            # 显式提供启动参数，只等待首个标签页可用。
            context = await self.driver.chromium.launch_persistent_context(
                user_data_dir=profile,
                executable_path=self.kernel,
                headless=headless,
                no_viewport=True,
                chromium_sandbox=True,
                ignore_default_args=True,
                env=launch_env,
                args=[
                    *proxy_args,
                    f"--user-data-dir={profile.resolve()}",
                    "--remote-debugging-pipe",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-search-engine-choice-screen",
                    "--disable-background-networking",
                    "--disable-background-timer-throttling",
                    "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding",
                    "--disable-sync",
                    *(["--headless", "--hide-scrollbars", "--mute-audio"] if headless else []),
                    f"--lang={locale}",
                    "--use-angle=swiftshader",
                    f"--fingerprint={env.seed}",
                    f"--fingerprint-platform={env.platform}",
                    f"--fingerprint-locale={locale}",
                    f"--fingerprint-timezone={timezone}",
                    startup,
                ],
                timeout=START_TIMEOUT_MS,
            )
            try:
                if proxy and proxy.scheme != "socks5" and proxy.username:
                    await configure_http_auth(context, proxy)
                page = context.pages[0] if context.pages else await context.wait_for_event(
                    "page", timeout=START_TIMEOUT_MS,
                )
                # 隐藏目标没有窗口缩放比例，从实际标签页读取。
                pixel_ratio = await page.evaluate("window.devicePixelRatio", isolated_context=True)
                values = await read_fingerprint(context, setup_search, rename)
                # 首次设置默认搜索引擎期间，保留原始新标签页，避免与首页导航同时进行。
                if not generate and not workflow and len(context.pages) == 1:
                    if page.url in ("about:blank", "chrome://newtab/", "chrome://new-tab-page-third-party/"):
                        await page.evaluate("location.replace('https://www.google.com/')")
                values["pixelRatio"] = pixel_ratio
                values["exitCountry"] = locale.split("-")[1]
                if not context.browser.is_connected():
                    raise RuntimeError("浏览器在启动时退出。")
            except BaseException:
                await context.close()
                raise
            self.contexts[env.id] = context
            context.on("close", lambda _: self._closed(env.id))
            return values
        finally:
            self.starting.remove(env.id)

    def _closed(self, env_id: int) -> None:
        self.contexts.pop(env_id)
        if env_id not in self.stopping:
            self.exited(env_id)

    async def stop(self, env_id: int) -> None:
        context = self.contexts.get(env_id)
        if context is None:
            return
        self.stopping.add(env_id)
        try:
            await context.close()
        finally:
            self.stopping.remove(env_id)

    async def close(self) -> None:
        try:
            for env_id in tuple(self.contexts):
                if env_id in self.contexts:
                    await self.stop(env_id)
        finally:
            if self.driver is not None:
                await self.driver.stop()
                self.driver = None
