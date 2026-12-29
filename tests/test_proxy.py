import json

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from orbit.browser import proxy_options
from orbit.environments import EnvironmentStore
from orbit.proxy import ExitInfo, Proxy, check_exit
from orbit.window import ProxyDialog


@pytest.mark.parametrize("text, expected", [
    ("HTTP://Example.org:8080", Proxy("http", "example.org", 8080)),
    ("10.0.0.1:8000:u:p:a", Proxy("socks5", "10.0.0.1", 8000, "u", "p:a")),
    ("https://u:p%40ss@domain.test:3128", Proxy("https", "domain.test", 3128, "u", "p@ss")),
    ("socks5://[::1]:1080:u:p", Proxy("socks5", "::1", 1080, "u", "p")),
])
def test_import(text, expected):
    assert Proxy.parse(text) == expected


@pytest.mark.parametrize("text", [
    "proxy.test:1080:user:pass", "user:pass:proxy.test:1080",
    "proxy.test:1080@user:pass", "user:pass@proxy.test:1080",
    "user|pass|proxy.test|1080", "proxy.test, 1080, user, pass",
    "user pass proxy.test 1080", "proxy.test:1080 user:pass",
    "socks5://user:pass@proxy.test:1080", "user:pass|proxy.test:1080",
])
def test_import_order(text):
    assert Proxy.parse(text) == Proxy("socks5", "proxy.test", 1080, "user", "pass")


def test_ambiguous_import():
    with pytest.raises(ValueError, match="无法区分"):
        Proxy.parse("a:1080:b:3128")
    assert Proxy.parse("user:1234:proxy.test:1080").password == "1234"


@pytest.mark.parametrize("text", ["ftp://domain:123", "a:0", "a:99999", "1.2.3.256:443", "a:80/path", "u@a:80"])
def test_invalid_proxy(text):
    with pytest.raises(ValueError):
        Proxy.parse(text)


def test_plaintext_config_and_reset(tmp_path, monkeypatch):
    store = EnvironmentStore(tmp_path)
    key = store.create("A", False)
    other = store.create("B", True)
    initial = store.list()
    store.save_fingerprint(key, {"region": "US"})
    info = ExitInfo("正常", 100, "192.0.2.1", "Japan · Tokyo", "JP", "ja-JP", "Asia/Tokyo")
    proxy = Proxy.parse("socks5://orbit:private-value@localhost:1080")
    store.save_proxy(key, proxy, info)
    store = EnvironmentStore(tmp_path)
    assert store.proxy(key) == proxy and store.proxy(other) is None
    with store.connect() as db:
        config = db.execute("SELECT config FROM proxies WHERE env_id = ?", (key,)).fetchone()[0]
    assert isinstance(config, str) and json.loads(config)["password"] == proxy.password
    assert store.pending_regions()[key]["timezone"] == "Asia/Tokyo"
    assert store.fingerprints()[key]["region"] == "US"
    with pytest.raises(ValueError):
        store.save_proxy(key, None, ExitInfo("超时", 8000))
    assert store.proxy(key) == proxy
    monkeypatch.setenv("CHROMIX_SOCKS5_AUTH", "old")
    args, env = proxy_options(proxy)
    assert "private-value" not in repr(args)
    assert json.loads(env["CHROMIX_SOCKS5_AUTH"])["password"] == proxy.password
    assert "CHROMIX_SOCKS5_AUTH" not in proxy_options(None)[1]
    store.save_proxy(key, None, info)
    assert store.proxy(key) is None and store.list() == initial
    store.save_fingerprint(key, {"region": "JP"})
    assert not store.pending_regions()


