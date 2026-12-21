"""Overview numbers for one class: attendance, grades and students who need a look.

Inactive students are left out of every figure. Scores that are NULL (exempt) are
ignored in averages, unlike a score of 0, and aren't missing work. A student's overall average
is the mean of their subject averages, so each subject counts equally.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from app.models import AttendanceStatus, Student, Subject
from app.repositories.dashboard_repo import AssignmentStats, CategoryPoints, DashboardRepository
from app.repositories.student_repo import StudentRepository
from app.repositories.subject_repo import SubjectRepository

# Lower bound (percent) of each letter grade, best first.
GRADE_SCALE: tuple[tuple[str, float], ...] = (("A", 90), ("B", 80), ("C", 70), ("D", 60), ("F", 0))

CHART_DAYS = 10
RECENT_ASSIGNMENTS = 5
ATTENTION_WINDOW_DAYS = 30
ABSENCE_LIMIT = 3
LATE_LIMIT = 3
NAMED_ABSENT = 5  # absent students named in "Today's register is done"
STREAK_LIMIT = 2  # absent in this many daily registers in a row
MISSING_LIMIT = 2
LOW_AVERAGE = 60.0  # the pass mark until Settings says otherwise: the D/F boundary

PRESENT, ABSENT, LATE, EXCUSED = (s.value for s in AttendanceStatus)


@dataclass
class DayAttendance:
    day: date
    counts: dict[str, int]  # status value -> number of students


@dataclass
class AttentionItem:
    student: Student
    kind: str  # "absent", "grades", "missing" or "late"
    reason: str
    subject_id: int | None = None  # for "grades", the subject with the lowest average


@dataclass
class SubjectSummary:
    subject: Subject
    average: float | None  # mean of the students' averages in this subject
    scored: int  # students with at least one score
    below_pass: int  # students whose average is under the pass mark
    below_pass_names: list[str] = field(default_factory=list)  # e.g. "Ada Lovelace 45%", lowest first


@dataclass
class DashboardSummary:
    active_students: int
    inactive_students: int
    week_rate: float | None  # percent; None when nothing was recorded
    previous_week_rate: float | None
    class_average: float | None
    missing_total: int
    attendance_days: list[DayAttendance] = field(default_factory=list)
    attention: list[AttentionItem] = field(default_factory=list)
    recent_assignments: list[AssignmentStats] = field(default_factory=list)
    grade_distribution: dict[str, int] = field(default_factory=dict)
    grade_names: dict[str, list[str]] = field(default_factory=dict)  # letter -> "Ada Lovelace 85%", best first
    subjects: list[SubjectSummary] = field(default_factory=list)
    today_counts: dict[str, int] = field(default_factory=dict)  # today's daily register, status -> students
    absent_today: list[str] = field(default_factory=list)  # names, in the daily register


def letter_grade(percent: float) -> str:
    for letter, lower in GRADE_SCALE:
        if percent >= lower:
            return letter
    return GRADE_SCALE[-1][0]


def attendance_rate(counts: dict[str, int]) -> float | None:
    """Present or late, as a percent of marked days. Excused days don't count either way."""
    attended = counts.get(PRESENT, 0) + counts.get(LATE, 0)
    marked = attended + counts.get(ABSENT, 0)
    return attended * 100 / marked if marked else None


def subject_averages(points: list[CategoryPoints]) -> dict[tuple[int, int], float]:
    """{(student_id, subject_id): percent} weighted by category, over the categories
    the student has scores in. If all of those have weight 0, they count equally.
    """
    groups: dict[tuple[int, int], list[CategoryPoints]] = {}
    for p in points:
        if p.possible > 0:
            groups.setdefault((p.student_id, p.subject_id), []).append(p)

    averages = {}
    for key, cats in groups.items():
        total_weight = sum(c.weight for c in cats)
        if total_weight > 0:
            averages[key] = sum(c.earned / c.possible * c.weight for c in cats) * 100 / total_weight
        else:
            averages[key] = sum(c.earned / c.possible for c in cats) * 100 / len(cats)
    return averages


