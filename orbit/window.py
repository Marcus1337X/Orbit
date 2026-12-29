import json
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
    QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .environments import REGIONS, Environment, EnvironmentStore
from .worker import BrowserWorker


ART = Path(__file__).with_name("art")
COUNTRIES = json.loads((ART / "regions.json").read_text(encoding="utf-8"))


@lru_cache
def icon(name: str, color: str = "#586884") -> QIcon:
    source = (ART / "lucide" / f"{name}.svg").read_bytes()
    renderer = QSvgRenderer(source.replace(b"currentColor", color.encode()))
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        renderer.render(painter)
    return QIcon(pixmap)


def suggested_name(environments: list[Environment]) -> str:
    names = {env.name for env in environments}
    number = len(environments) + 1
    while f"环境 {number:02d}" in names:
        number += 1
    return f"环境 {number:02d}"


STATUSES = {
    "stopped": "已停止", "starting": "启动中", "running": "运行中",
    "stopping": "停止中", "exited": "浏览器已退出", "deleting": "删除中",
}

OBSERVED_FIELDS = (
    ("系统", (("操作系统", "os"), ("User-Agent", "userAgent"), ("系统平台", "platform"))),
    ("显示", (("屏幕分辨率", "screen"), ("屏幕可用区域", "available"), ("像素倍率", "pixelRatio"))),
    ("硬件", (
        ("CPU 核心数", "cores"), ("设备内存", "memory"),
        ("GPU 厂商", "gpuVendor"), ("GPU 渲染器", "gpuRenderer"),
    )),
    ("区域", (("语言地区", "region"), ("系统时区", "timezone"), ("系统语言", "language"))),
)


def mode_name(headless: bool) -> str:
    return "无头" if headless else "有头"


class TitleBar(QFrame):
    def __init__(self, window, symbol="orbit"):
        super().__init__(window, objectName="titleBar")
        window.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setFixedHeight(40)
        bar = QHBoxLayout(self)
        bar.setContentsMargins(14, 0, 0, 0)
        bar.setSpacing(0)
        main = isinstance(window, QMainWindow)
        mark = QLabel()
        mark.setPixmap(icon(symbol, "#5956de").pixmap(25 if main else 19))
        bar.addWidget(mark)
        bar.addSpacing(8)
        bar.addWidget(QLabel(window.windowTitle(), objectName="brand"), 1)
        if main:
            self.add_button(bar, "minimize", "最小化", "minus", window.showMinimized)
        self.add_button(bar, "closeWindow", "关闭", "x", window.close)

    def add_button(self, bar, name, title, glyph, action):
        button = QPushButton(objectName=name)
        button.setIcon(icon(glyph))
        button.setAutoDefault(False)
        button.setFixedSize(46, 40)
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.clicked.connect(action)
        bar.addWidget(button)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()
        else:
            super().mousePressEvent(event)


class EnvironmentDialog(QDialog):
    def __init__(self, parent, env: Environment | None = None, default_name: str = "环境 01"):
        super().__init__(parent)
        self.setWindowTitle("编辑环境" if env else "添加环境")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(TitleBar(self, "square-pen" if env else "layers"))
        form = QVBoxLayout()
        layout.addLayout(form)
        form.setContentsMargins(22, 18, 22, 20)
        form.setSpacing(8)
        form.addWidget(QLabel("环境名称", objectName="fieldLabel"))
        self.name = QLineEdit(env.name if env else default_name)
        self.name.addAction(icon("tag"), QLineEdit.ActionPosition.LeadingPosition)
        self.name.setPlaceholderText("输入环境名称")
        self.name.setMaxLength(80)
        form.addWidget(self.name)
        form.addSpacing(6)
        form.addWidget(QLabel("运行方式", objectName="fieldLabel"))
        modes = QHBoxLayout()
        modes.setSpacing(10)
        form.addLayout(modes)
        self.modes = []
        for headless, symbol in ((False, "eye"), (True, "eye-off")):
            option = QPushButton(mode_name(headless), objectName="mode")
            option.setIcon(icon(symbol, "#5956de"))
            option.setCheckable(True)
            option.setAutoExclusive(True)
            option.setAutoDefault(False)
            option.setChecked(headless == (env.headless if env else False))
            modes.addWidget(option)
            self.modes.append(option)
        self.region = None
        if env:
            self.region = QComboBox()
            for label, locale, timezone in REGIONS:
                self.region.addItem(label, (locale, timezone))
            index = next((
                index for index, (_, locale, timezone) in enumerate(REGIONS)
                if (locale, timezone) == (env.locale, env.timezone)
            ), -1)
            if index == -1:
                self.region.addItem(f"{env.locale} / {env.timezone}", (env.locale, env.timezone))
                index = self.region.count() - 1
            self.region.setCurrentIndex(index)
            form.addSpacing(6)
            form.addWidget(QLabel("语言与时区", objectName="fieldLabel"))
            form.addWidget(self.region)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Ok)
        save.setText("保存" if env else "创建")
        save.setDefault(True)
        save.setProperty("primary", True)
        save.setEnabled(bool(self.name.text().strip()))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(lambda text: save.setEnabled(bool(text.strip())))
        form.addSpacing(14)
        form.addWidget(buttons)
        self.setFixedSize(368, self.sizeHint().height())
        self.name.setFocus()
        self.name.selectAll()

    def values(self) -> tuple[str, bool, str, str]:
        locale, timezone = self.region.currentData() if self.region else ("auto", "auto")
        return self.name.text().strip(), self.modes[1].isChecked(), locale, timezone