def test_proxy_dialog(qtbot, monkeypatch):
    result = ExitInfo("正常", 15, "192.0.2.1", "Japan · Tokyo", "JP", "ja-JP", "Asia/Tokyo")
    seen = []

    def check(proxy):
        seen.append(proxy)
        return result

    monkeypatch.setattr("orbit.window.check_exit", check)
    saved = []
    dialog = ProxyDialog(None, None, lambda proxy, info: saved.append(proxy))
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.protocol.currentText() == "SOCKS5"
    QApplication.clipboard().setText("https://u:p@localhost:1080")
    paste = next(b for b in dialog.findChildren(QPushButton) if b.text() == "粘贴")
    assert paste.y() > dialog.raw.geometry().bottom()
    paste.click()
    assert dialog.raw.displayText() == "https://u:p@localhost:1080"
    assert dialog.protocol.currentText() == "SOCKS5" and not dialog.host.text()
    labels = []

    def dismiss():
        popup = QApplication.activeModalWidget()
        if popup and popup.windowTitle() == "测试结果":
            labels.extend(label.text() for label in popup.findChildren(QLabel))
            popup.accept()
        else:
            QTimer.singleShot(10, dismiss)

    QTimer.singleShot(10, dismiss)
    dialog.begin("测试")
    assert dialog.protocol.currentText() == "HTTPS" and dialog.host.text() == "localhost"
    assert dialog.port.text() == "1080" and dialog.password.displayText() == "p"
    assert not dialog.raw.text()
    qtbot.waitUntil(lambda: bool(labels))
    assert {result.status, result.ip, result.location, "15 ms"} <= set(labels)
    assert not saved
    dialog.begin("保存")
    assert dialog.protocol.currentText() == "HTTPS" and dialog.host.text() == "localhost"
    assert dialog.port.text() == "1080" and dialog.password.text() == "p"
    assert not dialog.raw.text()
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert seen == [saved[0], saved[0]]


def test_failed_save_and_reset(qtbot, monkeypatch):
    proxy = Proxy.parse("http://domain.test:8080")
    saved = []
    dialog = ProxyDialog(None, proxy, lambda p, info: saved.append((p, info)))
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.protocol.currentText() == "HTTP"
    results = []
    monkeypatch.setattr(dialog, "show_result", results.append)
    direct = ExitInfo("正常", 20, "192.0.2.1", "Japan · Tokyo", "JP", "ja-JP", "Asia/Tokyo")
    monkeypatch.setattr("orbit.window.check_exit", lambda p: ExitInfo("认证失败", 50) if p else direct)
    dialog.begin("保存")
    qtbot.waitUntil(lambda: bool(results))
    assert results[0].status == "认证失败" and dialog.isVisible()
    dialog.raw.setText("pending")
    dialog.begin("重置")
    assert dialog.isVisible() and dialog.check is None and not saved
    assert dialog.protocol.currentText() == "SOCKS5"
    assert not any(edit.text() for edit in (dialog.raw, dialog.host, dialog.port, dialog.username, dialog.password))
    dialog.begin("保存")
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert saved == [(None, direct)]


def test_import_before_save(qtbot, monkeypatch):
    dialog = ProxyDialog(None, Proxy.parse("http://old.test:3128"), lambda p, info: None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.raw.setText("https://alice:pass:new.test:8080")
    seen = []

    def check(proxy):
        seen.append(proxy)
        return ExitInfo("正常", 30, "192.0.2.1", "France", "FR", "fr-FR", "Europe/Paris")

    monkeypatch.setattr("orbit.window.check_exit", check)
    dialog.begin("保存")
    assert (dialog.host.text(), dialog.port.text(), dialog.protocol.currentText()) == ("new.test", "8080", "HTTPS")
    qtbot.waitUntil(lambda: not dialog.isVisible())
    assert seen == [Proxy("https", "new.test", 8080, "alice", "pass")]


@pytest.mark.parametrize("code, status", [(28, "超时"), (7, "连接失败")])
def test_unavailable_proxy(monkeypatch, code, status):
    from subprocess import CompletedProcess

    def failed(args, **kwargs):
        assert "socks5h://localhost:8080" in args
        assert "private-value" not in repr(args)
        return CompletedProcess(args, code, b"", b"")

    monkeypatch.setattr("orbit.proxy.subprocess.run", failed)
    assert check_exit(Proxy.parse("localhost:8080:user:private-value")).status == status
