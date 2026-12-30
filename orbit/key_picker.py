from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from .keyboard import _keys, validate_key


_MODIFIERS = {"Control": "Ctrl", "Ctrl": "Ctrl", "Alt": "Alt", "Shift": "Shift",
              "Meta": "Win", "Win": "Win"}
_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
_ALIASES = {
    "Esc": "Escape", "PrtSc": "PrintScreen", "ScrLk": "ScrollLock",
    "Ins": "Insert", "Del": "Delete", "PgUp": "PageUp", "PgDn": "PageDown",
    "Caps": "CapsLock", "Num": "NumLock", "Menu": "ContextMenu",
}
_LABELS = {value: key for key, value in _ALIASES.items()}
_LABELS.update({"Enter": "Enter", "Space": "空格", "ArrowLeft": "←", "ArrowRight": "→",
                "ArrowUp": "↑", "ArrowDown": "↓", "NumpadAdd": "+", "NumpadSubtract": "-",
                "NumpadMultiply": "*", "NumpadDivide": "/", "NumpadDecimal": "."})


def _display_key(key):
    if len(key) == 1 and key.isascii() and key.isalpha():
        return key.upper()
    return _LABELS.get(key, key)


class KeyPicker(QDialog):
    def __init__(self, parent, value, combination):
        super().__init__(parent)
        self.combination = combination
        self.modifiers = set()
        self.main = ""
        self.selection = None
        self.keys = {}
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle("选择组合键" if combination else "选择单键")
        self.setObjectName("keyPicker")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._load(value)
        self._build()
        self._refresh()

    def _load(self, value):
        if not value:
            return
        try:
            keys = _keys(value)
        except ValueError:
            return
        keys = [_MODIFIERS.get(key, key) for key in keys]
        if self.combination and len(keys) > 1:
            self.modifiers.update(keys[:-1])
            self.main = keys[-1].upper() if len(keys[-1]) == 1 else keys[-1]
        elif not self.combination:
            self.main = keys[-1].upper() if len(keys[-1]) == 1 else keys[-1]
        elif keys:
            self.modifiers.update(keys if keys[0] in _MODIFIER_ORDER else ())

    def _build(self):
        self.setStyleSheet("""
            QDialog#keyPicker { background: #f1f4f8; color: #1f2937; }
            QFrame#keyCard { background: white; border: 1px solid #d9dfe8; border-radius: 16px; }
            QFrame#keyBoard { background: #f5f7fa; border: none; border-radius: 12px; }
            QLabel { color: #263445; }
            QLabel#keyPreview { background: white; border: 1px solid #d9dfe8;
                border-radius: 9px; padding: 9px 12px; font-size: 16px; }
            QLabel#keyHint { color: #66758a; font-size: 13px; }
            QPushButton#keyButton { color: #29384b; background: white;
                border: 1px solid #d9dfe8; border-radius: 7px; min-height: 37px;
                padding: 1px 0; font-size: 12px; }
            QPushButton#keyButton:hover { border-color: #94a3b8; background: #f8fafc; }
            QPushButton#keyButton:checked { color: white; border-color: #2563c9; background: #2563c9; }
            QPushButton#keyAction { color: #263445; background: white;
                border: 1px solid #d9dfe8; border-radius: 8px; min-height: 38px; padding: 0 14px; }
            QPushButton#keyAction[primary="true"] { color: white; background: #2563c9;
                border-color: #2563c9; }
            QPushButton#keyAction:disabled { color: #8994a3; background: #e8ecf0; }
        """)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 18)
        card = QFrame(objectName="keyCard")
        outer.addWidget(card)
        content = QVBoxLayout(card)
        content.setContentsMargins(18, 14, 18, 16)
        content.setSpacing(12)

        heading = QHBoxLayout()
        title = QLabel("选择组合键" if self.combination else "选择单键")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        heading.addWidget(title)
        heading.addStretch()
        cancel = QPushButton("取消", objectName="keyAction")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        heading.addWidget(cancel)
        content.addLayout(heading)

        self.preview = QLabel(objectName="keyPreview")
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        content.addWidget(self.preview)

        board = QFrame(objectName="keyBoard")
        grid = QGridLayout(board)
        grid.setContentsMargins(10, 10, 10, 10)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(5)
        for column in range(24):
            grid.setColumnStretch(column, 0 if column in (15, 19) else 1)
        grid.setColumnMinimumWidth(15, 6)
        grid.setColumnMinimumWidth(19, 6)
        self._put(grid, "Esc", "Escape", 0, 0)
        for index in range(12):
            self._put(grid, f"F{index + 1}", f"F{index + 1}", 0, 2 + index)
        for column, key in zip((16, 17, 18), ("PrintScreen", "ScrollLock", "Pause")):
            self._put(grid, _display_key(key), key, 0, column)

        top = ["`", *"1234567890", "-", "=", "Backspace"]
        for column, key in enumerate(top):
            span = 2 if key == "Backspace" else 1
            self._put(grid, "退格" if key == "Backspace" else key, key, 1, column, span)
        self._put(grid, "Ins", "Insert", 1, 16)
        self._put(grid, "Home", "Home", 1, 17)
        self._put(grid, "PgUp", "PageUp", 1, 18)
        for column, key in zip((20, 21, 22, 23), ("NumLock", "NumpadDivide", "NumpadMultiply", "NumpadSubtract")):
            self._put(grid, _display_key(key), key, 1, column)

        row = ["Tab", *"QWERTYUIOP", "[", "]", "\\"]
        for column, key in enumerate(row):
            span = 2 if key == "Tab" else 1
            self._put(grid, key, key, 2, column + int(column > 0), span)
        self._put(grid, "Del", "Delete", 2, 16)
        self._put(grid, "End", "End", 2, 17)
        self._put(grid, "PgDn", "PageDown", 2, 18)
        for column, key in zip((20, 21, 22), ("Numpad7", "Numpad8", "Numpad9")):
            self._put(grid, key.removeprefix("Numpad"), key, 2, column)
        self._put(grid, "+", "NumpadAdd", 2, 23, 1, 2)

        row = ["Caps", *"ASDFGHJKL", ";", "'", "Enter"]
        for column, key in enumerate(row):
            span = 2 if key in ("Caps", "Enter") else 1
            actual = _ALIASES.get(key, key)
            self._put(grid, key, actual, 3, column + int(column > 0), span)
        for column, key in zip((20, 21, 22), ("Numpad4", "Numpad5", "Numpad6")):
            self._put(grid, key.removeprefix("Numpad"), key, 3, column)

        row = ["Shift", *"ZXCVBNM", ",", ".", "/", "Shift"]
        for column, key in enumerate(row):
            span = 3 if column == 0 else 2 if column == 11 else 1
            self._put(grid, key, key, 4, column + 2 * int(column > 0), span)
        self._put(grid, "↑", "ArrowUp", 4, 17)
        for column, key in zip((20, 21, 22), ("Numpad1", "Numpad2", "Numpad3")):
            self._put(grid, key.removeprefix("Numpad"), key, 4, column)
        self._put(grid, "回车", "NumpadEnter", 4, 23, 1, 2)

        bottom = [("Ctrl", "Ctrl", 0, 1), ("Win", "Win", 1, 1), ("Alt", "Alt", 2, 1),
                  ("空格", "Space", 3, 6), ("Alt", "Alt", 9, 1), ("Win", "Win", 10, 1),
                  ("Menu", "ContextMenu", 11, 1), ("Ctrl", "Ctrl", 12, 3)]
        for caption, key, column, span in bottom:
            self._put(grid, caption, key, 5, column, span)
        self._put(grid, "←", "ArrowLeft", 5, 16)
        self._put(grid, "↓", "ArrowDown", 5, 17)
        self._put(grid, "→", "ArrowRight", 5, 18)
        self._put(grid, "0", "Numpad0", 5, 20, 2)
        self._put(grid, ".", "NumpadDecimal", 5, 22)
        content.addWidget(board)

        footer = QHBoxLayout()
        hint = "按顺序点选，再点一次取消选中" if self.combination else "点选一个按键即可完成"
        footer.addWidget(QLabel(hint, objectName="keyHint"))
        footer.addStretch()
        if self.combination:
            clear = QPushButton("清空", objectName="keyAction")
            clear.setAutoDefault(False)
            clear.clicked.connect(self._clear)
            footer.addWidget(clear)
            self.confirm = QPushButton("完成", objectName="keyAction")
            self.confirm.setAutoDefault(False)
            self.confirm.setProperty("primary", True)
            self.confirm.clicked.connect(self._accept)
            footer.addWidget(self.confirm)
        content.addLayout(footer)

        width = self.screen().availableGeometry().width()
        self.setFixedWidth(min(1720, max(920, int(width * .9)), width - 24))
        if width >= 1300 and self.screen().availableGeometry().height() >= 720:
            self.setStyleSheet(self.styleSheet() + """
                QPushButton#keyButton { font-size: 15px; min-height: 54px; }
            """)
        elif width < 1100:
            self.setStyleSheet(self.styleSheet() + """
                QPushButton#keyButton { font-size: 10px; min-height: 30px; }
            """)
            grid.setHorizontalSpacing(2)
            outer.setContentsMargins(6, 8, 6, 8)
            content.setContentsMargins(8, 10, 8, 10)
        self.adjustSize()
        self.setModal(True)
        self.setFocus()

    def _put(self, grid, caption, key, row, column, colspan=1, rowspan=1):
        button = QPushButton(caption, objectName="keyButton")
        button.setCheckable(True)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setMinimumWidth(0)
        button.setSizePolicy(button.sizePolicy().Policy.Ignored, button.sizePolicy().Policy.Expanding)
        button.setToolTip(key)
        button.clicked.connect(lambda checked=False, value=key: self._select(value))
        grid.addWidget(button, row, column, rowspan, colspan)
        self.keys[key] = self.keys.get(key, []) + [button]

    def _select(self, key):
        modifier = _MODIFIERS.get(key)
        if modifier:
            if not self.combination:
                self.selection = modifier
                self.accept()
                return
            if modifier in self.modifiers:
                self.modifiers.remove(modifier)
            else:
                self.modifiers.add(modifier)
        elif self.combination:
            self.main = "" if self.main == key else key
        else:
            self.selection = key
            self.accept()
            return
        self._refresh()

    def _clear(self):
        self.modifiers.clear()
        self.main = ""
        self._refresh()

    def _value(self):
        if not self.main:
            return ""
        prefix = [key for key in _MODIFIER_ORDER if key in self.modifiers]
        return "+".join([*prefix, self.main]) if prefix else self.main

    def _refresh(self):
        selected = set(self.modifiers)
        if self.main:
            selected.add(self.main)
        for key, buttons in self.keys.items():
            for button in buttons:
                button.setChecked(_MODIFIERS.get(key, key) in selected)
        if self.combination:
            pieces = [*sorted(self.modifiers, key=_MODIFIER_ORDER.index)]
            if self.main:
                pieces.append(_display_key(self.main))
            self.preview.setText("  +  ".join(pieces) if pieces else "请选择组合键")
            self.confirm.setEnabled(bool(self.main and self.modifiers))
        else:
            self.preview.setText(_display_key(self.main) if self.main else "请选择按键")

    def _accept(self):
        value = self._value()
        if value and self.modifiers:
            self.selection = validate_key(value)
            self.accept()

    def _physical_key(self, event):
        key = event.key()
        if key == Qt.Key.Key_Space:
            return "Space"
        special = {
            Qt.Key.Key_Return: "Enter", Qt.Key.Key_Enter: "Enter", Qt.Key.Key_Escape: "Escape",
            Qt.Key.Key_Tab: "Tab", Qt.Key.Key_Backtab: "Tab", Qt.Key.Key_Backspace: "Backspace", Qt.Key.Key_Delete: "Delete",
            Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home", Qt.Key.Key_End: "End",
            Qt.Key.Key_PageUp: "PageUp", Qt.Key.Key_PageDown: "PageDown",
            Qt.Key.Key_Left: "ArrowLeft", Qt.Key.Key_Right: "ArrowRight",
            Qt.Key.Key_Up: "ArrowUp", Qt.Key.Key_Down: "ArrowDown",
            Qt.Key.Key_CapsLock: "CapsLock", Qt.Key.Key_NumLock: "NumLock",
            Qt.Key.Key_ScrollLock: "ScrollLock", Qt.Key.Key_Print: "PrintScreen",
            Qt.Key.Key_Pause: "Pause", Qt.Key.Key_Menu: "ContextMenu",
        }
        for number in range(1, 25):
            if key == getattr(Qt.Key, f"Key_F{number}"):
                return f"F{number}"
        numpad = bool(event.modifiers() & Qt.KeyboardModifier.KeypadModifier)
        if numpad:
            if Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
                return f"Numpad{key - Qt.Key.Key_0}"
            special.update({
                Qt.Key.Key_Enter: "NumpadEnter", Qt.Key.Key_Plus: "NumpadAdd",
                Qt.Key.Key_Minus: "NumpadSubtract", Qt.Key.Key_Asterisk: "NumpadMultiply",
                Qt.Key.Key_Slash: "NumpadDivide", Qt.Key.Key_Period: "NumpadDecimal",
            })
        if key in special:
            return special[key]
        text = event.text()
        if len(text) == 1 and text.isascii() and text.isprintable():
            return text.upper() if text.isalpha() else text
        name = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)
        return name if name and len(name) == 1 and name.isascii() else ""

    def event(self, event):
        if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(event)
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if event.isAutoRepeat():
            return
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        modifier = {
            Qt.Key.Key_Control: "Ctrl", Qt.Key.Key_Alt: "Alt",
            Qt.Key.Key_Shift: "Shift", Qt.Key.Key_Meta: "Win",
        }.get(event.key())
        if modifier:
            if self.combination:
                self.modifiers.add(modifier)
                self._refresh()
            event.accept()
            return
        key = self._physical_key(event)
        if key:
            if self.combination:
                pressed = {modifier for flag, modifier in (
                    (Qt.KeyboardModifier.ControlModifier, "Ctrl"),
                    (Qt.KeyboardModifier.AltModifier, "Alt"),
                    (Qt.KeyboardModifier.ShiftModifier, "Shift"),
                    (Qt.KeyboardModifier.MetaModifier, "Win"),
                ) if event.modifiers() & flag}
                if pressed:
                    self.modifiers = pressed
                self.main = key
                self._refresh()
            else:
                self.selection = key
                self.accept()
            event.accept()
            return
        super().keyPressEvent(event)


def pick_key(parent, value: str, combination: bool) -> str | None:
    dialog = KeyPicker(parent, value, combination)
    dialog.exec()
    value = dialog.selection
    dialog.deleteLater()
    return value
