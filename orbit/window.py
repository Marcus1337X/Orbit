from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter,
    QStackedWidget, QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .environments import REGIONS, Environment, EnvironmentStore
from .worker import BrowserWorker


STATUSES = {
    "stopped": "已停止", "starting": "启动中", "running": "运行中",
    "stopping": "停止中", "exited": "浏览器已退出", "deleting": "删除中",
}

OBSERVED_FIELDS = (
    ("基础信息", (("内核版本", "version"),)),
    ("系统", (("操作系统", "os"), ("User-Agent", "userAgent"), ("系统平台", "platform"))),
    ("显示", (("屏幕分辨率", "screen"), ("屏幕可用区域", "available"), ("像素倍率", "pixelRatio"))),
    ("硬件", (
        ("CPU 核心数", "cores"), ("设备内存", "memory"),
        ("GPU 厂商", "gpuVendor"), ("GPU 渲染器", "gpuRenderer"),
    )),
    ("区域", (("所在地区（语言区域）", "region"), ("系统时区", "timezone"), ("系统语言", "language"))),
)


def mode_name(headless: bool) -> str:
    return "无头" if headless else "有头"


class EnvironmentDialog(QDialog):
    def __init__(self, parent, env: Environment | None = None):
        super().__init__(parent)
        self.setWindowTitle("编辑环境" if env else "新建环境")
        self.setMinimumWidth(370)
        form = QFormLayout(self)
        form.setContentsMargins(20, 18, 20, 18)
        form.setVerticalSpacing(12)
        self.name = QLineEdit(env.name if env else "")
        self.name.setPlaceholderText("输入环境名称")
        self.name.setMaxLength(80)
        self.mode = QComboBox()
        self.mode.addItem("有头（显示浏览器窗口）", False)
        self.mode.addItem("无头（后台运行）", True)
        self.region = QComboBox()
        for label, locale, timezone in REGIONS:
            self.region.addItem(label, (locale, timezone))
        if env:
            self.mode.setCurrentIndex(int(env.headless))
            index = next((
                index for index, (_, locale, timezone) in enumerate(REGIONS)
                if (locale, timezone) == (env.locale, env.timezone)
            ), -1)
            if index == -1:
                self.region.addItem(f"{env.locale} / {env.timezone}", (env.locale, env.timezone))
                index = self.region.count() - 1
            self.region.setCurrentIndex(index)
        form.addRow("名称", self.name)
        form.addRow("运行模式", self.mode)
        form.addRow("语言与时区", self.region)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Ok)
        save.setText("保存")
        save.setProperty("primary", True)
        save.setEnabled(bool(self.name.text().strip()))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(lambda text: save.setEnabled(bool(text.strip())))
        form.addRow(buttons)
        self.name.setFocus()
        self.name.selectAll()

    def values(self) -> tuple[str, bool, str, str]:
        locale, timezone = self.region.currentData()
        return self.name.text().strip(), self.mode.currentData(), locale, timezone


class DetailTable(QTableWidget):
    def __init__(self, name: str, parent):
        super().__init__(0, 2, parent)
        self.setAccessibleName(name)
        self.setHorizontalHeaderLabels(["项目", "值"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 158)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(31)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.copy_menu)
        self.cellDoubleClicked.connect(lambda row, _: self.copy(row))
        self.copy_shortcut = QShortcut(QKeySequence.StandardKey.Copy, self)
        self.copy_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.copy_shortcut.activated.connect(lambda: self.copy(self.currentRow()))

    def fill(self, groups) -> None:
        self.clearSpans()
        self.setRowCount(0)
        for title, rows in groups:
            row = self.rowCount()
            self.insertRow(row)
            heading = QTableWidgetItem(title)
            heading.setFlags(Qt.ItemFlag.ItemIsEnabled)
            heading.setBackground(Qt.GlobalColor.transparent)
            font = heading.font()
            font.setBold(True)
            heading.setFont(font)
            self.setSpan(row, 0, 1, 2)
            self.setItem(row, 0, heading)
            for label, value in rows:
                row = self.rowCount()
                self.insertRow(row)
                self.setItem(row, 0, QTableWidgetItem(label))
                item = QTableWidgetItem("浏览器未提供" if value is None else str(value))
                item.setData(Qt.ItemDataRole.UserRole, value)
                self.setItem(row, 1, item)
                if value is not None and len(str(value)) > 72:
                    self.setRowHeight(row, 58)

    def copy_menu(self, point) -> None:
        row = self.rowAt(point.y())
        if self.copy_value(row) is not None:
            menu = QMenu(self)
            action = menu.addAction("复制值")
            action.triggered.connect(lambda: self.copy(row))
            menu.exec(self.viewport().mapToGlobal(point))

    def copy_value(self, row: int):
        item = self.item(row, 1) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def copy(self, row: int) -> None:
        value = self.copy_value(row)
        if value is not None:
            QApplication.clipboard().setText(str(value))
            self.window().statusBar().showMessage("已复制", 1800)


