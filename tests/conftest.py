import os
import subprocess
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def kernel() -> Path:
    path = Path(os.environ["LOCALAPPDATA"]) / (
        "Orbit/runtime/chromix-v159.0.8154.58/chromix/chrome.exe"
    )
    assert path.is_file(), "请先使用 C:\\Orbit\\Start-Orbit.bat 安装 Chromix"
    return path


def browser_pids(kernel: Path) -> set[int]:
    result = subprocess.run(
        [
            "powershell.exe", "-NoProfile", "-Command",
            "Get-Process | Where-Object ProcessName -eq 'chrome' | "
            "Where-Object Path -eq $env:ORBIT_TEST_KERNEL | Select-Object -ExpandProperty Id",
        ],
        env={**os.environ, "ORBIT_TEST_KERNEL": str(kernel)},
        capture_output=True, text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return {int(pid) for pid in result.stdout.split()}


class LocalPage(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Orbit test</title>")

    def log_message(self, *_):
        pass


@contextmanager
def local_origin(handler=LocalPage):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def exercise_page(kernel, tmp_path, exercise):
    import asyncio
    from orbit.browser import Browsers
    from orbit.environments import EnvironmentStore

    async def run():
        store = EnvironmentStore(tmp_path)
        key = store.create("编排验证", True)
        browsers = Browsers(kernel, store, lambda _: None)
        try:
            await browsers.start(store.list()[0], workflow=True)
            await exercise(browsers.contexts[key].pages[0])
        finally:
            await browsers.close()

    asyncio.run(run())
