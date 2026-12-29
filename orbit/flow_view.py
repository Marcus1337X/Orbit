from copy import deepcopy
from dataclasses import replace
from sqlite3 import Error as DatabaseError

from PySide6.QtCore import Qt, QTimer, Signal, QSignalBlocker, QSize
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QFormLayout, QFrame,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSpinBox,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .flows import Flow, FlowStore, NODES, RunEvent, Step, walk
from .window import ART, SIDEBAR_WIDTH, TitleBar, icon, mode_name


KEY = Qt.ItemDataRole.UserRole
COLORS = {"执行中": "#0369a1", "成功": "#087c60", "失败": "#c73753", "跳过": "#8995a4"}


def button(text, glyph, callback, *, primary=False, compact=False):
    widget = QPushButton("" if compact else text, objectName="tool" if compact else "flowButton")
    widget.setAccessibleName(text)
    widget.setToolTip(text)
    widget.setIcon(icon(glyph, "#ffffff" if primary else "#475569"))
    widget.setProperty("primary", primary)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if compact:
        widget.setFixedSize(30, 30)
    widget.clicked.connect(callback)
    return widget


def combo():
    box = QComboBox()
    arrow = (ART / "lucide" / "chevron-down.svg").as_posix()
    box.setStyleSheet(f'QComboBox::down-arrow {{image: url("{arrow}"); width: 16px; height: 16px;}}')
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    return box


