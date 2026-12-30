from collections import deque
from copy import deepcopy
from pathlib import Path
from dataclasses import replace
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QTimer, Signal, QSignalBlocker, QSize, QItemSelectionModel
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QSpinBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QLayout, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QDoubleSpinBox,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .flow_files import export_flow, import_flow, read_flow
from .flows import Flow, FlowStore, DEFAULTS, NODES, RunEvent, Step, walk
from .mouse import selector
from .step_catalog import CATALOG, STEP_HELP, step_title
from .window import ART, SIDEBAR_WIDTH, TitleBar, icon


KEY = Qt.ItemDataRole.UserRole
COLORS = {"执行中": "#0369a1", "成功": "#087c60", "失败": "#c73753", "跳过": "#8995a4"}
HELP = {
    "导入": "从 JSON 文件添加独立流程。同名流程不会被覆盖。",
    "导出": "导出流程、引用的脚本和操作默认值。请勿分享包含隐私的文件。",
    "实时变量": "展开或收起本次运行中各变量的当前值。",
    "定位错误": "跳到最近一次失败的步骤，查看相关参数。",
    "调试设置": "设置独立间隔、重试次数和失败截图。右键步骤可设置断点。",
    "新建": "创建空白流程，编辑后自动保存。",
    "设置": "调整当前流程的执行间隔，或设置鼠标和键盘的默认参数。",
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
    "打开环境": "打开可见的浏览器，先访问目标网页，再回来拾取或录制。",
    "关闭环境": "关闭当前浏览器。流程运行前需要先关闭它。",
    "拾取": "移到网页元素上查看高亮，左键选中，Esc 取消。重新拾取会替换原规则。",
    "验证": "在当前网页查找此元素并高亮，不会点击它。",
    "录制": "在网页上移动鼠标，左键结束并保存轨迹，Esc 取消。",
    "更多设置": "设置步骤名称、备注、超时和失败处理。只影响当前步骤。",
    "恢复默认": "清除本步骤的自定义操作设置，重新跟随全局默认值。",
}


