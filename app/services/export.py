"""Write app data to files the teacher can open elsewhere, e.g. in a spreadsheet."""

import csv
import html
import os
import tempfile
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from app.models import AttendanceStatus, Student
from app.services.attendance import DayRegister, MonthRegister, PeriodSummary, RegisterRow, StudentHistory
from app.services.dashboard import attendance_rate, letter_grade
from app.services.gradebook import GradeSheet, format_number
from app.services.rankings import Ranking
from app.services.seating import SeatingPlan

ROSTER_COLUMNS = ("Student #", "Last name", "First name", "Status", "Notes")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(value: object) -> object:
    """Text that a spreadsheet would run as a formula, e.g. a note "=1+1", gets a leading
    apostrophe so it shows as typed. Numbers are left alone."""
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _write_csv(path: Path, rows: Sequence[Sequence[object]]) -> None:
    """UTF-8 with a byte-order mark so Excel shows accented names correctly. The file
    is written next to `path` first and renamed, so a failed export never leaves
    half a file behind.
    """
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".export-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows([_safe_cell(v) for v in row] for row in rows)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def _write_xlsx(path: Path, rows: Sequence[Sequence[object]], title: str, frozen: str = "A2") -> None:
    """An Excel workbook of one sheet (see _write_workbook)."""
    _write_workbook(path, [(title, rows, frozen)])


def _write_workbook(path: Path, sheets: Sequence[tuple[str, Sequence[Sequence[object]], str]]) -> None:
    """An Excel workbook with a sheet per (title, rows, frozen): each sheet's first row in
    bold, and the rows and columns before `frozen` kept in view while scrolling. Written
    next to `path` first and renamed, as _write_csv does; text is never read as a formula."""
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    titles: set[str] = set()
    for title, rows, frozen in sheets:
        name, n = safe_sheet_title(title), 1
        while name.lower() in titles:  # Excel won't have two sheets of one name
            n += 1
            name = f"{safe_sheet_title(title)[:27]} ({n})"
        titles.add(name.lower())
        sheet = workbook.create_sheet(name)
        for r, row in enumerate(rows, start=1):
            for c, value in enumerate(row, start=1):
                if isinstance(value, str):
                    value = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell = sheet.cell(r, c, value)
                if isinstance(value, str):
                    cell.data_type = "s"  # "=1+1" stays text
                if r == 1:
                    cell.font = Font(bold=True)
        for c in range(1, max((len(row) for row in rows), default=0) + 1):
            longest = max((len(str(row[c - 1])) for row in rows if c <= len(row)), default=0)
            sheet.column_dimensions[get_column_letter(c)].width = min(max(longest + 2, 6), 40)
        sheet.freeze_panes = frozen
    if not sheets:
        workbook.create_sheet("Sheet")
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".export-", suffix=".tmp")
    os.close(fd)
    try:
        workbook.save(tmp_name)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def safe_sheet_title(text: str) -> str:
    """`text` as an Excel sheet name: at most 31 characters, none of []:*?/\\."""
    name = "".join("-" if ch in '[]:*?/\\' else ch for ch in text).strip("' ")[:31]
    return name or "Sheet"


def _roster_rows(students: Sequence[Student]) -> list[Sequence[object]]:
    rows: list[Sequence[object]] = [ROSTER_COLUMNS]
    for s in students:
        rows.append((s.student_no or "", s.last_name, s.first_name, "Active" if s.active else "Inactive", s.notes))
    return rows


def write_roster_csv(path: Path, students: Sequence[Student]) -> None:
    """Save students as CSV, in the order given."""
    _write_csv(path, _roster_rows(students))


def write_roster_xlsx(path: Path, students: Sequence[Student], title: str = "Students") -> None:
    """Save students as an Excel workbook, the same columns as the CSV."""
    _write_xlsx(path, _roster_rows(students), title)


def write_year_roster_csv(path: Path, classes: Sequence[tuple[str, Sequence[Student]]]) -> None:
    """Save the students of several classes in one CSV, e.g. a whole school year for the
    office: a Class column, then the class list's columns. `classes` is (class name,
    students) in the order to write them."""
    rows: list[Sequence[object]] = [("Class",) + ROSTER_COLUMNS]
    for name, students in classes:
        for s in students:
            rows.append((name, s.student_no or "", s.last_name, s.first_name,
                         "Active" if s.active else "Inactive", s.notes))  # fmt: skip
    _write_csv(path, rows)


