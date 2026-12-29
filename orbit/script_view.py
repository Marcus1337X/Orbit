import asyncio
from sqlite3 import IntegrityError
from uuid import uuid4

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QVBoxLayout

from .flow_view import button, combo, duration
from .keyboard import run_script
from .window import TitleBar


class Scripts(QDialog):
    logged = Signal(str)
    completed = Signal(str)

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.store = view.store
        self.task = None
        self.setWindowTitle("Python 脚本")
        self.setFixedSize(620, 530)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(TitleBar(self, "code-xml"))
        body = QVBoxLayout()
        body.setContentsMargins(12, 6, 12, 12)
        layout.addLayout(body)
        row = QHBoxLayout()
        body.addLayout(row)
        self.list = combo()
        row.addWidget(self.list, 1)
        for title, glyph, callback, tip in (
            ("新增", "plus", lambda: self.new(False), "新建脚本。用 main() 返回需要输入的内容。"),
            ("复制", "copy", lambda: self.new(True), "复制当前代码，创建独立脚本。"),
            ("删除", "trash-2", self.delete, "删除后引用它的步骤需要重新选择脚本。"),
        ):
            control = button(title, glyph, callback)
            control.setToolTip(tip)
            row.addWidget(control)
        self.name = QLineEdit()
        self.name.setPlaceholderText("脚本名称")
        body.addWidget(self.name)
        self.code = QPlainTextEdit()
        self.code.setTabStopDistance(self.code.fontMetrics().horizontalAdvance(" ") * 4)
        self.code.setToolTip("main() 返回输入内容，print() 只写入调试日志。只运行可信代码。")
        body.addWidget(self.code)
        controls = QHBoxLayout()
        body.addLayout(controls)
        controls.addWidget(QLabel("超时"))
        self.timeout = duration(1)
        self.timeout.setValue(10000)
        controls.addWidget(self.timeout)
        controls.addStretch()
        self.test = button("测试", "play", self.execute)
        self.test.setToolTip("在独立进程中执行当前代码，超时自动终止。只运行可信脚本。")
        controls.addWidget(self.test)
        save = button("保存", "copy", self.save, primary=True)
        save.setToolTip("保存后，所有引用此脚本的流程都会使用新代码。")
        controls.addWidget(save)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setFixedHeight(94)
        body.addWidget(self.log)
        self.result = QLineEdit()
        self.result.setReadOnly(True)
        self.result.setPlaceholderText("返回值")
        body.addWidget(self.result)
        self.logged.connect(self.log.appendPlainText)
        self.completed.connect(self.finish)
        self.reload()
        self.list.currentIndexChanged.connect(self.select)

    def reload(self, key=None):
        self.library = self.store.scripts()
        self.list.blockSignals(True)
        self.list.clear()
        for uid, (name, _) in self.library.items():
            self.list.addItem(name, uid)
        self.list.setCurrentIndex(max(0, self.list.findData(key)))
        self.list.blockSignals(False)
        self.select()

    def select(self):
        key = self.list.currentData()
        if key:
            self.name.setText(self.library[key][0])
            self.code.setPlainText(self.library[key][1])
        else:
            self.new(False)

    def new(self, copy):
        self.list.blockSignals(True)
        self.list.setCurrentIndex(-1)
        self.list.blockSignals(False)
        self.name.setText(self.name.text() + " 副本" if copy else "")
        if not copy:
            self.code.setPlainText('def main():\n    print("测试")\n    return "Orbit"\n')
        self.name.setFocus()

    def save(self):
        key = self.list.currentData() or uuid4().hex
        name = self.name.text().strip()
        if not name:
            self.name.setFocus()
            return
        try:
            self.store.save_script(key, name, self.code.toPlainText())
        except IntegrityError:
            QMessageBox.warning(self, "保存失败", "脚本名称已存在")
            return
        self.reload(key)

    def delete(self):
        key = self.list.currentData()
        if key and self.view.main.confirm_action("删除", "删除所选脚本？", "脚本"):
            self.store.delete_script(key)
            self.reload()

    def execute(self):
        if self.task:
            self.task.cancel()
            return
        self.log.clear()
        self.result.clear()
        self.test.setText("停止")
        self.test.setToolTip("立即终止本次脚本测试。")
        self.task = asyncio.run_coroutine_threadsafe(
            self.run(self.code.toPlainText(), self.timeout.value()), self.view.main.worker.loop)

    async def run(self, code, timeout):
        result = ""
        try:
            async with asyncio.timeout(timeout / 1000):
                result = str(await run_script(code, self.logged.emit))
        except TimeoutError:
            self.logged.emit("运行超时")
        except asyncio.CancelledError:
            self.logged.emit("已停止")
        except Exception as error:
            self.logged.emit(str(error))
        finally:
            self.completed.emit(result)

    def finish(self, result):
        self.task = None
        self.result.setText(result)
        self.test.setText("测试")
        self.test.setToolTip("在独立进程中执行当前代码。只运行可信脚本。")

    def reject(self):
        if self.task:
            self.task.cancel()
            self.completed.connect(super().reject)
        else:
            super().reject()
