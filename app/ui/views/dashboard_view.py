import html
from datetime import date

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QHelpEvent, QPainter, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.repositories.dashboard_repo import AssignmentStats
from app.services.dashboard import (
    ABSENT,
    CHART_DAYS,
    EXCUSED,
    GRADE_SCALE,
    LATE,
    PRESENT,
    AttentionItem,
    DashboardService,
    DashboardSummary,
    DayAttendance,
    SubjectSummary,
    letter_grade,
    today_register,
)
from app.services.roster import RosterService
from app.ui import style
from app.ui.style import Panel

_KIND_COLOR = {"absent": "danger", "grades": "warn", "missing": "info", "late": "warn"}
_KIND_LABEL = {"absent": "Attendance", "grades": "Grades", "missing": "Missing", "late": "Late"}
ATTENTION_SHOWN = 5
KPI_HELP = {
    "Active students": "Students in this class who aren't deactivated. Inactive students are left out of every figure.",
    "Attendance this week": (
        "Present or late, as a share of the days marked present, late or absent in the daily register "
        "since Monday. Excused days count neither way."
    ),
    "Class average": (
        "The mean of the students' averages. Each student's average is the mean of their subject "
        "averages, weighted by grade category; work not handed in is left out, unlike a score of 0."
    ),
    "Missing work": "Scores not entered for assignments dated before today, over all active students.",
}
KPI_PAGE = {  # the page a click on a key number opens
    "Active students": "Manage classes",
    "Attendance this week": "Attendance",
    "Class average": "Rankings",
    "Missing work": "Gradebook",
}


def _clear(layout: QGridLayout | QVBoxLayout | QHBoxLayout) -> None:
    while (item := layout.takeAt(0)) is not None:
        if widget := item.widget():
            widget.hide()  # deleteLater() waits for the event loop; don't leave it on screen
            widget.deleteLater()
        elif child := item.layout():
            _clear(child)


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}%"


def _short_date(day: date | None) -> str:
    return f"{day.day} {day:%b}" if day else "No date"


def submitted_tip(a: AssignmentStats) -> str:
    """Who has no score for a recent assignment: nothing entered yet, or exempt."""
    if not a.not_entered and not a.exempt:
        return "Everyone has a score"
    lines = []
    if a.not_entered:
        lines.append("Nothing entered yet:\n" + "\n".join(a.not_entered))
    if a.exempt:
        lines.append("Exempt:\n" + "\n".join(a.exempt))
    return "\n\n".join(lines)


class Meter(QWidget):
    """A horizontal bar showing value / maximum."""

    def __init__(self, color: str = "accent", width: int | None = None, height: int = 8):
        super().__init__()
        self.value, self.maximum, self.color = 0.0, 1.0, color
        self._height = height
        self.setFixedHeight(height)
        if width:
            self.setFixedWidth(width)
        else:
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, value: float, maximum: float, color: str | None = None) -> None:
        self.value, self.maximum = value, maximum or 1.0
        self.color = color or self.color
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        radius = self._height / 2
        palette = self.palette()
        painter.setBrush(style.mix(palette.color(QPalette.ColorRole.Base), palette.color(QPalette.ColorRole.Text), 0.08))
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)
        fraction = max(0.0, min(1.0, self.value / self.maximum))
        if fraction:
            painter.setBrush(style.color(self, self.color))
            painter.drawRoundedRect(QRectF(0, 0, self.width() * fraction, self.height()), radius, radius)


