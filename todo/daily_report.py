"""Daily report built from the same local-day slices as the desktop history."""

from collections import Counter, defaultdict
from datetime import date, datetime, tzinfo

from .models import ExecutionEnd, ExecutionState


def duration_text(value: float) -> str:
    hours, remainder = divmod(int(value), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def daily_report(state: ExecutionState, day: date, now: datetime, *, zone: tzinfo | None = None) -> str:
    records = state.records_for_day(day, now, zone=zone)
    names = {}
    totals = defaultdict(float)
    statuses = {}
    completed = set()
    for record in records:
        period = state.periods[record.period_index]
        names[period.task_id] = " ".join(period.task_name.split())
        totals[period.task_id] += record.elapsed_seconds(now)
        statuses[period.task_id] = record.status_label
        if record.end_reason == ExecutionEnd.COMPLETED:
            completed.add(period.task_id)

    notes = defaultdict(list)
    for note in state.notes:
        local = note.recorded_at.astimezone(zone)
        if local.date() == day and note.recorded_at <= now:
            names.setdefault(note.task_id, " ".join(note.task_name.split()))
            notes[note.task_id].append((local.strftime("%H:%M"), note.text))

    counts = Counter(names.values())
    titles = {key: f"{name} [{key}]" if counts[name] > 1 else name for key, name in names.items()}
    summary = (f"执行 {len(totals)} 项  ·  完成 {len(completed)} 项  ·  "
               f"总用时 {duration_text(sum(totals.values()))}")
    if now.astimezone(zone).date() == day:
        summary += f"  ·  截至 {now.astimezone(zone):%H:%M}"
    lines = [f"工作日报  {day.isoformat()}", summary, "", "任务与进展"]
    if not titles:
        lines.append("当天暂无执行记录。")
    for index, (task_id, title) in enumerate(titles.items(), 1):
        status = statuses.get(task_id, "补充进展")
        lines.append(f"{index}. {title}  ·  {status}  ·  {duration_text(totals.get(task_id, 0))}")
        for stamp, text in notes[task_id]:
            detail = "\n      ".join(text.splitlines())
            lines.append(f"    {stamp}  {detail}")

    if records:
        lines.extend(["", "执行明细"])
    for record in records:
        task_id = state.periods[record.period_index].task_id
        start = record.started_at.astimezone(zone).strftime("%H:%M")
        end = "现在"
        if record.ended_at:
            local_end = record.ended_at.astimezone(zone)
            end = "24:00" if local_end.date() > day else local_end.strftime("%H:%M")
        lines.append(f"{start} – {end}    {titles[task_id]}  ·  {record.status_label}"
                     f"  ·  {duration_text(record.elapsed_seconds(now))}")
    return "\n".join(lines)