class MainWindow(QMainWindow):
    def __init__(self, kernel: Path, store: EnvironmentStore):
        super().__init__()
        self.store = store
        self.environments: dict[int, Environment] = {}
        self.states: dict[int, str] = {}
        self.observed: dict[int, dict] = {}
        self.closing = False
        self.setWindowTitle("Orbit")
        self.resize(1040, 670)
        self.setMinimumSize(880, 540)
        self.worker = BrowserWorker(kernel, store, self)
        self.worker.changed.connect(self.browser_changed)
        self.worker.failed.connect(self.operation_failed)
        self.worker.finished.connect(self.close)
        self.build()
        self.reload()
        self.worker.start()

    def build(self) -> None:
        shell = QWidget()
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(19, 13, 19, 0)
        layout.setSpacing(12)
        brand = QLabel("Orbit")
        brand.setObjectName("brand")
        layout.addWidget(brand)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(10)
        layout.addWidget(split, 1)
        self.setCentralWidget(shell)

        sidebar = QFrame()
        sidebar.setObjectName("panel")
        sidebar.setMinimumWidth(216)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(12, 13, 12, 12)
        bar = QHBoxLayout()
        heading = QLabel("环境")
        heading.setObjectName("heading")
        bar.addWidget(heading)
        bar.addStretch()
        new_button = QPushButton("新建环境")
        new_button.setObjectName("newEnvironment")
        new_button.setProperty("primary", True)
        new_button.clicked.connect(self.create_environment)
        bar.addWidget(new_button)
        left.addLayout(bar)
        self.env_list = QListWidget()
        self.env_list.setAccessibleName("环境列表")
        self.env_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.env_list.customContextMenuRequested.connect(self.environment_menu)
        self.env_list.currentItemChanged.connect(self.refresh_detail)
        left.addWidget(self.env_list)
        split.addWidget(sidebar)

        right = QFrame()
        right.setObjectName("panel")
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(16, 13, 16, 14)
        self.detail = QStackedWidget()
        right_layout.addWidget(self.detail)
        empty = QLabel("新建或选择一个环境")
        empty.setObjectName("muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.addWidget(empty)

        selected = QWidget()
        details = QVBoxLayout(selected)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(12)
        toolbar = QHBoxLayout()
        identity = QVBoxLayout()
        identity.setSpacing(4)
        self.name_label = QLabel()
        self.name_label.setObjectName("environmentName")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setWordWrap(True)
        self.status_label = QLabel()
        self.status_label.setObjectName("muted")
        identity.addWidget(self.name_label)
        identity.addWidget(self.status_label)
        toolbar.addLayout(identity, 1)
        self.edit_button = QPushButton("编辑")
        self.edit_button.clicked.connect(self.edit_environment)
        self.stop_button = QPushButton("停止")
        self.stop_button.clicked.connect(self.stop_environment)
        self.start_button = QPushButton("启动")
        self.start_button.setProperty("primary", True)
        self.start_button.clicked.connect(self.start_environment)
        for button in (self.edit_button, self.stop_button, self.start_button):
            toolbar.addWidget(button)
        details.addLayout(toolbar)

        self.tabs = QTabWidget()
        keep = QWidget()
        readings = QVBoxLayout(keep)
        readings.setContentsMargins(8, 9, 8, 8)
        self.reading_state = QLabel()
        self.reading_state.setObjectName("muted")
        self.reading_state.setWordWrap(True)
        readings.addWidget(self.reading_state)
        self.actual = DetailTable("浏览器实测信息", self)
        readings.addWidget(self.actual, 1)
        self.config = DetailTable("环境配置参数", self)
        self.tabs.addTab(keep, "浏览器实测")
        self.tabs.addTab(self.config, "环境配置")
        details.addWidget(self.tabs, 1)
        self.detail.addWidget(selected)
        split.addWidget(right)
        split.setSizes([248, 745])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        self.statusBar().setSizeGripEnabled(False)

    def current(self) -> Environment | None:
        item = self.env_list.currentItem()
        return self.environments.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def state(self, env: Environment) -> str:
        return self.states.get(env.id, "stopped")

    def row_text(self, env: Environment) -> str:
        return f"{env.name}\n{env.number}  ·  {mode_name(env.headless)}  ·  {STATUSES[self.state(env)]}"

    def reload(self, select: int | None = None) -> None:
        current = self.current()
        if select is None and current:
            select = current.id
        self.environments = {env.id: env for env in self.store.list()}
        self.env_list.blockSignals(True)
        self.env_list.clear()
        selected_row = 0
        for row, env in enumerate(self.environments.values()):
            item = QListWidgetItem(self.row_text(env))
            item.setData(Qt.ItemDataRole.UserRole, env.id)
            item.setSizeHint(QSize(160, 48))
            self.env_list.addItem(item)
            if env.id == select:
                selected_row = row
        self.env_list.setCurrentRow(selected_row)
        self.env_list.blockSignals(False)
        self.refresh_detail()

    def refresh_detail(self) -> None:
        env = self.current()
        self.detail.setCurrentIndex(1 if env else 0)
        if env is None:
            return
        state = self.state(env)
        idle = state in ("stopped", "exited")
        self.start_button.setEnabled(idle)
        self.edit_button.setEnabled(idle)
        self.stop_button.setEnabled(state == "running")
        self.name_label.setText(env.name)
        self.status_label.setText(f"{env.number}  ·  {mode_name(env.headless)}  ·  {STATUSES[state]}")
        observed = self.observed.get(env.id)
        self.actual.setVisible(observed is not None)
        if observed is not None:
            self.reading_state.setText("本次启动读取" if state == "running" else "上次启动读取")
            self.actual.fill(
                (group, [(label, observed[key]) for label, key in fields])
                for group, fields in OBSERVED_FIELDS
            )
        else:
            self.reading_state.setText("启动环境后读取浏览器实际值。")
        self.config.fill((
            ("基础信息", (
                ("环境编号", env.number), ("环境名称", env.name), ("运行模式", mode_name(env.headless)),
                ("指纹种子", env.seed), ("用户数据目录", str(self.store.profile(env.id))),
            )),
            ("Chromix 参数", (
                ("系统配置", env.platform), ("语言配置", env.locale), ("时区配置", env.timezone),
            )),
        ))

    def environment_menu(self, point) -> None:
        item = self.env_list.itemAt(point)
        if item is None:
            return
        self.env_list.setCurrentItem(item)
        env = self.current()
        state = self.state(env)
        idle = state in ("stopped", "exited")
        menu = QMenu(self)
        for text, callback, enabled in (
            ("启动", self.start_environment, idle), ("停止", self.stop_environment, state == "running"),
            ("编辑", self.edit_environment, idle), ("删除", self.delete_environment, idle),
        ):
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(callback)
        menu.exec(self.env_list.viewport().mapToGlobal(point))

    def create_environment(self) -> None:
        dialog = EnvironmentDialog(self)
        if dialog.exec():
            try:
                self.reload(self.store.create(*dialog.values()))
            except Exception as error:
                self.operation_failed(0, "create", str(error))

    def edit_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited"):
            dialog = EnvironmentDialog(self, env)
            if dialog.exec():
                try:
                    self.store.update(env.id, *dialog.values())
                    self.reload(env.id)
                except Exception as error:
                    self.operation_failed(env.id, "edit", str(error))

    def delete_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited"):
            box = QMessageBox(
                QMessageBox.Icon.Question, "删除环境",
                f"删除环境 {env.number} 及其浏览器数据？此操作无法撤销。",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self,
            )
            box.button(QMessageBox.StandardButton.Yes).setText("删除")
            box.button(QMessageBox.StandardButton.Cancel).setText("取消")
            box.setDefaultButton(QMessageBox.StandardButton.Cancel)
            if box.exec() == QMessageBox.StandardButton.Yes:
                self.browser_changed(env.id, "deleting", None)
                self.worker.submit("delete", env)

    def start_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited"):
            self.browser_changed(env.id, "starting", None)
            self.worker.submit("start", env)

    def stop_environment(self) -> None:
        env = self.current()
        if env and self.state(env) == "running":
            self.browser_changed(env.id, "stopping", None)
            self.worker.submit("stop", env)

    def browser_changed(self, env_id: int, state: str, values: dict | None) -> None:
        if state == "deleted":
            self.states.pop(env_id, None)
            self.observed.pop(env_id, None)
            self.reload()
            return
        self.states[env_id] = state
        if values is not None:
            self.observed[env_id] = values
        for row in range(self.env_list.count()):
            item = self.env_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == env_id:
                item.setText(self.row_text(self.environments[env_id]))
                if self.env_list.currentRow() == row:
                    self.refresh_detail()
                break

    def operation_failed(self, env_id: int, action: str, error: str) -> None:
        verbs = {"start": "启动", "stop": "停止", "delete": "删除", "edit": "编辑", "create": "新建", "close": "关闭"}
        if action == "delete":
            self.reload()
        box = QMessageBox(QMessageBox.Icon.Warning, "Orbit", f"{verbs[action]}环境失败。", parent=self)
        box.setInformativeText(f"环境编号 {env_id:06d}" if env_id else "可展开查看错误详情。")
        box.setDetailedText(error)
        box.button(QMessageBox.StandardButton.Ok).setText("确定")
        box.exec()

    def closeEvent(self, event) -> None:
        if self.worker.isRunning():
            event.ignore()
            if not self.closing:
                self.closing = True
                self.centralWidget().setEnabled(False)
                self.statusBar().showMessage("正在关闭浏览器并保存数据…")
                self.worker.shutdown()
        else:
            event.accept()
