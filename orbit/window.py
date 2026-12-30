import json
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, QThread, QTimer
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox,
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPushButton,
    QStackedWidget, QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget,
)

from .environments import MAX_ENVIRONMENTS, PREVIEW_ID, Environment, EnvironmentStore, suggested_name
from .proxy import PROTOCOLS, ExitInfo, Proxy, check_exit
from .worker import BrowserWorker


ART = Path(__file__).with_name("art")
SIDEBAR_WIDTH = 208
COUNTRIES = json.loads((ART / "regions.json").read_text(encoding="utf-8"))


@lru_cache
def icon(name: str, color: str = "#475569") -> QIcon:
    source = (ART / "lucide" / f"{name}.svg").read_bytes()
    renderer = QSvgRenderer(source.replace(b"currentColor", color.encode()))
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        renderer.render(painter)
    return QIcon(pixmap)


STATUSES = {
    "workflow": "编排中",
    "generating": "生成中", "stopped": "已停止", "starting": "启动中", "running": "运行中",
    "stopping": "停止中", "exited": "浏览器已退出", "deleting": "删除中", "resetting": "重置中",
}

OBSERVED_FIELDS = (
    ("系统", (("操作系统", "os"), ("用户代理", "userAgent"), ("系统平台", "platform"))),
    ("显示", (("屏幕像素", "screen"), ("可用区域", "available"), ("像素倍率", "pixelRatio"))),
    ("硬件", (
        ("核心数量", "cores"), ("设备内存", "memory"),
        ("显卡厂商", "gpuVendor"), ("图形渲染", "gpuRenderer"),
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
        mark.setPixmap(icon(symbol, "#475569").pixmap(25 if main else 19))
        bar.addWidget(mark)
        bar.addSpacing(8)
        brand = QLabel(window.windowTitle(), objectName="brand")
        bar.addWidget(brand)
        if main:
            brand.setFixedWidth(SIDEBAR_WIDTH - bar.contentsMargins().left() - mark.sizeHint().width() - 8)
            self.tabs = []
            for label, glyph in (("环境", "app-window"), ("编排", "workflow")):
                tab = QPushButton(label, objectName="sectionTab")
                tab.setToolTip("创建、启动和管理浏览器环境。" if label == "环境" else "编辑流程、运行步骤并查看日志。")
                tab.setCheckable(True)
                tab.setAutoExclusive(True)
                tab.setIcon(icon(glyph))
                tab.setFixedSize(98, 39)
                bar.addWidget(tab)
                self.tabs.append(tab)
            self.tabs[0].setChecked(True)
        bar.addStretch()
        if main:
            self.add_button(bar, "minimize", "最小化", "minus", window.showMinimized)
            self.maximize = self.add_button(bar, "maximize", "最大化", "square", window.toggle_maximize)
        close = self.add_button(bar, "closeWindow", "关闭", "x", window.close)
        close.installEventFilter(self)

    def eventFilter(self, button, event):
        if event.type() in (QEvent.Type.Enter, QEvent.Type.Leave):
            active = event.type() == QEvent.Type.Enter
            button.setIcon(icon("x", "#ffffff" if active else "#475569"))
            button.setProperty("highlighted", active)
            button.style().polish(button)
            button.update()
        return super().eventFilter(button, event)

    def add_button(self, bar, name, title, glyph, action):
        button = QPushButton(objectName=name)
        button.setIcon(icon(glyph))
        button.setAutoDefault(False)
        button.setFixedSize(46, 40)
        button.setAccessibleName(title)
        button.setToolTip(title)
        button.clicked.connect(action)
        bar.addWidget(button)
        return button

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and isinstance(self.window(), QMainWindow):
            self.window().toggle_maximize()
        else:
            super().mouseDoubleClickEvent(event)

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
            option.setIcon(icon(symbol, "#475569"))
            option.setToolTip("在后台运行，不显示浏览器窗口。" if headless else "显示可操作的浏览器窗口。")
            option.setCheckable(True)
            option.setAutoExclusive(True)
            option.setAutoDefault(False)
            option.setChecked(headless == (env.headless if env else False))
            modes.addWidget(option)
            self.modes.append(option)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Ok)
        save.setText("保存" if env else "创建")
        save.setToolTip("保存名称和运行方式。" if env else "创建环境并在后台采集浏览器参数。")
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
        save.setFocus()

    def values(self) -> tuple[str, bool]:
        return self.name.text().strip(), self.modes[1].isChecked()


class ProxyCheck(QThread):
    def __init__(self, parent, proxy):
        super().__init__(parent)
        self.proxy = proxy

    def run(self):
        try:
            self.result = check_exit(self.proxy)
        except OSError:
            self.result = ExitInfo("连接失败", 0)


class ProxyDialog(QDialog):
    def __init__(self, parent, proxy: Proxy | None, save):
        super().__init__(parent)
        self.save = save
        self.setWindowTitle("代理配置")
        self.check = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(TitleBar(self, "globe"))
        self.body = QWidget()
        layout.addWidget(self.body)
        form = QVBoxLayout(self.body)
        form.setContentsMargins(22, 16, 22, 20)
        form.setSpacing(7)
        form.addWidget(QLabel("代理信息", objectName="fieldLabel"))
        self.raw = QLineEdit()
        form.addWidget(self.raw)
        form.addWidget(QLabel("代理协议", objectName="fieldLabel"))
        self.protocol = QComboBox()
        arrow = (ART / "lucide" / "chevron-down.svg").as_posix()
        self.protocol.setStyleSheet(f'QComboBox::down-arrow {{image: url("{arrow}"); width: 16px; height: 16px;}}')
        self.protocol.setAccessibleName("代理协议")
        for scheme in PROTOCOLS:
            self.protocol.addItem(scheme.upper(), scheme)
        form.addWidget(self.protocol)
        self.host, self.port, self.username, self.password = (QLineEdit() for _ in range(4))
        for title, edit in (("地址", self.host), ("端口", self.port),
                            ("账号（可选）", self.username), ("密码（可选）", self.password)):
            form.addWidget(QLabel(title, objectName="fieldLabel"))
            form.addWidget(edit)
        form.addSpacing(10)
        buttons = QHBoxLayout()
        form.addLayout(buttons)
        for title in ("测试", "重置", "保存"):
            button = QPushButton(title)
            button.setAutoDefault(False)
            button.setProperty("primary", title == "保存")
            button.clicked.connect(lambda checked=False, verb=title: self.begin(verb))
            buttons.addWidget(button, 1)
        if proxy:
            self.fill(proxy)
        self.setFixedSize(392, self.sizeHint().height())

    def fill(self, proxy):
        self.protocol.setCurrentIndex(self.protocol.findData(proxy.scheme))
        self.host.setText(proxy.host)
        self.port.setText(str(proxy.port))
        self.username.setText(proxy.username)
        self.password.setText(proxy.password)
        self.raw.clear()

    def begin(self, verb):
        fields = (self.raw, self.host, self.port, self.username, self.password)
        if verb == "重置":
            for edit in fields:
                edit.clear()
            self.protocol.setCurrentIndex(0)
            return
        proxy = None
        if any(edit.text() for edit in fields):
            try:
                if self.raw.text():
                    proxy = Proxy.parse(self.raw.text(), self.protocol.currentData())
                    self.fill(proxy)
                else:
                    proxy = Proxy(self.protocol.currentData(), self.host.text(), int(self.port.text()),
                                  self.username.text(), self.password.text())
            except ValueError as error:
                message = str(error) if str(error).startswith("无法区分") else "请检查代理信息"
                QMessageBox.warning(self, "代理配置", message)
                return
        self.verb = verb
        self.body.setEnabled(False)
        self.setCursor(Qt.CursorShape.WaitCursor)
        self.check = ProxyCheck(self, proxy)
        self.check.finished.connect(self.checked)
        self.check.start()

    def reject(self):
        if self.check is None:
            super().reject()

    def checked(self):
        self.body.setEnabled(True)
        self.unsetCursor()
        result = self.check.result
        proxy = self.check.proxy
        self.check.deleteLater()
        self.check = None
        if self.verb == "保存" and result.status == "正常":
            try:
                self.save(proxy, result)
            except Exception as error:
                QMessageBox.warning(self, "代理配置", f"保存失败。{error}")
                return
            self.accept()
            return
        self.show_result(result)

    def show_result(self, result):
        popup = QDialog(self)
        popup.setWindowTitle("测试结果")
        layout = QVBoxLayout(popup)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(popup, "globe"))
        rows = QGridLayout()
        rows.setContentsMargins(20, 12, 20, 18)
        rows.setVerticalSpacing(12)
        rows.setHorizontalSpacing(24)
        layout.addLayout(rows)
        for index, (title, value) in enumerate((
            ("连接状态", result.status), ("出口地址", result.ip),
            ("国家地区", result.location), ("请求延迟", f"{result.latency} ms"),
        )):
            rows.addWidget(QLabel(title, objectName="fieldLabel"), index, 0)
            label = QLabel()
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setText(value or "—")
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rows.addWidget(label, index, 1)
        popup.setMinimumWidth(350)
        QTimer.singleShot(5000, popup, popup.accept)
        popup.exec()
        popup.deleteLater()


class GenerationView(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addSpacing(64)
        layout.addWidget(QLabel("正在生成指纹"), alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()
        self.angle = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)

    def showEvent(self, event):
        self.timer.start(32)

    def hideEvent(self, event):
        self.timer.stop()

    def advance(self):
        self.angle = (self.angle + 12) % 360
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(self.width() // 2, self.height() // 2 - 15)
            painter.setPen(QPen(QColor("#e2e8ef"), 4))
            painter.drawEllipse(-21, -21, 42, 42)
            pen = QPen(QColor("#475569"), 4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(-21, -21, 42, 42, -self.angle * 16, 110 * 16)


class CopyButton(QPushButton):
    def __init__(self, key: str):
        super().__init__(objectName="fact")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(key)
        self.setFixedHeight(58)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 0, 0, 0)
        layout.setSpacing(23)
        self.caption = QLabel(key, objectName="caption")
        self.value = QLabel(objectName="value")
        for label in (self.caption, self.value):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.caption)
        layout.addWidget(self.value, 1)
        self.clicked.connect(self.copy)

    def set_value(self, value: str | None) -> None:
        self.value.setText(value or "待启动")
        self.setEnabled(value is not None)

    def enterEvent(self, event):
        if self.isEnabled():
            self.setStyleSheet("""
                QPushButton { background: #dce7f4; }
                QPushButton:pressed { background: #cbdcee; }
                QLabel { color: #0061c5; }
            """)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.setStyleSheet("")
        super().leaveEvent(event)

    def copy(self) -> None:
        QApplication.clipboard().setText(self.value.text())
        QToolTip.showText(self.mapToGlobal(self.rect().center()), "已复制", self, self.rect(), 1100)


class DetailTable(QTableWidget):
    def __init__(self, name: str, parent):
        super().__init__(0, 3, parent)
        self.setAccessibleName(name)
        self.horizontalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 60)
        self.setColumnWidth(1, 100)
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
        icons = {"系统": "app-window", "显示": "monitor", "硬件": "cpu", "区域": "globe"}
        for title, rows in groups:
            first = self.rowCount()
            for label, value in rows:
                row = self.rowCount()
                self.insertRow(row)
                caption = QTableWidgetItem(label)
                caption.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                caption.setForeground(QColor("#526071"))
                font = self.font()
                font.setPixelSize(15)
                font.setBold(True)
                caption.setFont(font)
                self.setItem(row, 1, caption)
                item = QTableWidgetItem("浏览器未提供" if value is None else str(value))
                item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                if label == "设备内存" and value is not None:
                    item.setText(f"{value} GiB")
                if label in ("出口地区", "语言地区") and value in COUNTRIES:
                    item.setText(f"{COUNTRIES[value]}  ·  {value}")
                item.setData(Qt.ItemDataRole.UserRole, value)
                self.setItem(row, 2, item)
            badge = QLabel()
            badge.setPixmap(icon(icons[title], "#595959").pixmap(20))
            badge.setToolTip(title)
            badge.setAccessibleName(title)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setSpan(first, 0, len(rows), 1)
            self.setCellWidget(first, 0, badge)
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
                self.setRowHeight(row, max(39, self.sizeHintForRow(row)))
            else:
                self.setRowHeight(row, 1)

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
    NORMAL_SIZE = QSize(960, 680)

    def __init__(self, kernel: Path, store: EnvironmentStore):
        super().__init__()
        self.store = store
        self.environments: dict[int, Environment] = {}
        self.states: dict[int, str] = {}
        self.observed: dict[int, dict] = {}
        self.closing = False
        self.setWindowTitle("Orbit")
        self.unrestricted_size = self.maximumSize()
        self.setFixedSize(self.NORMAL_SIZE)
        self.worker = BrowserWorker(kernel, store, self)
        self.worker.changed.connect(self.browser_changed)
        self.worker.failed.connect(self.operation_failed)
        self.worker.finished.connect(self.close)
        self.build()
        self.reload()
        self.worker.environment_changed.connect(self.flow_environment_changed)
        self.worker.start()

    def build(self) -> None:
        from .flow_view import FlowView

        shell = QWidget()
        self.setCentralWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setWindowIcon(icon("orbit", "#475569"))
        self.title_bar = TitleBar(self)
        layout.addWidget(self.title_bar)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages, 1)
        environment_page = QWidget()
        self.pages.addWidget(environment_page)
        split = QHBoxLayout(environment_page)
        split.setContentsMargins(0, 0, 0, 0)
        split.setSpacing(0)
        sidebar = QFrame(objectName="sidebar")
        sidebar.setFixedWidth(SIDEBAR_WIDTH)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        header = QFrame(objectName="listHeader")
        header.setFixedHeight(60)
        bar = QHBoxLayout(header)
        bar.setContentsMargins(16, 0, 16, 0)
        bar.setSpacing(10)
        list_icon = QLabel()
        list_icon.setPixmap(icon("layers").pixmap(16))
        bar.addWidget(list_icon)
        bar.addWidget(QLabel("环境列表", objectName="listTitle"))
        self.count_label = QLabel(objectName="count")
        self.count_label.setMinimumWidth(24)
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addStretch()
        bar.addWidget(self.count_label, alignment=Qt.AlignmentFlag.AlignVCenter)
        left.addWidget(header)
        self.env_list = QListWidget()
        self.env_list.setAccessibleName("环境列表")
        self.env_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.env_list.customContextMenuRequested.connect(self.environment_menu)
        self.env_list.currentItemChanged.connect(self.refresh_detail)
        left.addWidget(self.env_list)
        self.new_button = QPushButton("添加环境", objectName="newEnvironment")
        self.new_button.setIcon(icon("plus", "#ffffff"))
        self.new_button.setFixedHeight(36)
        self.new_button.clicked.connect(self.create_environment)
        add_area = QHBoxLayout()
        add_area.setContentsMargins(16, 10, 16, 10)
        add_area.addWidget(self.new_button)
        left.addLayout(add_area)
        split.addWidget(sidebar)
        self.detail = QStackedWidget()
        split.addWidget(self.detail, 1)
        empty = QLabel("暂无环境", objectName="empty")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.detail.addWidget(empty)

        selected = QWidget()
        details = QVBoxLayout(selected)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(0)
        summary = QFrame(objectName="summary")
        summary.setFixedHeight(60)
        facts = QHBoxLayout(summary)
        facts.setContentsMargins(0, 0, 6, 0)
        facts.setSpacing(0)
        emblem = QLabel()
        emblem.setFixedWidth(60)
        emblem.setAlignment(Qt.AlignmentFlag.AlignCenter)
        emblem.setPixmap(icon("fingerprint-pattern", "#595959").pixmap(24))
        facts.addWidget(emblem)
        self.facts = {}
        for key in ("环境编号", "指纹种子", "内核版本"):
            button = CopyButton(key)
            self.facts[key] = button
            facts.addWidget(button, 1)
        details.addWidget(summary)
        self.actual = DetailTable("环境", self)
        details.addWidget(self.actual, 1)
        footer = QFrame(objectName="footer")
        footer.setFixedHeight(56)
        toolbar = QHBoxLayout(footer)
        toolbar.setContentsMargins(16, 0, 16, 0)
        toolbar.setSpacing(8)
        self.name_label = QLabel(objectName="heading")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setMinimumWidth(0)
        toolbar.addWidget(self.name_label)
        toolbar.addSpacing(6)
        mode = QFrame(objectName="runMode")
        mode_layout = QHBoxLayout(mode)
        mode_layout.setContentsMargins(12, 0, 12, 0)
        mode_layout.setSpacing(4)
        self.mode_icon = QLabel()
        self.mode_label = QLabel()
        mode_layout.addStretch()
        mode_layout.addWidget(self.mode_icon)
        mode_layout.addWidget(self.mode_label)
        mode_layout.addStretch()
        toolbar.addWidget(mode)
        self.stop_button = QPushButton("停止", objectName="stop")
        self.stop_button.setIcon(icon("square", "#c73753"))
        self.stop_button.clicked.connect(self.stop_environment)
        self.start_button = QPushButton("启动")
        self.start_button.setProperty("primary", True)
        self.start_button.setIcon(icon("play", "#ffffff"))
        self.start_button.clicked.connect(self.start_environment)
        for button in (mode, self.stop_button, self.start_button):
            button.setFixedSize(88, 34)
        for button in (self.stop_button, self.start_button):
            toolbar.addWidget(button)
        toolbar.addStretch()
        details.addWidget(footer)
        self.detail.addWidget(selected)
        self.generating = GenerationView()
        self.detail.addWidget(self.generating)
        self.flows = FlowView(self)
        self.flows.load_list()
        self.pages.addWidget(self.flows)
        for index, tab in enumerate(self.title_bar.tabs):
            tab.clicked.connect(lambda checked, i=index: self.pages.setCurrentIndex(i))
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().messageChanged.connect(lambda message: self.statusBar().setVisible(bool(message)))
        self.statusBar().hide()

    def toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.setMaximumSize(self.unrestricted_size)
            self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and not self.isMinimized():
            maximized = self.isMaximized()
            if not maximized:
                self.setFixedSize(self.NORMAL_SIZE)
            button = self.title_bar.maximize
            title = "还原" if maximized else "最大化"
            button.setIcon(icon("copy" if maximized else "square"))
            button.setAccessibleName(title)
            button.setToolTip(title)

    def current(self) -> Environment | None:
        item = self.env_list.currentItem()
        return self.environments.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def state(self, env: Environment) -> str:
        return self.states.get(env.id, "stopped")

    def update_row(self, item, env: Environment) -> None:
        state = self.state(env)
        color = "#949ba7"
        if state in ("running", "workflow"):
            color = "#23af69"
        elif state in ("starting", "stopping", "deleting", "generating", "resetting"):
            color = "#e98a10"
        item.setToolTip(f"{env.number}  {env.name} · {STATUSES[state]}")
        row = self.env_list.itemWidget(item)
        if row is None:
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(16, 0, 16, 0)
            line.setSpacing(10)
            dot = QLabel(objectName="dot")
            dot.setFixedWidth(16)
            dot.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.addWidget(dot)
            name = QLabel(objectName="rowName")
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setText(name.fontMetrics().elidedText(env.name, Qt.TextElideMode.ElideRight, 104))
            line.addWidget(name, 1)
            flag = QLabel(objectName="flag")
            flag.setFixedWidth(24)
            flag.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.addWidget(flag)
            row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.env_list.setItemWidget(item, row)
        row.findChild(QLabel, "dot").setPixmap(icon("circle", color).pixmap(10))
        code = self.observed[env.id]["exitCountry"] if env.id in self.observed else None
        flag = row.findChild(QLabel, "flag")
        if code in COUNTRIES:
            flag.setPixmap(QIcon(str(ART / "flags" / f"{code.lower()}.svg")).pixmap(20, 15))
        else:
            flag.setPixmap(icon("globe").pixmap(16))

    def reload(self, select: int | None = None) -> None:
        current = self.current()
        if select is None and current:
            select = current.id
        self.environments = {env.id: env for env in self.store.list()}
        self.observed = self.store.fingerprints()
        self.pending_regions = self.store.pending_regions()
        for key, region in self.pending_regions.items():
            if key in self.observed:
                self.observed[key].update(region)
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

    def flow_environment_changed(self, key):
        for item in list(self.states):
            if self.states[item] == "workflow":
                self.states.pop(item)
        if key:
            self.states[key] = "workflow"
        self.reload(key or None)

    def browser_available(self) -> bool:
        return not self.flows.phase and not any(state in ("generating", "starting", "running", "stopping", "workflow")
                       for state in self.states.values())

    def refresh_detail(self) -> None:
        available = self.browser_available()
        self.flows.refresh_controls()
        full = len(self.environments) >= MAX_ENVIRONMENTS
        self.new_button.setEnabled(available and not full)
        hint = "" if available else "请先停止当前环境"
        self.new_button.setToolTip(f"最多添加 {MAX_ENVIRONMENTS} 个环境" if full else hint or "创建独立环境并自动采集浏览器参数。")
        env = self.current()
        if env is None:
            self.detail.setCurrentIndex(0)
            return
        state = self.state(env)
        if state == "generating":
            self.detail.setCurrentWidget(self.generating)
            return
        self.detail.setCurrentIndex(1)
        idle = state in ("stopped", "exited")
        self.start_button.setEnabled(idle and available)
        self.start_button.setToolTip(hint or "启动这个环境并恢复上次的标签页。")
        self.stop_button.setToolTip("停止当前环境并保存浏览器数据。")
        self.stop_button.setEnabled(state == "running")
        show_stop = state in ("running", "stopping")
        self.start_button.setVisible(not show_stop)
        self.stop_button.setVisible(show_stop)
        self.start_button.setText("启动" if idle else STATUSES[state])
        self.stop_button.setText("停止中" if state == "stopping" else "停止")
        self.name_label.setText(self.name_label.fontMetrics().elidedText(env.name, Qt.TextElideMode.ElideRight, 200))
        self.name_label.setToolTip(env.name)
        self.mode_icon.setPixmap(icon("eye-off" if env.headless else "eye", "#475569").pixmap(16, 16))
        self.mode_label.setText(mode_name(env.headless))
        observed = self.observed.get(env.id)
        version = observed["version"] if observed else None
        for key, value in zip(self.facts, (env.number, str(env.seed), version)):
            self.facts[key].set_value(value)
        if observed:
            groups = []
            for group, fields in OBSERVED_FIELDS:
                rows = [(label, observed[key]) for label, key in fields]
                if group == "区域":
                    if observed["exitCountry"] == observed["region"]:
                        rows.pop(0)
                    rows.insert(0, ("出口地区", observed["exitCountry"]))
                groups.append((group, rows))
            self.actual.fill(groups)
        else:
            self.actual.fill((("区域", (("地区设置", "跟随出口 IP"), ("指纹状态", "待采集"))),))

    def generate(self, env_id: int) -> None:
        self.browser_changed(env_id, "generating", None)
        self.worker.submit("generate", self.environments[env_id])

    def environment_menu(self, point) -> None:
        item = self.env_list.itemAt(point)
        if item is None:
            return
        self.env_list.setCurrentItem(item)
        env = self.current()
        if self.flows.phase:
            return
        state = self.state(env)
        idle = state in ("stopped", "exited")
        menu = QMenu(self)
        for text, callback, enabled in (
            ("启动", self.start_environment, idle and self.browser_available()),
            ("停止", self.stop_environment, state == "running"),
            ("编辑", self.edit_environment, idle), ("代理", self.configure_proxy, idle),
            ("重置", self.reset_environment, idle),
            ("删除", self.delete_environment, idle),
        ):
            action = menu.addAction(text)
            action.setEnabled(enabled)
            action.triggered.connect(callback)
        menu.exec(self.env_list.viewport().mapToGlobal(point))

    def create_environment(self) -> None:
        dialog = EnvironmentDialog(self, default_name=suggested_name(list(self.environments.values())))
        if dialog.exec():
            try:
                env_id = self.store.create(*dialog.values())
                self.reload(env_id)
                self.generate(env_id)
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

    def configure_proxy(self) -> None:
        env = self.current()
        if not env or self.state(env) not in ("stopped", "exited"):
            return
        try:
            dialog = ProxyDialog(self, self.store.proxy(env.id),
                                 lambda proxy, result: self.store.save_proxy(env.id, proxy, result))
            try:
                if dialog.exec():
                    self.reload(env.id)
            finally:
                dialog.deleteLater()
        except Exception as error:
            self.operation_failed(env.id, "proxy", str(error))

    def confirm_action(self, verb: str, message: str, subject="环境") -> bool:
        box = QMessageBox(
            QMessageBox.Icon.Question, f"{verb}{subject}", message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self,
        )
        box.button(QMessageBox.StandardButton.Yes).setText(verb)
        box.button(QMessageBox.StandardButton.Cancel).setText("取消")
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        return box.exec() == QMessageBox.StandardButton.Yes

    def reset_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited"):
            message = f"清空环境 {env.number} 的全部浏览器数据和标签页？指纹种子保留。此操作无法撤销。"
            if self.confirm_action("重置", message):
                self.browser_changed(env.id, "resetting", None)
                self.worker.submit("reset", env)

    def delete_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited"):
            message = f"删除环境 {env.number} 及其浏览器数据？此操作无法撤销。"
            if self.confirm_action("删除", message):
                self.browser_changed(env.id, "deleting", None)
                self.worker.submit("delete", env)

    def start_environment(self) -> None:
        env = self.current()
        if env and self.state(env) in ("stopped", "exited") and self.browser_available():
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
        if state in ("stopped", "exited") and self.flows.preview_env and self.flows.preview_env.id == env_id:
            self.flows.preview_env = None
        if env_id == PREVIEW_ID:
            self.refresh_detail()
            return
        if values is not None:
            self.pending_regions.pop(env_id, None)
            self.observed[env_id] = values
        for row in range(self.env_list.count()):
            item = self.env_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == env_id:
                self.update_row(item, self.environments[env_id])
                self.refresh_detail()
                break

    def operation_failed(self, env_id: int, action: str, error: str) -> None:
        verbs = {"start": "启动", "stop": "停止", "reset": "重置", "delete": "删除",
                 "edit": "编辑", "create": "新建", "close": "关闭", "proxy": "配置代理"}
        if action == "delete":
            self.reload()
        message = "指纹生成失败。" if action == "generate" else f"{verbs[action]}环境失败。"
        launch_timeout = action == "start" and (
            "launch_persistent_context: Timeout" in error or 'waiting for event "page"' in error
        )
        if launch_timeout:
            message = "浏览器启动超时。"
        box = QMessageBox(QMessageBox.Icon.Warning, "Orbit", message,
                          QMessageBox.StandardButton.Ok, self)
        if env_id in self.environments:
            box.setInformativeText(f"环境编号 {self.environments[env_id].number}")
        if "无法识别出口 IP" in error or error.startswith("代理"):
            box.setInformativeText(error)
        elif launch_timeout and env_id in self.environments:
            env = self.environments[env_id]
            hint = "请检查网络后重试。" if env.headless else "重试时，若网页一直在加载，请按 Esc 停止加载。"
            box.setInformativeText(f"环境编号 {env.number}\n{hint}")
        box.setDetailedText(error)
        box.button(QMessageBox.StandardButton.Ok).setText("确定")
        box.exec()

    def closeEvent(self, event) -> None:
        if not self.closing and not self.flows.flush():
            event.ignore()
            return
        if self.worker.isRunning():
            event.ignore()
            if not self.closing:
                self.closing = True
                self.centralWidget().setEnabled(False)
                self.statusBar().showMessage("正在关闭浏览器并保存数据…")
                self.worker.shutdown()
        else:
            event.accept()
