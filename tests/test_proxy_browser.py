"""仅在 GitHub Actions 跑的回环代理，唯一允许转发的目标是出口查询服务。"""

import asyncio
import base64
import hashlib
import ssl
import subprocess
from dataclasses import replace

import pytest

from orbit import browser
from orbit.environments import EnvironmentStore
from orbit.proxy import Proxy, check_exit


def tls_proxy(tmp_path, monkeypatch):
    cert, key = tmp_path / "proxy.pem", tmp_path / "key.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", key, "-out", cert, "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=IP:127.0.0.1"], capture_output=True, check=True, timeout=10)
    public = subprocess.check_output(["openssl", "pkey", "-in", key, "-pubout", "-outform", "der"], timeout=10)
    pin = base64.b64encode(hashlib.sha256(public).digest()).decode()
    options = browser.proxy_options
    run = subprocess.run

    def with_cert(proxy):
        args, env = options(proxy)
        return [*args, f"--ignore-certificate-errors-spki-list={pin}"], env

    def trust_proxy(args, **kwargs):
        if str(args[0]).endswith("curl.exe"):
            args = [*args, "--proxy-cacert", str(cert)]
        return run(args, **kwargs)

    monkeypatch.setattr(browser, "proxy_options", with_cert)
    monkeypatch.setattr(subprocess, "run", trust_proxy)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context


async def tunnel(reader, writer, scheme, auth, connections):
    upstream = None
    try:
        read = reader.readexactly
        if scheme == "socks5":
            _, count = await read(2)
            methods = await read(count)
            method = 2 if auth else 0
            if method not in methods:
                writer.write(b"\x05\xff")
                return
            writer.write(bytes([5, method]))
            if auth:
                _, size = await read(2)
                user = await read(size)
                password = await read((await read(1))[0])
                if (user, password) != (b"orbit", b"sample"):
                    writer.write(b"\x01\x01")
                    return
                writer.write(b"\x01\x00")
            if await read(4) != b"\x05\x01\x00\x03":
                return
            host = await read((await read(1))[0])
            port = int.from_bytes(await read(2))
            if (host, port) != (b"ipwho.is", 443):
                writer.write(b"\x05\x02\x00\x01" + bytes(6))
                return
            connected = b"\x05\x00\x00\x01" + bytes(6)
        else:
            headers = await reader.readuntil(b"\r\n\r\n")
            if auth and b"proxy-authorization: basic " + base64.b64encode(b"orbit:sample").lower() not in headers.lower():
                writer.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="test"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
                return
            if not headers.startswith(b"CONNECT ipwho.is:443 "):
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                return
            connected = b"HTTP/1.1 200 Connection Established\r\n\r\n"
        remote, upstream = await asyncio.open_connection("ipwho.is", 443)
        connections.append(scheme)
        writer.write(connected)

        async def pipe(src, dst):
            try:
                while data := await src.read(65536):
                    dst.write(data)
                    await dst.drain()
            finally:
                dst.close()

        await asyncio.gather(pipe(reader, upstream), pipe(remote, writer))
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


@pytest.mark.parametrize("scheme", ["http", "https", "socks5"])
@pytest.mark.parametrize("auth", [True, False])
def test_proxy_browser_exit(kernel, tmp_path, scheme, auth, monkeypatch):
    tls = tls_proxy(tmp_path, monkeypatch) if scheme == "https" else None

    connections = []

    async def exercise(port):
        async with asyncio.timeout(45):
            proxy = Proxy(scheme, "127.0.0.1", port, "orbit" if auth else "", "sample" if auth else "")
            if auth:
                failed = await asyncio.to_thread(check_exit, replace(proxy, password="wrong"))
                assert failed.status == "认证失败"
            info = await asyncio.to_thread(check_exit, proxy)
            assert info.status == "正常" and connections
            store = EnvironmentStore(tmp_path)
            key = store.create("代理", True)
            store.save_proxy(key, proxy, info)
            browsers = browser.Browsers(kernel, store, lambda _: None)
            try:
                values = await browsers.start(store.list()[0], generate=True)
                assert values["language"] == info.locale and values["timezone"] == info.timezone
                before = len(connections)
                page = browsers.contexts[key].pages[0]
                response = await page.goto("https://ipwho.is/?fields=ip", timeout=15000)
                assert (await response.json())["ip"] == info.ip
                assert len(connections) > before
            finally:
                await browsers.close()

    async def run():
        async with await asyncio.start_server(
            lambda r, w: tunnel(r, w, scheme, auth, connections), "127.0.0.1", 0, ssl=tls,
            ssl_shutdown_timeout=2 if tls else None, ssl_handshake_timeout=5 if tls else None,
        ) as server:
            await asyncio.to_thread(asyncio.run, exercise(server.sockets[0].getsockname()[1]))

    # Windows 的 Proactor 在客户端重置连接时可能跳过 server._detach()。
    # 回环代理用 Selector 回收套接字，浏览器线程仍用默认的 Proactor 管理子进程。
    asyncio.run(run(), loop_factory=asyncio.SelectorEventLoop)