def overall_averages(by_subject: dict[tuple[int, int], float]) -> dict[int, float]:
    """{student_id: percent}: the mean of each student's subject averages."""
    per_student: dict[int, list[float]] = {}
    for (student_id, _subject_id), percent in by_subject.items():
        per_student.setdefault(student_id, []).append(percent)
    return {sid: sum(values) / len(values) for sid, values in per_student.items()}


def today_register(
    today: date, counts: dict[str, int], active: int, absent: list[str] | None = None
) -> tuple[str, str] | None:
    """(text, tone) about today's daily register, tone "warn" or "accent"; None on
    weekends or without students. A done register names the absent students, when few."""
    if today.weekday() >= 5 or not active:
        return None
    marked = sum(counts.values())
    if not marked:
        return "Today's register hasn't been taken yet.", "warn"
    if marked < active:
        return f"Today's register: {marked} of {active} students marked.", "warn"
    parts = []
    for status in (PRESENT, LATE, ABSENT, EXCUSED):
        if counts.get(status):
            part = f"{counts[status]} {status}"
            if status == ABSENT and absent and len(absent) <= NAMED_ABSENT:
                part += f" ({', '.join(absent)})"
            parts.append(part)
    return "Today's register is done: " + " · ".join(parts) + ".", "accent"


def absent_streak(marks: dict[date, str], taken: list[date]) -> int:
    """How many of the registers taken, newest first, the student missed in a row.

    A register in which the student isn't marked (yet) neither counts nor breaks the run,
    so the run of the days before shows while today's register is still being taken.
    """
    streak = 0
    for day in taken:
        status = marks.get(day)
        if status == ABSENT:
            streak += 1
        elif status is not None:
            break
    return streak


def _sum_counts(days: list[dict[str, int]]) -> dict[str, int]:
    total: dict[str, int] = {}
    for counts in days:
        for status, n in counts.items():
            total[status] = total.get(status, 0) + n
    return total


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