def write_year_roster_xlsx(path: Path, classes: Sequence[tuple[str, Sequence[Student]]]) -> None:
    """Save the students of several classes as an Excel workbook with a sheet per class,
    each with the class list's columns, in the order given."""
    _write_workbook(path, [(name, _roster_rows(students), "A2") for name, students in classes])


def roster_tsv(students: Sequence[Student]) -> str:
    """Students as tab-separated text with a heading row, to paste into a spreadsheet."""
    rows = [ROSTER_COLUMNS]
    for s in students:
        rows.append((s.student_no or "", s.last_name, s.first_name, "Active" if s.active else "Inactive",
                     " ".join(s.notes.split())))  # fmt: skip
    return "".join("\t".join(str(_safe_cell(v)) for v in row) + "\n" for row in rows)


def roster_html(students: Sequence[Student], title: str, printed: date | None = None) -> str:
    """A class list as a printable page, numbered in the order given, e.g. to tick off
    on a trip; the Student # column only when someone has a number, inactive students greyed."""
    printed = printed or date.today()
    numbered = any(s.student_no for s in students)
    border = "border: 1px solid #999; padding: 3px 6px;"
    cell = f'style="{border} text-align: center;"'
    text = f'style="{border} text-align: left;"'
    labels = [("", cell)] + ([("Student #", cell)] if numbered else [])
    labels += [("Last name", text), ("First name", text), ("Notes", text)]
    lines = ["<tr>" + "".join(f"<th {style}>{label}</th>" for label, style in labels) + "</tr>"]
    for n, s in enumerate(students, 1):
        cells = [f"<td {cell}>{n}</td>"] + ([f"<td {cell}>{html.escape(s.student_no or '')}</td>"] if numbered else [])
        cells += [f"<td {text}>{html.escape(value)}</td>" for value in (s.last_name, s.first_name, s.notes)]
        lines.append(("<tr>" if s.active else '<tr style="color: #777;">') + "".join(cells) + "</tr>")
    about = f"{len(students)} student{'' if len(students) == 1 else 's'}"
    if inactive := sum(not s.active for s in students):
        about += f" · {inactive} inactive, in grey"
    about += f" · printed {printed.day} {printed:%B} {printed.year}"
    return (
        '<html><body style="font-family: sans-serif; font-size: 10pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{about}</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="0">' + "".join(lines) + "</table>"
        "</body></html>"
    )


WHOLE_CLASS = "Whole class"  # the last name of the totals row in attendance CSVs


def _rate_cell(rate: float | None) -> object:
    return "" if rate is None else round(rate)


def _month_rows(register: MonthRegister) -> list[Sequence[object]]:
    """One column per day with P, L, A or E (blank = not marked), then each student's totals,
    the days the register was taken without a mark for them, and their attendance rate.
    A last "Whole class" row gives how many were absent each recorded day and the class's
    totals, as on screen."""
    header = ["Student #", "Last name", "First name"]
    header += [day.isoformat() for day in register.days]
    header += ["Present", "Absent", "Late", "Excused", "Not marked", "Attendance %"]
    rows: list[Sequence[object]] = [header]
    for row in register.rows:
        s, counts, rate = row.student, row.counts(), row.rate
        line: list[object] = [s.student_no or "", s.last_name, s.first_name]
        line += [row.statuses[day].value[0].upper() if day in row.statuses else "" for day in register.days]
        line += [counts["present"], counts["absent"], counts["late"], counts["excused"], register.unmarked(row)]
        line.append(_rate_cell(rate))
        rows.append(line)
    if register.rows:
        recorded, totals = set(register.recorded_days), register.counts()
        line = ["", WHOLE_CLASS, ""]
        line += [register.absent_on(day) if day in recorded else "" for day in register.days]
        line += [totals["present"], totals["absent"], totals["late"], totals["excused"],
                 sum(register.unmarked(row) for row in register.rows), _rate_cell(register.rate)]  # fmt: skip
        rows.append(line)
    return rows


def write_attendance_csv(path: Path, register: MonthRegister) -> None:
    """Save a month of attendance as CSV; see _month_rows()."""
    _write_csv(path, _month_rows(register))


def write_attendance_xlsx(path: Path, register: MonthRegister, title: str) -> None:
    """Save a month of attendance as an Excel workbook, the columns of the CSV, with the
    students' names kept in view while scrolling through the days."""
    _write_xlsx(path, _month_rows(register), title, frozen="D2")