class DetailTable(QTableWidget):
    def __init__(self, name: str, parent):
        super().__init__(0, 3, parent)
        self.setAccessibleName(name)
        self.horizontalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 60)
        self.setColumnWidth(1, 128)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(35)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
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
        icons = {
            "系统": ("app-window", "#6254df"), "显示": ("monitor", "#2675cf"),
            "硬件": ("cpu", "#b96313"), "区域": ("globe", "#098e73"),
            "基础信息": ("info", "#6254df"), "Chromix 参数": ("settings", "#6254df"),
        }
        for title, rows in groups:
            first = self.rowCount()
            for label, value in rows:
                row = self.rowCount()
                self.insertRow(row)
                caption = QTableWidgetItem(label)
                caption.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
                caption.setForeground(QColor("#617089"))
                font = self.font()
                font.setPixelSize(14)
                caption.setFont(font)
                self.setItem(row, 1, caption)
                item = QTableWidgetItem("浏览器未提供" if value is None else str(value))
                if label == "设备内存" and value is not None:
                    item.setText(f"{value} GiB")
                if label in ("出口地区", "语言地区") and value in COUNTRIES:
                    item.setText(f"{COUNTRIES[value][0]}  ·  {value}")
                item.setData(Qt.ItemDataRole.UserRole, value)
                self.setItem(row, 2, item)
            holder = QWidget()
            icon_layout = QVBoxLayout(holder)
            icon_layout.setContentsMargins(0, 0, 0, 0)
            badge = QLabel()
            badge.setPixmap(icon(*icons[title]).pixmap(20))
            badge.setFixedSize(36, 36)
            badge.setProperty("group", title)
            icon_layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignCenter)
            badge.setObjectName("badge")
            badge.setToolTip(title)
            badge.setAccessibleName(title)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setSpan(first, 0, len(rows), 1)
            self.setCellWidget(first, 0, holder)
            line = self.rowCount()
            self.insertRow(line)
            self.setSpan(line, 0, 1, 3)
            self.setRowHeight(line, 1)
            self.setCellWidget(line, 0, QFrame(objectName="rule"))
        self.fit_rows()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_rows()

    def fit_rows(self) -> None:
        self.verticalHeader().setMinimumSectionSize(1)
        for row in range(self.rowCount()):
            if self.item(row, 2):
                self.setRowHeight(row, max(35, self.sizeHintForRow(row)))
            else:
                self.setRowHeight(row, 9)

    def copy_menu(self, point) -> None:
        row = self.rowAt(point.y())
        if self.copy_value(row) is not None:
            menu = QMenu(self)
            action = menu.addAction("复制值")
            action.triggered.connect(lambda: self.copy(row))
            menu.exec(self.viewport().mapToGlobal(point))

    def copy_value(self, row: int):
        item = self.item(row, 2) if row >= 0 else None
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
        self.setFixedSize(960, 680)
        self.worker = BrowserWorker(kernel, store, self)
        self.worker.changed.connect(self.browser_changed)
        self.worker.failed.connect(self.operation_failed)
        self.worker.finished.connect(self.close)
        self.build()
        self.reload()
        self.worker.start()

    def build(self) -> None:
        shell = QWidget()
        self.setCentralWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setWindowIcon(icon("orbit", "#5956de"))
        layout.addWidget(TitleBar(self))
        self.flags = QPixmap(str(ART / "flags.png"))
        split = QHBoxLayout()
        split.setSpacing(0)
        layout.addLayout(split, 1)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(234)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        header = QFrame(objectName="listHeader")
        header.setFixedHeight(44)
        bar = QHBoxLayout(header)
        bar.setContentsMargins(18, 0, 16, 0)
        list_icon = QLabel()
        list_icon.setPixmap(icon("layers").pixmap(16))
        bar.addWidget(list_icon)
        bar.addWidget(QLabel("环境列表", objectName="listTitle"))
        self.count_label = QLabel(objectName="count")
        bar.addStretch()
        bar.addWidget(self.count_label, alignment=Qt.AlignmentFlag.AlignVCenter)
        left.addWidget(header)
        self.env_list = QListWidget()
        self.env_list.setAccessibleName("环境列表")
        self.env_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.env_list.customContextMenuRequested.connect(self.environment_menu)
        self.env_list.currentItemChanged.connect(self.refresh_detail)
        left.addWidget(self.env_list)
        new_button = QPushButton("添加环境", objectName="newEnvironment")
        new_button.setIcon(icon("plus", "#ffffff"))
        new_button.setFixedHeight(44)
        new_button.clicked.connect(self.create_environment)
        add_area = QHBoxLayout()
        add_area.setContentsMargins(14, 12, 14, 18)
        add_area.addWidget(new_button)
        left.addLayout(add_area)
        split.addWidget(sidebar)
        self.detail = QStackedWidget()
        split.addWidget(self.detail, 1)
        empty = QLabel("<h1>尚未创建环境</h1>点击左下角「添加环境」开始使用", objectName="empty")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.addWidget(empty)

        selected = QWidget()
        details = QVBoxLayout(selected)
        details.setContentsMargins(22, 8, 22, 18)
        details.setSpacing(0)
        self.tabs = QStackedWidget()
        summary = QFrame(objectName="summary")
        summary.setFixedHeight(74)
        facts = QHBoxLayout(summary)
        facts.setContentsMargins(6, 0, 6, 0)
        facts.setSpacing(0)
        self.facts = {}
        for key in ("环境编号", "指纹种子", "内核版本"):
            button = QPushButton(objectName="fact")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            fact_layout = QVBoxLayout(button)
            fact_layout.setContentsMargins(18, 6, 8, 6)
            fact_layout.setSpacing(2)
            fact_layout.addWidget(QLabel(key, objectName="caption"))
            fact_layout.addWidget(QLabel(objectName="value"))
            button.setFixedHeight(62)
            button.setToolTip("点击复制" + key)
            button.clicked.connect(lambda checked, btn=button: self.copy_fact(btn))
            self.facts[key] = button
            facts.addWidget(button, 1)
        details.addWidget(summary)
        self.actual = DetailTable("浏览器实测信息", self)
        self.config = DetailTable("环境配置参数", self)
        self.tabs.addWidget(self.actual)
        self.tabs.addWidget(self.config)
        nav = QHBoxLayout()
        nav.setContentsMargins(0, 8, 0, 0)
        nav.setSpacing(14)
        for index, title in enumerate(("浏览器实测", "环境配置")):
            button = QPushButton(title, objectName="page")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda checked, i=index: self.tabs.setCurrentIndex(i))
            nav.addWidget(button)
        nav.addStretch()
        details.addLayout(nav)
        details.addWidget(self.tabs, 1)
        footer = QFrame(objectName="footer")
        footer.setFixedHeight(68)
        toolbar = QHBoxLayout(footer)
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(12)
        self.name_label = QLabel(objectName="heading")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setMinimumWidth(0)
        self.status_label = QLabel(objectName="status")
        self.reading_state = QLabel(objectName="muted")
        toolbar.addWidget(self.name_label)
        toolbar.addWidget(self.status_label, alignment=Qt.AlignmentFlag.AlignVCenter)
        toolbar.addStretch()
        nav.addWidget(self.reading_state)
        self.edit_button = QPushButton("编辑")
        self.edit_button.setIcon(icon("square-pen", "#586884"))
        self.edit_button.clicked.connect(self.edit_environment)
        self.stop_button = QPushButton("停止", objectName="stop")
        self.stop_button.setIcon(icon("square", "#c73753"))
        self.stop_button.clicked.connect(self.stop_environment)
        self.start_button = QPushButton("启动")
        self.start_button.setProperty("primary", True)
        self.start_button.setIcon(icon("play", "#ffffff"))
        self.start_button.clicked.connect(self.start_environment)
        for button in (self.edit_button, self.stop_button, self.start_button):
            toolbar.addWidget(button)
        details.insertWidget(0, footer)
        self.detail.addWidget(selected)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().messageChanged.connect(lambda message: self.statusBar().setVisible(bool(message)))
        self.statusBar().hide()

    def copy_fact(self, button) -> None:
        QApplication.clipboard().setText(button.property("value"))
        self.statusBar().showMessage("已复制", 1800)

    def current(self) -> Environment | None:
        item = self.env_list.currentItem()
        return self.environments.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def state(self, env: Environment) -> str:
        return self.states.get(env.id, "stopped")

    def update_row(self, item, env: Environment) -> None:
        state = self.state(env)
        color = "#949ba7"
        if state == "running":
            color = "#23af69"
        elif state in ("starting", "stopping", "deleting"):
            color = "#e98a10"
        item.setToolTip(f"{env.number}  {env.name} · {STATUSES[state]}")
        row = self.env_list.itemWidget(item)
        if row is None:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(12, 0, 14, 0)
            line.setSpacing(10)
            line.addWidget(QLabel("●", objectName="dot"))
            name = QLabel(objectName="rowName")
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setText(name.fontMetrics().elidedText(env.name, Qt.TextElideMode.ElideRight, 122))
            line.addWidget(name, 1)
            line.addWidget(QLabel(objectName="flag"))
            row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.env_list.setItemWidget(item, row)
        row.findChild(QLabel, "dot").setStyleSheet(f"color: {color}; font-size: 12px;")
        code = self.observed.get(env.id, {}).get("region") or env.locale.split("-")[-1]
        flag = row.findChild(QLabel, "flag")
        if code in COUNTRIES:
            _, x, width, height = COUNTRIES[code]
            image = self.flags.copy(x, 0, width, height)
            image.setDevicePixelRatio(2)
            flag.setPixmap(image)
        else:
            flag.setText("自动" if code == "auto" else code)

    def reload(self, select: int | None = None) -> None:
        current = self.current()
        if select is None and current:
            select = current.id
        self.environments = {env.id: env for env in self.store.list()}
        self.env_list.blockSignals(True)
        self.env_list.clear()
        self.count_label.setText(str(len(self.environments)))
        selected_row = 0
        for row, env in enumerate(self.environments.values()):
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, env.id)
            item.setSizeHint(QSize(160, 50))
            self.env_list.addItem(item)
            self.update_row(item, env)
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
        self.start_button.setVisible(state != "running")
        self.stop_button.setVisible(state == "running")
        self.name_label.setText(self.name_label.fontMetrics().elidedText(env.name, Qt.TextElideMode.ElideRight, 200))
        self.name_label.setToolTip(env.name)
        self.status_label.setProperty("running", state == "running")
        self.status_label.style().polish(self.status_label)
        self.status_label.setText(f"{mode_name(env.headless)}  ·  {STATUSES[state]}")
        observed = self.observed.get(env.id)
        version = observed["version"] if observed else None
        for key, value in zip(self.facts, (env.number, str(env.seed), version)):
            button = self.facts[key]
            button.findChild(QLabel, "value").setText(value or "待启动")
            button.setProperty("value", value)
            button.setEnabled(value is not None)
        if observed:
            self.reading_state.setText("本次启动读取" if state == "running" else "上次启动读取")
            groups = []
            for group, fields in OBSERVED_FIELDS:
                rows = [(label, observed[key]) for label, key in fields]
                if group == "区域" and "exitCountry" in observed:
                    if observed["exitCountry"] == observed["region"]:
                        rows.pop(0)
                    rows.insert(0, ("出口地区", observed["exitCountry"]))
                groups.append((group, rows))
            self.actual.fill(groups)
        else:
            self.reading_state.setText("启动后实测")
            self.actual.fill((
                ("基础信息", (("环境名称", env.name), ("运行方式", mode_name(env.headless)))),
                ("区域", (("地区设置", "自动跟随出口 IP" if env.locale == "auto" else env.locale),
                        ("系统时区", "启动时识别" if env.locale == "auto" else env.timezone))),
            ))
        self.config.fill((
            ("基础信息", (
                ("环境编号", env.number), ("环境名称", env.name), ("运行方式", mode_name(env.headless)),
                ("指纹种子", env.seed), ("用户数据目录", str(self.store.profile(env.id))),
            )),
            ("Chromix 参数", (
                ("系统配置", env.platform), ("语言配置", "跟随出口 IP" if env.locale == "auto" else env.locale),
                ("时区配置", "跟随出口 IP" if env.locale == "auto" else env.timezone),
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
        dialog = EnvironmentDialog(self, default_name=suggested_name(list(self.environments.values())))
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
                    self.observed.pop(env.id, None)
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
                self.update_row(item, self.environments[env_id])
                if self.env_list.currentRow() == row:
                    self.refresh_detail()
                break

    def operation_failed(self, env_id: int, action: str, error: str) -> None:
        verbs = {"start": "启动", "stop": "停止", "delete": "删除", "edit": "编辑", "create": "新建", "close": "关闭"}
        if action == "delete":
            self.reload()
        box = QMessageBox(QMessageBox.Icon.Warning, "Orbit", f"{verbs[action]}环境失败。",
                          QMessageBox.StandardButton.Ok, self)
        box.setInformativeText(f"环境编号 {env_id:06d}" if env_id else "可展开查看错误详情。")
        if "无法识别出口 IP" in error:
            box.setInformativeText(error)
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