PLACEHOLDERS = {
    "name": "留空自动命名", "url": "https://example.com", "selector": "点击拾取，或填写定位规则",
    "target": "拾取拖拽终点", "visual": "例如：下一页", "visual_target": "例如：回收站",
    "file": "选择文件路径", "text": "输入文字或插入变量", "prompt": "填写弹窗内容，可留空",
    "attribute": "例如：href", "items": "选择列表变量", "left": "例如：{{数量}}", "right": "例如：10",
    "count": "例如：3", "duration": "例如：1.5", "track": "录制轨迹，或每行填写 X,Y,秒",
}
CHOICE_HELP = {
    "mode": "元素定位使用网页中的元素，视觉定位识别当前画面的文字。",
    "launch": "选择本次启动方式，不会修改环境原有设置。",
    "by": "序号从 1 开始。使用标题或网址时，请填写能区分标签页的部分。",
    "reply": "确定或取消下一次网页弹窗。请把这一步放在触发弹窗的操作前。",
    "op": "比较大小时两边都要填数字。选择包含时，只需填写要查找的部分。",
    "path": "沿直线或曲线移动，也可按录制的轨迹移动。",
    "easing": "控制移动时的快慢变化，移动总时间不变。",
    "initial": "默认从鼠标当前位置出发。指定起点时，先把指针移到该位置。",
    "aim": "默认使用元素中心。选择偏移后，可从中心向四周调整位置。",
    "source": "可直接输入文字，也可使用已保存的 Python 脚本返回的内容。",
    "entry": "一次输入全部内容，或按照字符间隔逐个输入。",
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
        return f"{value:g}"


def duration(minimum):
    box = Seconds()
    box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    box.setDecimals(1)
    box.setSingleStep(0.1)
    box.setRange(minimum, 86400)
    if not minimum:
        box.setSpecialValueText("关闭")
    box.setSuffix(" 秒")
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
        self.commands = commands
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(1, 68)
        self.setIndentation(16)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setDragDropOverwriteMode(False)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def keyPressEvent(self, event):
        if event.modifiers() == Qt.KeyboardModifier.ControlModifier and event.key() in self.commands:
            event.accept()
            self.commands[event.key()]()
            return
        super().keyPressEvent(event)

    def dropEvent(self, event):
        with QSignalBlocker(self):
            super().dropEvent(event)
        if event.isAccepted():
            self.moved.emit()


class FlowView(QWidget):
    def __init__(self, window):
        super().__init__(objectName="flowView")
        self.main = window
        self.store = FlowStore(window.store)
        self.defaults = {k: self.store.defaults(k) for k in DEFAULTS}
        self.pick_field = None
        self.preview = None
        self.preview_env = None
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

    def build_controls(self, center):
        panel = QFrame(objectName="stepTools")
        center.addWidget(panel)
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
        self.preferences = button("设置", "settings", self.edit_defaults)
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
        center = QVBoxLayout()
        center.setSpacing(0)
        body.addLayout(center, 1)
        self.build_controls(center)
        self.tree = StepTree({
            Qt.Key.Key_C: self.copy_selected,
            Qt.Key.Key_V: self.paste_selected,
            Qt.Key.Key_Z: lambda: self.restore_history(True),
            Qt.Key.Key_Y: lambda: self.restore_history(False),
        })
        self.tree.currentItemChanged.connect(self.show_parameters)
        self.tree.itemDoubleClicked.connect(self.rename_step)
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.itemChanged.connect(self.toggle_step)
        self.tree.customContextMenuRequested.connect(self.step_menu)
        self.tree.moved.connect(self.sync_tree)
        center.addWidget(self.tree, 1)
        self.inspector = QFrame(objectName="inspector")
        self.inspector.setFixedWidth(272)
        body.addWidget(self.inspector)
        details = QVBoxLayout(self.inspector)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(0)
        heading = bar(details, "flowHeader")
        heading.addWidget(QLabel("步骤参数", objectName="fieldLabel"))
        heading.addStretch()
        self.copy_step = button("复制步骤", "copy", self.duplicate_step, compact=True)
        self.remove_step = button("删除步骤", "trash-2", self.delete_step, compact=True)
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

    def edit_interval(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("执行间隔")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(dialog, "clock"))
        fields = QFormLayout()
        fields.setContentsMargins(16, 12, 16, 16)
        interval = duration(0)
        interval.setValue(self.flow.interval)
        interval.setToolTip("当前流程相邻步骤之间的等待时间，设为 0 可关闭。")
        fields.addRow("执行间隔", interval)
        fields.addRow(button("保存", "clock", dialog.accept, primary=True))
        layout.addLayout(fields)
        dialog.setFixedSize(300, dialog.sizeHint().height())
        if dialog.exec() and interval.value() != self.flow.interval:
            self.flow.interval = interval.value()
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
                flow, scripts, defaults = read_flow(Path(filename))
                if scripts and not self.main.confirm_action(
                        "导入", "流程包含 Python 脚本，运行时可访问本机文件。仅导入可信来源。", "流程"):
                    return
                self.load_list(import_flow(self.store, flow, scripts, defaults))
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
                    item.setSizeHint(0, QSize(0, 50))
                    item.setTextAlignment(1, Qt.AlignmentFlag.AlignCenter)
                    populate(item, step.children)

            if self.flow:
                populate(self.tree.invisibleRootItem(), self.flow.steps)
            self.tree.expandAll()
            self.tree.setCurrentItem(self.items.get(selected) or self.tree.topLevelItem(0))
        self.renumber()
        self.show_parameters()
        self.refresh_controls()

    def renumber(self):
        if not self.flow:
            return
        with QSignalBlocker(self.tree):
            for index, (step, active) in enumerate(walk(self.flow.steps), 1):
                item = self.items[step.id]
                prefix = ""
                if item.parent() and self.steps[item.parent().data(0, KEY)].kind == "if":
                    prefix = "否 · " if step.otherwise else "是 · "
                if step.breakpoint:
                    prefix = "● " + prefix
                title = step_title(step)
                name = step.name if step.name and step.name != NODES[step.kind].title else title
                item.setText(0, f"{index:02d}    {prefix}{name}")
                item.setToolTip(0, step.note or STEP_HELP.get(title, title))
                item.setForeground(0, QBrush(QColor("#263444" if active else "#929dab")))
                self.set_status(item, "等待中" if active else "跳过")

    def set_status(self, item, state):
        item.setText(1, state)
        item.setForeground(1, QBrush(QColor(COLORS.get(state, "#64748b"))))

    def sync_tree(self):
        def children(item):
            result = []
            for index in range(item.childCount()):
                child = item.child(index)
                step = self.steps[child.data(0, KEY)]
                self.items[step.id] = child
                step.children = children(child)
                result.append(step)
            return result

        self.flow.steps = children(self.tree.invisibleRootItem())
        self.renumber()
        self.commit()
        self.show_parameters()

    def toggle_step(self, item, column):
        if column == 0:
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
                self.renumber()
                self.commit()
            menu.addAction("改为是" if step.otherwise else "改为否", switch_branch)
        for label, pos in (("向前插入", "before"), ("向后插入", "after")):
            self.node_actions(menu.addMenu(label), pos)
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
            self.more.setChecked(True)
            self.name_edit.setFocus()
            self.name_edit.selectAll()

    def show_parameters(self):
        step = self.current_step()
        self.preview = None
        panel = QWidget(objectName="paramBody")
        form = QFormLayout(panel)
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        form.setContentsMargins(12, 12, 12, 12)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.copy_step.setEnabled(bool(step))
        self.remove_step.setEnabled(bool(step))
        if not step:
            self.params.setWidget(panel)
            return
        title = step_title(step)
        heading = QLabel(title, objectName="fieldLabel")
        heading.setToolTip(STEP_HELP.get(title, title))
        form.addRow(heading)
        details = QWidget()
        fields = QFormLayout(details)
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setVerticalSpacing(10)
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.input_form(step.kind, form, step.inputs, lambda: changed(), advanced=fields)
        output = QLineEdit(step.output)
        output.setPlaceholderText("例如：商品名称")
        output.setToolTip("给结果取一个名称，后续步骤可用 {{商品名称}} 读取。留空则不保存。")
        returns_data = step.kind == "data" or step.inputs.get("action") in ("获取标题", "获取网址")
        (form if returns_data else fields).addRow("保存变量", output)
        timeout = duration(0.1)
        timeout.setValue(step.timeout)
        timeout.setToolTip("超过这个时间仍未完成，就按失败处理。")
        if step.kind == "wait" and step.inputs["condition"] in ("元素出现", "元素消失", "页面加载"):
            form.addRow("等待上限", timeout)
        else:
            fields.addRow("超时时间", timeout)
        self.name_edit = QLineEdit(step.name)
        self.name_edit.setMaxLength(80)
        self.name_edit.setPlaceholderText(title)
        self.name_edit.setToolTip("修改列表里显示的名称，不改变实际操作。")
        fields.addRow("步骤名称", self.name_edit)
        note = QLineEdit(step.note)
        note.setPlaceholderText("写下这一步的用途")
        note.setToolTip("备注只用于说明，不参与执行。")
        fields.addRow("步骤备注", note)
        failure = combo()
        failure.addItem("停止流程", "stop")
        failure.addItem("跳过并继续", "continue")
        failure.setCurrentIndex(failure.findData(step.on_error))
        failure.setToolTip("选择跳过并继续时，会跳过这一步及其内部步骤，再执行后面的步骤。")
        fields.addRow("失败处理", failure)
        self.more = button("更多设置", "chevron-right", None)
        self.more.setCheckable(True)
        self.more.toggled.connect(details.setVisible)
        self.more.toggled.connect(lambda opened: self.more.setIcon(icon("chevron-down" if opened else "chevron-right")))
        form.addRow(self.more)
        custom = QCheckBox("独立间隔")
        custom.setToolTip("此步骤开始前使用单独的间隔，首个步骤无需等待。")
        custom.setChecked(step.interval is not None)
        interval = duration(0)
        interval.setValue(step.interval if custom.isChecked() else self.flow.interval)
        interval.setEnabled(custom.isChecked())
        custom.toggled.connect(interval.setEnabled)
        fields.addRow(custom, interval)
        retries = QSpinBox()
        retries.setRange(0, 10)
        retries.setValue(step.retries)
        retries.setToolTip("失败后重新执行此步骤的次数。涉及写入的操作可能重复生效。")
        fields.addRow("重试次数", retries)
        screenshot = QCheckBox("失败截图")
        screenshot.setChecked(step.screenshot)
        screenshot.setToolTip("最后一次尝试失败时，在本机保存当前网页截图。日志中可查看路径。")
        fields.addRow(screenshot)
        form.addRow(details)
        details.hide()
        message = QLabel(objectName="invalid")
        message.setWordWrap(True)
        form.addRow(message)

        def validate():
            try:
                step.parameters(defaults=self.defaults.get(step.kind))
                message.clear()
            except ValueError as error:
                message.setText(str(error))

        def changed():
            step.name = self.name_edit.text().strip() or title
            step.output = output.text().strip()
            step.timeout = timeout.value()
            step.on_error = failure.currentData()
            step.note = note.text()
            step.retries = retries.value()
            step.interval = interval.value() if custom.isChecked() else None
            step.screenshot = screenshot.isChecked()
            validate()
            self.renumber()
            self.save_timer.start()

        for field in (self.name_edit, output, note):
            field.textChanged.connect(changed)
        timeout.valueChanged.connect(changed)
        failure.currentIndexChanged.connect(changed)
        interval.valueChanged.connect(changed)
        custom.toggled.connect(changed)
        retries.valueChanged.connect(changed)
        screenshot.toggled.connect(changed)
        self.params.setWidget(panel)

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

    def input_form(self, kind, form, data, changed, global_edit=False, advanced=None):
        node = NODES[kind]
        specs = node.inputs
        defaults = self.defaults.get(kind, {})
        rows = {}
        editors = {}
        operation = data.get("action")
        if defaults and not global_edit:
            reset = button("恢复默认", "settings", lambda: restore())
            advanced.addRow(reset)

        def refresh():
            active = node.fields(Step.new(kind).inputs | defaults | data)
            for key, (layout, group) in rows.items():
                for row in group:
                    layout.setRowVisible(row, key in active)
            if self.preview and not global_edit:
                self.preview.setVisible("selector" in active or "track" in active)
            if not global_edit and defaults:
                reset.setVisible(bool(set(data).intersection(defaults)))

        def update(key, value):
            data[key] = value
            refresh()
            changed()

        def restore():
            for key in defaults:
                data.pop(key, None)
                edit = editors[key]
                with QSignalBlocker(edit):
                    if isinstance(edit, QComboBox):
                        edit.setCurrentIndex(edit.findData(defaults[key]))
                    elif isinstance(edit, QPlainTextEdit):
                        edit.setPlainText(defaults[key])
                    else:
                        edit.setText(defaults[key])
            refresh()
            changed()

        primary = form
        active = node.fields(Step.new(kind).inputs | defaults | data)
        if not global_edit and ("selector" in active or "track" in specs):
            self.preview = button("打开环境", "app-window", self.toggle_preview)
            form.addRow(self.preview)
        ordered = list(specs)
        if kind == "keyboard":
            ordered.remove("source")
            ordered.insert(1, "source")
        for key in ordered:
            spec = specs[key]
            if global_edit and key not in defaults:
                continue
            if key in ("action", "condition", "read", "test") or (kind == "loop" and key == "mode"):
                continue
            if kind not in ("mouse", "keyboard", "browser") and key not in active:
                continue
            basic = key in ("source", "entry", "char_ms")
            advanced_only = (key in defaults and not basic) or key == "seed"
            form = advanced if advanced_only and not global_edit else primary
            value = data.get(key, defaults.get(key))
            label_text = spec.label
            if key == "right" and data.get("test") != "变量比较":
                label_text = "匹配内容"
            if operation == "拖拽" and key in ("selector", "visual"):
                label_text = "起点元素" if key == "selector" else "起点文字"
            if key == "file" and operation != "上传文件":
                label_text = "保存路径"
            if key == "key" and "+" in value and len(value) > 1:
                label_text = "按键组合"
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
                    row.addWidget(field)
                    row.addWidget(QLabel("秒"))
                    form.addRow(label, row)
                rows[key] = form, range(start, form.rowCount())
                continue
            if key == "script":
                edit = combo()
                edit.setPlaceholderText("选择脚本")
                for uid, (name, _) in self.store.scripts().items():
                    edit.addItem(name, uid)
                edit.setCurrentIndex(edit.findData(value))
                edit.currentIndexChanged.connect(lambda _, field=edit: update("script", field.currentData()))
            elif spec.choices:
                edit = combo()
                for option in spec.choices:
                    caption = option
                    if kind == "mouse" and key == "mode":
                        caption += "定位"
                    elif key == "entry":
                        caption = "整体输入" if option == "一次性" else "逐字输入"
                    edit.addItem(caption, option)
                edit.setCurrentIndex(edit.findData(value))
                edit.currentIndexChanged.connect(lambda _, k=key, field=edit: update(k, field.currentData()))
            elif key in ("track", "text"):
                edit = QPlainTextEdit()
                edit.setFixedHeight(80)
                edit.setPlainText(value)
                edit.setToolTip("每行填写 X,Y,秒。时间从 0 开始递增。移动时长填“关闭” 使用录制时长。")
                if key == "text":
                    edit.setToolTip("输入内容，保留空格和换行。可使用 {{变量名}}。")
                edit.textChanged.connect(lambda field=edit, k=key: update(k, field.toPlainText()))
            else:
                edit = QLineEdit(value)
                if key in ("visual", "visual_target"):
                    edit.setToolTip("填写当前画面中的文字。没有找到或找到多处时，不会点击。")
                elif key == "key":
                    edit.setToolTip("单键如 Enter，组合键如 Ctrl+a、Shift+Tab。")
                elif key == "pause_every":
                    edit.setToolTip("每输入多少个字符停顿一次。填 0 不停顿。")
                elif key.endswith("_ms"):
                    edit.setToolTip("最短 0.1 秒。可填 0.1-0.3 或“关闭”。")
                elif key == "seed":
                    edit.setToolTip("同一步骤使用相同的种子，随机时间就能复现。")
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
                    edit.setToolTip("填写编号、唯一名称或变量。" if key == "match" else "创建时留空可自动命名。")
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
                if kind == "environment" and key == "mode":
                    hint = "有头会显示浏览器窗口，无头在后台运行。"
                edit.setToolTip(hint)
            else:
                placeholder = PLACEHOLDERS.get(key, "")
                if key == "visual" and operation == "拖拽":
                    placeholder = "例如：文件"
                elif key == "match":
                    placeholder = "输入环境名称或编号" if kind == "environment" else "输入序号、标题或网址"
                elif key == "right" and data["test"] != "变量比较":
                    placeholder = "例如：login" if data["test"] == "网址包含内容" else "例如：操作成功"
                    edit.setToolTip("填写要查找的部分内容。也可通过右侧按钮选择已有变量。")
                elif key == "key":
                    placeholder = "例如：Ctrl+A" if label_text == "按键组合" else "例如：Enter"
                elif key.endswith("_ms"):
                    placeholder = "例如：0.3"
                edit.setPlaceholderText(placeholder)
            edit.setObjectName("input_" + key)
            if not global_edit and isinstance(edit, QLineEdit):
                self.add_variable_menu(edit)
            editors[key] = edit
            start = form.rowCount()
            if key in ("url", "text"):
                label = QHBoxLayout()
                label.addWidget(QLabel(label_text))
                label.addStretch()
                if key == "text":
                    choose = button("插入变量", "variable", lambda: self.choose_variable(editors["text"]), compact=True)
                    choose.setToolTip("在光标位置插入变量。")
                    label.addWidget(choose)
                form.addRow(label)
                form.addRow(edit)
            elif spec.parse is selector:
                actions = QHBoxLayout()
                actions.addWidget(QLabel(label_text))
                actions.addStretch()
                for label, glyph in (("拾取", "mouse-pointer-2"), ("验证", "eye")):
                    actions.addWidget(button(label, glyph, lambda _, a=label, e=edit: self.pick(a, e)))
                form.addRow(actions)
                form.addRow(edit)
            elif key == "track":
                if not global_edit:
                    form.addRow(button("录制", "circle", lambda: self.pick("录制", editors["track"])))
                form.addRow(edit)
            else:
                if key.endswith("_ms") or key == "duration":
                    row = QHBoxLayout()
                    row.addWidget(edit)
                    row.addWidget(QLabel("秒"))
                    form.addRow(label_text, row)
                else:
                    form.addRow(label_text, edit)
            rows[key] = form, range(start, form.rowCount())
        refresh()
        if not global_edit:
            self.refresh_controls()

    def edit_defaults(self):
        menu = QMenu(self)
        interval = menu.addAction("执行间隔")
        interval.setEnabled(self.flow is not None)
        menu.addSeparator()
        choices = {menu.addAction(NODES[k].title[:2] + "设置"): k for k in DEFAULTS}
        action = menu.exec(self.preferences.mapToGlobal(self.preferences.rect().bottomLeft()))
        menu.deleteLater()
        if action is None:
            return
        if action == interval:
            self.edit_interval()
            return
        dialog = QDialog(self)
        kind = choices[action]
        dialog.setWindowTitle(NODES[kind].title + "默认设置")
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(dialog, "settings"))
        scroll = QScrollArea()
        panel = QWidget()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        form = QFormLayout(panel)
        form.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        values = self.defaults[kind].copy()
        self.input_form(kind, form, values, lambda: None, True)

        def save():
            try:
                active = NODES[kind].fields(Step.new(kind).inputs | values)
                for key in active.intersection(values):
                    NODES[kind].inputs[key].parse(values[key])
                self.store.save_defaults(kind, values)
            except (ValueError, DatabaseError) as error:
                QMessageBox.warning(dialog, "保存失败", str(error))
                return
            self.defaults[kind] = values
            dialog.accept()

        apply = button("保存", "settings", save, primary=True)
        apply.setToolTip("将设置应用到所有没有单独修改过的步骤。")
        layout.addWidget(apply)
        dialog.setFixedSize(360, 530)
        if dialog.exec():
            self.show_parameters()
        dialog.deleteLater()

    def toggle_preview(self):
        env = self.preview_target()
        if not env:
            self.summary.setText("请先在环境页添加用于拾取的环境")
            return
        if self.main.state(env) == "running":
            self.main.browser_changed(env.id, "stopping", None)
            self.main.worker.submit("stop", env)
        elif self.main.browser_available():
            self.preview_env = env.id
            self.main.browser_changed(env.id, "starting", None)
            self.main.worker.submit("start", replace(env, headless=False))

    def pick(self, action, field):
        env = self.preview_target()
        if not env or self.main.state(env) != "running":
            self.summary.setText("请先打开环境并进入目标网页")
            return
        if env.headless and self.preview_env != env.id:
            self.summary.setText("请先关闭无头环境，再从这里打开")
            return
        rule = field.text().strip() if action == "验证" else ""
        if action == "验证" and not rule:
            self.summary.setText("请先拾取元素")
            return
        self.pick_field = field
        self.phase = action + "中"
        self.summary.setText(self.phase + " · Esc 取消" if action != "验证" else self.phase)
        self.tree.setEnabled(False)
        self.refresh_controls()
        self.stop_button.setToolTip("取消本次拾取、验证或录制，保留原有设置。")
        self.main.worker.request_picker(env.id, action, rule)

    def picked(self, value, status):
        if value:
            if isinstance(self.pick_field, QPlainTextEdit):
                self.pick_field.setPlainText(value)
            else:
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
        return next((env for env in self.main.environments.values()
                     if self.main.state(env) == "running"), self.main.current())

    def refresh_controls(self):
        busy = bool(self.phase)
        available = self.main.browser_available()
        env = self.preview_target()
        idle = env and self.main.state(env) in ("stopped", "exited")
        can_start = bool(self.steps and not busy and available)
        show_step = busy and self.phase != "已暂停" and self.pick_field is None
        self.running_step.setVisible(show_step)
        self.params.setVisible(not show_step)
        self.load_file.setEnabled(not busy)
        self.save_file.setEnabled(not busy and bool(self.flow))
        self.sidebar.setEnabled(not busy)
        self.preferences.setEnabled(not busy)
        self.scripts.setEnabled(not busy)
        if self.preview:
            self.preview.setText("关闭环境" if env and self.main.state(env) == "running" else "打开环境")
            self.preview.setToolTip(HELP[self.preview.text()] if env else "请先在环境页添加用于拾取的环境。")
            self.preview.setEnabled(bool(env and ((idle and available) or self.main.state(env) == "running")))
        for widget in (self.add, self.variables, self.inspector):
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
                    step.parameters(defaults=self.defaults.get(step.kind))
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
        for step, _ in walk(snapshot.steps):
            step.inputs = step.settings(self.defaults.get(step.kind))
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
                self.set_status(item, event.state)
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

    def finished(self, result):
        self.phase = ""
        for key, item in self.items.items():
            with QSignalBlocker(self.tree):
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if item.text(1) == "等待中":
                self.progress(RunEvent("跳过", "", key, self.steps[key].name))
        self.progress(RunEvent(result))
        self.show_parameters()
        self.main.refresh_detail()
