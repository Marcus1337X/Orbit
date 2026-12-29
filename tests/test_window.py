from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from orbit.environments import EnvironmentStore
from orbit.window import MainWindow, OBSERVED_FIELDS, suggested_name

from conftest import browser_pids


def test_store_crud_preserves_configuration_and_numbering(tmp_path):
    store = EnvironmentStore(tmp_path)
    first_id = store.create("第一个", False, "zh-CN", "Asia/Shanghai")
    second_id = store.create("第二个", True, "en-US", "America/New_York")
    first, second = store.list()
    assert suggested_name([first, second]) == "环境 03"
    assert [first.number, second.number] == ["000001", "000002"]
    assert 0 < first.seed < 2**32

    store.update(first_id, "已编辑", True, "ja-JP", "Asia/Tokyo")
    reloaded = EnvironmentStore(tmp_path)
    updated = reloaded.list()[0]
    assert (updated.name, updated.headless, updated.locale, updated.timezone) == (
        "已编辑", True, "ja-JP", "Asia/Tokyo",
    )
    assert (updated.number, updated.seed) == (first.number, first.seed)
    assert reloaded.list()[1] == second

    store.delete(first_id)
    assert store.list() == [second]
    assert store.create("第三个", True, "zh-CN", "Asia/Shanghai") > second_id


def test_window_create_edit_start_show_copy_delete_and_close(qtbot, kernel, tmp_path):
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
            dialog.modes[1].click()
            dialog.accept()
            assert dialog.region is None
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
        assert (env.locale, env.timezone) == ("auto", "auto")
        assert env.headless

        def edit():
            dialog = QApplication.activeModalWidget()
            original_region = dialog.region.currentData()
            dialog.region.setCurrentText("英国")
            dialog.name.setText("已编辑")
            dialog.accept()
            assert original_region == ("auto", "auto")

        QTimer.singleShot(0, edit)
        qtbot.mouseClick(window.edit_button, Qt.MouseButton.LeftButton)
        assert window.current().name == "已编辑"
        assert window.current().locale == "en-GB"
        assert window.current().seed == env.seed

        qtbot.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
        assert window.state(env) == "starting" and not window.start_button.isEnabled()
        ticked = []
        QTimer.singleShot(0, lambda: ticked.append(True))
        qtbot.waitUntil(lambda: window.stop_button.isEnabled(), timeout=40_000)
        assert ticked
        assert window.reading_state.text() == "本次启动读取"

        values = window.observed[env.id]
        expected = {label: values[key] for _, fields in OBSERVED_FIELDS for label, key in fields}
        measured = {}
        for row in range(window.actual.rowCount()):
            if window.actual.item(row, 2) is not None:
                measured[window.actual.item(row, 1).text()] = window.actual.copy_value(row)
        assert measured == expected
        assert measured["GPU 厂商"] and measured["GPU 渲染器"]
        qtbot.mouseClick(window.facts["内核版本"], Qt.MouseButton.LeftButton)
        assert QApplication.clipboard().text() == values["version"]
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
        assert window.reading_state.text() == "上次启动读取"
        assert store.profile(env.id).exists()

        def confirm():
            dialog = QApplication.activeModalWidget()
            dialog.button(QMessageBox.StandardButton.Yes).click()

        QTimer.singleShot(0, confirm)
        window.delete_environment()
        qtbot.waitUntil(lambda: window.env_list.count() == 0, timeout=20_000)
        assert not store.list()
        assert not store.profile(env.id).exists()

        store.create("关闭时自动停止", True, "zh-CN", "Asia/Shanghai")
        window.reload()
        qtbot.mouseClick(window.start_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.stop_button.isEnabled(), timeout=40_000)
    finally:
        window.close()
        qtbot.waitUntil(lambda: not window.worker.isRunning(), timeout=40_000)
    assert browser_pids(kernel) == before
