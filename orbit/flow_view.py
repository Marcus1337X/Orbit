from collections import deque
from copy import deepcopy
from pathlib import Path
from secrets import randbelow
from dataclasses import replace
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QTimer, Signal, QSignalBlocker, QSize, QItemSelectionModel, QRect, QModelIndex, QPoint
from PySide6.QtGui import QColor, QBrush, QValidator, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QLayout, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QDoubleSpinBox,
    QButtonGroup, QSpinBox, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QStyleOptionViewItem, QStyle,
)

from .environments import Environment, PREVIEW_ID
from .flow_files import export_flow, import_flow, read_flow
from .flows import Flow, FlowStore, NODES, RunEvent, Step, walk
from .mouse import selector
from .step_catalog import CATALOG, STEP_HELP, step_title
from .window import ART, SIDEBAR_WIDTH, TitleBar, icon


KEY = Qt.ItemDataRole.UserRole
BRANCH = KEY + 1
COLORS = {"执行中": "#0369a1", "成功": "#087c60", "失败": "#c73753", "跳过": "#8995a4"}
HELP = {
    "导入": "从 JSON 文件添加独立流程。同名流程不会被覆盖。",
    "导出": "导出流程及其引用的脚本。请勿分享包含隐私的文件。",
    "实时变量": "展开或收起本次运行中各变量的当前值。",
    "定位错误": "跳到最近一次失败的步骤，查看相关参数。",
    "新建": "创建空白流程，编辑后自动保存。",
    "设置": "设置当前流程的执行间隔、超时、失败处理、重试和截图。右键步骤可单独设置。",
    "变量": "保存流程中要重复使用的值。用 {{名称}} 引用。",
    "步骤": "在流程末尾添加操作。右键已有步骤可在前后插入。",
    "运行": "从头运行当前流程，环境由流程步骤决定。",
    "单步": "只执行一个步骤，然后暂停。再次点击可执行下一步。",
    "暂停": "暂停等待和后续步骤。正在执行的鼠标动作或网页请求会先完成。",
    "继续": "从暂停位置继续运行，直到结束或再次暂停。",
    "停止": "结束本次运行并关闭浏览器。已完成的操作不会撤销。",
    "复制步骤": "在当前步骤后创建副本，包含参数和所有子步骤。",
    "删除步骤": "从流程中移除当前步骤及其子步骤。",
    "运行日志": "展开或收起步骤结果、用时和失败原因。",
    "复制日志": "复制当前日志，方便粘贴到其他地方。",
    "清空日志": "清空当前日志，不影响流程和浏览器。",
    "打开环境": "打开浏览器，进入目标网页后可拾取元素。",
    "关闭环境": "关闭当前浏览器。流程运行前需要先关闭它。",
    "拾取": "移到网页元素上查看高亮，左键选中，Esc 取消。重新拾取会替换原规则。",
    "验证": "在当前网页查找此元素并高亮，不会点击它。",

}


PLACEHOLDERS = {
    "name": "留空自动命名", "url": "https://example.com", "selector": "拾取或填写定位规则",
    "target": "拾取拖拽终点", "visual": "例如：下一页", "visual_target": "例如：回收站",
    "file": "选择文件路径", "text": "输入文字或插入变量", "prompt": "填写弹窗内容，可留空",
    "attribute": "例如：href", "items": "选择列表变量", "left": "例如：{{数量}}", "right": "例如：10",
    "count": "例如：3", "duration": "例如：1.5",
}
CHOICE_HELP = {
    "mode": "元素定位使用网页中的元素，视觉定位识别当前画面的文字。",
    "launch": "选择本次启动方式，不会修改环境原有设置。",
    "by": "序号从 1 开始。使用标题或网址时，请填写能区分标签页的部分。",
    "reply": "确定或取消下一次网页弹窗。请把这一步放在触发弹窗的操作前。",
    "op": "比较大小时两边都要填数字。选择包含时，只需填写要查找的部分。",
    "direction": "选择网页或指定区域的滚动方向。",
    "source": "可直接输入文字，也可使用已保存的 Python 脚本返回的内容。",
    "clear": "选是时会先清空当前输入框，再写入新内容。",
    "script": "使用所选脚本的返回值。可在上方的脚本菜单中创建和测试。",
}


def button(text, glyph, callback, *, primary=False, compact=False):
    widget = QPushButton("" if compact else text, objectName="tool" if compact else "flowButton")
    widget.setAccessibleName(text)
    widget.setToolTip(HELP.get(text, text))
    widget.setIcon(icon(glyph, "#ffffff" if primary else "#475569"))
    widget.setProperty("primary", primary)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if compact:
        widget.setFixedSize(30, 30)
    if callback is not None:
        widget.clicked.connect(callback)
    return widget


def combo():
    box = QComboBox()
    arrow = (ART / "lucide" / "chevron-down.svg").as_posix()
    box.setStyleSheet(f'QComboBox::down-arrow {{image: url("{arrow}"); width: 16px; height: 16px;}}')
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    return box


class Seconds(QDoubleSpinBox):
    def textFromValue(self, value):
        return f"{value:g}" if value else ""

    def validate(self, text, pos):
        if not text and not self.minimum():
            return QValidator.State.Acceptable, text, pos
        return super().validate(text, pos)

    def valueFromText(self, text):
        return super().valueFromText(text) if text else 0.


def duration(minimum):
    box = Seconds()
    box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    box.setDecimals(1)
    box.setSingleStep(0.1)
    box.setRange(minimum, 86400)
    if minimum:
        box.setSuffix(" 秒")
    return box


def timeout_field(form, label, value, hint):
    box = duration(0)
    box.setObjectName("timeout")
    box.lineEdit().setPlaceholderText(hint)
    box.setValue(value or 0)
    box.setToolTip("输入 0.1 至 86400 秒。清空后恢复默认时间。固定和区间等待按填写的时间执行。")
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addWidget(box, 1)
    row.addWidget(QLabel("秒"))
    form.addRow(label, row)
    return box


def bar(parent, name, height=48):
    panel = QFrame(objectName=name)
    panel.setFixedHeight(height)
    parent.addWidget(panel)
    line = QHBoxLayout(panel)
    line.setContentsMargins(12, 0, 12, 0)
    line.setSpacing(6)
    return line


