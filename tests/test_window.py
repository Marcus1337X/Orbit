import sqlite3

import pytest
from PySide6.QtCore import QEvent, QPointF, QTimer, Qt
from PySide6.QtGui import QHoverEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from orbit.environments import EnvironmentStore
from orbit.window import MainWindow, OBSERVED_FIELDS, suggested_name

from conftest import browser_pids


def test_existing_environment_keeps_number_and_profile(tmp_path):
    db = sqlite3.connect(tmp_path / "environments.sqlite3")
    with db:
        db.execute("CREATE TABLE environments (id INTEGER PRIMARY KEY, name, headless, seed, platform, locale, timezone)")
        db.execute("INSERT INTO environments VALUES (12, '旧环境', 0, 42, 'windows', 'auto', 'auto')")
    db.close()
    store = EnvironmentStore(tmp_path)
    store.create("新环境", True)
    old, new = EnvironmentStore(tmp_path).list()
    assert old.number == "000012" and old.seed == 42
    assert store.profile(old.id).name == "000012"
    assert new.number != old.number


def test_store_crud_preserves_configuration_and_numbering(tmp_path):
    store = EnvironmentStore(tmp_path)
    first_id = store.create("第一个", False)
    second_id = store.create("第二个", True)
    first, second = store.list()
    assert suggested_name([first, second]) == "环境 03"
    assert first.number != second.number
    assert all(len(env.number) == 6 and 100000 <= int(env.number) <= 999999 for env in (first, second))
    assert 0 < first.seed < 2**32

    store.update(first_id, "已编辑", True)
    reloaded = EnvironmentStore(tmp_path)
    updated = reloaded.list()[0]
    assert (updated.name, updated.headless) == ("已编辑", True)
    assert (updated.number, updated.seed) == (first.number, first.seed)
    assert reloaded.list()[1] == second

    store.delete(first_id)
    assert store.list() == [second]
    assert store.create("第三个", True) > second_id


def test_hover_delete_targets_unselected_environment(qtbot, kernel, tmp_path):
    store = EnvironmentStore(tmp_path)
    first = store.create("环境 01", False)
    second = store.create("环境 02", True)
    window = MainWindow(kernel, store)
    qtbot.addWidget(window)
    window.show()
    try:
        row = window.env_list.itemWidget(window.env_list.item(1))
        corner = QPointF(row.width() - 10, 9)

        def hover(point):
            event = QHoverEvent(QEvent.Type.HoverMove, point, row.mapToGlobal(point), QPointF())
            QApplication.sendEvent(row, event)

        hover(corner)
        assert row.remove.isVisible()
        hover(QPointF(row.rect().center()))
        assert row.remove.isHidden()
        window.browser_changed(second, "running", None)
        hover(corner)
        assert row.remove.isHidden()
        window.browser_changed(second, "stopped", None)
        hover(corner)
        assert row.remove.isVisible()
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().button(QMessageBox.StandardButton.Yes).click())
        qtbot.mouseClick(row.remove, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.env_list.count() == 1)
        assert window.current().id == first
        assert [env.id for env in store.list()] == [first]
    finally:
        window.close()
        qtbot.waitUntil(lambda: not window.worker.isRunning())


def test_maximize_and_restore(qtbot, kernel, tmp_path):
    window = MainWindow(kernel, EnvironmentStore(tmp_path))
    qtbot.addWidget(window)
    window.show()
    try:
        button = window.title_bar.maximize
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(window.isMaximized)
        assert button.toolTip() == "还原"
        qtbot.waitUntil(lambda: window.size() == window.screen().availableGeometry().size(), timeout=2000)
        qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.isMaximized())
        assert button.toolTip() == "最大化"
        assert window.size() == window.minimumSize() == window.maximumSize() == window.NORMAL_SIZE
    finally:
        window.close()
        qtbot.waitUntil(lambda: not window.worker.isRunning())