def attendance_month_tsv(register: MonthRegister) -> str:
    """A month of attendance as tab-separated text, to paste into a spreadsheet."""
    return "".join("\t".join(str(_safe_cell(v)) for v in row) + "\n" for row in _month_rows(register))


def _summary_rows(summary: PeriodSummary) -> list[Sequence[object]]:
    """Each student's totals for a period, e.g. a term, with their attendance rate, and a
    last "Whole class" row with the class's totals and rate."""
    rows: list[Sequence[object]] = [
        ["Student #", "Last name", "First name", "Present", "Late", "Absent", "Excused", "Not marked", "Attendance %"]
    ]
    for row in summary.rows:
        s, c, rate = row.student, row.counts, row.rate
        rows.append(
            [s.student_no or "", s.last_name, s.first_name, c["present"], c["late"], c["absent"], c["excused"],
             row.unmarked, _rate_cell(rate)]
        )  # fmt: skip
    if summary.rows:
        totals = {key: sum(row.counts[key] for row in summary.rows) for key in ("present", "late", "absent", "excused")}
        rows.append(
            ["", WHOLE_CLASS, "", totals["present"], totals["late"], totals["absent"], totals["excused"],
             sum(row.unmarked for row in summary.rows), _rate_cell(attendance_rate(totals))]
        )  # fmt: skip
    return rows


def write_attendance_summary_csv(path: Path, summary: PeriodSummary) -> None:
    """Save each student's totals for a period as CSV; see _summary_rows()."""
    _write_csv(path, _summary_rows(summary))


def write_attendance_summary_xlsx(path: Path, summary: PeriodSummary) -> None:
    """Save each student's totals for a period as an Excel workbook; see _summary_rows()."""
    title = f"{summary.start.day} {summary.start:%b %Y} to {summary.end.day} {summary.end:%b %Y}"
    _write_xlsx(path, _summary_rows(summary), title, frozen="D2")


def write_student_history_csv(path: Path, history: StudentHistory) -> None:
    """Save every marked day of one student in one register, oldest first, e.g. for a
    meeting with their parents."""
    rows: list[Sequence[object]] = [("Date", "Day", "Status", "Note")]
    for record in sorted(history.records, key=lambda r: r.date):
        rows.append((record.date.isoformat(), f"{record.date:%A}", record.status.value.capitalize(), record.note))
    _write_csv(path, rows)


def history_text(history: StudentHistory, register_name: str) -> str:
    """The days a student wasn't present, oldest first, as text for a message, e.g.

    Ada Lovelace · Daily (homeroom)
    18 present · 1 late · 2 absent · 0 excused · attendance 90%
    Tue 3 Nov 2026: Absent (Flu)
    """
    counts, rate = history.counts(), history.rate
    totals = " · ".join(f"{counts[s]} {s}" for s in ("present", "late", "absent", "excused"))
    totals += "" if rate is None else f" · attendance {rate:.0f}%"
    lines = [f"{history.student.full_name} · {register_name}", totals]
    for record in sorted(history.not_present, key=lambda r: r.date):
        day = record.date
        note = f" ({record.note})" if record.note else ""
        lines.append(f"{day:%a} {day.day} {day:%b %Y}: {record.status.value.capitalize()}{note}")
    return "\n".join(lines) + "\n"