class StepTree(QTreeWidget):
    moved = Signal()

    def __init__(self, commands):
        super().__init__()
        self.rows = {}
        self.drop_rect = QRect()
        self.commands = commands
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(1, 82)
        self.setIndentation(16)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.itemExpanded.connect(self.updateGeometries)
        self.itemCollapsed.connect(self.updateGeometries)

    def updateGeometries(self):
        # 每个分支单独排版，后续步骤从较长一列的底部继续。
        root = self.invisibleRootItem()
        widths = {}

        def indent(item):
            return 16 if item is not root and item.data(0, BRANCH) is None else 0

        def measure(item):
            children = [item.child(i) for i in range(item.childCount())] if item is root or item.isExpanded() else []
            split = children and children[0].data(0, BRANCH) is not None
            sizes = [measure(child) for child in children]
            if split:
                widths[item] = sum(sizes) + 12
            else:
                widths[item] = max(sizes) + indent(item) if sizes else 190
            return widths[item]

        def place(item, x, y, width):
            if item is not root:
                height = item.sizeHint(0).height()
                self.rows[item] = QRect(x, y, width, height)
                y += height
                if not item.isExpanded():
                    return y
            if item.childCount() == 2 and item.child(0).data(0, BRANCH) is not None:
                left, right = item.child(0), item.child(1)
                half = max(widths[left], min((width - 12) // 2, width - 12 - widths[right]))
                return max(place(left, x, y, half), place(right, x + half + 12, y, width - half - 12)) + 8
            offset = indent(item)
            for i in range(item.childCount()):
                y = place(item.child(i), x + offset, y, width - offset)
            return y

        self.rows.clear()
        width = max(measure(root) + 16, self.viewport().width())
        height = place(root, 8, 0, width - 16)
        for bar, extent, page in ((self.horizontalScrollBar(), width, self.viewport().width()),
                                  (self.verticalScrollBar(), height, self.viewport().height())):
            bar.setPageStep(page)
            bar.setSingleStep(24)
            bar.setRange(0, max(0, extent - page))
        self.viewport().update()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()

    def visualItemRect(self, item):
        return self.rows.get(item, QRect()).translated(-self.horizontalScrollBar().value(),
                                                      -self.verticalScrollBar().value())

    def visualRect(self, index):
        item = self.itemFromIndex(index)
        rect = self.visualItemRect(item)
        if item and item.childCount() and item.data(0, BRANCH) is None:
            rect.adjust(18, 0, 0, 0)
        return rect

    def indexAt(self, point):
        pos = point + QPoint(self.horizontalScrollBar().value(), self.verticalScrollBar().value())
        for item, rect in self.rows.items():
            if rect.contains(pos):
                return self.indexFromItem(item)
        return QModelIndex()

    def scrollToItem(self, item, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        self.scrollTo(self.indexFromItem(item), hint)

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        rect = self.visualRect(index)
        if rect.isEmpty():
            return
        for bar, start, end in ((self.verticalScrollBar(), rect.top(), rect.bottom()),
                                (self.horizontalScrollBar(), rect.left(), rect.right())):
            if end - start < bar.pageStep():
                bar.setValue(bar.value() + min(0, start) + max(0, end + 1 - bar.pageStep()))

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        option = QStyleOptionViewItem()
        self.initViewItemOption(option)
        normal = option.state
        for item in self.rows:
            rect = self.visualItemRect(item)
            if not event.rect().intersects(rect):
                continue
            branch = item.data(0, BRANCH)
            selected = item.isSelected()
            if branch is None:
                color = "#edf4ff" if selected else "#ffffff"
                border = "#5084ff" if selected else "#dce2ec"
            else:
                color = "#e6eaf1" if branch else "#e4eeff"
                border = color
            painter.setPen(QColor(border))
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(rect.adjusted(0, 5, -1, -5), 7, 7)
            if branch is None and item.childCount():
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#475569"))
                center = QPoint(rect.left() + 12, rect.center().y())
                triangle = ((-4, -2), (4, -2), (0, 3)) if item.isExpanded() else ((-2, -4), (-2, 4), (3, 0))
                painter.drawPolygon([center + QPoint(x, y) for x, y in triangle])
                rect.adjust(18, 0, 0, 0)
            status = 68 if branch is not None or rect.width() > 235 else 60
            for col, cell in enumerate((rect.adjusted(0, 0, -status, 0), rect.adjusted(rect.width() - status, 0, 0, 0))):
                option.rect = cell
                option.state = normal | QStyle.StateFlag.State_Selected if selected else normal
                index = self.indexFromItem(item, col)
                self.itemDelegateForIndex(index).paint(painter, option, index)
        if not self.drop_rect.isEmpty():
            painter.setPen(QColor("#5084ff"))
            painter.setBrush(QColor(80, 132, 255, 36))
            painter.drawRoundedRect(self.drop_rect, 6, 6)
        painter.end()

    def mousePressEvent(self, event):
        point = event.position().toPoint()
        item = self.itemAt(point)
        if item and item.childCount() and item.data(0, BRANCH) is None and event.button() == Qt.MouseButton.LeftButton:
            if point.x() < self.visualItemRect(item).left() + 20:
                item.setExpanded(not item.isExpanded())
                return
        QAbstractItemView.mousePressEvent(self, event)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier and event.key() in self.commands:
            event.accept()
            self.commands[event.key()]()
            return
        super().keyPressEvent(event)

    def dragMoveEvent(self, event):
        super().dragMoveEvent(event)
        self.drop_rect = QRect()
        target = self.itemAt(event.position().toPoint())
        if target and event.isAccepted():
            position = self.dropIndicatorPosition()
            rect = self.visualItemRect(target)
            if position == self.DropIndicatorPosition.OnItem:
                self.drop_rect = rect.adjusted(0, 5, -1, -5)
            elif target.data(0, BRANCH) is not None:
                event.ignore()
            else:
                top = position == self.DropIndicatorPosition.AboveItem
                self.drop_rect = QRect(rect.left(), rect.top() if top else rect.bottom(), rect.width(), 2)
        self.viewport().update()

    def dragLeaveEvent(self, event):
        self.drop_rect = QRect()
        super().dragLeaveEvent(event)
        self.viewport().update()

    def dropEvent(self, event):
        self.drop_rect = QRect()
        self.viewport().update()
        with QSignalBlocker(self):
            super().dropEvent(event)
        if event.isAccepted():
            self.moved.emit()


class FlowView(QWidget):
    def __init__(self, window):
        super().__init__(objectName="flowView")
        self.main = window
        self.store = FlowStore(window.store)
        self.pick_field = None
        self.preview_env = None
        self.temporary = Environment(PREVIEW_ID, "", "临时预览", False, randbelow(2**32 - 1) + 1, "windows")
        self.has_selector = False
        self.key = self.flow = None
        self.copied = []
        self.last_error = None
        self.past = deque(maxlen=40)
        self.future = deque(maxlen=40)
        self.items = {}
        self.steps = {}
        self.phase = ""
        self.save_failed = False
        self.save_timer = QTimer(self, singleShot=True, interval=250)
        self.save_timer.timeout.connect(self.commit)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.build_list(layout)
        right = QVBoxLayout()
        right.setSpacing(0)
        layout.addLayout(right, 1)
        self.build_controls(right)
        self.build_editor(right)
        self.build_log(right)
        window.worker.progress.connect(self.progress)
        window.worker.flow_finished.connect(self.finished)
        window.worker.picked.connect(self.picked)

    def build_list(self, layout):
        self.sidebar = QFrame(objectName="sidebar")
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        layout.addWidget(self.sidebar)
        left = QVBoxLayout(self.sidebar)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        header = bar(left, "flowListBar", 52)
        header.setContentsMargins(7, 0, 7, 0)
        header.setSpacing(4)
        self.load_file = button("导入", "file-down", lambda: self.transfer(False))
        self.save_file = button("导出", "file-up", lambda: self.transfer(True))
        for control in (button("新建", "plus", lambda: self.edit_flow("新建")), self.load_file, self.save_file):
            header.addWidget(control, 1)
        self.names = QListWidget()
        self.names.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.names.customContextMenuRequested.connect(self.flow_menu)
        self.names.currentItemChanged.connect(self.select_flow)
        self.names.itemDoubleClicked.connect(lambda _: self.edit_flow("命名"))
        left.addWidget(self.names, 1)

    def build_controls(self, parent):
        panel = QFrame(objectName="stepTools")
        parent.addWidget(panel)
        grid = QGridLayout(panel)
        grid.setContentsMargins(12, 10, 12, 10)
        grid.setSpacing(6)
        self.run_button = button("运行", "play", lambda: self.start(), primary=True)
        self.single_button = button("单步", "step-forward", self.single)
        self.pause_button = button("暂停", "pause", self.pause)
        self.stop_button = button("停止", "square", self.stop)
        self.add = button("步骤", "plus", self.add_menu)
        self.scripts = button("脚本", "code-xml", self.edit_scripts)
        self.scripts.setToolTip("管理和测试 Python 脚本，返回的内容可供键盘输入。")
        self.variables = button("变量", "variable", lambda: self.edit_flow("变量"))
        self.preferences = button("设置", "settings", lambda: self.edit_settings())
        rows = ((self.run_button, self.single_button, self.pause_button, self.stop_button),
                (self.add, self.scripts, self.variables, self.preferences))
        for row, controls in enumerate(rows):
            for column, control in enumerate(controls):
                control.setFixedHeight(34)
                grid.addWidget(control, row, column)
                grid.setColumnStretch(column, 1)

    def build_editor(self, parent):
        body = QHBoxLayout()
        body.setSpacing(0)
        parent.addLayout(body, 1)
        self.tree = StepTree({
            Qt.Key.Key_C: self.copy_selected,
            Qt.Key.Key_V: self.paste_selected,
            Qt.Key.Key_Z: lambda: self.restore_history(True),
            Qt.Key.Key_Y: lambda: self.restore_history(False),
        })
        self.tree.currentItemChanged.connect(self.show_parameters)
        self.tree.itemDoubleClicked.connect(self.rename_step)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemClicked.connect(self.branch_menu)
        self.tree.itemChanged.connect(self.toggle_step)
        self.tree.customContextMenuRequested.connect(self.step_menu)
        self.tree.moved.connect(self.sync_tree)
        body.addWidget(self.tree, 1)
        self.inspector = QFrame(objectName="inspector")
        self.inspector.setFixedWidth(324)
        body.addWidget(self.inspector)
        details = QVBoxLayout(self.inspector)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(0)
        heading = bar(details, "flowHeader")
        heading.addWidget(QLabel("步骤参数", objectName="fieldLabel"))
        heading.addStretch()
        self.copy_step = button("复制步骤", "copy", self.duplicate_step, compact=True)
        self.remove_step = button("删除步骤", "trash-2", self.delete_step, compact=True)
        self.preview = button("打开环境", "app-window", self.toggle_preview)
        self.preview.hide()
        heading.addWidget(self.preview)
        heading.addWidget(self.copy_step)
        heading.addWidget(self.remove_step)
        self.running_step = QLabel(objectName="fieldLabel")
        self.running_step.setTextFormat(Qt.TextFormat.PlainText)
        self.running_step.setWordWrap(True)
        self.running_step.setMargin(16)
        self.running_step.hide()
        details.addWidget(self.running_step)
        self.params = QScrollArea()
        self.params.setWidgetResizable(True)
        self.params.setFrameShape(QFrame.Shape.NoFrame)
        details.addWidget(self.params)

    def build_log(self, parent):
        line = bar(parent, "footer", 42)
        self.toggle_log = button("运行日志", "chevron-right", self.fold_log)
        self.toggle_log.setCheckable(True)
        line.addWidget(self.toggle_log)
        self.live = QPlainTextEdit(objectName="runLog")
        self.live.setReadOnly(True)
        self.live.setFixedHeight(122)
        self.live.hide()
        self.watch = button("实时变量", "variable", self.live.setVisible)
        self.watch.setCheckable(True)
        line.addWidget(self.watch)
        self.error_button = button("定位错误", "bug", self.locate_error, compact=True)
        self.error_button.hide()
        line.addWidget(self.error_button)
        self.summary = QLabel(objectName="muted")
        line.addWidget(self.summary, 1)
        self.logs = QPlainTextEdit(objectName="runLog")
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(5000)
        self.logs.setFixedHeight(122)
        self.logs.hide()
        panels = QHBoxLayout()
        panels.setSpacing(1)
        panels.addWidget(self.logs, 2)
        panels.addWidget(self.live, 1)
        parent.addLayout(panels)
        line.addWidget(button("复制日志", "copy", self.copy_log, compact=True))
        line.addWidget(button("清空日志", "trash-2", self.logs.clear, compact=True))

    def fold_log(self, visible):
        self.logs.setVisible(visible)
        self.toggle_log.setIcon(icon("chevron-down" if visible else "chevron-right"))

    def copy_log(self):
        if self.logs.toPlainText():
            QApplication.clipboard().setText(self.logs.toPlainText())

    def load_list(self, select=None):
        with QSignalBlocker(self.names):
            self.names.clear()
            row = 0
            for key, name in self.store.list().items():
                item = QListWidgetItem(icon("workflow"), name)
                item.setData(KEY, key)
                item.setToolTip(name)
                item.setSizeHint(QSize(0, 42))
                if key == select:
                    row = self.names.count()
                self.names.addItem(item)
            self.names.setCurrentRow(row)
        self.select_flow()

    def select_flow(self):
        if not self.flush():
            with QSignalBlocker(self.names):
                for row in range(self.names.count()):
                    if self.names.item(row).data(KEY) == self.key:
                        self.names.setCurrentRow(row)
            return
        item = self.names.currentItem()
        self.key = item.data(KEY) if item else None
        self.flow = self.store.load(self.key) if item else None
        self.past.clear()
        self.future.clear()
        self.snapshot = deepcopy(self.flow)
        self.error_button.hide()
        self.live.clear()
        self.logs.clear()
        self.summary.clear()
        self.render()

    def flow_menu(self, point):
        item = self.names.itemAt(point)
        if not item:
            return
        self.names.setCurrentItem(item)
        menu = QMenu(self)
        for label in ("命名", "复制", "删除"):
            menu.addAction(label)
        action = menu.exec(self.names.viewport().mapToGlobal(point))
        menu.deleteLater()
        if action:
            self.edit_flow(action.text())

    def edit_flow(self, verb):
        if not self.flush():
            return
        if verb == "删除":
            if self.main.confirm_action("删除", f"删除流程「{self.flow.name}」？", "流程"):
                try:
                    self.store.delete(self.key)
                except DatabaseError as error:
                    QMessageBox.warning(self, "删除失败", str(error))
                    return
                self.key = None
                self.load_list()
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("流程变量" if verb == "变量" else verb + "流程")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(dialog, "workflow"))
        box = QVBoxLayout()
        box.setContentsMargins(18, 10, 18, 18)
        layout.addLayout(box)
        if verb == "变量":
            box.addWidget(QLabel("每行一个 名称=值，参数中使用 {{名称}}", objectName="muted"))
            edit = QPlainTextEdit()
            edit.setPlainText("\n".join(f"{k}={v}" for k, v in self.flow.variables.items()))
        else:
            names = set(self.store.list().values())
            name = self.flow.name if self.flow else ""
            if verb == "新建":
                name = next(f"流程 {n:02d}" for n in range(1, len(names) + 2) if f"流程 {n:02d}" not in names)
            if verb == "复制":
                name += " 副本"
            edit = QLineEdit(name)
            edit.setMaxLength(80)
            edit.selectAll()
        box.addWidget(edit)
        save = QPushButton("保存")
        save.setToolTip("保存当前修改并关闭窗口。")
        save.setDefault(True)
        save.setProperty("primary", True)
        save.clicked.connect(dialog.accept)
        box.addWidget(save)
        dialog.setFixedSize(360, dialog.sizeHint().height())
        edit.setFocus()
        while dialog.exec():
            if verb == "变量":
                values = {}
                for line in edit.toPlainText().splitlines():
                    if not line.strip():
                        continue
                    key, sep, value = line.partition("=")
                    key = key.strip()
                    if not sep or not key.isidentifier() or key in values:
                        QMessageBox.warning(dialog, "流程变量", "请检查变量名和格式")
                        break
                    values[key] = value
                else:
                    self.flow.variables = values
                    self.commit()
                    self.show_parameters()
                    break
                continue
            name = edit.text().strip()
            if not name or (name in names and not (verb == "命名" and name == self.flow.name)):
                QMessageBox.warning(dialog, "流程名称", "名称为空或已存在")
                continue
            flow = Flow(name) if verb == "新建" else replace(self.flow, name=name)
            try:
                key = self.store.save(flow, self.key if verb == "命名" else None)
            except DatabaseError as error:
                QMessageBox.warning(self, "保存失败", str(error))
                continue
            self.load_list(key)
            break
        dialog.deleteLater()

    def edit_settings(self, step=None):
        target = step or self.flow
        dialog = QDialog(self, objectName="flowSettings")
        dialog.setWindowTitle("独立设置" if step else "流程设置")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(dialog, "settings"))
        fields = QFormLayout()
        fields.setContentsMargins(16, 12, 16, 16)
        fields.setSpacing(10)
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(fields)

        def choice(label, options, value, help_text):
            if step:
                options.insert(0, ("跟随流程", None))
            group = QButtonGroup(dialog)
            row = QHBoxLayout()
            row.setSpacing(8)
            for caption, data in options:
                item = QPushButton(caption, objectName="option")
                item.setAutoDefault(False)
                item.setProperty("value", data)
                item.setToolTip(help_text)
                item.setCheckable(True)
                item.setChecked(data == value)
                group.addButton(item)
                row.addWidget(item, 1)
            fields.addRow(label, row)
            return group

        mode = ("区间时间" if target.interval_max is not None else "固定时间" if target.interval
                else "关闭" if target.interval == 0 else None)
        interval = choice("执行间隔", [(s, s) for s in ("关闭", "固定时间", "区间时间")], mode,
                          "首个步骤立即运行。后续步骤执行前等待指定时间，区间内每次自动取值。")
        minimum, maximum = duration(0.1), duration(0.1)
        minimum.setValue(target.interval or 1)
        maximum.setValue(target.interval_max or max(2, minimum.value()))
        minimum.setToolTip("单位为秒，最短 0.1 秒。")
        maximum.setToolTip("单位为秒，最长时间不能小于最短时间。")
        label = QLabel()
        fields.addRow(label, minimum)
        fields.addRow("最长时间", maximum)
        timeout = None
        if not step or not (step.timed_wait or step.kind == "control"):
            hint = f"跟随流程 {self.flow.default_timeout(step):g}" if step else "默认 30，环境操作 120"
            timeout = timeout_field(fields, "超时时间", target.timeout, hint)
            failure = choice("失败处理", [("停止流程", "stop"), ("跳过并继续", "continue")], target.on_error,
                             "重试后仍然失败时，停止流程或跳过该步骤及其子步骤。")
            retries = QSpinBox()
            retries.setRange(-1 if step else 0, 10)
            retries.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            if step:
                retries.setSpecialValueText("跟随流程")
            retries.setValue(target.retries if target.retries is not None else -1)
            retries.setToolTip("失败后重复执行当前步骤。涉及提交或写入的操作可能重复生效。")
            retry_line = QHBoxLayout()
            retry_line.setSpacing(8)
            retry_line.addWidget(retries, 1)
            for text, hint, callback in (("−", "减少一次重试。设为 0 时不重试。", retries.stepDown),
                                         ("＋", "增加一次重试，最多 10 次。", retries.stepUp)):
                control = QPushButton(text, objectName="sideAction")
                control.setToolTip(hint)
                control.setAutoDefault(False)
                control.clicked.connect(callback)
                retry_line.addWidget(control)
            fields.addRow("重试次数", retry_line)
            screenshot = choice("失败截图", [("开启", True), ("关闭", False)], target.screenshot,
                                "最后一次尝试失败时保存网页截图，可在日志中查看路径。")
        save = button("保存", "settings", dialog.accept, primary=True)
        fields.addRow(save)

        def refresh():
            mode = interval.checkedButton().property("value")
            ranged = mode == "区间时间"
            label.setText("最短时间" if ranged else "等待时间")
            fields.setRowVisible(minimum, ranged or mode == "固定时间")
            fields.setRowVisible(maximum, ranged)
            dialog.setFixedSize(520, dialog.sizeHint().height())

        interval.buttonClicked.connect(refresh)
        minimum.valueChanged.connect(maximum.setMinimum)
        maximum.setMinimum(minimum.value())
        refresh()
        if dialog.exec():
            mode = interval.checkedButton().property("value")
            target.interval = None if mode is None else 0 if mode == "关闭" else minimum.value()
            target.interval_max = maximum.value() if mode == "区间时间" else None
            if timeout is not None:
                target.timeout = timeout.value() or (None if step else 0)
                target.on_error = failure.checkedButton().property("value")
                target.retries = retries.value() if retries.value() >= 0 else None
                target.screenshot = screenshot.checkedButton().property("value")
            self.commit()
            self.show_parameters()
        dialog.deleteLater()

    def flush(self):
        if not self.save_timer.isActive() and not self.save_failed:
            return True
        return self.commit()

    def commit(self):
        self.save_timer.stop()
        try:
            self.store.save(self.flow, self.key)
            if self.snapshot != self.flow:
                self.past.append(self.snapshot)
                self.future.clear()
                self.snapshot = deepcopy(self.flow)
            self.save_failed = False
            return True
        except DatabaseError as error:
            self.save_failed = True
            QMessageBox.warning(self, "保存失败", str(error))
            return False

    def restore_history(self, undo):
        if self.phase or not self.flush():
            return
        source, target = (self.past, self.future) if undo else (self.future, self.past)
        if not source:
            return
        try:
            self.store.save(source[-1], self.key)
        except DatabaseError as error:
            QMessageBox.warning(self, "保存失败", str(error))
            return
        current = self.current_step()
        target.append(self.snapshot)
        self.snapshot = source.pop()
        self.flow = deepcopy(self.snapshot)
        self.render(current.id if current else None)

    def transfer(self, exporting):
        if not self.flush():
            return
        if exporting:
            filename, _ = QFileDialog.getSaveFileName(self, "导出流程", self.flow.name + ".json", "JSON (*.json)")
        else:
            filename, _ = QFileDialog.getOpenFileName(self, "导入流程", "", "JSON (*.json)")
        if not filename:
            return
        try:
            if exporting:
                export_flow(self.store, self.flow, Path(filename))
                self.summary.setText("已导出")
            else:
                flow, scripts = read_flow(Path(filename))
                if scripts and not self.main.confirm_action(
                        "导入", "流程包含 Python 脚本，运行时可访问本机文件。仅导入可信来源。", "流程"):
                    return
                self.load_list(import_flow(self.store, flow, scripts))
        except (OSError, DatabaseError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as error:
            QMessageBox.warning(self, "导出失败" if exporting else "导入失败", str(error))

    def selected_roots(self):
        selected = {item.data(0, KEY) for item in self.tree.selectedItems()}
        roots = []
        def collect(steps):
            for step in steps:
                if step.id in selected:
                    roots.append(step)
                else:
                    collect(step.children)
        collect(self.flow.steps)
        return roots

    def copy_selected(self):
        if self.phase or not self.flow:
            return
        roots = self.selected_roots()
        if roots:
            self.copied = deepcopy(roots)
            self.summary.setText(f"已复制 {len(roots)} 项")

    def paste_selected(self):
        if self.phase or not self.flow or not self.copied:
            return
        target = self.current_step()
        group = self.siblings() if target else self.flow.steps
        index = group.index(target) + 1 if target else len(group)
        copies = [step.duplicate() for step in self.copied]
        for step in copies:
            step.otherwise = bool(target and target.otherwise)
        group[index:index] = copies
        self.commit()
        self.render(copies[0].id)
        for step in copies:
            self.items[step.id].setSelected(True)

    def toggle_breakpoint(self):
        for step in self.selected_roots():
            step.breakpoint = not step.breakpoint
        self.commit()
        self.renumber()

    def locate_error(self):
        if self.last_error in self.items:
            item = self.items[self.last_error]
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)

    def current_step(self):
        item = self.tree.currentItem()
        return self.steps[item.data(0, KEY)] if item else None

    def render(self, selected=None):
        folded = {key for key, item in self.items.items() if item.childCount() and not item.isExpanded()}
        self.items.clear()
        self.steps.clear()
        with QSignalBlocker(self.tree):
            self.tree.clear()

            def populate(parent, steps):
                for step in steps:
                    item = QTreeWidgetItem(parent)
                    self.items[step.id] = item
                    self.steps[step.id] = step
                    item.setData(0, KEY, step.id)
                    item.setCheckState(0, Qt.CheckState.Checked if step.enabled else Qt.CheckState.Unchecked)
                    item.setIcon(0, icon(NODES[step.kind].icon))
                    item.setSizeHint(0, QSize(0, 62))
                    item.setTextAlignment(1, Qt.AlignmentFlag.AlignCenter)
                    if step.kind == "if":
                        for otherwise, label in ((False, "是"), (True, "否")):
                            group = QTreeWidgetItem(item)
                            group.setData(0, KEY, step.id)
                            group.setData(0, BRANCH, otherwise)
                            group.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsDropEnabled)
                            group.setSizeHint(0, QSize(0, 44))
                            group.setText(0, label)
                            group.setText(1, "＋ 添加")
                            group.setForeground(0, QBrush(QColor("#475569" if otherwise else "#2159ca")))
                            group.setForeground(1, QBrush(QColor("#475569")))
                            group.setToolTip(0, f"条件{'不成立' if otherwise else '成立'}时执行。点击添加步骤。")
                            populate(group, (child for child in step.children if child.otherwise == otherwise))
                    else:
                        populate(item, step.children)

            if self.flow:
                populate(self.tree.invisibleRootItem(), self.flow.steps)
            self.tree.expandAll()
            for key in folded & self.items.keys():
                self.items[key].setExpanded(False)
            self.tree.updateGeometries()
            chosen = self.items.get(selected) or self.tree.topLevelItem(0)
            self.tree.setCurrentItem(chosen)
            if chosen:
                self.tree.scrollToItem(chosen)
        self.renumber()
        self.show_parameters()
        self.refresh_controls()

    def renumber(self):
        if not self.flow:
            return
        with QSignalBlocker(self.tree):
            for index, (step, active) in enumerate(walk(self.flow.steps), 1):
                item = self.items[step.id]
                prefix = "● " if step.breakpoint else ""
                title = step_title(step)
                name = step.name if step.name and step.name != NODES[step.kind].title else title
                item.setText(0, f"{index:02d}    {prefix}{name}")
                item.setToolTip(0, step.note or STEP_HELP.get(title, title))
                item.setForeground(0, QBrush(QColor("#263444" if active else "#929dab")))
                self.set_status(item, "等待中" if active else "跳过")

    def set_status(self, item, state, branch=None):
        if self.steps[item.data(0, KEY)].kind == "if":
            for i, title in enumerate(("是", "否")):
                taken = branch is not None and i == (0 if branch else 1)
                item.child(i).setText(0, title + (" · 已进入" if taken else ""))
        item.setText(1, state)
        item.setForeground(1, QBrush(QColor(COLORS.get(state, "#64748b"))))

    def sync_tree(self):
        def children(item):
            result = []
            for index in range(item.childCount()):
                child = item.child(index)
                if child.data(0, BRANCH) is not None:
                    result.extend(children(child))
                    continue
                step = self.steps[child.data(0, KEY)]
                step.otherwise = bool(item.data(0, BRANCH))
                step.children = children(child)
                if step.kind == "if":
                    step.children.sort(key=lambda s: s.otherwise)
                result.append(step)
            return result

        selected = self.current_step()
        self.flow.steps = children(self.tree.invisibleRootItem())
        self.commit()
        self.items.clear()
        self.render(selected.id if selected else None)

    def toggle_step(self, item, column):
        if column == 0 and item.data(0, BRANCH) is None:
            self.steps[item.data(0, KEY)].enabled = item.checkState(0) == Qt.CheckState.Checked
            self.renumber()
            self.commit()

    def siblings(self):
        parent = self.tree.currentItem().parent()
        return self.steps[parent.data(0, KEY)].children if parent else self.flow.steps

    def add_step(self, kind, position="append", preset=None):
        step = Step.new(kind)
        if preset:
            step.inputs.update(preset)
        step.name = step_title(step)
        current = self.current_step()
        if position == "append" or not current:
            self.flow.steps.append(step)
        elif position in ("child", "else"):
            step.otherwise = position == "else"
            current.children.append(step)
            current.children.sort(key=lambda s: s.otherwise)
        else:
            group = self.siblings()
            step.otherwise = current.otherwise
            group.insert(group.index(current) + int(position == "after"), step)
        self.commit()
        self.render(step.id)

    def duplicate_step(self):
        if len(self.tree.selectedItems()) > 1:
            self.copy_selected()
            self.paste_selected()
            return
        current = self.current_step()
        group = self.siblings()
        copy = current.duplicate()
        group.insert(group.index(current) + 1, copy)
        self.commit()
        self.render(copy.id)

    def delete_step(self):
        if len(self.tree.selectedItems()) > 1:
            roots = self.selected_roots()
            if not self.main.confirm_action("删除", f"删除选中的 {len(roots)} 项及其子步骤？", "步骤"):
                return
            for step in roots:
                parent = self.items[step.id].parent()
                group = self.steps[parent.data(0, KEY)].children if parent else self.flow.steps
                group.remove(step)
            self.commit()
            self.render()
            return
        step = self.current_step()
        if step.children and not self.main.confirm_action("删除", "同时删除所有子步骤？", "步骤"):
            return
        group = self.siblings()
        index = group.index(step)
        group.remove(step)
        parent = self.tree.currentItem().parent()
        selected = group[min(index, len(group) - 1)].id if group else parent.data(0, KEY) if parent else None
        self.commit()
        self.render(selected)

    def node_actions(self, menu, position):
        for category, entries in CATALOG.items():
            group = menu.addMenu(icon(NODES[entries[0][1]].icon), category)
            group.setToolTipsVisible(True)
            for title, kind, preset, help_text in entries:
                action = group.addAction(title)
                action.setToolTip(help_text)
                action.triggered.connect(lambda checked=False, k=kind, p=preset: self.add_step(k, position, p))

    def add_menu(self):
        menu = QMenu(self)
        self.node_actions(menu, "append")
        menu.exec(self.add.mapToGlobal(self.add.rect().bottomLeft()))
        menu.deleteLater()

    def history_menu(self, menu):
        menu.addSeparator()
        pending = self.save_timer.isActive()
        menu.addAction("撤销", lambda: self.restore_history(True)).setEnabled(bool(self.past) or pending)
        menu.addAction("重做", lambda: self.restore_history(False)).setEnabled(bool(self.future) and not pending)

    def branch_menu(self, item, column=0):
        otherwise = item.data(0, BRANCH)
        if self.phase or otherwise is None:
            return
        self.tree.setCurrentItem(item.parent())
        menu = QMenu(self)
        self.node_actions(menu, "else" if otherwise else "child")
        rect = self.tree.visualItemRect(item)
        menu.exec(self.tree.viewport().mapToGlobal(rect.bottomLeft()))
        menu.deleteLater()

    def step_menu(self, point):
        item = self.tree.itemAt(point)
        if self.phase or not self.flow:
            return
        if not item:
            menu = QMenu(self)
            menu.addAction("粘贴", self.paste_selected).setEnabled(bool(self.copied))
            self.history_menu(menu)
            menu.exec(self.tree.viewport().mapToGlobal(point))
            menu.deleteLater()
            return
        if item.data(0, BRANCH) is not None:
            self.branch_menu(item)
            return
        if item.isSelected():
            self.tree.setCurrentItem(item, 0, QItemSelectionModel.SelectionFlag.NoUpdate)
        else:
            self.tree.setCurrentItem(item)
        step = self.current_step()
        menu = QMenu(self)
        start = menu.addAction("从此处运行")
        start.setEnabled(self.run_button.isEnabled())
        start.triggered.connect(lambda: self.start(step.id))
        menu.addSeparator()
        if step.kind == "if":
            self.node_actions(menu.addMenu("是"), "child")
            self.node_actions(menu.addMenu("否"), "else")
        elif step.kind != "control":
            self.node_actions(menu.addMenu("添加子步骤"), "child")
        if item.parent() and self.steps[item.parent().data(0, KEY)].kind == "if":
            def switch_branch():
                step.otherwise = not step.otherwise
                self.siblings().sort(key=lambda s: s.otherwise)
                self.commit()
                self.render(step.id)
            menu.addAction("改为是" if step.otherwise else "改为否", switch_branch)
        for label, pos in (("向前插入", "before"), ("向后插入", "after")):
            self.node_actions(menu.addMenu(label), pos)
        menu.addAction("独立设置", lambda: self.edit_settings(step))
        menu.addAction("移除断点" if step.breakpoint else "设置断点", self.toggle_breakpoint)
        menu.addAction("复制", self.copy_selected)
        menu.addAction("粘贴", self.paste_selected).setEnabled(bool(self.copied))
        menu.addAction("创建副本", self.duplicate_step)
        menu.addAction("禁用" if step.enabled else "启用",
                       lambda: item.setCheckState(0, Qt.CheckState.Unchecked if step.enabled else Qt.CheckState.Checked))
        menu.addAction("删除", self.delete_step)
        self.history_menu(menu)
        menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()

    def rename_step(self):
        if not self.phase and self.current_step():
            self.name_edit.setFocus()
            self.name_edit.selectAll()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.inspector.setFixedWidth(max(324, min(504, round(self.width() * .27))))
        self.sidebar.setFixedWidth(max(SIDEBAR_WIDTH, min(288, round(self.width() * .16))))
        wide = self.width() >= 1300
        if self.property("wide") != wide:
            self.setProperty("wide", wide)
            for child in self.findChildren(QWidget):
                child.style().unpolish(child)
                child.style().polish(child)
            for control in (self.run_button, self.single_button, self.pause_button, self.stop_button,
                            self.add, self.scripts, self.variables, self.preferences):
                control.setFixedHeight(42 if wide else 34)
            self.space_form()

    def space_form(self):
        panel = self.params.widget()
        if panel:
            card = panel.findChild(QFrame, "paramCard")
            if card:
                gap = 20 if self.property("wide") else 12
                card.layout().setContentsMargins(gap, gap, gap, gap)
                card.layout().setVerticalSpacing(14 if self.property("wide") else 8)

    def options(self, form, title, key, entries, value, callback, columns=0):
        form.addRow(QLabel(title, objectName="groupTitle"))
        grid = QGridLayout()
        grid.setSpacing(8)
        group = QButtonGroup(form.parentWidget())
        for i, (name, caption, tip) in enumerate(entries):
            control = QPushButton(caption, objectName="option")
            control.setProperty("choice", key)
            control.setProperty("value", name)
            control.setToolTip(tip)
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            control.setCheckable(True)
            control.setChecked(value == name)
            group.addButton(control)
            row, col = divmod(i, columns or len(entries))
            grid.addWidget(control, row, col)
            grid.setColumnStretch(col, 1)
            control.clicked.connect(lambda _, v=name: callback(v))
        form.addRow(grid)

    def operation_form(self, form, step):
        data = step.inputs

        def change(key, value):
            if data[key] == value:
                return
            previous = step_title(step)
            data[key] = value
            if step.name == previous:
                step.name = step_title(step)
            self.renumber()
            self.save_timer.start()
            self.show_parameters()

        def choices(title, key, entries, columns=0):
            self.options(form, title, key, entries, data[key], lambda v: change(key, v), columns)

        if step.kind == "mouse":
            choices("操作方式", "action", [(p["action"], p["action"], tip)
                    for _, _, p, tip in CATALOG["鼠标操作"]], 3)
        else:
            choices("操作方式", "action", [("输入文本", "文本", STEP_HELP["输入文本"]),
                                         ("按键", "按键", "选择单个按键或组合快捷键。")])
        rule = QFrame(objectName="sectionRule")
        rule.setFixedHeight(1)
        form.addRow(rule)
        if step.kind == "mouse":
            if data["action"] == "滚动":
                choices("滚动方向", "direction", [(d, d[:2], d + "网页或指定区域。")
                                                for d in ("向上滚动", "向下滚动", "向左滚动", "向右滚动")], 2)
        elif data["action"] == "输入文本":
            choices("输入来源", "source", [("固定文本", "固定文本", "输入指定文本或引用变量。"),
                                         ("脚本输出", "脚本输出", "使用脚本 main() 返回的内容。")])
        else:
            combination = "+" in data["key"] and len(data["key"]) > 1

            def switch_type(value):
                if combination != (value == "组合键"):
                    change("key", "Ctrl+A" if value == "组合键" else "Enter")

            self.options(form, "按键类型", "key_type",
                         [("单键", "单键", STEP_HELP["单独按键"]), ("组合键", "组合键", STEP_HELP["组合按键"])],
                         "组合键" if combination else "单键", switch_type)
            form.addRow(QLabel("已选按键"))
            line = QHBoxLayout()
            line.setSpacing(8)
            display = QFrame(objectName="keyDisplay")
            keys = QHBoxLayout(display)
            keys.setContentsMargins(8, 4, 8, 4)
            keys.setSpacing(3)
            parts = data["key"].split("+")
            if data["key"].endswith("+"):
                parts[-2:] = ["+"]
            for i, part in enumerate(parts):
                if i:
                    keys.addWidget(QLabel("+"))
                cap = QLabel(part, objectName="keyCap")
                cap.setToolTip(part)
                keys.addWidget(cap)
            keys.addStretch()
            line.addWidget(display, 1)

            def select():
                from .key_picker import pick_key
                value = pick_key(self, data["key"], combination)
                if value:
                    change("key", value)

            choose = QPushButton("选择", objectName="sideAction")
            choose.setToolTip("打开键盘，选择要按下的按键。")
            choose.clicked.connect(select)
            line.addWidget(choose)
            form.addRow(line)

    def show_parameters(self):
        step = self.current_step()
        self.has_selector = False
        panel = QWidget(objectName="paramBody")
        column = QVBoxLayout(panel)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(6)
        basic = QFrame(objectName="paramCard")
        form = QFormLayout(basic)
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setHorizontalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.copy_step.setEnabled(bool(step))
        self.remove_step.setEnabled(bool(step))
        if not step:
            self.params.setWidget(panel)
            return
        title = step_title(step)
        self.name_edit = QLineEdit(step.name)
        self.name_edit.setMaxLength(80)
        self.name_edit.setPlaceholderText(title)
        self.name_edit.setToolTip(STEP_HELP.get(title, title) + " 可直接修改步骤名称。")
        name_label = QLabel("步骤名称")
        name_label.setMinimumWidth(84)
        form.addRow(name_label, self.name_edit)
        column.addWidget(basic)
        if step.kind in ("mouse", "keyboard"):
            self.operation_form(form, step)
        self.input_form(step.kind, form, step.inputs, lambda: changed())
        output = None
        if step.output or step.kind == "data" or step.inputs.get("action") in ("获取标题", "获取网址"):
            output = QLineEdit(step.output)
            output.setPlaceholderText("例如：商品名称")
            output.setToolTip("给结果取一个名称，后续步骤可用 {{商品名称}} 读取。留空则不保存。")
            form.addRow("保存变量", output)
        timeout = None
        if step.kind == "wait" and not step.timed_wait:
            timeout = timeout_field(form, "等待上限", step.timeout, f"跟随流程 {self.flow.default_timeout(step):g}")
        note = QLineEdit(step.note)
        note.setPlaceholderText("选填")
        note.setToolTip("备注只用于说明，不参与执行。")
        form.addRow("步骤备注", note)
        message = QLabel(objectName="invalid")
        message.setWordWrap(True)
        message.hide()
        column.addWidget(message)
        column.addStretch()

        def validate():
            try:
                step.parameters()
                message.hide()
            except ValueError as error:
                message.setText(str(error))
                message.show()

        def changed():
            step.name = self.name_edit.text().strip() or title
            if output is not None:
                step.output = output.text().strip()
            if timeout is not None:
                step.timeout = timeout.value() or None
            step.note = note.text()
            validate()
            self.renumber()
            self.save_timer.start()

        for field in (self.name_edit, output, note):
            if field is not None:
                field.textChanged.connect(changed)
        if timeout is not None:
            timeout.valueChanged.connect(changed)
        self.params.setWidget(panel)
        self.space_form()

    def variable_names(self):
        names = dict.fromkeys(self.flow.variables)
        for step, enabled in walk(self.flow.steps):
            if step is self.current_step():
                break
            if enabled and step.output:
                names[step.output] = None
        parent = self.tree.currentItem().parent()
        while parent:
            if self.steps[parent.data(0, KEY)].kind == "loop":
                names.update({"循环序号": None, "循环项": None})
            parent = parent.parent()
        return names

    def add_variable_menu(self, field):
        if self.variable_names():
            action = field.addAction(icon("variable"), QLineEdit.ActionPosition.TrailingPosition)
            action.setToolTip("插入流程变量或前面步骤的输出。")
            action.triggered.connect(lambda: self.choose_variable(field))

    def choose_variable(self, field):
        menu = QMenu(self)
        for name in self.variable_names():
            menu.addAction(name)
        if menu.isEmpty():
            menu.addAction("暂无变量").setEnabled(False)
        action = menu.exec(field.mapToGlobal(field.rect().bottomLeft()))
        menu.deleteLater()
        if action:
            insert = field.insert if isinstance(field, QLineEdit) else field.insertPlainText
            insert("{{" + action.text() + "}}")

    def edit_scripts(self):
        from .script_view import Scripts
        dialog = Scripts(self)
        dialog.exec()
        dialog.deleteLater()
        self.show_parameters()

    def input_form(self, kind, form, data, changed):
        node = NODES[kind]
        specs = node.inputs
        operation = data.get("action")
        rows = {}

        def refresh():
            active = node.fields(data)
            for key, (layout, group) in rows.items():
                for row in group:
                    layout.setRowVisible(row, key in active)
            self.has_selector = "selector" in active or "visual" in active

        def update(key, value):
            data[key] = value
            if key == "mode" and "selector" in specs:
                self.save_timer.start()
                self.show_parameters()
                return
            refresh()
            changed()

        active = node.fields(data)
        ordered = list(specs)
        if operation == "滚动":
            ordered = ["amount", "mode", "selector", "visual"]
        for key in ordered:
            spec = specs[key]
            if key in ("action", "condition", "read", "test") or (kind == "loop" and key == "mode"):
                continue
            if kind in ("keyboard", "mouse") and key in ("direction", "source", "key"):
                continue
            if key not in active and not (operation == "处理弹窗" and key == "prompt"):
                continue
            value = data[key]
            label_text = spec.label
            if key == "right" and data.get("test") != "变量比较":
                label_text = "匹配内容"
            if key == "file" and operation != "上传文件":
                label_text = "保存路径"
            if spec.choices and key in ("mode", "launch", "by", "reply", "clear"):
                if key == "mode" and "selector" in specs:
                    self.options(form, label_text, key, [
                        ("元素", "元素", "拾取网页元素或填写定位规则。"),
                        ("视觉", "视觉", "按当前视窗中的文字定位，不会自动滚动页面。"),
                    ], value, lambda v: update("mode", v))
                    continue
                hint = CHOICE_HELP[key]
                if key == "mode" and kind == "environment":
                    hint = "有头显示浏览器窗口，无头在后台运行。"
                self.options(form, label_text, key, [(v, v, hint) for v in spec.choices], value,
                             lambda v, k=key: update(k, v))
                continue
            if key == "period":
                low, _, high = value.partition("-")
                start = form.rowCount()
                minimum = QLineEdit(low, objectName="input_minimum")
                maximum = QLineEdit(high or low, objectName="input_maximum")
                for field, label, example in ((minimum, "最短时间", "0.5"), (maximum, "最长时间", "1.5")):
                    field.setPlaceholderText(example)
                    field.setToolTip("单位为秒，最短 0.1 秒。最长时间不能小于最短时间。")
                    field.textChanged.connect(lambda _: update("period", minimum.text() + "-" + maximum.text()))
                    self.add_variable_menu(field)
                    row = QHBoxLayout()
                    row.setSpacing(6)
                    row.addWidget(field)
                    row.addWidget(QLabel("秒"))
                    form.addRow(label, row)
                rows[key] = form, range(start, form.rowCount())
                continue
            if key == "script":
                edit = combo()
                edit.setPlaceholderText("选择已保存的脚本")
                for uid, (name, _) in self.store.scripts().items():
                    edit.addItem(name, uid)
                edit.setCurrentIndex(edit.findData(value))
                edit.currentIndexChanged.connect(lambda _, field=edit: update("script", field.currentData()))
            elif spec.choices:
                edit = combo()
                for option in spec.choices:
                    edit.addItem(option, option)
                edit.setCurrentIndex(edit.findData(value))
                edit.currentIndexChanged.connect(lambda _, k=key, field=edit: update(k, field.currentData()))
            elif key == "text":
                edit = QPlainTextEdit()
                edit.setMinimumHeight(84)
                edit.setMaximumHeight(130)
                edit.setPlainText(value)
                edit.setToolTip("保留原有空格和换行。可引用变量，输入完成后将自动核对内容。")
                edit.textChanged.connect(lambda field=edit: update("text", field.document().toRawText().replace("\u2029", "\n")))
            else:
                edit = QLineEdit(value)
                if key in ("visual", "visual_target"):
                    edit.setToolTip("填写当前画面中的文字。没有找到或找到多处时，不会点击。" if kind == "mouse"
                                    else "填写要识别的文字。仅检查当前视窗，英文按完整单词匹配，不区分大小写。")
                elif key == "amount":
                    edit.setToolTip("按指定方向滚动的像素数，须填写正整数。")
                elif key == "items":
                    edit.setToolTip("选择列表变量，或填写列表，例如 [1,2,3]。")
                elif key in ("left", "right"):
                    edit.setToolTip("选择变量，也可直接填写比较的内容。")
                elif key == "count":
                    edit.setToolTip("输入循环次数。单次流程最多累计 10000 次。")
                elif key == "file":
                    def choose_file(_, field=edit):
                        action = data["action"]
                        if action == "上传文件":
                            path, _ = QFileDialog.getOpenFileName(self, "选择上传文件")
                        else:
                            pattern = "图片 (*.png *.jpg)" if action == "页面截图" else "所有文件 (*)"
                            path, _ = QFileDialog.getSaveFileName(self, "另存为", "", pattern)
                        if path:
                            field.setText(path)
                    browse = edit.addAction(icon("layers"), QLineEdit.ActionPosition.TrailingPosition)
                    browse.setToolTip("选择上传文件或保存位置。")
                    browse.triggered.connect(choose_file)
                    edit.setToolTip("填写完整路径和文件名。保存时请使用新文件名。")
                elif kind == "environment":
                    edit.setToolTip("创建时留空可自动命名。")
                elif key == "match":
                    edit.setToolTip("序号从 1 开始。标题和网址按包含的内容查找，只能匹配一个标签页。")
                elif key == "prompt":
                    edit.setToolTip("放在触发弹窗的步骤前，仅处理此标签页的下一次弹窗。")
                elif key == "duration":
                    edit.setToolTip("单位为秒，最短 0.1 秒。")
                elif key == "url":
                    edit.setToolTip("填写完整网址或选择变量。")
                elif key == "attribute":
                    edit.setToolTip("例如 title、href 或 data-id。")
                elif key in ("selector", "target"):
                    edit.setToolTip("拾取或填写能唯一找到元素的规则，例如 #submit。")
                else:
                    edit.setToolTip("单位为网页像素。X 向右，Y 向下。")
                edit.textChanged.connect(lambda text, k=key: update(k, text))
            if isinstance(edit, QComboBox):
                hint = CHOICE_HELP[key]
                edit.setToolTip(hint)
            else:
                placeholder = PLACEHOLDERS.get(key, "")
                if key == "match":
                    placeholder = "输入序号、标题或网址"
                elif key == "right" and data["test"] != "变量比较":
                    placeholder = "例如：login" if data["test"] == "网址包含内容" else "例如：操作成功"
                    edit.setToolTip("填写要查找的部分内容。也可通过右侧按钮选择已有变量。")
                elif operation == "滚动" and key == "selector":
                    placeholder = "留空滚动整个网页"
                    edit.setToolTip("默认滚动整个网页。需要滚动局部区域时，拾取该区域内的元素。")
                edit.setPlaceholderText(placeholder)
            edit.setObjectName("input_" + key)
            if isinstance(edit, QLineEdit):
                self.add_variable_menu(edit)
            start = form.rowCount()
            if key in ("url", "text"):
                label = QHBoxLayout()
                label.addWidget(QLabel(label_text))
                label.addStretch()
                if key == "text":
                    choose = button("插入变量", "variable", lambda _, field=edit: self.choose_variable(field), compact=True)
                    choose.setToolTip("在光标位置插入变量。")
                    label.addWidget(choose)
                form.addRow(label)
                form.addRow(edit)
            elif spec.parse is selector or key in ("visual", "visual_target"):
                visual = key.startswith("visual")
                drag = operation == "拖拽"
                if drag:
                    if key in ("selector", "visual"):
                        form.addRow(QLabel("路径设定", objectName="groupTitle"))
                    edit.setPlaceholderText("起点对象" if key in ("selector", "visual") else "终点对象")
                else:
                    form.addRow(QLabel("操作对象" if kind == "mouse" else label_text))
                actions = QHBoxLayout()
                actions.setSpacing(6)
                actions.addWidget(edit, 1)
                pick = QPushButton("拾取", objectName="sideAction")
                pick.setToolTip("点选网页中的文字，填入当前步骤。" if visual else HELP["拾取"])
                pick.clicked.connect(lambda _, e=edit: self.pick("拾取", e))
                actions.addWidget(pick)
                verify = button("验证", "eye", lambda _, e=edit: self.pick("验证", e), compact=True)
                verify.setToolTip("验证当前画面能否识别此文字。" if visual else HELP["验证"])
                actions.addWidget(verify)
                form.addRow(actions)
            elif key in ("amount", "duration"):
                row = QHBoxLayout()
                row.setSpacing(6)
                row.addWidget(edit)
                row.addWidget(QLabel("像素" if key == "amount" else "秒"))
                form.addRow(label_text, row)
            else:
                form.addRow(label_text, edit)
            rows[key] = form, range(start, form.rowCount())
        refresh()
        self.refresh_controls()

    def toggle_preview(self):
        env = self.preview_target()
        if self.main.state(env) == "running":
            self.main.browser_changed(env.id, "stopping", None)
            self.main.worker.submit("stop", env)
        elif self.main.browser_available():
            self.preview_env = replace(env, headless=False)
            self.main.browser_changed(env.id, "starting", None)
            self.main.worker.submit("start", self.preview_env)

    def pick(self, action, field):
        rule = field.text().strip() if action == "验证" else ""
        if action == "验证" and not rule:
            self.summary.setText("请先填写目标文字" if field.objectName().startswith("input_visual") else "请先拾取元素")
            return
        env = self.preview_target()
        if self.main.state(env) != "running":
            if self.main.browser_available():
                self.toggle_preview()
                self.summary.setText("进入目标网页后，再点击" + action)
            else:
                self.summary.setText("请等待环境就绪")
            return
        if env.headless:
            self.summary.setText("请先关闭无头环境，再从这里打开")
            return
        self.pick_field = field
        self.phase = action + "中"
        self.summary.setText(self.phase + " · Esc 取消" if action != "验证" else self.phase)
        self.tree.setEnabled(False)
        self.refresh_controls()
        self.stop_button.setToolTip("取消本次拾取或验证，保留原有设置。")
        if field.objectName().startswith("input_visual"):
            action = "文字" + action
        elif action == "验证" and self.current_step().kind in ("wait", "data", "if"):
            action = "定位验证"
        self.main.worker.request_picker(env.id, action, rule)

    def picked(self, value, status):
        if value:
            self.pick_field.setText(value)
        self.pick_field = None
        self.phase = ""
        self.tree.setEnabled(True)
        self.stop_button.setToolTip(HELP["停止"])
        self.summary.setText(status[:32])
        self.summary.setToolTip(status)
        self.refresh_controls()
        self.main.refresh_detail()
        self.main.raise_()
        self.main.activateWindow()

    def preview_target(self):
        if self.preview_env and self.main.state(self.preview_env) in ("starting", "running", "stopping"):
            return self.preview_env
        return next((env for env in self.main.environments.values()
                     if self.main.state(env) == "running"), self.main.current() or self.temporary)

    def refresh_controls(self):
        busy = bool(self.phase)
        available = self.main.browser_available()
        env = self.preview_target()
        state = self.main.state(env)
        can_start = bool(self.steps and not busy and available)
        show_step = busy and self.phase != "已暂停" and self.pick_field is None
        self.running_step.setVisible(show_step)
        self.params.setVisible(not show_step)
        self.load_file.setEnabled(not busy)
        self.save_file.setEnabled(not busy and bool(self.flow))
        self.sidebar.setEnabled(not busy)
        self.preferences.setEnabled(bool(self.flow) and not busy)
        self.scripts.setEnabled(not busy)
        preview_open = env is self.preview_env
        self.preview.setVisible(self.has_selector or preview_open)
        self.preview.setText({"starting": "启动中", "stopping": "关闭中", "running": "关闭环境"}.get(state, "打开环境"))
        self.preview.setToolTip("打开临时浏览器用于拾取，关闭后清除临时数据。" if
                                env.id == PREVIEW_ID and not preview_open else HELP.get(self.preview.text(), self.preview.text()))
        self.preview.setEnabled(not busy and (available or state == "running"))
        self.inspector.setEnabled(not busy and (bool(self.flow) or preview_open))
        for widget in (self.add, self.variables):
            widget.setEnabled(bool(self.flow) and not busy)
        self.tree.setDragEnabled(not busy)
        self.tree.setAcceptDrops(not busy)
        self.run_button.setEnabled(can_start)
        self.run_button.setToolTip("请先停止当前环境" if not available and not busy else HELP["运行"])
        self.single_button.setEnabled(can_start or self.phase == "已暂停")
        paused = self.phase == "已暂停"
        self.pause_button.setEnabled(self.phase in ("运行中", "已暂停"))
        self.pause_button.setText("继续" if paused else "暂停")
        self.pause_button.setToolTip(HELP[self.pause_button.text()])
        self.pause_button.setIcon(icon("play" if paused else "pause"))
        self.stop_button.setEnabled(busy and self.phase != "停止中")

    def start(self, start=None, single=False):
        if not self.run_button.isEnabled() or not self.flush():
            return
        self.error_button.hide()
        self.live.clear()
        plan = self.flow.plan(start)
        if not any(active for _, active in plan):
            self.summary.setText("没有可执行步骤")
            return
        for step, active in plan:
            if active:
                try:
                    step.parameters()
                except ValueError as error:
                    self.tree.setCurrentItem(self.items[step.id])
                    self.progress(RunEvent("失败", str(error), step.id, step.name))
                    self.fold_open()
                    return
        self.phase = "启动中"
        self.running_step.clear()
        self.fold_open()
        self.main.refresh_detail()
        with QSignalBlocker(self.tree):
            for step, active in plan:
                item = self.items[step.id]
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.set_status(item, "等待中" if active else "跳过")
        self.progress(RunEvent("启动中", self.flow.name))
        snapshot = deepcopy(self.flow)
        self.main.worker.start_flow(snapshot, start, single)

    def fold_open(self):
        self.toggle_log.setChecked(True)
        self.fold_log(True)

    def control(self, action):
        self.main.worker.submit_control(action)

    def single(self):
        if self.phase == "已暂停":
            self.control("single")
        else:
            self.start(single=True)

    def pause(self):
        self.control("resume" if self.phase == "已暂停" else "pause")

    def stop(self):
        if self.pick_field is not None:
            self.main.worker.request_picker(None, "取消")
            return
        self.phase = "停止中"
        self.summary.setText(self.phase)
        self.refresh_controls()
        self.control("stop")

    def progress(self, event):
        if event.variables is not None:
            values = "\n".join(f"{key} = {str(value)[:1000]}" for key, value in event.variables.items())
            if values != self.live.toPlainText():
                self.live.setPlainText(values)
        if event.state == "变量更新":
            return
        if event.state == "执行中":
            step = self.steps[event.step_id]
            self.running_step.setText(step.name + ("\n\n" + step.note if step.note else ""))
        if event.state == "失败" and event.step_id:
            self.last_error = event.step_id
            self.error_button.show()
        if event.step_id:
            item = self.items[event.step_id]
            with QSignalBlocker(self.tree):
                self.set_status(item, event.state, event.branch)
            if event.state in ("执行中", "断点", "失败"):
                parent = item.parent()
                while parent:
                    parent.setExpanded(True)
                    parent = parent.parent()
                with QSignalBlocker(self.tree):
                    self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
        elif self.phase != "停止中" and event.state in ("运行中", "已暂停"):
            self.phase = event.state
            if self.phase == "已暂停":
                self.show_parameters()
            self.refresh_controls()
        self.summary.setText(event.state)
        parts = (event.time, event.name, event.state, event.message)
        self.logs.appendPlainText("   ".join(part for part in parts if part))

    def finished(self, result, running):
        self.preview_env = running
        self.phase = ""
        for key, item in self.items.items():
            with QSignalBlocker(self.tree):
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if item.text(1) == "等待中":
                self.progress(RunEvent("跳过", "", key, self.steps[key].name))
        self.progress(RunEvent(result))
        self.show_parameters()
        self.main.refresh_detail()
