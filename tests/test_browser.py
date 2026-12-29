import asyncio
import os
import signal
import threading
from pathlib import Path
from time import monotonic

import pytest

from orbit.browser import Browsers, exit_region, needs_search_setup, read_fingerprint
from orbit.environments import EnvironmentStore

from conftest import LocalPage, browser_pids, local_origin


@pytest.mark.parametrize("slow_document", [False, True], ids=["slow-image", "slow-document"])
def test_restore_slow_page(kernel, tmp_path, slow_document):
    release = threading.Event()
    release.set()

    class SlowPage(LocalPage):
        def do_GET(self):
            if self.path == "/image":
                if not slow_document:
                    release.wait(40)
                self.send_response(204)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            elif self.path == "/":
                if slow_document:
                    release.wait(30)
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b'<!doctype html><img src="/image">')
            else:
                super().do_GET()

    async def run(origin):
        store = EnvironmentStore(tmp_path)
        store.create("慢页面", False)
        env = store.list()[0]
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            await browsers.start(env)
            await browsers.contexts[env.id].pages[0].goto(origin)
            await browsers.stop(env.id)
            release.clear()
            await browsers.start(env)
            page, = browsers.contexts[env.id].pages
            await page.wait_for_url(origin + "/", wait_until="domcontentloaded")
            if not slow_document:
                assert await page.evaluate("document.readyState") == "interactive"
            release.set()
            await page.wait_for_load_state()
        finally:
            release.set()
            await browsers.close()

    with local_origin(SlowPage) as origin:
        asyncio.run(run(origin))


def test_google_start_and_tab_restore(kernel, tmp_path):
    async def run(origin):
        store = EnvironmentStore(tmp_path)
        store.create("恢复标签页", False)
        env = store.list()[0]
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            await browsers.start(env, generate=True)
            await browsers.stop(env.id)
            await browsers.start(env)
            context = browsers.contexts[env.id]
            page, = context.pages
            await page.wait_for_url("https://www.google.com/**", wait_until="commit", timeout=10000)
            opened = []
            context.once("page", lambda tab: opened.append(tab))
            await read_fingerprint(context, setup_search=False)
            assert not opened
            await page.goto(origin + "/first")
            other = await context.new_page()
            await other.goto(origin + "/second")
            await browsers.stop(env.id)
            await browsers.start(env)
            pages = browsers.contexts[env.id].pages
            assert sorted(page.url for page in pages) == [origin + "/first", origin + "/second"]
        finally:
            await browsers.close()

    with local_origin() as origin:
        asyncio.run(run(origin))


def test_web_locale_without_matching_ui_pack(kernel, tmp_path, monkeypatch):
    monkeypatch.setattr("orbit.browser.exit_region", lambda proxy: ("en-CA", "America/Toronto"))

    async def run(origin):
        store = EnvironmentStore(tmp_path)
        key = store.create("加拿大", True)
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            values = await browsers.start(store.list()[0], workflow=True)
            page = browsers.contexts[key].pages[0]
            await page.goto(origin)
            actual = await page.evaluate("navigator.language", isolated_context=False)
            assert actual == values["language"] == "en-CA"
            assert values["region"] == values["exitCountry"] == "CA"
        finally:
            await browsers.close()

    with local_origin() as origin:
        asyncio.run(run(origin))