def history_html(history: StudentHistory, register_name: str, printed: date | None = None) -> str:
    """A student's attendance in one register as a printable page, e.g. for a meeting with
    parents: the totals, each month's totals and rate, newest first, and every day not
    present, oldest first, with its note."""
    printed = printed or date.today()
    cell = 'style="border: 1px solid #999; padding: 3px 6px; text-align: center;"'
    text = 'style="border: 1px solid #999; padding: 3px 6px; text-align: left;"'
    table = '<table width="100%" style="border-collapse: collapse;" cellspacing="0">'
    statuses = ("present", "late", "absent", "excused")
    counts, rate = history.counts(), history.rate
    totals = " · ".join(f"{counts[s]} {s}" for s in statuses)
    totals += "" if rate is None else f" · attendance {rate:.0f}%"
    months = [f"<tr><th {text}>Month</th>" + "".join(f"<th {cell}>{s.capitalize()}</th>" for s in statuses)
              + f"<th {cell}>Rate</th></tr>"]  # fmt: skip
    for first, month in history.by_month():
        month_rate = attendance_rate(month)
        months.append(
            f"<tr><td {text}>{first:%B %Y}</td>" + "".join(f"<td {cell}>{month[s]}</td>" for s in statuses)
            + f"<td {cell}>{'—' if month_rate is None else f'{month_rate:.0f}%'}</td></tr>"
        )  # fmt: skip
    days = [f"<tr><th {text}>Day</th><th {text}>Status</th><th {text}>Note</th></tr>"]
    for record in sorted(history.not_present, key=lambda r: r.date):
        day = record.date
        days.append(
            f"<tr><td {text}>{day:%a} {day.day} {day:%b %Y}</td><td {text}>{record.status.value.capitalize()}</td>"
            f"<td {text}>{html.escape(record.note)}</td></tr>"
        )
    body = [
        f'<h2 style="margin-bottom: 2px;">{html.escape(history.student.full_name)}</h2>',
        f'<p style="color: #555;">{html.escape(register_name)} register · printed '
        f"{printed.day} {printed:%B} {printed.year}</p>",
        f"<p><b>{totals}</b></p>",
    ]
    if history.records:
        body += ['<h3 style="margin-bottom: 2px;">By month</h3>', table + "".join(months) + "</table>"]
        body.append('<h3 style="margin-bottom: 2px;">Days not present</h3>')
        body.append(table + "".join(days) + "</table>" if history.not_present else "<p>Present every marked day.</p>")
    else:
        body.append("<p>No marks yet in this register.</p>")
    return '<html><body style="font-family: sans-serif; font-size: 10pt;">' + "".join(body) + "</body></html>"


def absence_report(register: DayRegister, title: str) -> str:
    """The day's register as short text for the school office, e.g.

    7B · Daily (homeroom) · Monday 2 November 2026
    Absent (2): Ada Lovelace (Flu, 3rd day), Alan Turing
    Late (1): Grace Hopper
    In class: 22 of 24.

    An absence that runs on from earlier registers says which day of it this is.
    Students not marked yet are named last, since they don't count as present.
    """
    day = register.day
    lines = [f"{title} · {day:%A} {day.day} {day:%B} {day.year}"]
    groups = [(s.value.capitalize(), [r for r in register.rows if r.status is s])
              for s in (AttendanceStatus.ABSENT, AttendanceStatus.LATE, AttendanceStatus.EXCUSED)]  # fmt: skip
    groups.append(("Not marked", [r for r in register.rows if r.status is None]))
    for label, rows in groups:
        if rows:
            names = [r.student.full_name + _absence_details(r) for r in rows]
            lines.append(f"{label} ({len(rows)}): " + ", ".join(names))
    if len(lines) == 1:
        lines.append(f"Everyone present ({len(register.rows)})." if register.rows else "No students.")
    else:  # the office's headcount
        here = sum(1 for r in register.rows if r.status in (AttendanceStatus.PRESENT, AttendanceStatus.LATE))
        lines.append(f"In class: {here} of {len(register.rows)}.")  # late students are here too
    return "\n".join(lines) + "\n"


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _absence_details(row: RegisterRow) -> str:
    """ " (Flu, 3rd day)", " (Flu)", " (2nd day)" or ""."""
    parts = [row.note] if row.note else []
    if row.status is AttendanceStatus.ABSENT and row.absent_streak >= 2:
        parts.append(f"{_ordinal(row.absent_streak)} day")
    return f" ({', '.join(parts)})" if parts else ""


STATUS_MARK = {"present": "/", "late": "L", "absent": "A", "excused": "E"}


def _numbers_column(students: list[Student]) -> list[str]:
    """The printed No. column: the students' numbers when the class uses them ("—"
    for one without), otherwise 1, 2, 3... so the rows can still be pointed at."""
    if any(s.student_no for s in students):
        return [s.student_no or "—" for s in students]
    return [str(n) for n in range(1, len(students) + 1)]


