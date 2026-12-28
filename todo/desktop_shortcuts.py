"""Editable, window-scoped keyboard shortcuts for the Windows workspace."""

import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QSaveFile, Qt, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)


COMMANDS = {
    "save": ("保存 / 确认", "Ctrl+S"),
    "new": ("新增任务", "Ctrl+N"),
    "keep": ("仅加入任务列表", "Ctrl+1"),
    "activate": ("新增后立即执行", "Ctrl+2"),
    "progress": ("补充进展 / 信息", "Ctrl+E"),
    "switch": ("选择任务切换", "Ctrl+K"),
    "interrupt": ("中断当前任务", "Ctrl+Shift+I"),
    "resume": ("恢复上一项", "Ctrl+R"),
    "finish": ("完成当前任务", "Ctrl+Shift+F"),
    "report": ("打开今日日报", "Ctrl+Shift+D"),
    "pdf": ("日报导出 PDF", "Ctrl+Shift+S"),
}
DEFAULTS = {key: value for key, (_, value) in COMMANDS.items()}
SETTINGS_KEY = "Ctrl+,"
SAVE_ALIASES = ("Ctrl+Return", "Ctrl+Enter", "Ctrl+Num+Enter")
RESERVED = {
    SETTINGS_KEY, *SAVE_ALIASES, "Alt+F4", "Ctrl+A", "Ctrl+C", "Ctrl+X", "Ctrl+V", "Ctrl+Z",
    "Ctrl+Y", "Ctrl+Shift+Z", "Ctrl+Backspace", "Ctrl+Delete", "Ctrl+Insert", "Ctrl+Tab",
}


def validate_keys(keys: dict[str, str]) -> None:
    used = {}
    for command, (title, _) in COMMANDS.items():
        value = keys[command]
        sequence = QKeySequence(value) if isinstance(value, str) else QKeySequence()
        canonical = sequence.toString()
        if sequence.count() != 1 or not canonical:
            raise ValueError(f"请为「{title}」输入一组快捷键")
        key = sequence[0].key()
        modifiers = sequence[0].keyboardModifiers()
        if not (Qt.Key.Key_F1 <= key <= Qt.Key.Key_F24 or
                modifiers & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            raise ValueError(f"「{title}」请使用 Ctrl、Alt 组合键或 F1 至 F24")
        if canonical in RESERVED or key in (
            Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_Escape, Qt.Key.Key_unknown,
            Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta,
        ):
            raise ValueError(f"{value} 是保留按键，请更换")
        if canonical in used:
            raise ValueError(f"「{title}」与「{used[canonical]}」重复，请更换快捷键")
        used[canonical] = title


class Shortcuts(QObject):
    changed = Signal()

    def __init__(self, task_file: Path):
        super().__init__()
        self.path = task_file.with_name(task_file.name + ".shortcuts.json")
        self.keys = DEFAULTS.copy()
        self.load_error = False
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError
            keys = {key: saved.get(key, value) for key, value in DEFAULTS.items()}
            validate_keys(keys)
            self.keys = keys
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            self.load_error = True

    def apply(self, keys: dict[str, str]):
        validate_keys(keys)
        data = json.dumps(keys, indent=2).encode("utf-8")
        file = QSaveFile(str(self.path))
        if not file.open(QIODevice.OpenModeFlag.WriteOnly) or file.write(data) != len(data) or not file.commit():
            raise OSError(file.errorString())
        self.keys = keys.copy()
        self.load_error = False
        self.changed.emit()

    def bind(self, owner, command, callback, *, button=None, hint=None):
        binding = CommandShortcut(owner, self, command, button, hint)
        binding.activated.connect(callback)

    def bind_save(self, dialog, actions):
        hint = QLabel()
        hint.setProperty("role", "muted")
        actions.addWidget(hint)
        self.bind(dialog, "save", dialog.save.click, button=dialog.save, hint=hint)


class CommandShortcut(QShortcut):
    def __init__(self, owner, settings, command, button, hint):
        super().__init__(owner)
        self.setAutoRepeat(False)
        self.settings = settings
        self.command = command
        self.button = button
        self.hint = hint
        self.description = (button.toolTip() or button.text()) if button else ""
        self.refresh()
        settings.changed.connect(self.refresh)

    @Slot()
    def refresh(self):
        value = self.settings.keys[self.command]
        sequences = [QKeySequence(value)]
        if self.command == "save":
            sequences.extend(QKeySequence(key) for key in SAVE_ALIASES)
        self.setKeys(sequences)
        if self.button:
            self.button.setToolTip(f"{self.description}（{value}）")
        if self.hint:
            self.hint.setText(f"{value} / Ctrl+Enter")


class ShortcutDialog(QDialog):
    def __init__(self, owner, settings: Shortcuts):
        super().__init__(owner)
        self.settings = settings
        self.setWindowTitle("快捷键设置")
        self.setMinimumWidth(400)
        content = QVBoxLayout(self)
        content.setContentsMargins(20, 16, 20, 16)
        content.setSpacing(10)
        intro = QLabel("选中一项后按下组合键，仅在 TodoList 内生效。")
        intro.setWordWrap(True)
        content.addWidget(intro)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        fields = QWidget()
        fields.setObjectName("workspace")
        form = QFormLayout(fields)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(5)
        scroll.setWidget(fields)
        content.addWidget(scroll, 1)
        self.editors = {}
        for command, (title, _) in COMMANDS.items():
            editor = QKeySequenceEdit(QKeySequence(settings.keys[command]))
            editor.setAccessibleName(title)
            editor.setMaximumSequenceLength(1)
            editor.keySequenceChanged.connect(self.check)
            editor.editingFinished.connect(self.finish_recording)
            form.addRow(title, editor)
            self.editors[command] = editor
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        content.addWidget(self.status)
        actions = QHBoxLayout()
        content.addLayout(actions)
        reset = QPushButton("恢复默认")
        reset.setProperty("kind", "quiet")
        reset.clicked.connect(self.reset)
        actions.addWidget(reset)
        actions.addStretch()
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.save = QPushButton("保存")
        self.save.setProperty("kind", "primary")
        self.save.setDefault(True)
        self.save.clicked.connect(self.accept)
        actions.addWidget(self.save)
        self.save.setFocus()
        self.check()
        settings.bind(self, "save", self.save.click, button=self.save)
        available = owner.screen().availableGeometry()
        self.resize(min(440, available.width() - 24), min(fields.sizeHint().height() + 140, available.height() - 64))

    def values(self):
        return {key: editor.keySequence().toString() for key, editor in self.editors.items()}

    def finish_recording(self):
        if self.sender().hasFocus() and self.save.isEnabled():
            self.save.setFocus()

    def check(self):
        try:
            validate_keys(self.values())
        except ValueError as error:
            self.status.setText(str(error))
            self.save.setEnabled(False)
        else:
            self.status.setText("Ctrl+Enter 始终可保存。Ctrl+, 打开快捷键设置。")
            self.save.setEnabled(True)

    def reset(self):
        for key, editor in self.editors.items():
            editor.setKeySequence(QKeySequence(DEFAULTS[key]))

    def accept(self):
        try:
            self.settings.apply(self.values())
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        super().accept()