def test_default_region_follows_exit_on_restart(kernel, tmp_path):
    async def run():
        store = EnvironmentStore(tmp_path)
        store.create("自动地区", True)
        env = store.list()[0]
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            for expected_name in ("Chromium", "我的资料"):
                locale, zone = await asyncio.to_thread(exit_region)
                result = await browsers.start(env)
                assert (result["language"], result["timezone"]) == (locale, zone)
                assert result["region"] == result["exitCountry"] == locale.split("-")[1]
                page = browsers.contexts[env.id].pages[0]
                await page.goto("chrome://settings/searchEngines", wait_until="commit")
                language, provider = await page.evaluate("""async () => {
                    const {sendWithPromise} = await import('chrome://resources/js/cr.js');
                    const engines = await sendWithPromise('getSearchEnginesList');
                    return [document.documentElement.lang, engines.defaults.find(e => e.default).url];
                }""", isolated_context=False)
                assert language.split("-")[0] == locale.split("-")[0]
                assert provider == "https://www.google.com/search?q=%s"
                await page.goto("chrome://settings/manageProfile")
                name = page.get_by_role("textbox").last
                await name.wait_for()
                assert await name.input_value() == expected_name
                if expected_name == "Chromium":
                    await page.evaluate("chrome.send('setProfileName', ['我的资料'])", isolated_context=False)
                await browsers.stop(env.id)
                assert not needs_search_setup(store.profile(env.id))
        finally:
            await browsers.close()

    asyncio.run(run())


async def wait_for_cleanup(kernel: Path, baseline: set[int]) -> None:
    deadline = monotonic() + 10
    while True:
        remaining = await asyncio.to_thread(browser_pids, kernel) - baseline
        if not remaining:
            return
        assert monotonic() < deadline, f"Chromix 残留进程 PID {remaining}"
        await asyncio.sleep(0.15)


async def browser_cdp(context, method: str) -> dict:
    cdp = await context.browser.new_browser_cdp_session()
    try:
        return await cdp.send(method)
    finally:
        await cdp.detach()


@pytest.mark.parametrize("headless", [False, True], ids=["headed", "headless"])
def test_native_fingerprint_on_cpu(kernel, tmp_path, headless):
    async def run(origin):
        store = EnvironmentStore(tmp_path)
        store.create("实测环境", headless)
        env = store.list()[0]
        baseline = browser_pids(kernel)
        exits = []
        browsers = Browsers(kernel, store, exits.append)
        try:
            values = await browsers.start(env)
            with pytest.raises(RuntimeError, match="已启动"):
                await browsers.start(env)
            context = browsers.contexts[env.id]
            page = context.pages[0]
            await page.goto("chrome://version/")
            arguments = (await page.locator("#command_line").inner_text()).split()
            assert "--no-sandbox" not in arguments
            assert "--disable-blink-features=AutomationControlled" not in arguments
            await page.goto(origin)
            independent = await page.evaluate("""() => {
                const canvas = document.createElement('canvas');
                const webgl = canvas.getContext('webgl2');
                const ext = webgl.getExtension('WEBGL_debug_renderer_info');
                return [
                    navigator.userAgentData.platform, navigator.userAgent, navigator.platform,
                    screen.width + ' × ' + screen.height,
                    screen.availWidth + ' × ' + screen.availHeight,
                    window.devicePixelRatio, navigator.hardwareConcurrency, navigator.deviceMemory,
                    webgl.getParameter(ext.UNMASKED_VENDOR_WEBGL),
                    webgl.getParameter(ext.UNMASKED_RENDERER_WEBGL),
                    new Intl.Locale(navigator.language).region,
                    new Intl.DateTimeFormat().resolvedOptions().timeZone, navigator.language
                ];
            }""", isolated_context=False)
            assert independent == [values[key] for key in (
                "os", "userAgent", "platform", "screen", "available", "pixelRatio", "cores",
                "memory", "gpuVendor", "gpuRenderer", "region", "timezone", "language",
            )]
            assert values["version"] == "159.0.8154.58"
            assert [values["os"], values["platform"], values["region"]] == ["Windows", "Win32", values["exitCountry"]]
            assert values["language"] and values["timezone"]
            assert values["gpuVendor"] and values["gpuRenderer"]
            gpu = (await browser_cdp(context, "SystemInfo.getInfo"))["gpu"]
            assert "SwiftShader" in gpu["auxAttributes"]["glRenderer"]
            assert "SwiftShader" not in values["gpuRenderer"]
            await browsers.stop(env.id)
            await wait_for_cleanup(kernel, baseline)

            restarted = EnvironmentStore(tmp_path).list()[0]
            assert restarted.seed == env.seed and restarted == env
            assert await browsers.start(restarted) == values
            assert not exits
        finally:
            await browsers.close()
        await wait_for_cleanup(kernel, baseline)

    with local_origin() as origin:
        asyncio.run(run(origin))