@pytest.mark.parametrize("headless", [False, True])
def test_window_create_edit_start_show_copy_delete_and_close(qtbot, kernel, tmp_path, headless):
    store = EnvironmentStore(tmp_path)
    before = browser_pids(kernel)
    window = MainWindow(kernel, store)
    qtbot.addWidget(window)
    window.show()
    try:
        def create():
            dialog = QApplication.activeModalWidget()
            default_name = dialog.name.text()
            name_active = dialog.focusWidget() is dialog.name or dialog.name.hasSelectedText()
            dialog.name.setText("可复制的环境")
            dialog.modes[int(headless)].click()
            dialog.accept()
            assert dialog.minimumSize() == dialog.maximumSize()
            assert default_name == "环境 01"
            assert not name_active
            assert [button.text() for button in dialog.modes] == ["有头", "无头"]

        QTimer.singleShot(0, create)
        new_button = window.findChild(type(window.start_button), "newEnvironment")
        qtbot.mouseClick(new_button, Qt.MouseButton.LeftButton)
        assert window.name_label.text() == "可复制的环境"
        env = window.current()
        assert window.minimumSize() == window.maximumSize()
        assert window.detail.currentWidget() == window.generating
        qtbot.waitUntil(lambda: window.state(env) == "stopped", timeout=45_000)
        snapshot = EnvironmentStore(tmp_path).fingerprints()[env.id]
        assert snapshot["version"] == window.observed[env.id]["version"]
        assert snapshot["gpuRenderer"]
        assert not window.worker.browsers.contexts
        assert bool(env.headless) == headless

        def edit():
            dialog = QApplication.activeModalWidget()
            dialog.name.setText("已编辑")
            dialog.accept()

        QTimer.singleShot(0, edit)
        qtbot.mouseClick(window.edit_button, Qt.MouseButton.LeftButton)
        assert window.current().name == "已编辑"
        assert window.observed[env.id] == snapshot
        assert window.current().seed == env.seed

        qtbot.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
        assert window.state(env) == "starting" and not window.start_button.isEnabled()
        ticked = []
        QTimer.singleShot(0, lambda: ticked.append(True))
        qtbot.waitUntil(lambda: window.stop_button.isEnabled(), timeout=40_000)
        assert ticked

        values = window.observed[env.id]
        expected = {label: values[key] for _, fields in OBSERVED_FIELDS for label, key in fields}
        if values["exitCountry"] == values["region"]:
            expected.pop("语言地区")
        expected["出口地区"] = values["exitCountry"]
        measured = {}
        for row in range(window.actual.rowCount()):
            if window.actual.item(row, 2) is not None:
                measured[window.actual.item(row, 1).text()] = window.actual.copy_value(row)
        assert measured == expected
        assert measured["显卡厂商"] and measured["图形渲染"]
        for key, value in (("环境编号", env.number), ("指纹种子", str(env.seed)), ("内核版本", values["version"])):
            qtbot.mouseClick(window.facts[key], Qt.MouseButton.LeftButton)
            assert QApplication.clipboard().text() == value
        language_row = next(
            row for row in range(window.actual.rowCount())
            if window.actual.item(row, 1) and window.actual.item(row, 1).text() == "系统语言"
        )
        window.actual.setFocus()
        window.actual.setCurrentCell(language_row, 2)
        qtbot.keyClick(window.actual, Qt.Key.Key_C, modifier=Qt.KeyboardModifier.ControlModifier)
        qtbot.waitUntil(lambda: QApplication.clipboard().text() == values["language"])

        qtbot.mouseClick(window.stop_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.state(env) == "stopped", timeout=30_000)
        assert window.observed[env.id] == store.fingerprints()[env.id]
        assert store.profile(env.id).exists()

        def confirm():
            dialog = QApplication.activeModalWidget()
            dialog.button(QMessageBox.StandardButton.Yes).click()

        QTimer.singleShot(0, confirm)
        window.delete_environment()
        qtbot.waitUntil(lambda: window.env_list.count() == 0, timeout=20_000)
        assert not store.list()
        assert not store.fingerprints()
        assert not store.profile(env.id).exists()

        store.create("关闭时自动停止", True)
        window.reload()
        qtbot.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.stop_button.isEnabled(), timeout=40_000)
    finally:
        window.close()
        qtbot.waitUntil(lambda: not window.worker.isRunning(), timeout=40_000)
    assert browser_pids(kernel) == before
