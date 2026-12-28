"""Top-edge presentation of the desktop task panel."""

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QWidget


class DockablePanel(QWidget):
    """Resize the native window as it opens, so a closed panel doesn't intercept clicks."""

    BAR_HEIGHT = 32
    BAR_WIDTH = 272
    PANEL_WIDTH = 400
    HANDLE_WIDTH = 104
    HANDLE_HEIGHT = 4
    PANEL_OFFSET = 48

    def __init__(self, board):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.board = board
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.panel = QFrame(self)
        self.panel.setObjectName("overlay")
        self.docked = board.dock_action.isChecked()
        self.free_position = None
        self.area = board.screen().availableGeometry()
        self.openness = 0.0
        self.expanded = False
        self.title = ""
        self.elapsed = ""
        self.running = False
        self.pending = 0
        self.animation = QVariantAnimation(self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.valueChanged.connect(self.layout_panel)
        self.collapse_timer = QTimer(self)
        self.collapse_timer.setSingleShot(True)
        self.collapse_timer.setInterval(420)
        self.collapse_timer.timeout.connect(self.collapse_if_idle)
        # The click-through handle receives no mouse enter/leave events.
        self.edge_timer = QTimer(self)
        self.edge_timer.setInterval(90)
        self.edge_timer.timeout.connect(self.check_edge)
        self.edge_hover = QTimer(self)
        self.edge_hover.setSingleShot(True)
        self.edge_hover.setInterval(380)
        self.edge_hover.timeout.connect(self.open_from_edge)

    def handle_rect(self):
        x = self.area.left() + (self.area.width() - self.HANDLE_WIDTH) // 2
        return QRect(x, self.area.top(), self.HANDLE_WIDTH, self.HANDLE_HEIGHT)

    def watch_edge(self):
        if self.docked and self.isVisible():
            # The native window handle only exists after the first show.
            self.set_click_through(not self.openness)
            self.edge_timer.start()
            self.check_edge()

    def check_edge(self):
        if not self.docked or not self.isVisible():
            return
        at_edge = self.handle_rect().contains(QCursor.pos())
        if self.openness or self.expanded:
            # Give the pointer time to cross the gap between the edge and the panel.
            if self.expanded and at_edge:
                self.collapse_timer.start()
            return
        if at_edge and not QApplication.mouseButtons():
            if not self.edge_hover.isActive():
                self.edge_hover.start()
        else:
            self.edge_hover.stop()

    def open_from_edge(self):
        if (self.docked and self.isVisible() and self.handle_rect().contains(QCursor.pos())
                and not QApplication.mouseButtons()
                and not QApplication.activeModalWidget() and not QApplication.activePopupWidget()):
            self.reveal()
            self.collapse_timer.start()

    def set_click_through(self, enabled):
        handle = self.windowHandle()
        flag = Qt.WindowType.WindowTransparentForInput
        if handle and bool(handle.flags() & flag) != enabled:
            handle.setFlag(flag, enabled)

    def stop_watching_edge(self):
        self.edge_timer.stop()
        self.edge_hover.stop()
        self.set_click_through(False)

    def set_summary(self, active, queue):
        self.running = active is not None
        self.pending = len(queue)
        self.title = active.name if active else (f"待恢复 · {queue[0].name}" if queue else "专注工作台")
        self.setAccessibleName(self.title)
        self.update()

    def set_elapsed(self, value):
        if self.elapsed != value:
            self.elapsed = value
            if self.docked and self.openness:
                self.update(0, 0, self.width(), self.BAR_HEIGHT + 8)
        if self.isVisible() and self.area != self.screen().availableGeometry():
            self.area = self.screen().availableGeometry()
            self.layout_panel()

    def present(self, automatic):
        screen = None if self.docked or self.free_position is None else QApplication.screenAt(self.free_position)
        self.area = (screen or self.board.screen()).availableGeometry()
        if not self.isVisible():
            self.expanded = False
            self.openness = 0.0
        self.layout_panel()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, automatic or self.docked)
        self.show()
        self.raise_()
        self.watch_edge()

    def set_docked(self, docked):
        if self.docked == docked:
            return
        if docked:
            self.free_position = self.pos()
            self.area = self.screen().availableGeometry()
        self.animation.stop()
        self.collapse_timer.stop()
        self.stop_watching_edge()
        self.docked = docked
        self.expanded = False
        self.openness = 0.0
        self.layout_panel()
        self.watch_edge()
        self.update()

    def layout_panel(self, openness=None):
        if openness is not None:
            self.openness = openness
        if self.docked and not self.openness:
            self.panel.hide()
            self.setGeometry(self.handle_rect())
            self.set_click_through(True)
            self.update()
            return
        area = self.area
        width = min(self.PANEL_WIDTH, area.width() - 8)
        height = self.panel.sizeHint().height()
        if self.docked:
            fraction = self.openness
            narrow = min(self.BAR_WIDTH, width)
            w = narrow + round((width - narrow) * fraction)
            top = self.BAR_HEIGHT + round(7 * fraction)
            h = top + round((height + 2) * fraction)
            self.panel.setGeometry((w - width) // 2 + 2, top, width - 4, height)
            self.panel.show()
            self.setGeometry(area.left() + (area.width() - w) // 2, area.top() + self.PANEL_OFFSET, w, h)
            self.set_click_through(False)
        else:
            self.panel.setGeometry(3, 3, width - 6, height)
            self.panel.show()
            pos = self.free_position
            x = pos.x() if pos else area.right() - width - 24
            y = pos.y() if pos else area.top() + 36
            self.setGeometry(max(area.left(), min(x, area.right() + 1 - width)),
                             max(area.top(), min(y, area.bottom() - height - 5)), width, height + 6)
            self.free_position = self.pos()
        self.update()

    def moveEvent(self, event):
        super().moveEvent(event)
        if not self.docked and self.isVisible():
            self.free_position = self.pos()
            self.area = self.screen().availableGeometry()

    def reveal(self, *, immediate=False):
        if not self.docked or not self.isVisible():
            return
        self.edge_hover.stop()
        self.collapse_timer.stop()
        if immediate:
            self.animation.stop()
            self.expanded = True
            self.layout_panel(1.0)
        else:
            self.animate(True)

    def animate(self, expand):
        if self.expanded == expand:
            return
        self.expanded = expand
        self.animation.stop()
        self.animation.setDuration(185 if expand else 155)
        self.animation.setStartValue(self.openness)
        self.animation.setEndValue(1.0 if expand else 0.0)
        self.animation.start()

    def enterEvent(self, event):
        if self.openness:
            self.reveal()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.docked and self.expanded:
            self.collapse_timer.start()
        super().leaveEvent(event)

    def collapse_if_idle(self):
        if not self.docked or not self.isVisible() or self.geometry().contains(QCursor.pos()):
            return
        if (self.handle_rect().contains(QCursor.pos()) or QApplication.activeModalWidget() or QApplication.activePopupWidget()
                or self.board.resume_prompt or QApplication.mouseButtons()):
            self.collapse_timer.start()
            return
        self.animate(False)

    def hideEvent(self, event):
        self.collapse_timer.stop()
        self.animation.stop()
        self.stop_watching_edge()
        if not self.docked:
            self.free_position = self.pos()
        super().hideEvent(event)

    def paintEvent(self, event):
        if not self.docked:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.width()
        if not self.openness:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#c58236" if self.pending else "#299276"))
            painter.drawRoundedRect(QRectF(0, -self.height(), width, 2 * self.height()), 4, 4)
            return
        height = self.BAR_HEIGHT + round(7 * self.openness)
        ink = QLinearGradient(0, 0, width, height)
        ink.setColorAt(0, QColor("#1c2725"))
        ink.setColorAt(1, QColor("#131818"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawRoundedRect(QRectF(0, -16, width, self.height() + 16), 16, 16)

        mid = height / 2
        color = "#7ee2b8" if self.running else ("#f4c384" if self.pending else "#a6b2ae")
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(18, mid), 4, 4)
        painter.setPen(QPen(QColor("#adbbb6"), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        dy = 2 - 4 * self.openness
        painter.drawPolyline([QPointF(width - 22, mid - dy), QPointF(width - 18, mid + dy),
                              QPointF(width - 14, mid - dy)])
        right = width - 33
        if self.running:
            clock = QFont("Consolas")
            clock.setPixelSize(15)
            clock.setWeight(QFont.Weight.DemiBold)
            painter.setFont(clock)
            clock_width = QFontMetrics(clock).horizontalAdvance(self.elapsed) + 2
            painter.setPen(QColor("#a4ebce"))
            painter.drawText(QRectF(right - clock_width, 0, clock_width, height),
                             Qt.AlignmentFlag.AlignCenter, self.elapsed)
            right -= clock_width + 10
        font = self.font()
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        if self.pending:
            count = str(self.pending)
            badge = max(20, QFontMetrics(font).horizontalAdvance(count) + 10)
            box = QRectF(right - badge, mid - 9, badge, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#493b29"))
            painter.drawRoundedRect(box, 9, 9)
            painter.setPen(QColor("#ffd19a"))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, count)
            right -= badge + 8
        painter.setPen(QColor("#f5f8f6"))
        room = max(0, right - 31)
        text = QFontMetrics(font).elidedText(" ".join(self.title.splitlines()), Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRectF(31, 0, room, height), Qt.AlignmentFlag.AlignVCenter, text)