def duration(minimum):
    box = QSpinBox()
    box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
    box.setRange(minimum, 86400000)
    box.setSuffix(" ms")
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

    def __init__(self):
        super().__init__()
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
        self.key = self.flow = None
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
        self.load_list()
        window.worker.progress.connect(self.progress)
        window.worker.flow_finished.connect(self.finished)

    def build_list(self, layout):
        self.sidebar = QFrame(objectName="sidebar")
        self.sidebar.setFixedWidth(SIDEBAR_WIDTH)
        layout.addWidget(self.sidebar)
        left = QVBoxLayout(self.sidebar)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        header = bar(left, "listHeader", 56)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索流程")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search"), QLineEdit.ActionPosition.LeadingPosition)
        self.search.textChanged.connect(self.filter_flows)
        header.addWidget(self.search)
        self.names = QListWidget()
        self.names.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.names.customContextMenuRequested.connect(self.flow_menu)
        self.names.currentItemChanged.connect(self.select_flow)
        self.names.itemDoubleClicked.connect(lambda _: self.edit_flow("重命名"))
        left.addWidget(self.names, 1)
        footer = bar(left, "flowBottom", 56)
        footer.addWidget(button("新增流程", "plus", lambda: self.edit_flow("新增"), primary=True))

    def build_controls(self, parent):
        top = bar(parent, "summary", 56)
        self.env = combo()
        self.env.setMinimumWidth(108)
        self.env.setPlaceholderText("选择环境")
        self.env.currentIndexChanged.connect(self.env_changed)
        self.mode = combo()
        self.mode.addItems([mode_name(False), mode_name(True)])
        self.mode.setFixedWidth(78)
        top.addWidget(self.env, 1)
        top.addWidget(self.mode)
        top.addWidget(QLabel("间隔", objectName="muted"))
        self.interval = duration(0)
        self.interval.setFixedWidth(105)
        self.interval.valueChanged.connect(self.change_interval)
        top.addWidget(self.interval)
        self.run_button = button("运行", "play", lambda: self.start(), primary=True)
        self.single_button = button("单步", "step-forward", self.single)
        self.pause_button = button("暂停", "pause", self.pause)
        self.stop_button = button("停止", "square", self.stop)
        for control in (self.run_button, self.single_button, self.pause_button, self.stop_button):
            top.addWidget(control)

    def build_editor(self, parent):
        body = QHBoxLayout()
        body.setSpacing(0)
        parent.addLayout(body, 1)
        center = QVBoxLayout()
        center.setSpacing(0)
        body.addLayout(center, 1)
        head = bar(center, "flowHeader")
        head.addWidget(QLabel("执行步骤", objectName="fieldLabel"))
        self.count = QLabel(objectName="count")
        self.count.setFixedHeight(22)
        head.addWidget(self.count)
        head.addStretch()
        self.variables = button("变量", "variable", lambda: self.edit_flow("变量"))
        self.add = button("添加步骤", "plus", self.add_menu)
        head.addWidget(self.variables)
        head.addWidget(self.add)
        self.tree = StepTree()
        self.tree.currentItemChanged.connect(self.show_parameters)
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
        self.params = QScrollArea()
        self.params.setWidgetResizable(True)
        self.params.setFrameShape(QFrame.Shape.NoFrame)
        details.addWidget(self.params)

    def build_log(self, parent):
        line = bar(parent, "footer", 42)
        self.toggle_log = button("运行日志", "chevron-right", self.fold_log)
        self.toggle_log.setCheckable(True)
        line.addWidget(self.toggle_log)
        self.summary = QLabel(objectName="muted")
        line.addWidget(self.summary, 1)
        self.logs = QPlainTextEdit(objectName="runLog")
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(5000)
        self.logs.setFixedHeight(122)
        self.logs.hide()
        parent.addWidget(self.logs)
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
            self.search.clear()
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

    def filter_flows(self, text):
        first = None
        for row in range(self.names.count()):
            item = self.names.item(row)
            hidden = text.casefold() not in item.text().casefold()
            item.setHidden(hidden)
            if not hidden and first is None:
                first = item
        if not self.names.currentItem() or self.names.currentItem().isHidden():
            self.names.setCurrentItem(first)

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
        self.logs.clear()
        self.summary.clear()
        with QSignalBlocker(self.interval):
            self.interval.setValue(self.flow.interval if self.flow else 0)
        self.render()

    def flow_menu(self, point):
        item = self.names.itemAt(point)
        if not item:
            return
        self.names.setCurrentItem(item)
        menu = QMenu(self)
        for label in ("重命名", "复制", "删除"):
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
            if verb == "新增":
                name = next(f"流程 {n:02d}" for n in range(1, len(names) + 2) if f"流程 {n:02d}" not in names)
            if verb == "复制":
                name += " 副本"
            edit = QLineEdit(name)
            edit.setMaxLength(80)
            edit.selectAll()
        box.addWidget(edit)
        save = QPushButton("保存")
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
                    break
                continue
            name = edit.text().strip()
            if not name or (name in names and not (verb == "重命名" and name == self.flow.name)):
                QMessageBox.warning(dialog, "流程名称", "名称为空或已存在")
                continue
            flow = Flow(name) if verb == "新增" else replace(self.flow, name=name)
            try:
                key = self.store.save(flow, self.key if verb == "重命名" else None)
            except DatabaseError as error:
                QMessageBox.warning(self, "保存失败", str(error))
                continue
            self.load_list(key)
            break
        dialog.deleteLater()

    def change_interval(self, value):
        self.flow.interval = value
        self.save_timer.start()

    def flush(self):
        if not self.save_timer.isActive() and not self.save_failed:
            return True
        return self.commit()

    def commit(self):
        self.save_timer.stop()
        try:
            self.store.save(self.flow, self.key)
            self.save_failed = False
            return True
        except DatabaseError as error:
            self.save_failed = True
            QMessageBox.warning(self, "保存失败", str(error))
            return False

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
                    item.setSizeHint(0, QSize(0, 43))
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
        self.count.setText(str(len(self.steps)))
        if not self.flow:
            return
        with QSignalBlocker(self.tree):
            for index, (step, active) in enumerate(walk(self.flow.steps), 1):
                item = self.items[step.id]
                item.setText(0, f"{index:02d}    {step.name or NODES[step.kind].title}")
                item.setToolTip(0, step.note or NODES[step.kind].title)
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

    def add_step(self, kind, position="append"):
        step = Step.new(kind)
        current = self.current_step()
        if position == "append" or not current:
            self.flow.steps.append(step)
        elif position == "child":
            current.children.append(step)
        else:
            group = self.siblings()
            group.insert(group.index(current) + int(position == "after"), step)
        self.commit()
        self.render(step.id)

    def duplicate_step(self):
        current = self.current_step()
        group = self.siblings()
        copy = current.duplicate()
        group.insert(group.index(current) + 1, copy)
        self.commit()
        self.render(copy.id)

    def delete_step(self):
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
        for kind, node in NODES.items():
            action = menu.addAction(icon(node.icon), node.title)
            action.triggered.connect(lambda checked=False, k=kind: self.add_step(k, position))

    def add_menu(self):
        menu = QMenu(self)
        self.node_actions(menu, "append")
        menu.exec(self.add.mapToGlobal(self.add.rect().bottomLeft()))
        menu.deleteLater()

    def step_menu(self, point):
        item = self.tree.itemAt(point)
        if not item or self.phase:
            return
        self.tree.setCurrentItem(item)
        step = self.current_step()
        menu = QMenu(self)
        start = menu.addAction("从此处运行")
        start.setEnabled(self.run_button.isEnabled())
        start.triggered.connect(lambda: self.start(step.id))
        menu.addSeparator()
        for label, pos in (("向前插入", "before"), ("向后插入", "after"), ("添加子步骤", "child")):
            self.node_actions(menu.addMenu(label), pos)
        menu.addAction("复制", self.duplicate_step)
        menu.addAction("禁用" if step.enabled else "启用",
                       lambda: item.setCheckState(0, Qt.CheckState.Unchecked if step.enabled else Qt.CheckState.Checked))
        menu.addAction("删除", self.delete_step)
        menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()

    def show_parameters(self):
        step = self.current_step()
        panel = QWidget()
        panel.setObjectName("paramBody")
        form = QFormLayout(panel)
        form.setContentsMargins(12, 12, 12, 12)
        form.setVerticalSpacing(10)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.params.setWidget(panel)
        self.copy_step.setEnabled(bool(step))
        self.remove_step.setEnabled(bool(step))
        if not step:
            return
        node = NODES[step.kind]
        form.addRow(QLabel(node.title, objectName="fieldLabel"))
        self.name_edit = QLineEdit(step.name)
        self.name_edit.setMaxLength(80)
        form.addRow("名称", self.name_edit)
        fields = {}
        for key, param in node.inputs.items():
            edit = QLineEdit(step.inputs[key])
            edit.setToolTip("支持 {{变量名}}")
            edit.setObjectName("input_" + key)
            form.addRow(QLabel(param.label, objectName="muted"))
            form.addRow(edit)
            fields[key] = edit
        output = QLineEdit(step.output)
        output.setToolTip("输出变量名")
        form.addRow("输出", output)
        timeout = duration(1)
        timeout.setValue(step.timeout)
        form.addRow("超时", timeout)
        failure = combo()
        failure.addItem("停止流程", "stop")
        failure.addItem("继续执行", "continue")
        failure.setCurrentIndex(failure.findData(step.on_error))
        form.addRow("失败时", failure)
        note = QLineEdit(step.note)
        form.addRow("备注", note)
        message = QLabel(objectName="invalid")
        message.setWordWrap(True)
        form.addRow(message)

        def validate():
            try:
                step.parameters()
                message.clear()
            except ValueError as error:
                message.setText(str(error))

        def changed():
            step.name = self.name_edit.text().strip() or node.title
            step.inputs = {k: field.text() for k, field in fields.items()}
            step.output = output.text().strip()
            step.timeout = timeout.value()
            step.on_error = failure.currentData()
            step.note = note.text()
            validate()
            self.renumber()
            self.save_timer.start()

        for field in (self.name_edit, *fields.values(), output, note):
            field.textChanged.connect(changed)
        timeout.valueChanged.connect(changed)
        failure.currentIndexChanged.connect(changed)
        validate()

    def sync_environments(self):
        previous = self.env.currentData()
        with QSignalBlocker(self.env):
            self.env.clear()
            for env in self.main.environments.values():
                self.env.addItem(f"{env.name} · {env.number}", env.id)
            self.env.setCurrentIndex(max(0, self.env.findData(previous)))
        if self.env.currentData() != previous:
            self.env_changed()

    def env_changed(self):
        env = self.main.environments.get(self.env.currentData())
        if env:
            self.mode.setCurrentIndex(int(env.headless))
        self.refresh_controls()

    def refresh_controls(self):
        busy = bool(self.phase)
        available = self.main.browser_available()
        env = self.main.environments.get(self.env.currentData())
        idle = env and self.main.state(env) in ("stopped", "exited")
        can_start = bool(self.steps and idle and not busy and available)
        self.sidebar.setEnabled(not busy)
        self.env.setEnabled(not busy)
        self.mode.setEnabled(not busy)
        for widget in (self.interval, self.add, self.variables, self.inspector):
            widget.setEnabled(bool(self.flow) and not busy)
        self.tree.setDragEnabled(not busy)
        self.tree.setAcceptDrops(not busy)
        self.run_button.setEnabled(can_start)
        self.run_button.setToolTip("请先停止当前环境" if not available and not busy else "运行")
        self.single_button.setEnabled(can_start or self.phase == "已暂停")
        paused = self.phase == "已暂停"
        self.pause_button.setEnabled(self.phase in ("运行中", "已暂停"))
        self.pause_button.setText("继续" if paused else "暂停")
        self.pause_button.setIcon(icon("play" if paused else "pause"))
        self.stop_button.setEnabled(busy and self.phase != "停止中")

    def start(self, start=None, single=False):
        if not self.run_button.isEnabled() or not self.flush():
            return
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
        env = replace(self.main.environments[self.env.currentData()], headless=bool(self.mode.currentIndex()))
        self.phase = "启动中"
        self.fold_open()
        self.main.browser_changed(env.id, "workflow", None)
        with QSignalBlocker(self.tree):
            for step, active in plan:
                item = self.items[step.id]
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                self.set_status(item, "等待中" if active else "跳过")
        self.progress(RunEvent("启动中", f"{self.flow.name} · {env.name} · {mode_name(env.headless)}"))
        self.main.worker.start_flow(env, deepcopy(self.flow), start, single)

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
        self.phase = "停止中"
        self.summary.setText(self.phase)
        self.refresh_controls()
        self.control("stop")

    def progress(self, event):
        if event.step_id:
            item = self.items[event.step_id]
            with QSignalBlocker(self.tree):
                self.set_status(item, event.state)
            if event.state == "执行中":
                parent = item.parent()
                while parent:
                    parent.setExpanded(True)
                    parent = parent.parent()
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
        elif self.phase != "停止中" and event.state in ("运行中", "已暂停"):
            self.phase = event.state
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
        self.refresh_controls()