class DashboardService:
    def __init__(
        self, dashboard: DashboardRepository, students: StudentRepository, subjects: SubjectRepository
    ):
        self.dashboard = dashboard
        self.students = students
        self.subjects = subjects
        self.pass_mark = LOW_AVERAGE  # percent: an average under this is pointed out

    def summary(self, class_id: int, today: date | None = None) -> DashboardSummary:
        today = today or date.today()
        active, inactive = self.dashboard.count_students(class_id)

        week_start = today - timedelta(days=today.weekday())
        by_date = self.dashboard.attendance_by_date(class_id, week_start - timedelta(days=7), today)
        this_week = [c for d, c in by_date.items() if d >= week_start]
        last_week = [c for d, c in by_date.items() if d < week_start]

        chart_dates = self.dashboard.recent_attendance_dates(class_id, today, CHART_DAYS)
        chart_counts = (
            self.dashboard.attendance_by_date(class_id, chart_dates[0], chart_dates[-1])
            if chart_dates
            else {}
        )

        by_subject = subject_averages(self.dashboard.category_points(class_id))
        averages = overall_averages(by_subject)
        missing = self.dashboard.missing_by_student(class_id, today)
        subjects = self.subjects.list_for_class(class_id)

        names = {s.id: s.full_name for s in self.students.list_for_class(class_id)} if subjects else {}
        subject_summaries = []
        low_subjects: dict[int, list[tuple[str, float, int]]] = {}  # student id -> failing subjects, with ids
        for subject in subjects:
            scores = {sid: pct for (sid, sub_id), pct in by_subject.items() if sub_id == subject.id}
            low = {sid: pct for sid, pct in scores.items() if pct < self.pass_mark}
            for sid, pct in low.items():
                low_subjects.setdefault(sid, []).append((subject.name, pct, subject.id))
            subject_summaries.append(
                SubjectSummary(
                    subject=subject,
                    average=sum(scores.values()) / len(scores) if scores else None,
                    scored=len(scores),
                    below_pass=len(low),
                    below_pass_names=[
                        f"{names[sid]} {pct:.0f}%"
                        for sid, pct in sorted(low.items(), key=lambda item: item[1])
                        if sid in names
                    ],
                )
            )

        distribution = {letter: 0 for letter, _ in GRADE_SCALE}
        grade_names: dict[str, list[str]] = {letter: [] for letter, _ in GRADE_SCALE}
        for sid, percent in sorted(averages.items(), key=lambda item: -item[1]):
            distribution[letter_grade(percent)] += 1
            if sid in names:
                grade_names[letter_grade(percent)].append(f"{names[sid]} {percent:.0f}%")

        return DashboardSummary(
            active_students=active,
            inactive_students=inactive,
            week_rate=attendance_rate(_sum_counts(this_week)),
            previous_week_rate=attendance_rate(_sum_counts(last_week)),
            class_average=sum(averages.values()) / len(averages) if averages else None,
            missing_total=sum(missing.values()),
            attendance_days=[DayAttendance(d, chart_counts.get(d, {})) for d in chart_dates],
            attention=self._needs_attention(class_id, today, low_subjects, missing),
            recent_assignments=self.dashboard.recent_assignments(class_id, RECENT_ASSIGNMENTS, today),
            grade_distribution=distribution,
            grade_names=grade_names,
            subjects=subject_summaries,
            today_counts=by_date.get(today, {}),
            absent_today=self._absent_on(class_id, today),
        )

    def _absent_on(self, class_id: int, day: date) -> list[str]:
        marks = self.dashboard.daily_marks(class_id, day, day)
        return [s.full_name for s in self.students.list_for_class(class_id) if marks.get(s.id, {}).get(day) == ABSENT]

    def _needs_attention(
        self,
        class_id: int,
        today: date,
        low_subjects: dict[int, list[tuple[str, float, int]]],
        missing: dict[int, int],
    ) -> list[AttentionItem]:
        """One item per student, using the most serious reason. Most serious first."""
        window_start = today - timedelta(days=ATTENTION_WINDOW_DAYS - 1)
        attendance = self.dashboard.attendance_by_student(class_id, window_start, today)
        marks = self.dashboard.daily_marks(class_id, window_start, today)
        taken = sorted({day for days in marks.values() for day in days}, reverse=True)
        window = f"in {ATTENTION_WINDOW_DAYS} days"

        items: list[tuple[int, AttentionItem]] = []
        for student in self.students.list_for_class(class_id):
            counts = attendance.get(student.id, {})
            streak = absent_streak(marks.get(student.id, {}), taken)
            absences = counts.get(ABSENT, 0)
            absent_reason = f"{_plural(absences, 'absence')} {window}"
            if streak >= STREAK_LIMIT:  # a run is the thing to follow up
                absent_reason = (
                    f"{absent_reason}, the last {streak} in a row"
                    if absences >= ABSENCE_LIMIT
                    else f"Absent the last {streak} registers in a row"
                )
            low = low_subjects.get(student.id, [])
            if len(low) == 1:
                grades_reason = f"{low[0][0]} average is {low[0][1]:.0f}%"
            else:
                grades_reason = f"Below {self.pass_mark:.0f}% in {len(low)} subjects"
            checks = [
                ("absent", absences >= ABSENCE_LIMIT or streak >= STREAK_LIMIT, absent_reason),
                ("grades", bool(low), grades_reason),
                ("missing", missing.get(student.id, 0) >= MISSING_LIMIT,
                 f"{_plural(missing.get(student.id, 0), 'missing assignment')}"),
                ("late", counts.get(LATE, 0) >= LATE_LIMIT,
                 f"Late {counts.get(LATE, 0)} times {window}"),
            ]  # fmt: skip
            lowest = min(low, key=lambda x: x[1])[2] if low else None
            for priority, (kind, hit, reason) in enumerate(checks):
                if hit:
                    items.append((priority, AttentionItem(student, kind, reason, lowest if kind == "grades" else None)))
                    break
        # list_for_class is already sorted by name, and sort() is stable.
        items.sort(key=lambda item: item[0])
        return [item for _, item in items]
