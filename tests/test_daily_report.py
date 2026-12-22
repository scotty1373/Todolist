from datetime import date, datetime, timedelta, timezone
import unittest

from todo.daily_report import daily_report
from todo.models import ExecutionEnd, ExecutionPeriod, ExecutionState, ProgressNote


class DailyReportTests(unittest.TestCase):
    zone = timezone(timedelta(hours=8))
    day = date(2026, 12, 9)
    midnight = datetime(2026, 12, 8, 16, tzinfo=timezone.utc)

    def test_local_day_splits_midnight_and_groups_notes_across_sessions(self):
        at = self.midnight
        periods = (
            ExecutionPeriod("a", "任务", at - timedelta(hours=1), at + timedelta(minutes=10), ExecutionEnd.SWITCHED),
            ExecutionPeriod("b", "任务", at + timedelta(minutes=10), at + timedelta(minutes=25), ExecutionEnd.COMPLETED),
            ExecutionPeriod("a", "任务", at + timedelta(minutes=25)),
        )
        notes = (
            ProgressNote("a", "任务", "昨天的备注", at - timedelta(seconds=1)),
            ProgressNote("a", "任务", "第一行\n第二行", at),
            ProgressNote("a", "任务", "刚刚补充", at + timedelta(minutes=30)),
        )
        state = ExecutionState((), periods, None, notes)
        now = at + timedelta(minutes=35)
        text = daily_report(state, self.day, now, zone=self.zone)
        self.assertIn("执行 2 项  ·  完成 1 项  ·  总用时 00:35:00", text)
        self.assertIn("任务 [a]  ·  进行中  ·  00:20:00", text)
        self.assertIn("任务 [b]  ·  已完成  ·  00:15:00", text)
        self.assertNotIn("昨天的备注", text)
        self.assertIn("00:00  第一行\n      第二行", text)
        self.assertIn("00:30  刚刚补充", text)
        self.assertIn("00:25 – 现在", text)
        yesterday = daily_report(state, self.day - timedelta(days=1), now, zone=self.zone)
        self.assertIn("昨天的备注", yesterday)
        self.assertNotIn("第一行", yesterday)
        self.assertIn("23:00 – 24:00", yesterday)
        self.assertIn("跨日继续", yesterday)
        self.assertNotIn("已完成", yesterday)

    def test_deleted_task_and_completion_exactly_at_midnight(self):
        at = self.midnight
        state = ExecutionState((), (
            ExecutionPeriod("a", "A", at - timedelta(minutes=20), at, ExecutionEnd.COMPLETED),
            ExecutionPeriod("b", "B", at, at + timedelta(minutes=4), ExecutionEnd.DELETED),
        ), None, (ProgressNote("b", "B", "删除前进展", at + timedelta(seconds=30)),))
        text = daily_report(state, self.day, at + timedelta(hours=1), zone=self.zone)
        self.assertIn("执行 2 项  ·  完成 1 项  ·  总用时 00:04:00", text)
        self.assertIn("B  ·  任务删除", text)
        self.assertIn("删除前进展", text)
        self.assertIn("A  ·  已完成  ·  00:00:00", text)
        empty = daily_report(state, self.day - timedelta(days=2), at, zone=self.zone)
        self.assertIn("当天暂无执行记录", empty)