def test_profiles_are_isolated_and_survive_restart(kernel, tmp_path):
    async def run(origin):
        store = EnvironmentStore(tmp_path)
        store.create("甲", True)
        store.create("乙", True)
        first, second = store.list()
        baseline = browser_pids(kernel)
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            result, blocked = await asyncio.gather(
                browsers.start(first), browsers.start(second), return_exceptions=True,
            )
            assert isinstance(result, dict)
            assert isinstance(blocked, RuntimeError) and "只能运行一个环境" in str(blocked)
            with pytest.raises(RuntimeError, match="只能运行一个环境"):
                await browsers.start(second, generate=True)
            for env, marker in ((first, "profile-a"), (second, "profile-b")):
                if env == second:
                    await browsers.start(second)
                page = browsers.contexts[env.id].pages[0]
                await page.goto(origin)
                assert await page.evaluate("localStorage.getItem('profile')") is None
                assert not await browsers.contexts[env.id].cookies(origin)
                await page.evaluate("(value) => localStorage.setItem('profile', value)", marker)
                await browsers.contexts[env.id].add_cookies([
                    {"url": origin, "name": "profile", "value": marker, "expires": 2_100_000_000}
                ])
                await browsers.stop(env.id)
            for env, marker in ((first, "profile-a"), (second, "profile-b")):
                await browsers.start(env)
                page = browsers.contexts[env.id].pages[0]
                await page.goto(origin)
                assert await page.evaluate("localStorage.getItem('profile')") == marker
                assert (await browsers.contexts[env.id].cookies(origin))[0]["value"] == marker
                await browsers.stop(env.id)
        finally:
            await browsers.close()
        await wait_for_cleanup(kernel, baseline)
        store.delete(first.id)
        assert not store.profile(first.id).exists()
        assert store.profile(second.id).is_dir()
        assert store.list() == [second]

    with local_origin() as origin:
        asyncio.run(run(origin))


def test_abnormal_exit_releases_browser_and_allows_restart(kernel, tmp_path):
    async def run():
        store = EnvironmentStore(tmp_path)
        store.create("异常退出", True)
        env = store.list()[0]
        baseline = browser_pids(kernel)
        exited = asyncio.Event()
        browsers = Browsers(kernel, store, lambda _: exited.set())
        try:
            await browsers.start(env)
            processes = await browser_cdp(browsers.contexts[env.id], "SystemInfo.getProcessInfo")
            pid = next(p["id"] for p in processes["processInfo"] if p["type"] == "browser")
            os.kill(pid, signal.SIGTERM)
            await asyncio.wait_for(exited.wait(), timeout=15)
            assert env.id not in browsers.contexts
            await wait_for_cleanup(kernel, baseline)
            assert (await browsers.start(env))["language"]
        finally:
            await browsers.close()
        await wait_for_cleanup(kernel, baseline)

    asyncio.run(run())


def test_start_stop_cycles_leave_no_processes(kernel, tmp_path):
    async def run():
        store = EnvironmentStore(tmp_path)
        store.create("循环启停", False)
        env_id = store.list()[0].id
        baseline = browser_pids(kernel)
        unexpected_exits = []
        browsers = Browsers(kernel, store, unexpected_exits.append)
        try:
            for cycle in range(4):
                store.update(env_id, "循环启停", bool(cycle % 2))
                env = store.list()[0]
                fingerprint = await browsers.start(env)
                assert fingerprint["version"] == "159.0.8154.58"
                assert fingerprint["gpuRenderer"]
                await browsers.stop(env.id)
                assert not browsers.contexts
                await wait_for_cleanup(kernel, baseline)
            assert not unexpected_exits
        finally:
            await browsers.close()
        await wait_for_cleanup(kernel, baseline)

    asyncio.run(run())
