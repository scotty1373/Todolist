"""Top-edge presentation of the desktop task panel."""

import sys

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QApplication, QFrame, QWidget

from .desktop_style import ACCENT, MUTED, RESUME, TEXT


if sys.platform == "win32":
    from ctypes import WinDLL, c_int, c_short

    _get_async_key_state = WinDLL("user32").GetAsyncKeyState
    _get_async_key_state.argtypes = (c_int,)
    _get_async_key_state.restype = c_short
else:
    _get_async_key_state = None


def mouse_buttons_down():
    # A click-through window can miss releases, leaving Qt's button state stale.
    if _get_async_key_state is not None:
        return any(_get_async_key_state(key) < 0 for key in (0x01, 0x02, 0x04, 0x05, 0x06))
    return bool(QApplication.mouseButtons())


class DockablePanel(QWidget):
    """Keep a click-through handle when closed and fade the full-size panel in place."""

    BAR_HEIGHT = 39
    PANEL_WIDTH = 400
    HANDLE_WIDTH = 104
    HANDLE_HEIGHT = 4
    FADE_OPACITY = 0.16

    def __init__(self, board):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.board = board
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.panel = QFrame(self)
        self.panel.setObjectName("overlay")
        self.header = QWidget(self)
        self.header.setCursor(Qt.CursorShape.SizeHorCursor)
        self.header.setToolTip("按住任务标题，可沿屏幕顶部左右拖动")
        self.docked = board.dock_action.isChecked()
        self.dock_position = max(0.0, min(1.0, board.preferences.value("dockPosition", 0.5, type=float)))
        self.drag_offset = None
        self.free_position = None
        self.area = board.screen().availableGeometry()
        self.expanded = False
        self.title = ""
        self.elapsed = ""
        self.running = False
        self.pending = 0
        self.animation = QPropertyAnimation(self, b"windowOpacity", self)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation.finished.connect(self.finish_fade)
        self.collapse_timer = QTimer(self)
        self.collapse_timer.setSingleShot(True)
        self.collapse_timer.setInterval(420)
        self.collapse_timer.timeout.connect(self.collapse_if_idle)
        # The click-through handle receives no mouse enter/leave events.
        self.edge_timer = QTimer(self)
        self.edge_timer.setInterval(60)
        self.edge_timer.timeout.connect(self.check_edge)
        self.edge_hover = QTimer(self)
        self.edge_hover.setSingleShot(True)
        self.edge_hover.setInterval(340)
        self.edge_hover.timeout.connect(self.open_from_edge)

    def handle_rect(self):
        return QRect(self.dock_left(self.HANDLE_WIDTH), self.area.top(), self.HANDLE_WIDTH, self.HANDLE_HEIGHT)

    def panel_width(self):
        return min(self.PANEL_WIDTH, self.area.width() - 8)

    def dock_left(self, width):
        panel_width = self.panel_width()
        travel = self.area.width() - panel_width
        return self.area.left() + round(travel * self.dock_position) + (panel_width - width) // 2

    def watch_edge(self):
        if self.docked and self.isVisible():
            # The native window handle only exists after the first show.
            self.set_click_through(not self.showing_panel())
            self.edge_timer.start()
            self.check_edge()

    def check_edge(self):
        if not self.docked or not self.isVisible():
            return
        if self.drag_offset is not None and not mouse_buttons_down():
            self.end_dock_drag()
        if self.showing_panel():
            return
        if self.handle_rect().contains(QCursor.pos()) and not mouse_buttons_down():
            if not self.edge_hover.isActive():
                self.edge_hover.start()
        else:
            self.edge_hover.stop()

    def open_from_edge(self):
        if (self.docked and self.isVisible() and self.handle_rect().contains(QCursor.pos())
                and not mouse_buttons_down()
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
            if self.docked and self.showing_panel():
                self.update(0, 0, self.width(), self.BAR_HEIGHT)
        if self.isVisible() and self.area != self.screen().availableGeometry():
            self.area = self.screen().availableGeometry()
            self.layout_panel()

    def present(self, automatic):
        screen = None if self.docked or self.free_position is None else QApplication.screenAt(self.free_position)
        self.area = (screen or self.board.screen()).availableGeometry()
        reset = not self.isVisible() or automatic
        if reset:
            self.end_dock_drag()
            self.animation.stop()
            self.collapse_timer.stop()
            self.edge_hover.stop()
            self.expanded = False
        self.layout_panel()
        if reset:
            self.setWindowOpacity(1.0)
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
        self.end_dock_drag()
        self.animation.stop()
        self.collapse_timer.stop()
        self.stop_watching_edge()
        self.docked = docked
        self.expanded = False
        self.layout_panel()
        self.setWindowOpacity(1.0)
        self.watch_edge()
        self.update()

    def showing_panel(self):
        return self.expanded or self.animation.state() == QAbstractAnimation.State.Running

    def layout_panel(self):
        if self.docked and not self.showing_panel():
            self.set_click_through(True)
            self.panel.hide()
            self.header.hide()
            self.setGeometry(self.handle_rect())
            self.update()
            return
        area = self.area
        width = self.panel_width()
        height = self.panel.sizeHint().height()
        if self.docked:
            self.setGeometry(self.dock_left(width), area.top(), width, self.BAR_HEIGHT + height + 2)
            self.panel.setGeometry(2, self.BAR_HEIGHT, width - 4, height)
            self.panel.show()
            self.header.setGeometry(0, 0, width, self.BAR_HEIGHT)
            self.header.show()
            self.set_click_through(False)
        else:
            self.header.hide()
            self.panel.setGeometry(3, 3, width - 6, height)
            self.panel.show()
            pos = self.free_position
            x = pos.x() if pos else area.right() - width - 24
            y = pos.y() if pos else area.top() + 36
            self.setGeometry(max(area.left(), min(x, area.right() + 1 - width)),
                             max(area.top(), min(y, area.bottom() - height - 5)), width, height + 6)
            self.free_position = self.pos()
        self.update()

    def mousePressEvent(self, event):
        if (event.button() == Qt.MouseButton.LeftButton and self.docked and self.showing_panel()
                and self.header.geometry().contains(event.position().toPoint())):
            self.reveal(immediate=True)
            self.drag_offset = event.globalPosition().toPoint().x() - self.x()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            left = event.globalPosition().toPoint().x() - self.drag_offset - self.area.left()
            travel = self.area.width() - self.panel_width()
            self.dock_position = max(0.0, min(1.0, left / travel))
            self.move(self.dock_left(self.width()), self.area.top())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.drag_offset is not None:
            self.end_dock_drag()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def end_dock_drag(self):
        if self.drag_offset is not None:
            self.drag_offset = None
            self.board.preferences.setValue("dockPosition", self.dock_position)
            self.board.preferences.sync()
            self.collapse_timer.start()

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
            self.layout_panel()
            self.setWindowOpacity(1.0)
        else:
            self.animate(True)

    def animate(self, expand):
        if self.expanded == expand:
            return
        start = self.windowOpacity() if self.showing_panel() else self.FADE_OPACITY
        self.expanded = expand
        self.animation.stop()
        if expand:
            self.setWindowOpacity(start)
            self.layout_panel()
        self.animation.setDuration(150 if expand else 120)
        self.animation.setStartValue(start)
        self.animation.setEndValue(1.0 if expand else self.FADE_OPACITY)
        self.animation.start()

    def finish_fade(self):
        if not self.expanded:
            self.layout_panel()
            self.setWindowOpacity(1.0)

    def enterEvent(self, event):
        if self.showing_panel():
            self.reveal()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self.docked and self.expanded:
            self.collapse_timer.start()
        super().leaveEvent(event)

    def collapse_if_idle(self):
        if not self.docked or not self.isVisible() or self.geometry().contains(QCursor.pos()):
            return
        if (QApplication.activeModalWidget() or QApplication.activePopupWidget()
                or self.board.resume_prompt or mouse_buttons_down()):
            self.collapse_timer.start()
            return
        self.animate(False)

    def hideEvent(self, event):
        self.end_dock_drag()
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
        if not self.showing_panel():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#c58236" if self.pending else "#299276"))
            painter.drawRoundedRect(QRectF(0, -self.height(), width, 2 * self.height()), 4, 4)
            return
        height = self.BAR_HEIGHT
        header = QLinearGradient(0, 0, 0, height)
        header.setColorAt(0, QColor("#e2eee7"))
        header.setColorAt(1, QColor("#f2f7ef"))
        painter.setPen(QPen(QColor("#c6d7cd"), 1))
        painter.setBrush(header)
        painter.drawRoundedRect(QRectF(0.5, -16, width - 1, self.height() + 15.5), 16, 16)

        mid = height / 2
        color = ACCENT if self.running else (RESUME if self.pending else MUTED)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(18, mid), 4, 4)
        painter.setPen(QPen(QColor(MUTED), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPolyline([QPointF(width - 22, mid + 2), QPointF(width - 18, mid - 2),
                              QPointF(width - 14, mid + 2)])
        right = width - 33
        if self.running:
            clock = QFont("Consolas")
            clock.setPixelSize(15)
            clock.setWeight(QFont.Weight.DemiBold)
            painter.setFont(clock)
            clock_width = QFontMetrics(clock).horizontalAdvance(self.elapsed) + 2
            painter.setPen(QColor(ACCENT))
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
            painter.setBrush(QColor("#f4e6d1"))
            painter.drawRoundedRect(box, 9, 9)
            painter.setPen(QColor(RESUME))
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, count)
            right -= badge + 8
        painter.setPen(QColor(TEXT))
        room = max(0, right - 31)
        text = QFontMetrics(font).elidedText(" ".join(self.title.splitlines()), Qt.TextElideMode.ElideRight, room)
        painter.drawText(QRectF(31, 0, room, height), Qt.AlignmentFlag.AlignVCenter, text)
