from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QSettings, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QSystemTrayIcon, QToolButton, QWidget

from todo.desktop import FloatingFocus, NewTaskDialog, SwitchDialog, TaskDesktop, TaskInfoDialog
from todo.desktop_report import DailyReportDialog, save_report
from todo.desktop_shortcuts import DEFAULTS, ShortcutDialog, Shortcuts
from todo.models import Task
from todo.storage import TaskStorage


class DesktopTrayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test", "-platform", "offscreen"])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.window = TaskDesktop(TaskStorage(Path(directory.name) / "tasks.json"))
        self.addCleanup(self.dispose_windows)
        self.tray_available = self.enterContext(patch.object(self.window, "tray_available", return_value=True))
        self.quit = self.enterContext(patch.object(self.app, "quit"))
        self.window.show()
        self.app.processEvents()

    def dispose_windows(self):
        # Drain Qt's deferred deletes on the GUI thread before threaded tests run.
        self.window.poller.stop()
        if self.window.floating:
            self.window.floating.deleteLater()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_close_keeps_top_handle_and_tray_click_restores_maximized(self):
        self.window.showMaximized()
        self.window.close()
        self.app.processEvents()
        self.assertTrue(self.window.minimized_to_tray)
        self.assertFalse(self.window.isVisible())
        overlay = self.window.floating
        self.assertTrue(overlay.isVisible())
        self.assertEqual(overlay.geometry(), overlay.handle_rect())
        self.assertTrue(overlay.windowHandle().flags() & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(self.window.poller.isActive())
        self.quit.assert_not_called()

        self.window.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.isMaximized())
        self.assertFalse(self.window.minimized_to_tray)
        self.assertFalse(overlay.isVisible())

    def test_close_and_restore_from_overlay_reuses_handle(self):
        self.window.close()
        overlay = self.window.floating
        for _ in range(2):
            self.assertTrue(overlay.isVisible())
            overlay.reveal(immediate=True)
            main = next(b for b in overlay.findChildren(QPushButton) if b.text() == "主窗口")
            main.click()
            self.assertTrue(self.window.isVisible())
            self.assertFalse(overlay.isVisible())
            self.window.close()
            self.assertIs(self.window.floating, overlay)
            self.assertEqual(overlay.geometry(), overlay.handle_rect())

    def test_minimize_keeps_overlay_and_tray_exit_quits(self):
        self.window.showMinimized()
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.floating.isVisible())
        self.quit.assert_not_called()
        menu = self.window.tray.contextMenu()
        next(action for action in menu.actions() if action.text() == "退出").trigger()
        self.quit.assert_called_once()
        self.assertFalse(self.window.poller.isActive())
        self.assertFalse(self.window.floating.isVisible())

    def test_top_bar_tracks_execution_and_collapses_to_its_own_hit_area(self):
        store = self.window.storage
        store.add_task(Task("A"), activate=True)
        store.add_task(Task("B"), activate=True)
        self.window.refresh(force=True)
        self.window.showMinimized()
        self.app.processEvents()
        overlay = self.window.floating
        area = overlay.screen().availableGeometry()
        self.assertTrue(overlay.docked)
        self.assertFalse(overlay.panel.isVisible())
        self.assertEqual(overlay.y(), area.top())
        self.assertLessEqual(abs(overlay.geometry().center().x() - area.center().x()), 1)
        self.assertEqual((overlay.title, overlay.pending), ("B", 1))
        self.assertEqual(overlay.elapsed, self.window.elapsed.text())
        compact = overlay.geometry()
        with patch.object(overlay, "layout_panel", wraps=overlay.layout_panel) as layout_panel:
            overlay.reveal()
            opened = overlay.geometry()
            QTest.qWait(230)
            self.assertEqual(overlay.geometry(), opened)
            layout_panel.assert_called_once()
        self.assertTrue(overlay.panel.isVisible())
        self.assertTrue(overlay.resume.isVisible())
        self.assertGreater(overlay.height(), compact.height())
        self.assertEqual(overlay.y(), compact.top())
        self.assertFalse(self.window.isVisible())
        with patch("todo.desktop_dock.QCursor.pos", return_value=area.bottomLeft()):
            overlay.collapse_if_idle()
            QTest.qWait(210)
        self.assertEqual(overlay.geometry(), compact)
        self.assertFalse(overlay.panel.isVisible())

    def test_docked_handle_passes_clicks_and_only_opens_after_hover(self):
        self.window.open_floating()
        overlay = self.window.floating
        edge = overlay.geometry().center()
        edge.setY(overlay.area.top() + 1)
        transparent = Qt.WindowType.WindowTransparentForInput
        with patch("todo.desktop_dock.QCursor.pos", return_value=edge) as cursor:
            self.assertTrue(overlay.edge_timer.isActive())
            self.assertEqual((overlay.width(), overlay.height()), (104, 4))
            self.assertTrue(overlay.windowHandle().flags() & transparent)
            overlay.check_edge()
            self.assertTrue(overlay.edge_hover.isActive())
            cursor.return_value = edge + QPoint(0, 16)
            overlay.check_edge()
            self.assertFalse(overlay.edge_hover.isActive())
            overlay.open_from_edge()
            self.assertFalse(overlay.expanded)
            cursor.return_value = edge
            QTest.qWait(760)
            self.assertTrue(overlay.panel.isVisible())
            self.assertEqual(overlay.y(), overlay.area.top())
            self.assertTrue(overlay.geometry().contains(edge))
            self.assertFalse(overlay.windowHandle().flags() & transparent)
            overlay.collapse_if_idle()
            self.assertTrue(overlay.expanded)
            cursor.return_value = overlay.area.bottomLeft()
            overlay.collapse_if_idle()
            QTest.qWait(220)
            self.assertTrue(overlay.windowHandle().flags() & transparent)
            self.assertEqual(overlay.geometry(), overlay.handle_rect())

    def test_handle_stops_watching_when_hidden_or_floating_and_restarts_on_dock(self):
        self.window.open_floating()
        overlay = self.window.floating
        transparent = Qt.WindowType.WindowTransparentForInput
        with patch("todo.desktop_dock.QCursor.pos", return_value=overlay.geometry().center()):
            overlay.check_edge()
            self.assertTrue(overlay.edge_hover.isActive())
            overlay.hide()
            self.assertFalse(overlay.edge_timer.isActive())
            self.assertFalse(overlay.edge_hover.isActive())
        self.window.open_floating()
        self.assertTrue(overlay.windowHandle().flags() & transparent)
        self.window.dock_action.trigger()
        self.assertFalse(overlay.docked)
        self.assertTrue(overlay.panel.isVisible())
        self.assertFalse(overlay.edge_timer.isActive())
        self.assertFalse(overlay.windowHandle().flags() & transparent)
        overlay.mode.click()
        self.assertTrue(overlay.edge_timer.isActive())
        self.assertTrue(overlay.windowHandle().flags() & transparent)

    def test_docked_hover_recovers_after_qt_misses_the_mouse_release(self):
        self.window.showMinimized()
        self.app.processEvents()
        self.assertFalse(self.window.isVisible())
        overlay = self.window.floating
        with patch("todo.desktop_dock.QCursor.pos", return_value=overlay.handle_rect().center()), \
                patch.object(QApplication, "mouseButtons", return_value=Qt.MouseButton.LeftButton), \
                patch("todo.desktop_dock._get_async_key_state", return_value=-32768) as native_state:
            overlay.check_edge()
            self.assertFalse(overlay.edge_hover.isActive())
            overlay.open_from_edge()
            self.assertFalse(overlay.expanded)

            native_state.return_value = 1  # A past press, with no button currently down.
            QTest.qWait(800)
            self.assertTrue(overlay.panel.isVisible())

            with patch("todo.desktop_dock.QCursor.pos", return_value=overlay.area.bottomLeft()):
                overlay.collapse_if_idle()
                QTest.qWait(220)
            self.assertEqual(overlay.geometry(), overlay.handle_rect())

    def test_top_bar_waits_for_popups_and_cancels_pending_collapse(self):
        self.window.open_floating()
        overlay = self.window.floating
        overlay.reveal(immediate=True)
        with patch("todo.desktop_dock.QCursor.pos", return_value=QPoint(-1, -1)):
            for name in ("activeModalWidget", "activePopupWidget"):
                with patch.object(QApplication, name, return_value=overlay):
                    overlay.collapse_if_idle()
                    self.assertTrue(overlay.expanded)
                    self.assertTrue(overlay.collapse_timer.isActive())
            overlay.reveal()
            self.assertFalse(overlay.collapse_timer.isActive())
            overlay.collapse_if_idle()
            QTest.qWait(50)
            overlay.reveal()
            QTest.qWait(220)
        self.assertTrue(overlay.expanded)
        self.assertEqual(overlay.windowOpacity(), 1.0)
        self.window.close()
        self.assertTrue(overlay.isVisible())
        self.assertEqual(overlay.geometry(), overlay.handle_rect())
        self.assertFalse(overlay.expanded)
        self.assertFalse(overlay.collapse_timer.isActive())

    def test_dock_choice_is_persisted_and_free_panel_can_move(self):
        self.window.open_floating()
        overlay = self.window.floating
        overlay.reveal(immediate=True)
        overlay.mode.click()
        self.assertFalse(overlay.docked)
        self.assertTrue(overlay.drag_bar.isVisible())
        settings = QSettings(self.window.preferences.fileName(), QSettings.Format.IniFormat)
        self.assertFalse(settings.value("dockAtTop", True, type=bool))
        overlay.move(42, 50)
        overlay.mode.click()
        self.assertTrue(self.window.dock_action.isChecked())
        self.assertTrue(settings.value("dockAtTop", False, type=bool))
        self.window.dock_action.trigger()
        self.assertEqual(overlay.pos(), QPoint(42, 50))

    def test_dragging_docked_title_moves_the_hover_handle_and_saves_position(self):
        self.window.open_floating()
        overlay = self.window.floating
        original_handle = overlay.handle_rect()
        overlay.reveal(immediate=True)
        header = overlay.header
        start = header.rect().center()
        left_button = Qt.MouseButton.LeftButton
        QTest.mousePress(header, left_button, pos=start)
        QTest.mouseMove(header, start + QPoint(120, 25))
        QTest.mouseRelease(header, left_button, pos=start)

        moved_handle = overlay.handle_rect()
        self.assertEqual(moved_handle.x(), original_handle.x() + 120)
        self.assertEqual(overlay.y(), overlay.area.top())
        with patch("todo.desktop_dock.QCursor.pos", return_value=overlay.area.bottomLeft()):
            overlay.collapse_if_idle()
            QTest.qWait(220)
        self.assertEqual(overlay.geometry(), moved_handle)
        settings = QSettings(self.window.preferences.fileName(), QSettings.Format.IniFormat)
        self.assertEqual(settings.value("dockPosition", 0.5, type=float), overlay.dock_position)
        restored = FloatingFocus(self.window)
        self.addCleanup(restored.deleteLater)
        self.assertEqual(restored.handle_rect(), moved_handle)

    def test_close_without_tray_keeps_taskbar_access(self):
        self.tray_available.return_value = False
        self.window.close()
        self.app.processEvents()
        self.assertFalse(self.window.minimized_to_tray)
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.isMinimized())
        self.assertTrue(self.window.floating.isVisible())
        self.quit.assert_not_called()
        self.window.show_main_window()
        self.assertFalse(self.window.floating.isVisible())

    def test_more_menu_exit_quits_even_with_tray_available(self):
        more = next(b for b in self.window.findChildren(QToolButton) if b.text() == "更多")
        next(action for action in more.menu().actions() if action.text() == "退出").trigger()
        self.quit.assert_called_once()
        self.assertFalse(self.window.isVisible())
        self.assertFalse(self.window.poller.isActive())

    def test_keyboard_progress_save_respects_newlines_and_hidden_drafts(self):
        self.window.storage.add_task(Task("任务"), activate=True)
        self.window.refresh(force=True)
        self.window.activateWindow()
        self.app.processEvents()
        ctrl = Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(self.window, Qt.Key.Key_E, ctrl)
        editor = self.window.note_input
        self.assertTrue(editor.hasFocus())
        QTest.keyClicks(editor, "line1")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QTest.keyClicks(editor, "line2")
        self.assertFalse(self.window.execution.notes)
        self.window.note_button.click()
        QTest.keyClick(self.window, Qt.Key.Key_S, ctrl)
        self.assertFalse(self.window.execution.notes)
        self.window.note_button.click()
        QTest.keyClick(editor, Qt.Key.Key_S, ctrl)
        self.assertEqual(self.window.execution.notes[0].text, "line1\nline2")
        self.assertFalse(self.window.progress_editor.isVisible())
        self.window.note_button.click()
        QTest.keyClicks(editor, "second")
        QTest.keyClick(editor, Qt.Key.Key_Return, ctrl)
        self.assertEqual(len(self.window.execution.notes), 2)

    def test_settings_rebind_and_persist_for_existing_overlay(self):
        self.window.storage.add_task(Task("任务"), activate=True)
        self.window.refresh(force=True)
        self.window.open_floating()
        overlay = self.window.floating
        ctrl = Qt.KeyboardModifier.ControlModifier
        settings = self.window.shortcuts
        dialog = ShortcutDialog(self.window, settings)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        editor = dialog.editors["save"]
        editor.setFocus()
        QTest.keyClick(editor, Qt.Key.Key_J, ctrl)
        self.assertEqual(dialog.values()["save"], "Ctrl+J")
        self.assertTrue(dialog.save.hasFocus())
        QTest.keyClick(dialog.save, Qt.Key.Key_S, ctrl)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(Shortcuts(self.window.storage.file_path).keys["save"], "Ctrl+J")
        self.assertEqual(self.window.save_note.text(), "保存进展")
        self.assertNotIn("Ctrl+J", self.window.save_note.toolTip())
        overlay.reveal(immediate=True)
        overlay.activateWindow()
        self.app.processEvents()
        QTest.keyClick(overlay, Qt.Key.Key_E, ctrl)
        self.assertTrue(overlay.quick_note.hasFocus())
        self.assertIsNone(self.app.activeModalWidget())
        overlay.quick_note.setPlainText("悬浮窗新增进展")
        QTest.keyClick(overlay.quick_note, Qt.Key.Key_S, ctrl)
        self.assertFalse(self.window.execution.notes)
        QTest.keyClick(overlay.quick_note, Qt.Key.Key_J, ctrl)
        self.assertEqual(self.window.execution.notes[0].text, "悬浮窗新增进展")

    def test_shortcut_keys_are_only_displayed_in_settings(self):
        self.window.storage.add_task(Task("任务"), activate=True)
        self.window.refresh(force=True)
        self.window.open_floating()
        overlay = self.window.floating
        current = self.window.execution.current_task
        create = NewTaskDialog(self.window, current)
        switch = SwitchDialog(self.window, current, "")
        info = TaskInfoDialog(overlay, self.window.execution, "")
        report = DailyReportDialog(overlay, date.today(), "日报")
        self.assertEqual((create.keep.text(), create.activate.text()), ("只加入任务列表", "切换到新任务"))
        self.assertEqual((report.txt.text(), report.pdf.text()), ("保存 TXT", "导出 PDF"))
        self.assertEqual(overlay.info.text(), "任务说明")
        for view in (self.window, overlay, create, switch, info, report):
            for widget in view.findChildren(QWidget):
                self.assertNotIn("Ctrl+", widget.toolTip())
                if isinstance(widget, (QPushButton, QLabel)):
                    self.assertNotIn("Ctrl+", widget.text())
        more = next(b for b in self.window.findChildren(QToolButton) if b.text() == "更多")
        self.assertIn("快捷键设置…", [action.text() for action in more.menu().actions()])

    def test_shortcut_conflicts_cancel_reset_and_invalid_config(self):
        settings = self.window.shortcuts
        settings.apply({**DEFAULTS, "new": "F8"})
        dialog = ShortcutDialog(self.window, settings)
        for invalid in ("Ctrl+S", "Ctrl+Enter", "Ctrl+,", "Ctrl+V", "A"):
            dialog.editors["new"].setKeySequence(QKeySequence(invalid))
            self.assertFalse(dialog.save.isEnabled(), invalid)
        dialog.reset()
        self.assertTrue(dialog.save.isEnabled())
        self.assertEqual(dialog.values(), DEFAULTS)
        dialog.reject()
        self.assertEqual(settings.keys["new"], "F8")
        settings.path.write_text("{", encoding="utf-8")
        recovered = Shortcuts(self.window.storage.file_path)
        self.assertTrue(recovered.load_error)
        self.assertEqual(recovered.keys, DEFAULTS)

    def test_new_task_save_key_requires_explicit_choice(self):
        dialog = NewTaskDialog(self.window, None)
        dialog.show()
        dialog.activateWindow()
        self.app.processEvents()
        ctrl = Qt.KeyboardModifier.ControlModifier
        dialog.name.setText("新任务")
        QTest.keyClick(dialog.name, Qt.Key.Key_S, ctrl)
        self.assertTrue(dialog.isVisible())
        QTest.keyClick(dialog.name, Qt.Key.Key_1, ctrl)
        QTest.keyClick(dialog.name, Qt.Key.Key_S, ctrl)
        self.assertTrue(dialog.keep.isChecked())
        self.assertEqual(dialog.result(), 1)

    def create_from_overlay(self, name, choice, progress=""):
        overlay = self.window.floating
        overlay.reveal(immediate=True)
        owners = []

        def fill_dialog():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, NewTaskDialog):
                owners.append(dialog.parentWidget())
                dialog.name.setText(name)
                if choice:
                    getattr(dialog, choice).click()
                    if progress:
                        dialog.note.setPlainText(progress)
                    dialog.save.click()
                if dialog.isVisible():
                    dialog.reject()

        QTimer.singleShot(0, fill_dialog)
        QTest.mouseClick(overlay.add_task, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(owners, [overlay])
        self.assertFalse(self.window.isVisible())
        self.assertTrue(overlay.isVisible())

    def test_overlay_add_only_preserves_timer_and_selects_new_task_by_id(self):
        store = self.window.storage
        store.add_task(Task("同名任务"))
        current = store.add_task(Task("原任务"), activate=True)
        self.window.refresh(force=True)
        period = self.window.execution.active_period
        self.window.showMinimized()
        self.app.processEvents()
        self.create_from_overlay("同名任务", "keep")
        state = store.get_execution_state()
        self.assertEqual(state.current_task.id, current.id)
        self.assertEqual(state.active_period, period)
        self.assertEqual(len(state.tasks), 3)
        self.assertEqual(self.window.floating.tasks.currentData(), state.tasks[-1].id)
        self.assertTrue(self.window.floating.switch.isEnabled())

    def test_overlay_create_cancel_switch_complete_and_resume(self):
        self.window.dock_action.setChecked(False)
        self.window.showMinimized()
        self.app.processEvents()
        overlay = self.window.floating
        self.create_from_overlay("取消", None)
        self.assertFalse(self.window.execution.tasks)
        self.create_from_overlay("原任务", "activate")
        original = self.window.execution.current_task
        self.assertEqual(original.name, "原任务")
        screen = overlay.screen().availableGeometry()
        overlay.move(screen.left(), screen.bottom() + 1 - overlay.height())
        self.create_from_overlay("插入任务", "activate")
        self.assertEqual(self.window.execution.current_task.name, "插入任务")
        self.assertTrue(overlay.resume.isVisible())
        self.assertLessEqual(overlay.geometry().bottom(), screen.bottom())
        self.assertEqual(self.window.resume_queue[0].id, original.id)
        overlay.finish.click()
        overlay.resume.go.click()
        self.assertEqual(self.window.execution.current_task.id, original.id)
        self.assertFalse(overlay.resume.isVisible())
        self.assertFalse(self.window.isVisible())

    def test_overlay_reminds_once_per_completion_and_preserves_the_chain(self):
        self.window.showMinimized()
        self.app.processEvents()
        overlay = self.window.floating
        self.create_from_overlay("A", "activate")
        self.create_from_overlay("B", "activate", "下一步核对 A")
        self.create_from_overlay("C", "activate", "下一步核对 B")
        self.assertIn("B → A", overlay.resume.chain.full_text)
        self.assertIn("下一步核对 B", overlay.resume.details.progress.full_text)
        overlay.finish.click()
        prompt = self.window.resume_prompt
        self.assertTrue(prompt.isVisible())
        self.window.refresh(force=True)
        self.assertIs(self.window.resume_prompt, prompt)
        prompt.go.click()
        self.assertEqual(self.window.execution.current_task.name, "B")
        self.assertIn("下一步核对 B", overlay.context.progress.full_text)
        self.assertIn("下一步核对 A", overlay.resume.details.progress.full_text)
        self.assertFalse(overlay.resume.chain.isVisible())
        overlay.finish.click()
        self.window.resume_prompt.reject()
        self.window.refresh(force=True)
        self.assertIsNone(self.window.resume_prompt)
        self.assertIsNone(self.window.execution.current_task)
        overlay.resume.go.click()
        self.assertEqual(self.window.execution.current_task.name, "A")
        self.assertFalse(self.window.isVisible())

    def test_supplement_from_overlay_and_export_without_opening_dashboard(self):
        self.window.showMinimized()
        self.app.processEvents()
        overlay = self.window.floating
        self.assertFalse(overlay.info.isEnabled())
        self.create_from_overlay("整理记录", "activate")
        self.window.note_input.setPlainText("主窗口草稿")
        self.assertEqual(overlay.quick_note.toPlainText(), "主窗口草稿")
        seen = []

        def edit():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, TaskInfoDialog):
                seen.append(dialog.note.toPlainText())
                dialog.description.setPlainText("客户资料")
                dialog.note.setPlainText("第一轮访谈完成")
                if len(seen) == 1:
                    dialog.reject()
                else:
                    dialog.save.click()

        QTimer.singleShot(0, edit)
        overlay.info.click()
        self.assertFalse(self.window.execution.notes)
        self.assertEqual(self.window.execution.current_task.description, "")
        QTimer.singleShot(0, edit)
        overlay.info.click()
        self.assertEqual(seen, ["主窗口草稿"] * 2)
        self.assertEqual(self.window.execution.current_task.description, "客户资料")
        self.assertEqual(self.window.execution.notes[0].text, "第一轮访谈完成")
        self.assertEqual(self.window.note_input.toPlainText(), "")
        self.assertEqual(overlay.quick_note.toPlainText(), "")
        state = self.window.execution
        reports = []

        def preview():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, DailyReportDialog):
                reports.append((dialog.day, dialog.editor.toPlainText()))
                dialog.editor.insertPlainText("仅用于预览")
                dialog.reject()

        QTimer.singleShot(0, preview)
        overlay.report.click()
        self.assertFalse(self.window.isVisible())
        self.assertEqual(reports[0][0], date.today())
        self.assertIn("第一轮访谈完成", reports[0][1])
        self.assertNotIn("客户资料", reports[0][1])
        self.window.show_main_window()
        self.window.set_history_day(1)
        QTimer.singleShot(0, preview)
        self.window.export_report.click()
        self.assertEqual(reports[1][0], date.today() - timedelta(days=1))
        self.assertNotIn("第一轮访谈完成", reports[1][1])
        self.assertEqual(self.window.storage.get_execution_state(), state)

    def test_inline_progress_saves_without_dialog_or_changing_the_timer(self):
        store = self.window.storage
        task = store.add_task(Task("当前任务", description="原有说明"), activate=True)
        self.window.refresh(force=True)
        expected_period = self.window.execution.active_period
        self.window.showMinimized()
        self.app.processEvents()
        overlay = self.window.floating
        overlay.reveal(immediate=True)
        self.assertTrue(overlay.quick_note.isVisible())
        self.assertFalse(overlay.quick_save.isEnabled())
        overlay.activateWindow()
        self.app.processEvents()
        QTest.mouseClick(overlay.quick_note.viewport(), Qt.MouseButton.LeftButton)
        QTest.keyClicks(overlay.quick_note, "first")
        QTest.keyClick(overlay.quick_note, Qt.Key.Key_Return)
        QTest.keyClicks(overlay.quick_note, "second")
        self.assertEqual(self.window.note_drafts[task.id], "first\nsecond")
        with patch("todo.desktop_dock.QCursor.pos", return_value=overlay.area.bottomLeft()):
            overlay.collapse_if_idle()
            self.assertTrue(overlay.expanded)
        QTest.keyClick(overlay.quick_note, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNone(self.app.activeModalWidget())
        self.assertFalse(self.window.isVisible())
        self.assertFalse(overlay.quick_save.isEnabled())
        state = store.get_execution_state()
        self.assertEqual(state.notes[0].text, "first\nsecond")
        self.assertEqual(state.active_period, expected_period)
        self.assertEqual(state.current_task.description, "原有说明")
        self.assertNotIn(task.id, self.window.note_drafts)

    def test_inline_progress_keeps_draft_if_task_changes_before_save(self):
        store = self.window.storage
        original = store.add_task(Task("原任务"), activate=True)
        other = store.add_task(Task("插入任务"))
        self.window.refresh(force=True)
        self.window.open_floating()
        overlay = self.window.floating
        overlay.reveal(immediate=True)
        overlay.quick_note.setPlainText("只属于原任务")
        store.mark_doing(other.id)
        with patch.object(QMessageBox, "warning") as warning:
            overlay.quick_save.click()
            warning.assert_called_once()
        self.assertEqual(overlay.quick_note.toPlainText(), "只属于原任务")
        self.assertFalse(store.get_execution_state().notes)
        self.window.refresh()
        self.assertEqual(overlay.quick_note.toPlainText(), "")
        store.mark_doing(original.id)
        self.window.refresh()
        self.assertEqual(overlay.quick_note.toPlainText(), "只属于原任务")

    def test_report_saves_pdf_and_utf8_text(self):
        folder = self.window.storage.file_path.parent
        text = "工作日报\n\n任务与进展\n1. 核对清单 <test>\n    10:20  已确认"
        save_report(folder / "工作日报.txt", text)
        self.assertEqual((folder / "工作日报.txt").read_text(encoding="utf-8"), text)
        save_report(folder / "工作日报.pdf", text)
        pdf = (folder / "工作日报.pdf").read_bytes()
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        with self.assertRaises(ValueError):
            save_report(self.window.storage.file_path, text)

    def test_interrupt_cancel_draft_and_resume_with_context(self):
        store = self.window.storage
        a = store.add_task(Task("A"), activate=True)
        self.window.refresh(force=True)
        self.window.note_input.setPlainText("检查最后一页")
        seen = []

        def fill():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, SwitchDialog):
                seen.append(dialog.note.toPlainText())
                if len(seen) == 1:
                    dialog.reject()
                else:
                    dialog.save.click()

        QTimer.singleShot(0, fill)
        self.window.interrupt.click()
        self.assertEqual(store.get_execution_state().current_task.id, a.id)
        self.assertFalse(store.get_execution_state().notes)
        QTimer.singleShot(0, fill)
        self.window.interrupt.click()
        self.assertEqual(seen, ["检查最后一页"] * 2)
        self.assertIsNone(self.window.resume_prompt)
        self.assertNotIn(a.id, self.window.note_drafts)
        self.window.resume_card.go.click()
        self.assertIn("检查最后一页", self.window.current_context.progress.full_text)
        self.assertIn("累计", self.window.current_context.timing.full_text)

    def test_external_switch_invalidates_open_prompt_and_tray_only_notifies_once(self):
        store = self.window.storage
        store.add_task(Task("A"), activate=True)
        b = store.add_task(Task("B"), activate=True)
        self.window.refresh(force=True)
        store.mark_done(b.id)
        self.window.poll()
        self.assertTrue(self.window.resume_prompt.isVisible())
        c = store.add_task(Task("C"), activate=True)
        self.window.refresh(force=True)
        self.assertIsNone(self.window.resume_prompt)
        self.window.close()
        self.window.floating.close()
        with patch.object(self.window.tray, "supportsMessages", return_value=True), \
                patch.object(self.window.tray, "showMessage") as notify:
            store.mark_done(c.id)
            self.window.refresh(force=True)
            self.window.refresh(force=True)
            notify.assert_called_once()
        self.assertFalse(self.window.isVisible())
        self.assertIsNone(self.window.resume_prompt)
