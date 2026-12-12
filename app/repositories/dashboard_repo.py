"""Read-only aggregate queries for the dashboard.

Inactive students are left out everywhere. Attendance means daily (homeroom)
attendance only, i.e. records without a subject.
"""

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date


@dataclass
class CategoryPoints:
    """One student's scored points in one category (scores that are NULL are skipped)."""

    student_id: int
    subject_id: int
    category_id: int
    weight: float
    earned: float
    possible: float


@dataclass
class AssignmentStats:
    id: int
    title: str
    subject: str
    category: str
    date: date | None
    max_score: float
    submitted: int  # active students with a score (not NULL)
    average_percent: float | None
    subject_id: int = 0
    not_entered: list[str] = field(default_factory=list)  # active students with nothing entered, by last name
    exempt: list[str] = field(default_factory=list)  # active students marked exempt, by last name


class DashboardRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def count_students(self, class_id: int) -> tuple[int, int]:
        """(active, inactive) student counts."""
        row = self.conn.execute(
            """
            SELECT coalesce(sum(active = 1), 0) AS active, coalesce(sum(active = 0), 0) AS inactive
            FROM students WHERE class_id = ?
            """,
            (class_id,),
        ).fetchone()
        return row["active"], row["inactive"]

    def recent_attendance_dates(self, class_id: int, on_or_before: date, limit: int) -> list[date]:
        """The most recent days with any attendance recorded, oldest first."""
        rows = self.conn.execute(
            """
            SELECT DISTINCT a.date FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.class_id = ? AND s.active = 1 AND a.subject_id IS NULL AND a.date <= ?
            ORDER BY a.date DESC LIMIT ?
            """,
            (class_id, on_or_before.isoformat(), limit),
        )
        return sorted(date.fromisoformat(r["date"]) for r in rows)

    def attendance_by_student(
        self, class_id: int, start: date, end: date
    ) -> dict[int, dict[str, int]]:
        """{student_id: {status: count}} for days in [start, end]."""
        rows = self.conn.execute(
            """
            SELECT a.student_id, a.status, count(*) AS n FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.class_id = ? AND s.active = 1 AND a.subject_id IS NULL
              AND a.date BETWEEN ? AND ?
            GROUP BY a.student_id, a.status
            """,
            (class_id, start.isoformat(), end.isoformat()),
        )
        result: dict[int, dict[str, int]] = defaultdict(dict)
        for r in rows:
            result[r["student_id"]][r["status"]] = r["n"]
        return dict(result)

    def daily_marks(self, class_id: int, start: date, end: date) -> dict[int, dict[date, str]]:
        """{student_id: {day: status}} in the daily register for days in [start, end]."""
        rows = self.conn.execute(
            """
            SELECT a.student_id, a.date, a.status FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.class_id = ? AND s.active = 1 AND a.subject_id IS NULL
              AND a.date BETWEEN ? AND ?
            """,
            (class_id, start.isoformat(), end.isoformat()),
        )
        result: dict[int, dict[date, str]] = defaultdict(dict)
        for r in rows:
            result[r["student_id"]][date.fromisoformat(r["date"])] = r["status"]
        return dict(result)

    def attendance_by_date(
        self, class_id: int, start: date, end: date
    ) -> dict[date, dict[str, int]]:
        """{day: {status: count}} for days in [start, end]."""
        rows = self.conn.execute(
            """
            SELECT a.date, a.status, count(*) AS n FROM attendance a
            JOIN students s ON s.id = a.student_id
            WHERE s.class_id = ? AND s.active = 1 AND a.subject_id IS NULL
              AND a.date BETWEEN ? AND ?
            GROUP BY a.date, a.status
            """,
            (class_id, start.isoformat(), end.isoformat()),
        )
        result: dict[date, dict[str, int]] = defaultdict(dict)
        for r in rows:
            result[date.fromisoformat(r["date"])][r["status"]] = r["n"]
        return dict(result)

    def category_points(self, class_id: int) -> list[CategoryPoints]:
        rows = self.conn.execute(
            """
            SELECT sc.student_id, a.subject_id, c.id AS category_id, c.weight,
                   sum(sc.score) AS earned, sum(a.max_score) AS possible
            FROM scores sc
            JOIN assignments a ON a.id = sc.assignment_id
            JOIN subjects sub ON sub.id = a.subject_id
            JOIN categories c ON c.id = a.category_id
            JOIN students s ON s.id = sc.student_id
            WHERE sub.class_id = ? AND s.active = 1 AND sc.score IS NOT NULL
            GROUP BY sc.student_id, c.id
            """,
            (class_id,),
        )
        return [
            CategoryPoints(
                r["student_id"], r["subject_id"], r["category_id"], r["weight"], r["earned"], r["possible"]
            )
            for r in rows
        ]

    def missing_by_student(self, class_id: int, today: date) -> dict[int, int]:
        """{student_id: number of assignments dated before `today` with nothing entered}.
        One dated today isn't missing yet: its scores are often entered later that day.
        An exempt student (a NULL score) isn't missing anything."""
        rows = self.conn.execute(
            """
            SELECT s.id AS student_id, count(*) AS n
            FROM students s
            JOIN subjects sub ON sub.class_id = s.class_id
            JOIN assignments a ON a.subject_id = sub.id
            LEFT JOIN scores sc ON sc.assignment_id = a.id AND sc.student_id = s.id
            WHERE s.class_id = ? AND s.active = 1
              AND a.date IS NOT NULL AND a.date < ? AND sc.id IS NULL
            GROUP BY s.id
            """,
            (class_id, today.isoformat()),
        )
        return {r["student_id"]: r["n"] for r in rows}

    def recent_assignments(self, class_id: int, limit: int, on_or_before: date) -> list[AssignmentStats]:
        """Newest assignments first; undated ones come last. Assignments dated after
        `on_or_before`, e.g. next week's test, aren't recent and are left out."""
        rows = self.conn.execute(
            """
            SELECT a.id, a.title, a.subject_id, sub.name AS subject, c.name AS category, a.date, a.max_score,
                   count(s.id) AS submitted,
                   avg(CASE WHEN s.id IS NOT NULL THEN sc.score * 100.0 / a.max_score END) AS avg_pct
            FROM assignments a
            JOIN subjects sub ON sub.id = a.subject_id
            JOIN categories c ON c.id = a.category_id
            LEFT JOIN scores sc ON sc.assignment_id = a.id AND sc.score IS NOT NULL
            LEFT JOIN students s ON s.id = sc.student_id AND s.active = 1
            WHERE sub.class_id = ? AND (a.date IS NULL OR a.date <= ?)
            GROUP BY a.id
            ORDER BY a.date IS NULL, a.date DESC, a.id DESC
            LIMIT ?
            """,
            (class_id, on_or_before.isoformat(), limit),
        )
        stats = [
            AssignmentStats(
                id=r["id"],
                title=r["title"],
                subject=r["subject"],
                category=r["category"],
                date=date.fromisoformat(r["date"]) if r["date"] else None,
                max_score=r["max_score"],
                submitted=r["submitted"],
                average_percent=r["avg_pct"],
                subject_id=r["subject_id"],
            )
            for r in rows
        ]
        self._add_unscored(stats)
        return stats

    def _add_unscored(self, stats: list[AssignmentStats]) -> None:
        """Name the active students of each assignment's class without a score for it."""
        if not stats:
            return
        by_id = {a.id: a for a in stats}
        marks = ", ".join("?" * len(by_id))
        rows = self.conn.execute(
            f"""
            SELECT a.id, st.first_name, st.last_name, sc.id IS NOT NULL AS exempt
            FROM assignments a
            JOIN subjects sub ON sub.id = a.subject_id
            JOIN students st ON st.class_id = sub.class_id AND st.active = 1
            LEFT JOIN scores sc ON sc.assignment_id = a.id AND sc.student_id = st.id
            WHERE a.id IN ({marks}) AND sc.score IS NULL
            """,
            list(by_id),
        ).fetchall()
        for r in sorted(rows, key=lambda r: (r["last_name"].casefold(), r["first_name"].casefold())):
            name = f"{r['first_name']} {r['last_name']}"
            (by_id[r["id"]].exempt if r["exempt"] else by_id[r["id"]].not_entered).append(name)