def attendance_month_html(register: MonthRegister, title: str, printed: date | None = None) -> str:
    """A printable month register: students down the side, days across, totals on the right.

    Present is "/", late "L", absent "A", excused "E"; a blank cell is not marked.
    Weekend days (listed only when marked) are shaded. The notes written that month
    follow the table, since a cell has no room for them.
    """
    days = register.days
    printed = printed or date.today()
    cell = 'style="border: 1px solid #999; padding: 2px 3px; text-align: center;"'
    name_cell = 'style="border: 1px solid #999; padding: 2px 6px; text-align: left;"'

    def day_cell(day: date) -> str:
        return cell.replace('center;"', 'center; background: #e6e6e6;"') if day.weekday() >= 5 else cell

    head = [f"<th {cell}>No.</th>", f"<th {name_cell}>Student</th>"]
    head += [f"<th {day_cell(day)}>{day:%a}<br>{day.day}</th>" for day in days]
    head += [f"<th {cell}>{label}</th>" for label in ("Abs", "Late", "Exc", "%")]
    lines = ["<tr>" + "".join(head) + "</tr>"]
    numbers = _numbers_column([row.student for row in register.rows])
    for number, row in zip(numbers, register.rows):
        counts, rate = row.counts(), row.rate
        cells = [f"<td {cell}>{html.escape(number)}</td>"]
        cells.append(f"<td {name_cell}>{html.escape(row.student.last_name)}, {html.escape(row.student.first_name)}</td>")
        for day in days:
            status = row.statuses.get(day)
            cells.append(f"<td {day_cell(day)}>{STATUS_MARK[status.value] if status else ''}</td>")
        cells += [f"<td {cell}>{counts[k]}</td>" for k in ("absent", "late", "excused")]
        cells.append(f"<td {cell}>{'' if rate is None else round(rate)}</td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    absent = [f"<td {day_cell(day)}>{register.absent_on(day) or ''}</td>" for day in days]
    lines.append(
        f'<tr><td {cell}></td><td {name_cell}><b>Absent</b></td>{"".join(absent)}'
        + f"<td {cell}></td>" * 4 + "</tr>"
    )
    rate = register.rate
    students, recorded = len(register.rows), len(register.recorded_days)
    summary = f"{students} student{'' if students == 1 else 's'} · {recorded} day{'' if recorded == 1 else 's'} recorded"
    if rate is not None:
        summary += f" · attendance {rate:.0f}%"
    summary += f" · printed {printed.day} {printed:%B} {printed.year}"
    return (
        '<html><body style="font-family: sans-serif; font-size: 8pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{summary}. Present /, late L, absent A, excused E; blank = not marked.</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="0">' + "".join(lines) + "</table>"
        + _notes_html(register)
        + "</body></html>"
    )


def attendance_period_html(summary: PeriodSummary, title: str, printed: date | None = None) -> str:
    """Each student's totals for a period, e.g. a term, as a printable page."""
    printed = printed or date.today()
    cell = 'style="border: 1px solid #999; padding: 3px 6px; text-align: right;"'
    name_cell = 'style="border: 1px solid #999; padding: 3px 6px; text-align: left;"'
    labels = ("Present", "Late", "Absent", "Excused", "Not marked", "Attendance")
    head = [f"<th {name_cell}>No.</th>", f"<th {name_cell}>Student</th>"] + [f"<th {cell}>{x}</th>" for x in labels]
    lines = ["<tr>" + "".join(head) + "</tr>"]
    totals = {key: 0 for key in ("present", "late", "absent", "excused")}
    numbers = _numbers_column([row.student for row in summary.rows])
    for number, row in zip(numbers, summary.rows):
        c, rate = row.counts, row.rate
        for key in totals:
            totals[key] += c[key]
        name = f"{row.student.last_name}, {row.student.first_name}"
        cells = [f"<td {name_cell}>{html.escape(number)}</td>",
                 f"<td {name_cell}>{html.escape(name)}</td>"]  # fmt: skip
        cells += [f"<td {cell}>{v}</td>" for v in (c["present"], c["late"], c["absent"], c["excused"], row.unmarked)]
        cells.append(f"<td {cell}>{'—' if rate is None else f'{rate:.0f}%'}</td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    if summary.rows:
        rate = attendance_rate(totals)
        cells = [f"<td {name_cell}></td>", f"<td {name_cell}><b>{WHOLE_CLASS}</b></td>"]
        cells += [f"<td {cell}><b>{totals[k]}</b></td>" for k in ("present", "late", "absent", "excused")]
        cells.append(f"<td {cell}><b>{sum(row.unmarked for row in summary.rows)}</b></td>")
        cells.append(f"<td {cell}><b>{'—' if rate is None else f'{rate:.0f}%'}</b></td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    days = summary.recorded_days
    about = (
        f"{summary.start.day} {summary.start:%B %Y} to {summary.end.day} {summary.end:%B %Y} · "
        f"{days} day{'' if days == 1 else 's'} recorded · printed {printed.day} {printed:%B} {printed.year}. "
        "Attendance counts present and late out of the days marked; excused days count neither way."
    )
    return (
        '<html><body style="font-family: sans-serif; font-size: 9pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{about}</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="0">' + "".join(lines) + "</table>"
        "</body></html>"
    )


def _notes_html(register: MonthRegister) -> str:
    """The month's notes, by day and then in register order; "" when there are none."""
    notes = sorted(
        ((day, n, row, note) for n, row in enumerate(register.rows) for day, note in row.notes.items()),
        key=lambda item: (item[0], item[1]),
    )
    if not notes:
        return ""
    items = []
    for day, _n, row, note in notes:
        status = row.statuses.get(day)
        mark = f" ({STATUS_MARK[status.value]})" if status else ""
        name = f"{row.student.last_name}, {row.student.first_name}"
        items.append(f"<li>{day:%a} {day.day}: {html.escape(name)}{mark}: {html.escape(note)}</li>")
    return '<h3 style="margin-bottom: 2px;">Notes</h3><ul style="margin-top: 2px;">' + "".join(items) + "</ul>"


def _gradebook_rows(sheet: GradeSheet) -> list[Sequence[object]]:
    """Students down, then each assignment's points, each category's percent and the average.
    An exempt student's cell says "ex"; one with nothing entered is empty."""
    header = ["Student #", "Last name", "First name"]
    header += [f"{a.title} (/{format_number(a.max_score)})" for a in sheet.assignments]
    header += [f"{c.name} %" for c in sheet.categories]
    header += ["Average %", "Grade"]
    rows: list[Sequence[object]] = [header]
    for student in sheet.students:
        row: list[object] = [student.student_no or "", student.last_name, student.first_name]
        for a in sheet.assignments:
            if not sheet.is_entered(a.id, student.id):
                row.append("")
            else:
                score = sheet.score(a.id, student.id)
                row.append("ex" if score is None else int(score) if score == int(score) else score)  # 8, not 8.0
        percents = sheet.category_percents(student.id)
        row += [round(percents[c.id], 1) if c.id in percents else "" for c in sheet.categories]
        average = sheet.average(student.id)
        row += [round(average, 1), letter_grade(average)] if average is not None else ["", ""]
        rows.append(row)
    return rows


def write_gradebook_csv(path: Path, sheet: GradeSheet) -> None:
    """Save one subject's gradebook as CSV, e.g. for the school's report cards."""
    _write_csv(path, _gradebook_rows(sheet))


def write_gradebook_xlsx(path: Path, sheet: GradeSheet) -> None:
    """Save one subject's gradebook as an Excel workbook, the same columns as the CSV,
    with the students' names kept in view while scrolling."""
    _write_xlsx(path, _gradebook_rows(sheet), sheet.subject.name, frozen="D2")


def gradebook_html(
    sheet: GradeSheet,
    title: str,
    pass_mark: float,
    students: Sequence[Student] | None = None,
    printed: date | None = None,
) -> str:
    """A subject's gradebook as a printable page: a row per student (in the order of
    `students`, by default the sheet's) with their scores, average and grade, averages
    under `pass_mark` in red and missing work (nothing entered for an assignment dated
    before `printed`) shaded; the last row gives each assignment's class average."""
    printed = printed or date.today()
    students = list(sheet.students if students is None else students)
    border = "border: 1px solid #999; padding: 3px 5px;"
    cell = f'style="{border} text-align: center;"'
    name_cell = f'style="{border} text-align: left;"'
    head = [f"<th {name_cell}>Student</th>"]
    head += [f"<th {cell}>{html.escape(a.title)}<br>/ {format_number(a.max_score)}</th>" for a in sheet.assignments]
    head += [f"<th {cell}>Average</th>", f"<th {cell}>Grade</th>"]
    lines = ["<tr>" + "".join(head) + "</tr>"]
    missing = 0
    for student in students:
        cells = [f"<td {name_cell}>{html.escape(student.full_name)}</td>"]
        for a in sheet.assignments:
            if sheet.is_entered(a.id, student.id):
                score = sheet.score(a.id, student.id)
                cells.append(f"<td {cell}>{'ex' if score is None else format_number(score)}</td>")
            elif a.date is not None and a.date < printed:
                missing += 1
                cells.append(f'<td style="{border} background-color: #fde9c8;"></td>')
            else:
                cells.append(f"<td {cell}></td>")
        average = sheet.average(student.id)
        if average is None:
            cells += [f"<td {cell}>—</td>", f"<td {cell}></td>"]
        else:
            low = " color: #b00020; font-weight: bold;" if average < pass_mark else ""
            mark = f'style="{border} text-align: center;{low}"'
            cells += [f"<td {mark}>{average:.0f}%</td>", f"<td {mark}>{letter_grade(average)}</td>"]
        lines.append("<tr>" + "".join(cells) + "</tr>")
    bold = f'style="{border} text-align: center; font-weight: bold;"'
    totals = [f'<td style="{border} text-align: left; font-weight: bold;">Class average</td>']
    for a in sheet.assignments:
        value = sheet.assignment_average(a.id)
        totals.append(f"<td {bold}>{'—' if value is None else f'{value:.0f}%'}</td>")
    overall = sheet.class_average()
    totals += [f"<td {bold}>{'—' if overall is None else f'{overall:.0f}%'}</td>", f"<td {bold}></td>"]
    lines.append("<tr>" + "".join(totals) + "</tr>")
    n = len(sheet.assignments)
    about = [f"{len(students)} student{'' if len(students) == 1 else 's'}", f"{n} assignment{'' if n == 1 else 's'}"]
    failing = sum((a := sheet.average(s.id)) is not None and a < pass_mark for s in students)
    if failing:
        about.append(f"{failing} under the pass mark of {format_number(pass_mark)}%, in red")
    if missing:
        about.append(f"{missing} missing, shaded")
    about.append(f"printed {printed.day} {printed:%B} {printed.year}")
    return (
        '<html><body style="font-family: sans-serif; font-size: 9pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{" · ".join(about)}</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="0">' + "".join(lines) + "</table>"
        "</body></html>"
    )


def _ranking_rows(ranking: Ranking, overall: bool) -> list[Sequence[object]]:
    """A ranking best first; students with nothing scored come last without a place.
    An `overall` ranking also says how many subjects each average is made of."""
    header = ["Place", "Student #", "Last name", "First name", "Average %", "Grade"]
    if overall:
        header.append("Subjects")
    rows: list[Sequence[object]] = [header]
    for r in ranking.ranked:
        s = r.student
        row = [r.place, s.student_no or "", s.last_name, s.first_name, round(r.average, 1), letter_grade(r.average)]
        if overall:
            row.append(ranking.subjects_counted.get(s.id, 0))
        rows.append(row)
    for s in ranking.unranked:
        rows.append(["", s.student_no or "", s.last_name, s.first_name, "", ""] + ([0] if overall else []))
    return rows


def write_ranking_csv(path: Path, ranking: Ranking, overall: bool = False) -> None:
    """Save a ranking as CSV (see _ranking_rows)."""
    _write_csv(path, _ranking_rows(ranking, overall))


def write_ranking_xlsx(path: Path, ranking: Ranking, overall: bool = False, title: str = "Ranking") -> None:
    """Save a ranking as an Excel workbook, the same columns as the CSV."""
    _write_xlsx(path, _ranking_rows(ranking, overall), title)


def ranking_tsv(ranking: Ranking, overall: bool = False) -> str:
    """A ranking as tab-separated text, to paste into a spreadsheet."""
    return "".join("\t".join(str(_safe_cell(v)) for v in row) + "\n" for row in _ranking_rows(ranking, overall))


def ranking_html(
    ranking: Ranking, title: str, pass_mark: float, overall: bool = False, printed: date | None = None
) -> str:
    """A ranking as a printable page, best first, averages under `pass_mark` in red;
    students with nothing scored come last without a place."""
    printed = printed or date.today()
    cell = 'style="border: 1px solid #999; padding: 3px 6px; text-align: center;"'
    name_cell = 'style="border: 1px solid #999; padding: 3px 6px; text-align: left;"'
    labels = ["Place", "Student", "Average", "Grade"] + (["Subjects"] if overall else [])
    lines = ["<tr>" + "".join(f"<th {name_cell if x == 'Student' else cell}>{x}</th>" for x in labels) + "</tr>"]
    for r in ranking.ranked:
        place = f"{r.place}{'=' if r.shared else ''}"
        low = ' color: #b00020; font-weight: bold;' if r.average < pass_mark else ""
        mark = f'style="border: 1px solid #999; padding: 3px 6px; text-align: center;{low}"'
        cells = [f"<td {cell}>{place}</td>", f"<td {name_cell}>{html.escape(r.student.full_name)}</td>",
                 f"<td {mark}>{r.average:.1f}%</td>", f"<td {mark}>{letter_grade(r.average)}</td>"]  # fmt: skip
        if overall:
            cells.append(f"<td {cell}>{ranking.subjects_counted.get(r.student.id, 0)}</td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    for s in ranking.unranked:
        cells = [f"<td {cell}>—</td>", f'<td {name_cell}>{html.escape(s.full_name)}</td>']
        cells += [f"<td {cell}>—</td>", f"<td {cell}></td>"] + ([f"<td {cell}>0</td>"] if overall else [])
        lines.append('<tr style="color: #777;">' + "".join(cells) + "</tr>")
    n = len(ranking.ranked)
    about = f"{n} student{'' if n == 1 else 's'} ranked"
    failing = sum(r.average < pass_mark for r in ranking.ranked)
    if failing:
        about += f" · {failing} under the pass mark of {format_number(pass_mark)}%, in red"
    if ranking.unranked:
        about += f" · {len(ranking.unranked)} with nothing scored yet, listed last"
    about += f" · printed {printed.day} {printed:%B} {printed.year}"
    return (
        '<html><body style="font-family: sans-serif; font-size: 10pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{about}</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="0">' + "".join(lines) + "</table>"
        "</body></html>"
    )


def seating_tsv(plan: SeatingPlan, students_view: bool = False) -> str:
    """The desks as tab-separated names, laid out as seating_plan_html() lays them out,
    with the front of the room on its own line; a free seat or a spot without a desk is empty."""
    layout = plan.layout
    rows = range(layout.rows) if students_view else reversed(range(layout.rows))
    lines = []
    for row in rows:
        cols = reversed(range(layout.cols)) if students_view else range(layout.cols)
        names = [(s.full_name if (s := plan.student_at(row, col)) else "") for col in cols]
        lines.append("\t".join(str(_safe_cell(name)) for name in names))
    return "\n".join(["Front of the room", *lines] if students_view else [*lines, "Front of the room"]) + "\n"


def seating_plan_html(
    plan: SeatingPlan, title: str, printed: date | None = None, students_view: bool = False
) -> str:
    """A printable seating plan: the desks as the teacher sees them, the front of the
    room at the bottom, then the students without a seat. A spot with no desk is blank.
    In the `students_view` the front is at the top and left and right are swapped."""
    printed = printed or date.today()
    layout = plan.layout
    width = f"{100 / layout.cols:.1f}%"
    seat = f'style="border: 1px solid #777; padding: 14px 4px; text-align: center; width: {width};"'
    lines = []
    rows = range(layout.rows) if students_view else reversed(range(layout.rows))
    for row in rows:
        cells = []
        for col in reversed(range(layout.cols)) if students_view else range(layout.cols):
            if (row, col) in plan.gaps:  # no desk: no box
                cells.append(f'<td style="width: {width};">&nbsp;</td>')
                continue
            student = plan.student_at(row, col)
            name = f"{html.escape(student.first_name)}<br>{html.escape(student.last_name)}" if student else "&nbsp;"
            cells.append(f"<td {seat}>{name}</td>")
        lines.append("<tr>" + "".join(cells) + "</tr>")
    front = (
        f'<tr><td colspan="{layout.cols}" style="padding: 8px; text-align: center; color: #555;">'
        "Front of the room</td></tr>"
    )
    seated = len(plan.seats)
    summary = f"{seated} of {len(plan.students)} students seated · printed {printed.day} {printed:%B} {printed.year}"
    unseated = ""
    if plan.unseated:
        names = ", ".join(html.escape(s.full_name) for s in plan.unseated)
        unseated = f"<p><b>Not seated:</b> {names}</p>"
    return (
        '<html><body style="font-family: sans-serif; font-size: 10pt;">'
        f'<h2 style="margin-bottom: 2px;">{html.escape(title)}</h2>'
        f'<p style="color: #555;">{summary}</p>'
        '<table width="100%" style="border-collapse: collapse;" cellspacing="6">'
        + (front + "".join(lines) if students_view else "".join(lines) + front)
        + "</table>" + unseated + "</body></html>"
    )
