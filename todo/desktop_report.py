"""Editable daily report preview and local file export for the desktop app."""

from datetime import date
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, QStandardPaths, Qt
from PySide6.QtGui import QColor, QFont, QPageSize, QPdfWriter, QTextCursor, QTextDocument
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout,
)

from .desktop_style import ACCENT, MUTED, TEXT


def _write_pdf(output: QSaveFile, text: str) -> None:
    writer = QPdfWriter(output)
    writer.setTitle(text.partition("\n")[0])
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(144)
    document = QTextDocument()
    document.setDefaultFont(QApplication.font())
    document.setPlainText(text)
    block = document.begin()
    while block.isValid():
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        style = cursor.charFormat()
        title = block.blockNumber() == 0
        section = block.text() in ("任务与进展", "执行明细")
        if title or section:
            style.setFontPointSize(19 if title else 14)
            style.setFontWeight(QFont.Weight.Bold)
            style.setForeground(QColor(ACCENT))
        else:
            muted = block.blockNumber() == 1 or block.text().startswith("    ")
            style.setForeground(QColor(MUTED if muted else TEXT))
        cursor.mergeCharFormat(style)
        spacing = cursor.blockFormat()
        spacing.setBottomMargin(7 if title or section else 4)
        cursor.setBlockFormat(spacing)
        block = block.next()
    document.print_(writer)


def save_report(path: Path, text: str) -> None:
    suffix = path.suffix.lower()
    if suffix not in (".txt", ".pdf"):
        raise ValueError("请使用 .txt 或 .pdf 文件名")
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    try:
        if suffix == ".pdf":
            _write_pdf(output, text)
            if not output.pos():
                raise OSError("生成 PDF 失败")
        else:
            data = text.encode("utf-8")
            if output.write(data) != len(data):
                raise OSError(output.errorString())
    except Exception:
        output.cancelWriting()
        raise
    if not output.commit():
        raise OSError(output.errorString())


class DailyReportDialog(QDialog):
    def __init__(self, parent, day: date, report: str):
        super().__init__(parent)
        self.day = day
        self.setWindowTitle(f"工作日报 · {day.isoformat()}")
        screen = parent.screen().availableGeometry()
        self.resize(min(690, screen.width() - 40), min(620, screen.height() - 70))
        content = QVBoxLayout(self)
        content.setContentsMargins(20, 18, 20, 18)
        content.setSpacing(12)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setProperty("role", "muted")
        self.status.setWordWrap(True)
        content.addWidget(self.status)
        self.editor = QPlainTextEdit(report)
        self.editor.setAccessibleName("日报内容")
        content.addWidget(self.editor, 1)
        actions = QHBoxLayout()
        content.addLayout(actions)
        close = QPushButton("关闭")
        close.setProperty("kind", "quiet")
        close.clicked.connect(self.reject)
        actions.addWidget(close)
        actions.addStretch()
        self.copy = QPushButton("复制全文")
        self.copy.clicked.connect(self.copy_report)
        self.txt = QPushButton("保存 TXT")
        self.txt.clicked.connect(lambda: self.export("txt"))
        self.pdf = QPushButton("导出 PDF")
        self.pdf.setProperty("kind", "primary")
        self.pdf.clicked.connect(lambda: self.export("pdf"))
        parent.shortcuts.bind(self, "save", self.txt.click, button=self.txt)
        parent.shortcuts.bind(self, "pdf", self.pdf.click, button=self.pdf)
        self.txt.setText(f"保存 TXT  {parent.shortcuts.keys['save']}")
        self.pdf.setText(f"导出 PDF  {parent.shortcuts.keys['pdf']}")
        for action in (self.copy, self.txt, self.pdf):
            actions.addWidget(action)
        self.editor.textChanged.connect(self.update_actions)
        self.update_actions()

    def update_actions(self):
        self.status.setText("可在导出前编辑。此处修改仅用于本次日报。")
        enabled = bool(self.editor.toPlainText().strip())
        for action in (self.copy, self.txt, self.pdf):
            action.setEnabled(enabled)

    def copy_report(self):
        QApplication.clipboard().setText(self.editor.toPlainText())
        self.status.setText("日报已复制")

    def export(self, extension: str):
        folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        picker = QFileDialog(self, "保存工作日报", folder, f"{extension.upper()} (*.{extension})")
        picker.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        picker.setDefaultSuffix(extension)
        picker.selectFile(f"工作日报-{self.day.isoformat()}.{extension}")
        result = picker.exec()
        picker.deleteLater()
        if result != QDialog.DialogCode.Accepted:
            return
        path = Path(picker.selectedFiles()[0])
        try:
            if path.suffix.lower() != f".{extension}":
                raise ValueError(f"请将文件名后缀设为 .{extension}")
            save_report(path, self.editor.toPlainText())
        except (ValueError, OSError, RuntimeError) as error:
            QMessageBox.warning(self, "日报保存失败", str(error))
            return
        self.status.setText(f"已保存至 {path}")