class AttendanceChart(QWidget):
    """Stacked columns per day: present at the bottom, then excused, late, absent."""

    ORDER = (PRESENT, EXCUSED, LATE, ABSENT)
    LABEL_SPACE = 24

    day_clicked = Signal(object)  # the date of the column clicked

    def __init__(self):
        super().__init__()
        self.days: list[DayAttendance] = []
        self.today: date | None = None
        self.setMinimumHeight(190)
        self.setMouseTracking(True)

    def sizeHint(self) -> QSize:
        return QSize(520, 210)

    def set_days(self, days: list[DayAttendance], today: date) -> None:
        self.days, self.today = days, today
        self.update()

    def _column_rects(self) -> list[QRectF]:
        count = len(self.days)
        gap = 12
        width = (self.width() - gap * (count - 1)) / count
        height = self.height() - self.LABEL_SPACE
        return [QRectF(i * (width + gap), 0, width, height) for i in range(count)]

    def _day_at(self, x: float) -> DayAttendance | None:
        for day, rect in zip(self.days, self._column_rects()):
            if rect.left() <= x <= rect.right():
                return day
        return None

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            if day := self._day_at(event.position().x()):
                parts = [f"{day.counts[s]} {s}" for s in self.ORDER if day.counts.get(s)]
                text = f"{day.day:%a %d %b}: " + ", ".join(parts) + "\nClick to open this day"
                QToolTip.showText(event.globalPos(), text, self)
            else:
                QToolTip.hideText()
            return True
        return super().event(event)

    def mouseMoveEvent(self, event) -> None:
        over = self._day_at(event.position().x()) is not None
        self.setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and (day := self._day_at(event.position().x())):
            self.day_clicked.emit(day.day)
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        if not self.days:
            painter.setPen(palette.color(QPalette.ColorRole.PlaceholderText))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No attendance recorded yet.")
            return

        biggest = max(sum(d.counts.values()) for d in self.days) or 1
        for day, column in zip(self.days, self._column_rects()):
            is_today = day.day == self.today
            y = column.bottom()
            painter.setPen(Qt.PenStyle.NoPen)
            for status in self.ORDER:
                n = day.counts.get(status, 0)
                if not n:
                    continue
                height = column.height() * n / biggest
                color = style.color(self, style.STATUS_COLOR[status])
                if status == PRESENT and not is_today:
                    color = style.mix(palette.color(QPalette.ColorRole.Base), color, 0.5)
                painter.setBrush(color)
                painter.drawRect(QRectF(column.left(), y - height, column.width(), height))
                y -= height

            font = painter.font()
            font.setBold(is_today)
            painter.setFont(font)
            role = QPalette.ColorRole.WindowText if is_today else QPalette.ColorRole.PlaceholderText
            painter.setPen(palette.color(role))
            label_rect = QRectF(column.left() - 6, column.bottom() + 4, column.width() + 12, self.LABEL_SPACE - 4)
            painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, f"{day.day:%a}"[:2] + f" {day.day.day}")


class ClickableRow(QFrame):
    """A frame that reports left clicks, for list rows that open something."""

    clicked = Signal()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class ClickableLabel(QLabel):
    """A bold label that reports left clicks and shows a pointing hand, for names that open something."""

    clicked = Signal()

    def __init__(self, text: str, tip: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        font = self.font()
        font.setBold(True)
        self.setFont(font)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(tip)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class DashboardView(QWidget):
    """Overview of the selected class: key numbers, attendance, grades, students to check on."""

    navigate_requested = Signal(str)  # page name, e.g. "Attendance"
    day_requested = Signal(object)  # a date whose register to open on the Attendance page
    history_requested = Signal(int)  # a student whose attendance history to show
    scores_requested = Signal(int, int)  # a student whose scores to show, and in which subject (0: the current)
    gradebook_requested = Signal(int, int)  # a subject whose gradebook to open, and an assignment in it (0: none)
    create_class_requested = Signal()
    manage_subjects_requested = Signal()

    def __init__(self, dashboard: DashboardService, roster: RosterService, parent: QWidget | None = None):
        super().__init__(parent)
        self.dashboard = dashboard
        self.roster = roster
        self.class_id: int | None = None
        self._attention: list[AttentionItem] = []
        self._attention_expanded = False

        # --- header ---
        self.date_label = style.caption("")
        self.title_label = style.label("", 1.9)
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(self.date_label)
        titles.addWidget(self.title_label)

        gradebook_button = QPushButton("Open gradebook")
        gradebook_button.clicked.connect(lambda: self.navigate_requested.emit("Gradebook"))
        attendance_button = QPushButton("Take attendance")
        attendance_button.setObjectName("Primary")
        attendance_button.clicked.connect(lambda: self.navigate_requested.emit("Attendance"))

        header = QHBoxLayout()
        header.addLayout(titles)
        header.addStretch()
        header.addWidget(gradebook_button, alignment=Qt.AlignmentFlag.AlignBottom)
        header.addWidget(attendance_button, alignment=Qt.AlignmentFlag.AlignBottom)
        self.today_label = style.label("", bold=True)
        self.today_label.linkActivated.connect(lambda _link: self.day_requested.emit(date.today()))
        self.today_label.hide()

        # --- key numbers ---
        kpi_panel = QFrame()
        kpi_panel.setObjectName("Panel")
        kpi_layout = QHBoxLayout(kpi_panel)
        kpi_layout.setContentsMargins(0, 0, 0, 0)
        kpi_layout.setSpacing(0)
        self.kpis: dict[str, tuple[QLabel, QLabel]] = {}
        self.kpi_cells: dict[str, ClickableRow] = {}
        for i, name in enumerate(("Active students", "Attendance this week", "Class average", "Missing work")):
            if i:
                line = QFrame()
                line.setObjectName("Divider")
                line.setFixedWidth(1)
                kpi_layout.addWidget(line)
            frame = ClickableRow()
            frame.setCursor(Qt.CursorShape.PointingHandCursor)
            frame.clicked.connect(lambda page=KPI_PAGE[name]: self.navigate_requested.emit(page))
            cell = QVBoxLayout(frame)
            cell.setContentsMargins(20, 16, 20, 16)
            cell.setSpacing(4)
            title, value, sub = style.label(name, 0.92, muted=True), style.label("—", 2.1), style.label("", 0.85, muted=True)
            sub.setWordWrap(True)
            for text in (title, value, sub):
                text.setToolTip(f"{KPI_HELP[name]}\nClick to open {KPI_PAGE[name]}.")
            cell.addWidget(title)
            cell.addWidget(value)
            cell.addWidget(sub)
            cell.addStretch()
            kpi_layout.addWidget(frame, stretch=1)
            self.kpi_cells[name] = frame
            self.kpis[name] = (value, sub)

        # --- attendance chart + needs attention ---
        chart_panel = Panel("Attendance", f"Last {CHART_DAYS} days with attendance recorded · click a day to open it")
        legend = QHBoxLayout()
        legend.setSpacing(14)
        self.legend_swatches: list[tuple[QLabel, str]] = []
        for status in (PRESENT, LATE, ABSENT, EXCUSED):
            swatch = QLabel()
            swatch.setFixedSize(10, 10)
            self.legend_swatches.append((swatch, style.STATUS_COLOR[status]))
            legend.addWidget(swatch)
            legend.addWidget(style.label(status.capitalize(), 0.85, muted=True))
        legend.addStretch()
        chart_panel.body.addLayout(legend)
        self.chart = AttendanceChart()
        self.chart.day_clicked.connect(self.day_requested)
        chart_panel.body.addWidget(self.chart, stretch=1)

        attention_panel = Panel("Needs attention")
        attention_panel.setMinimumWidth(280)
        attention_panel.setMaximumWidth(380)
        self.attention_count = style.label("", 0.85, muted=True)
        attention_panel.header.addWidget(self.attention_count)
        self.attention_list = QVBoxLayout()
        self.attention_list.setSpacing(0)
        attention_panel.body.addLayout(self.attention_list)
        attention_panel.body.addStretch()

        middle = QHBoxLayout()
        middle.setSpacing(16)
        middle.addWidget(chart_panel, stretch=2)
        middle.addWidget(attention_panel, stretch=1)

        # --- recent assignments + grade distribution ---
        assignments_panel = Panel("Recent assignments")
        self.assignments_grid = QGridLayout()
        self.assignments_grid.setHorizontalSpacing(16)
        self.assignments_grid.setVerticalSpacing(10)
        assignments_panel.body.addLayout(self.assignments_grid)
        assignments_panel.body.addStretch()

        grades_panel = Panel("Grade distribution", "Current weighted averages")
        grades_panel.setMinimumWidth(260)
        grades_panel.setMaximumWidth(380)
        self.grade_rows: dict[str, tuple[Meter, QLabel]] = {}
        grades_grid = QGridLayout()
        grades_grid.setHorizontalSpacing(12)
        grades_grid.setVerticalSpacing(10)
        bounds = [lower for _, lower in GRADE_SCALE]
        for row, (letter, lower) in enumerate(GRADE_SCALE):
            upper = 100 if row == 0 else bounds[row - 1] - 1
            meter = Meter("accent", height=12)
            count = style.label("0", bold=True)
            count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grades_grid.addWidget(style.label(letter, 1.15, bold=True), row, 0)
            grades_grid.addWidget(meter, row, 1)
            grades_grid.addWidget(count, row, 2)
            grades_grid.addWidget(style.label(f"{lower:.0f}–{upper:.0f}" if lower else f"below {bounds[row - 1]:.0f}", 0.85, muted=True), row, 3)
            self.grade_rows[letter] = (meter, count)
        grades_grid.setColumnStretch(1, 1)
        grades_panel.body.addLayout(grades_grid)
        grades_panel.body.addStretch()

        subjects_panel = Panel("Subjects", "Class average in each subject")
        self.subjects_grid = QGridLayout()
        self.subjects_grid.setHorizontalSpacing(16)
        self.subjects_grid.setVerticalSpacing(10)
        subjects_panel.body.addLayout(self.subjects_grid)
        subjects_panel.body.addStretch()

        bottom = QHBoxLayout()
        bottom.setSpacing(16)
        bottom.addWidget(subjects_panel, stretch=2)
        bottom.addWidget(grades_panel, stretch=1)

        content = QWidget()
        content.setObjectName("DashboardContent")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(24, 20, 24, 20)
        content_layout.setSpacing(16)
        # Wrapped labels make the scroll area ignore the minimum height; enforce it.
        content_layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        content_layout.addLayout(header)
        content_layout.addWidget(self.today_label)
        content_layout.addWidget(kpi_panel)
        content_layout.addLayout(middle, stretch=1)
        content_layout.addLayout(bottom)
        content_layout.addWidget(assignments_panel)

        scroll = QScrollArea()
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)

        # --- empty state (no class yet) ---
        empty_page = QWidget()
        empty_label = QLabel("<h2>No class selected</h2><p>Create a class to see its overview.</p>")
        empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        create_button = QPushButton("Create a class…")
        create_button.clicked.connect(self.create_class_requested)
        empty_layout = QVBoxLayout(empty_page)
        empty_layout.addStretch()
        empty_layout.addWidget(empty_label)
        empty_layout.addWidget(create_button, alignment=Qt.AlignmentFlag.AlignCenter)
        empty_layout.addStretch()

        self.pages = QStackedWidget()
        self.pages.addWidget(empty_page)
        self.pages.addWidget(scroll)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.pages)

        self._apply_style()

    # --- public ----------------------------------------------------------------

    def set_class(self, class_id: int | None) -> None:
        if class_id != self.class_id:
            self._attention_expanded = False
        self.class_id = class_id
        self.refresh()

    def refresh(self) -> None:
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if school_class is None:
            self.pages.setCurrentIndex(0)
            return
        self.pages.setCurrentIndex(1)
        today = date.today()
        summary = self.dashboard.summary(school_class.id, today)

        self.date_label.setText(f"{today:%A}, {today.day} {today:%B}".upper())
        self.title_label.setText(f"Today in {school_class.name}")
        self._show_kpis(summary)
        self._show_today(today, summary)
        self.chart.set_days(summary.attendance_days, today)
        self._show_attention(summary.attention)
        self._show_assignments(summary.recent_assignments, summary.active_students)
        self._show_grades(summary.grade_distribution, summary.grade_names)
        self._show_subjects(summary.subjects)

    # --- Qt events -------------------------------------------------------------

    def showEvent(self, event) -> None:
        # Other pages may have changed students, attendance or scores meanwhile.
        super().showEvent(event)
        self.refresh()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    # --- helpers ---------------------------------------------------------------

    def _apply_style(self) -> None:
        self._border = style.border(self)
        self.setStyleSheet("#DashboardContent { background: palette(window); }" + style.card_stylesheet(self))
        for swatch, color in self.legend_swatches:
            swatch.setStyleSheet(f"background: {style.color(self, color).name()}; border-radius: 2px;")

    def _show_kpis(self, s: DashboardSummary) -> None:
        value, sub = self.kpis["Active students"]
        value.setText(str(s.active_students))
        sub.setText(f"{s.inactive_students} inactive" if s.inactive_students else "All active")

        value, sub = self.kpis["Attendance this week"]
        value.setText(_percent(s.week_rate))
        sub.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        if s.week_rate is None:
            sub.setText("Nothing recorded this week")
        elif s.previous_week_rate is None:
            sub.setText("No data for last week")
        else:
            change = s.week_rate - s.previous_week_rate
            sub.setText(f"{change:+.1f} pts vs last week")
            if abs(change) >= 0.05:
                style.set_color(sub, style.color(self, "accent" if change > 0 else "danger"))

        value, sub = self.kpis["Class average"]
        value.setText(_percent(s.class_average))
        sub.setText(
            f"Grade {letter_grade(s.class_average)} · weighted" if s.class_average is not None else "No scores yet"
        )

        value, sub = self.kpis["Missing work"]
        value.setText(str(s.missing_total))
        sub.setForegroundRole(QPalette.ColorRole.PlaceholderText)
        if s.missing_total:
            sub.setText("Scores missing on past assignments")
            style.set_color(sub, style.color(self, "warn"))
        else:
            sub.setText("Nothing missing")

    def _show_today(self, today: date, s: DashboardSummary) -> None:
        status = today_register(today, s.today_counts, s.active_students, s.absent_today)
        self.today_label.setVisible(status is not None)
        if status is not None:
            text, tone = status
            text = html.escape(text, quote=False)  # names may hold < or &
            if tone == "warn":  # not finished: offer to open it
                text = f'{text} <a href="take">Take attendance now</a>'
            self.today_label.setText(text)
            style.set_color(self.today_label, style.color(self, tone))

    def _toggle_attention(self) -> None:
        self._attention_expanded = not self._attention_expanded
        self._show_attention(self._attention)

    def _show_attention(self, items: list[AttentionItem]) -> None:
        self._attention = items
        _clear(self.attention_list)
        self.attention_count.setText(f"{len(items)} student{'' if len(items) == 1 else 's'}" if items else "")
        if not items:
            self.attention_list.addWidget(style.label("Nobody needs attention right now.", muted=True))
            return

        shown = items if self._attention_expanded else items[:ATTENTION_SHOWN]
        for i, item in enumerate(shown):
            color, soft = style.color(self, _KIND_COLOR[item.kind]), style.soft(self, _KIND_COLOR[item.kind])
            row = ClickableRow()
            row.setObjectName("AttentionRow")
            if item.kind in ("absent", "late"):
                row.setCursor(Qt.CursorShape.PointingHandCursor)
                row.setToolTip(f"Click to see {item.student.first_name}'s attendance history")
                row.clicked.connect(lambda sid=item.student.id: self.history_requested.emit(sid))
            else:  # grades or missing work
                row.setCursor(Qt.CursorShape.PointingHandCursor)
                row.setToolTip(f"Click to see {item.student.first_name}'s scores in the gradebook")
                row.clicked.connect(
                    lambda sid=item.student.id, sub=item.subject_id or 0: self.scores_requested.emit(sid, sub)
                )
            if i:
                row.setStyleSheet(f"#AttentionRow {{ border-top: 1px solid {self._border.name()}; }}")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 10, 0, 10)
            row_layout.setSpacing(12)

            initials = (item.student.first_name[:1] + item.student.last_name[:1]).upper()
            avatar = style.label(initials, 0.85, bold=True)
            avatar.setFixedSize(34, 34)
            avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
            avatar.setStyleSheet(f"background: {soft.name(QColor.NameFormat.HexArgb)}; color: {color.name()}; border: none; border-radius: 17px;")

            text = QVBoxLayout()
            text.setSpacing(1)
            text.addWidget(style.label(item.student.full_name, bold=True))
            text.addWidget(style.label(item.reason, 0.85, muted=True))

            badge = style.label(_KIND_LABEL[item.kind], 0.8, bold=True)
            badge.setStyleSheet(
                f"background: {soft.name(QColor.NameFormat.HexArgb)}; color: {color.name()}; border: none; border-radius: 9px; padding: 2px 8px;"
            )

            row_layout.addWidget(avatar)
            row_layout.addLayout(text, stretch=1)
            row_layout.addWidget(badge, alignment=Qt.AlignmentFlag.AlignVCenter)
            self.attention_list.addWidget(row)

        if len(items) > ATTENTION_SHOWN:
            if self._attention_expanded:
                text = "Show fewer"
            else:
                text = f"+ {len(items) - ATTENTION_SHOWN} more · Show all"
            more = style.label(f'<a href="toggle">{text}</a>', 0.85, muted=True)
            more.setContentsMargins(0, 8, 0, 0)
            more.linkActivated.connect(lambda _link: self._toggle_attention())
            self.attention_list.addWidget(more)

    def _show_assignments(self, assignments: list[AssignmentStats], active_students: int) -> None:
        grid = self.assignments_grid
        _clear(grid)
        if not assignments:
            grid.addWidget(style.label("No assignments yet. They will show up here once you add them.", muted=True), 0, 0)
            return

        headers = ("Assignment", "Subject", "Date", "Submitted", "Average")
        for col, text in enumerate(headers):
            caption = style.caption(text)
            if col == 4:
                caption.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(caption, 0, col)
        for row, a in enumerate(assignments, start=1):
            title = ClickableLabel(a.title, f"Click to open {a.title} in the {a.subject} gradebook")
            title.clicked.connect(lambda sid=a.subject_id, aid=a.id: self.gradebook_requested.emit(sid, aid))
            grid.addWidget(title, row, 0)
            subject = style.label(a.subject, 0.92, muted=True)
            subject.setToolTip(a.category)
            grid.addWidget(subject, row, 1)
            grid.addWidget(style.label(_short_date(a.date), 0.92, muted=True), row, 2)

            submitted = QHBoxLayout()
            submitted.setSpacing(8)
            meter = Meter(width=70, height=6)
            meter.set_value(a.submitted, active_students, "accent" if a.submitted >= active_students else "warn")
            submitted.addWidget(meter)
            count = style.label(f"{a.submitted}/{active_students}", 0.92, muted=True)
            submitted.addWidget(count)
            submitted.addStretch()
            grid.addLayout(submitted, row, 3)
            meter.setToolTip(submitted_tip(a))
            count.setToolTip(meter.toolTip())

            average = style.label("—" if a.average_percent is None else f"{a.average_percent:.0f}%", bold=True)
            average.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(average, row, 4)
        grid.setColumnStretch(0, 1)

    def _show_grades(self, distribution: dict[str, int], names: dict[str, list[str]]) -> None:
        """How many students have each letter grade; pointing at a row names them, best first."""
        biggest = max(distribution.values(), default=0) or 1
        for letter, (meter, count) in self.grade_rows.items():
            n = distribution.get(letter, 0)
            meter.set_value(n, biggest, "warn" if letter in ("D", "F") else "accent")
            count.setText(str(n))
            tip = f"{letter}:\n" + "\n".join(names[letter]) if names.get(letter) else ""
            meter.setToolTip(tip)
            count.setToolTip(tip)

    def _show_subjects(self, subjects: list[SubjectSummary]) -> None:
        grid = self.subjects_grid
        _clear(grid)
        if not subjects:
            hint = style.label('No subjects yet. Add them in <a href="subjects">Manage classes</a>.', muted=True)
            hint.setWordWrap(True)
            hint.linkActivated.connect(lambda _link: self.manage_subjects_requested.emit())
            grid.addWidget(hint, 0, 0)
            return

        for col, text in enumerate(("Subject", "Teacher", "Class average", f"Below {self.dashboard.pass_mark:.0f}%")):
            caption = style.caption(text)
            if col == 3:
                caption.setAlignment(Qt.AlignmentFlag.AlignRight)
            grid.addWidget(caption, 0, col)
        for row, s in enumerate(subjects, start=1):
            name = ClickableLabel(s.subject.name, f"Click to open the {s.subject.name} gradebook")
            name.clicked.connect(lambda sid=s.subject.id: self.gradebook_requested.emit(sid, 0))
            grid.addWidget(name, row, 0)
            grid.addWidget(style.label(s.subject.teacher or "You", 0.92, muted=True), row, 1)

            average = QHBoxLayout()
            average.setSpacing(10)
            meter = Meter(height=8)
            if s.average is not None:
                color = "danger" if s.average < self.dashboard.pass_mark else "warn" if s.average < 70 else "accent"
                meter.set_value(s.average, 100, color)
            average.addWidget(meter, stretch=1)
            value = style.label("No scores" if s.average is None else f"{s.average:.0f}% {letter_grade(s.average)}", 0.92, bold=s.average is not None, muted=s.average is None)
            value.setMinimumWidth(64)
            average.addWidget(value)
            grid.addLayout(average, row, 2)

            below = style.label(str(s.below_pass) if s.scored else "—", bold=bool(s.below_pass), muted=not s.below_pass)
            below.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if s.below_pass:
                style.set_color(below, style.color(self, "danger"))
                below.setToolTip(f"Under {self.dashboard.pass_mark:.0f}%:\n" + "\n".join(s.below_pass_names))
            grid.addWidget(below, row, 3)
        grid.setColumnStretch(2, 1)
