import sqlite3
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QSettings, QSignalBlocker, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.config import LOG_FILENAME, AppConfig, settings_dir
from app.repositories.class_repo import ClassRepository
from app.repositories.seating_repo import SeatingRepository
from app.repositories.student_repo import StudentRepository
from app.services.attendance import AttendanceService
from app.services.backup import copy_database, manual_backup_reminder
from app.services.dashboard import DashboardService
from app.services.gradebook import GradebookService
from app.services.rankings import RankingService
from app.services.roster import RosterError, RosterService, sister_class_name
from app.services.seating import SeatingService
from app.ui.dialogs.class_dialog import ClassDialog
from app.ui.dialogs.new_year_dialog import NewYearDialog
from app.ui.dialogs.shortcuts_dialog import ShortcutsDialog
from app.ui.dialogs.student_dialog import StudentDialog
from app.ui.dialogs.subject_dialog import SubjectDialog
from app.ui.files import ask_save_path
from app.ui.views.attendance_view import AttendanceView
from app.ui.views.classes_view import ClassesView
from app.ui.views.dashboard_view import DashboardView
from app.ui.views.gradebook_view import GradebookView
from app.ui.views.rankings_view import RankingsView
from app.ui.views.seating_view import SeatingView
from app.ui.views.settings_view import SettingsView

BOTTOM_PAGES = ("Settings",)  # pinned to the bottom of the sidebar


class MainWindow(QMainWindow):
    """Sidebar navigation and a stack of pages.

    The window keeps the current class and subject, which are chosen on the
    Classes page and shown in the title bar. Every page implements
    `set_class(class_id | None)` and is told whenever the class changes. Pages
    that work per subject (e.g. the gradebook) also implement `set_subject(subject_id | None)`.
    """

    def __init__(
        self,
        roster: RosterService,
        dashboard: DashboardService,
        attendance: AttendanceService,
        grades: GradebookService,
        config: AppConfig,
        settings: QSettings | None = None,
        save_config: Callable[[AppConfig], None] | None = None,
        restore_backup: Callable[[Path], Path] | None = None,
        seating: SeatingService | None = None,
    ):
        """`settings` keeps window state between sessions; None remembers nothing.
        `save_config` writes changes made on the Settings page; None keeps them for this session.
        `restore_backup` replaces the data with a backup's (see SettingsView); None hides Restore.
        `seating` defaults to one on the roster's database."""
        super().__init__()
        self.roster = roster
        self.config = config
        self.settings = settings
        self.class_id: int | None = None
        self.subject_id: int | None = None
        self._last_subject: dict[int, int] = self._saved_subjects()  # class id -> subject picked in it last
        self.resize(1100, 700)

        # --- pages ---
        self.dashboard_view = DashboardView(dashboard, roster)
        self.dashboard_view.create_class_requested.connect(lambda: self.new_class())
        self.dashboard_view.navigate_requested.connect(self.show_page)
        self.dashboard_view.manage_subjects_requested.connect(self.show_subjects)
        self.dashboard_view.day_requested.connect(self.show_attendance_day)
        self.dashboard_view.history_requested.connect(self.show_attendance_history)
        self.dashboard_view.scores_requested.connect(lambda sid, sub: self.show_student_scores(sid, sub or None))
        self.dashboard_view.gradebook_requested.connect(self.show_gradebook)
        self.attendance_view = AttendanceView(attendance, roster)
        self.attendance_view.class_selected.connect(self.select_class)
        self.attendance_view.navigate_requested.connect(self.show_page)
        self.attendance_view.scores_requested.connect(self.show_student_scores)
        self.attendance_view.edit_student_requested.connect(self.edit_student)
        self.gradebook_view = GradebookView(grades, roster)
        self.gradebook_view.pass_mark = config.pass_mark
        dashboard.pass_mark = config.pass_mark
        self.gradebook_view.manage_subjects_requested.connect(self.show_subjects)
        self.gradebook_view.subject_selected.connect(self.select_subject)
        self.gradebook_view.history_requested.connect(self.show_attendance_history)
        self.gradebook_view.edit_student_requested.connect(self.edit_student)
        self.rankings_view = RankingsView(RankingService(grades), roster)
        self.rankings_view.rankings.method = config.ranking_method
        self.rankings_view.pass_mark = config.pass_mark
        self.rankings_view.manage_subjects_requested.connect(self.show_subjects)
        self.rankings_view.navigate_requested.connect(self.show_page)
        self.rankings_view.subject_selected.connect(self.select_subject)
        self.rankings_view.student_requested.connect(self.show_student_scores)
        self.rankings_view.history_requested.connect(self.show_attendance_history)
        self.rankings_view.edit_student_requested.connect(self.edit_student)
        if seating is None:
            conn = roster.classes.conn
            seating = SeatingService(SeatingRepository(conn), StudentRepository(conn), ClassRepository(conn))
        self.seating_view = SeatingView(seating, roster)
        self.seating_view.history_requested.connect(self.show_attendance_history)
        self.seating_view.scores_requested.connect(self.show_student_scores)
        self.seating_view.edit_student_requested.connect(self.edit_student)
        self.settings_view = SettingsView(
            config,
            save_config,
            restore_backup,
            describe_data=roster.describe_data,
            last_backup=self._last_backup if settings is not None else None,
        )
        self.settings_view.restored.connect(self._data_replaced)
        self.settings_view.close_requested.connect(self.close)
        self.settings_view.back_up_requested.connect(self.back_up_now)
        self.settings_view.config_changed.connect(self._config_changed)
        self.classes_view = ClassesView(roster)
        self.classes_view.roster_view.create_class_requested.connect(lambda: self.new_class())
        self.classes_view.roster_view.history_requested.connect(self.show_attendance_history)
        self.classes_view.roster_view.scores_requested.connect(self.show_student_scores)
        self.classes_view.roster_view.class_requested.connect(self.select_class)
        self.classes_view.class_selected.connect(self.select_class)
        self.classes_view.subject_selected.connect(self.select_subject)
        self.classes_view.new_class_requested.connect(lambda term: self.new_class(term))
        self.classes_view.new_year_requested.connect(self.start_new_year)
        self.classes_view.rename_year_requested.connect(self.rename_year)
        self.classes_view.edit_class_requested.connect(self.edit_class)
        self.classes_view.delete_class_requested.connect(self.delete_class)
        self.classes_view.copy_class_requested.connect(self.copy_class)
        self.classes_view.new_subject_requested.connect(self.new_subject)
        self.classes_view.copy_subjects_requested.connect(self.copy_subjects)
        self.classes_view.edit_subject_requested.connect(self.edit_subject)
        self.classes_view.delete_subject_requested.connect(self.delete_subject)
        self.pages: list[tuple[str, QWidget]] = [
            ("Dashboard", self.dashboard_view),
            ("Attendance", self.attendance_view),
            ("Gradebook", self.gradebook_view),
            ("Rankings", self.rankings_view),
            ("Seating", self.seating_view),
            ("Manage classes", self.classes_view),
            ("Settings", self.settings_view),
        ]
        self.stack = QStackedWidget()
        for _name, page in self.pages:
            self.stack.addWidget(page)

        # --- sidebar ---
        # Two lists sharing one selection: the pages at the top, Settings at the bottom.
        self.nav = QListWidget()
        self.nav_bottom = QListWidget()
        for index, (name, _page) in enumerate(self.pages):
            keys = QKeySequence(f"Ctrl+{index + 1}")
            item = QListWidgetItem(name)
            item.setToolTip(f"{name} ({keys.toString(QKeySequence.SequenceFormat.NativeText)})")
            item.setData(Qt.ItemDataRole.UserRole, index)
            (self.nav_bottom if name in BOTTOM_PAGES else self.nav).addItem(item)
            QShortcut(keys, self, activated=lambda index=index: self.go_to(index))
        for nav in (self.nav, self.nav_bottom):
            # Follow the selection, not the current item: Qt moves the current item
            # (without selecting it) when an empty list gets focus.
            nav.itemSelectionChanged.connect(lambda nav=nav: self._nav_picked(nav))
        self.nav_bottom.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav_bottom.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.nav_bottom.setFixedHeight(
            self.nav_bottom.sizeHintForRow(0) * self.nav_bottom.count() + 2 * self.nav_bottom.frameWidth()
        )

        sidebar = QWidget()
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.addWidget(self.nav, stretch=1)
        sidebar_layout.addWidget(self.nav_bottom)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(sidebar)
        self.splitter.addWidget(self.stack)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([220, 880])
        self.splitter.setCollapsible(0, False)
        self.setCentralWidget(self.splitter)
        self._restore_window_state()

        self.statusBar().showMessage(f"Data file: {config.db_path}")
        self._build_menus()

        self.go_to(0)
        # Read both before select_class() picks (and saves) a subject of its own.
        saved_class, saved_subject = self._saved_id("class_id"), self._saved_id("subject_id")
        self.select_class(saved_class)
        if saved_subject is not None:
            self.select_subject(saved_subject)
        if self.settings is not None:
            self.show_page(str(self.settings.value("session/page", "")))  # last session's page
            tab = self._saved_id("attendance_tab")  # Day or Month
            if tab is not None and 0 <= tab < self.attendance_view.tabs.count():
                self.attendance_view.tabs.setCurrentIndex(tab)
            if self.settings.value("session/attendance_by_number", False, type=bool):
                self.attendance_view.set_order(by_number=True)
            if self.settings.value("session/gradebook_by_average", False, type=bool):
                self.gradebook_view.set_order(by_average=True)
            if self.settings.value("session/rankings_overall", False, type=bool):
                self.rankings_view.set_overall(True)
            if self.settings.value("session/seating_students_view", False, type=bool):
                self.seating_view.set_students_view(True)
            layout = self._saved_id("seating_layout")  # the seating plan shown last
            if layout is not None:
                self.seating_view.show_layout(layout)
            tab = self._saved_id("classes_tab")  # Students or Subjects
            if tab is not None and 0 <= tab < self.classes_view.tabs.count():
                self.classes_view.tabs.setCurrentIndex(tab)
            if self.settings.value("session/roster_show_inactive", False, type=bool):
                self.classes_view.roster_view.show_inactive.setChecked(True)
            sort = str(self.settings.value("session/roster_sort", ""))  # e.g. "0 asc"
            column, _, order = sort.partition(" ")
            if column.isdigit() and int(column) < self.classes_view.roster_view.model.columnCount():
                direction = Qt.SortOrder.DescendingOrder if order == "desc" else Qt.SortOrder.AscendingOrder
                self.classes_view.roster_view.table.sortByColumn(int(column), direction)
        self._remind_to_back_up()

    # --- menus ---------------------------------------------------------------

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        backup = file_menu.addAction("&Back up now…", self.back_up_now)
        backup.setShortcut(QKeySequence("Ctrl+Shift+B"))
        file_menu.addAction("&Open data folder", self.open_data_folder)
        file_menu.addAction("Open &log file", self.open_log_file)
        file_menu.addSeparator()
        quit_action = file_menu.addAction("&Quit", self.close)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)

        view_menu = self.menuBar().addMenu("&View")
        reload_action = view_menu.addAction("&Reload page", self.reload_page)
        reload_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Refresh))
        view_menu.addSeparator()
        # With Shift: Ctrl+Page Up / Page Down alone switch the tabs of the Attendance and Manage classes pages.
        previous_class = view_menu.addAction("&Previous class", lambda: self.step_class(-1))
        previous_class.setShortcut(QKeySequence("Ctrl+Shift+PgUp"))
        next_class = view_menu.addAction("&Next class", lambda: self.step_class(1))
        next_class.setShortcut(QKeySequence("Ctrl+Shift+PgDown"))
        go_to_class = view_menu.addAction("&Go to class…", self.go_to_class)
        go_to_class.setShortcut(QKeySequence("Ctrl+G"))

        help_menu = self.menuBar().addMenu("&Help")
        shortcuts = help_menu.addAction("&Keyboard shortcuts", self.show_shortcuts)
        shortcuts.setShortcut(QKeySequence(Qt.Key.Key_F1))
        help_menu.addSeparator()
        help_menu.addAction("&About Classroom Manager", self.show_about)

    def back_up_now(self) -> None:
        """Save a copy of the database wherever the teacher likes, e.g. a USB stick."""
        saved = str(self.settings.value("backup/folder", "")) if self.settings is not None else ""
        folder = Path(saved) if saved and Path(saved).is_dir() else Path.home()
        # Not "classroom_…": that prefix marks automatic backups, which get pruned. The time
        # keeps a second backup of the day from replacing the first one on the same stick.
        name = f"Classroom backup {datetime.now():%Y-%m-%d %H-%M}"
        dest = ask_save_path(self, "Back up now", name, "Classroom Manager backups", ".db", folder)
        if dest is None:
            return
        if dest.resolve() == self.config.db_path.resolve():
            QMessageBox.warning(self, "Back up now", "Choose another file than the data file itself.")
            return
        try:
            copy_database(self.config.db_path, dest)
        except (OSError, sqlite3.Error) as exc:
            QMessageBox.warning(self, "Back up now", f"The backup could not be saved:\n{exc}")
            return
        if self.settings is not None:
            self.settings.setValue("backup/folder", str(dest.parent))  # e.g. the USB stick, next time
            self.settings.setValue("backup/last", datetime.now().isoformat(timespec="seconds"))
        self.statusBar().showMessage(f"Backup saved to {dest}", 10_000)
        self.settings_view.refresh()

    def _last_backup(self) -> tuple[datetime, str] | None:
        """When Back up now last saved a copy and to which folder; None if it never did."""
        try:
            when = datetime.fromisoformat(str(self.settings.value("backup/last", "")))
        except ValueError:
            return None
        return when, str(self.settings.value("backup/folder", ""))

    def _remind_to_back_up(self, now: datetime | None = None) -> None:
        """Suggest Back up now in the status bar if no copy was saved elsewhere lately."""
        if self.settings is None or not self.roster.list_classes():
            return  # nothing worth saving yet
        try:
            last = datetime.fromisoformat(str(self.settings.value("backup/last", "")))
        except ValueError:
            last = None
        if reminder := manual_backup_reminder(last, now or datetime.now()):
            self.statusBar().showMessage(
                f"{reminder} Save a copy, e.g. on a USB stick: File → Back up now (Ctrl+Shift+B)."
            )

    def _config_changed(self, changed: AppConfig) -> None:
        """A setting was changed on the Settings page."""
        pass_mark_changed = changed.pass_mark != self.config.pass_mark
        method_changed = changed.ranking_method != self.config.ranking_method
        self.config = changed
        if method_changed:
            self.rankings_view.rankings.method = changed.ranking_method
            self.rankings_view.refresh()
        if pass_mark_changed:
            self.gradebook_view.pass_mark = changed.pass_mark
            self.gradebook_view.refresh()
            self.dashboard_view.dashboard.pass_mark = changed.pass_mark
            self.dashboard_view.refresh()
            self.rankings_view.pass_mark = changed.pass_mark
            self.rankings_view.refresh()

    def open_data_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.config.data_dir)))

    def reload_page(self) -> None:
        """Read the page shown from the database again."""
        if refresh := getattr(self.stack.currentWidget(), "refresh", None):
            refresh()
            self.statusBar().showMessage("Page reloaded", 3_000)

    def show_shortcuts(self) -> None:
        ShortcutsDialog(self).exec()

    def open_log_file(self) -> None:
        """Open the log (with the details of any error) in the system's text viewer."""
        log_file = settings_dir() / LOG_FILENAME
        target = log_file if log_file.exists() else settings_dir()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "About Classroom Manager",
            f"<h3>Classroom Manager {__version__}</h3>"
            "<p>Classes, attendance, grades and seating for one teacher, offline.</p>"
            f"<p>Data file:<br>{self.config.db_path}</p>"
            f"<p>Automatic backups:<br>{self.config.backup_dir}</p>",
        )

    # --- window state --------------------------------------------------------

    def _restore_window_state(self) -> None:
        if self.settings is None:
            return
        if geometry := self.settings.value("window/geometry"):
            self.restoreGeometry(geometry)
        if splitter := self.settings.value("window/splitter"):
            self.splitter.restoreState(splitter)

    def _saved_id(self, key: str) -> int | None:
        """A number (e.g. a class or subject id) saved last session, if any."""
        value = self.settings.value(f"session/{key}") if self.settings is not None else None
        try:
            return int(value) if value not in (None, "") else None
        except (TypeError, ValueError):
            return None

    def _saved_subjects(self) -> dict[int, int]:
        """The subject last picked in each class, saved as e.g. "3:7 4:9" (class id:subject id)."""
        saved = str(self.settings.value("session/class_subjects", "")) if self.settings is not None else ""
        classes = {c.id for c in self.roster.list_classes()}  # forget the classes deleted since
        picked = {}
        for pair in saved.split():
            class_id, _, subject_id = pair.partition(":")
            if class_id.isdigit() and subject_id.isdigit() and int(class_id) in classes:
                picked[int(class_id)] = int(subject_id)
        return picked

    def _save_selection(self) -> None:
        if self.settings is not None:
            self.settings.setValue("session/class_id", "" if self.class_id is None else self.class_id)
            self.settings.setValue("session/subject_id", "" if self.subject_id is None else self.subject_id)
            pairs = " ".join(f"{c}:{x}" for c, x in self._last_subject.items())
            self.settings.setValue("session/class_subjects", pairs)

    def closeEvent(self, event) -> None:
        if self.settings is not None:
            self.settings.setValue("window/geometry", self.saveGeometry())
            self.settings.setValue("window/splitter", self.splitter.saveState())
            self.settings.setValue("session/page", self.pages[self.stack.currentIndex()][0])
            self.settings.setValue("session/attendance_tab", self.attendance_view.tabs.currentIndex())
            self.settings.setValue("session/attendance_by_number", self.attendance_view.by_number)
            self.settings.setValue("session/gradebook_by_average", self.gradebook_view.by_average)
            self.settings.setValue("session/rankings_overall", self.rankings_view.overall)
            layout = self.seating_view.layout_id
            self.settings.setValue("session/seating_layout", "" if layout is None else layout)
            self.settings.setValue("session/seating_students_view", self.seating_view.students_view)
            self.settings.setValue("session/classes_tab", self.classes_view.tabs.currentIndex())
            roster_view = self.classes_view.roster_view
            self.settings.setValue("session/roster_show_inactive", roster_view.show_inactive.isChecked())
            order = "desc" if roster_view.proxy.sortOrder() == Qt.SortOrder.DescendingOrder else "asc"
            self.settings.setValue("session/roster_sort", f"{roster_view.proxy.sortColumn()} {order}")
            self.settings.sync()
        super().closeEvent(event)

    def go_to(self, index: int) -> None:
        """Show page `index` of `self.pages` and highlight it in the sidebar."""
        self.stack.setCurrentIndex(index)
        for nav in (self.nav, self.nav_bottom):
            rows = [r for r in range(nav.count()) if nav.item(r).data(Qt.ItemDataRole.UserRole) == index]
            with QSignalBlocker(nav):
                if rows:
                    nav.setCurrentRow(rows[0])
                else:
                    nav.clearSelection()

    def _nav_picked(self, nav: QListWidget) -> None:
        if selected := nav.selectedItems():
            self.go_to(selected[0].data(Qt.ItemDataRole.UserRole))

    def show_page(self, name: str) -> None:
        for index, (page_name, _page) in enumerate(self.pages):
            if page_name == name:
                self.go_to(index)
                return

    def show_attendance_day(self, day: date) -> None:
        """Open the daily register of `day` for the current class."""
        self.show_page("Attendance")
        self.attendance_view.register_combo.setCurrentIndex(0)  # the dashboard shows the daily register
        self.attendance_view.open_day(day)

    def show_attendance_history(self, student_id: int) -> None:
        """Show a student's daily attendance history over the Attendance page."""
        self.show_page("Attendance")
        self.attendance_view.register_combo.setCurrentIndex(0)  # the dashboard counts the daily register
        self.attendance_view.show_student_history(student_id)

    def show_gradebook(self, subject_id: int, assignment_id: int = 0) -> None:
        """Open the gradebook of `subject_id`, at `assignment_id`'s column if given."""
        self.select_subject(subject_id)
        self.show_page("Gradebook")
        if assignment_id:
            self.gradebook_view.go_to_assignment(assignment_id)

    def show_student_scores(self, student_id: int, subject_id: int | None = None) -> None:
        """Open the gradebook of `subject_id`, or of the current subject, at `student_id`'s row."""
        if subject_id is not None and subject_id != self.subject_id:
            self.select_subject(subject_id)
        self.show_page("Gradebook")
        self.gradebook_view.go_to_student(student_id)

    def edit_student(self, student_id: int) -> None:
        """Edit a student of the current class, e.g. their notes, over the page shown."""
        if self.class_id is None:
            return
        students = self.roster.list_students(self.class_id, include_inactive=True)
        student = next((s for s in students if s.id == student_id), None)
        if student is None:
            return
        dialog = StudentDialog(
            self.roster.save_student,
            student.class_id,
            student,
            parent=self,
            same_name=self.roster.same_name_students,
            suggest_no=lambda: self.roster.suggest_student_no(student.class_id),
        )
        if dialog.exec():
            self.classes_view.roster_view.refresh()
            if refresh := getattr(self.stack.currentWidget(), "refresh", None):
                refresh()  # the other pages read the students again when shown

    def show_subjects(self) -> None:
        """Open Manage classes on the Subjects tab of the current class."""
        self.show_page("Manage classes")
        self.classes_view.tabs.setCurrentWidget(self.classes_view.subject_box)

    def _data_replaced(self) -> None:
        """Reload every page after the whole database was swapped, e.g. by a restore."""
        self.attendance_view.clear_undo()  # its snapshots belong to the old data
        self.gradebook_view.clear_undo()
        self.seating_view.clear_undo()
        self.select_class(self.class_id)

    # --- classes -------------------------------------------------------------

    def select_class(self, class_id: int | None = None) -> None:
        """Make `class_id` current, or keep the current class, or fall back to the
        first class of the newest school year.

        Call it after any change to the classes so every page reloads.
        """
        classes = self.roster.list_classes()
        wanted = class_id if class_id is not None else self.class_id
        if wanted in [c.id for c in classes]:
            self.class_id = wanted
        else:
            terms = self.roster.list_terms()
            newest = [c for c in classes if terms and c.term == terms[0]] or classes
            self.class_id = newest[0].id if newest else None
        for _name, page in self.pages:
            page.set_class(self.class_id)
        self.select_subject()

    def step_class(self, step: int) -> None:
        """Go to the next (1) or previous (-1) class of the current class's school year,
        in Manage classes order, round from the last to the first; the page shown stays."""
        current = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if current is None:
            return
        classes = self.roster.list_classes(current.term)
        ids = [c.id for c in classes]
        if len(ids) < 2:
            self.statusBar().showMessage(f"{current.display_name} is the only class of its school year", 4000)
            return
        chosen = classes[(ids.index(current.id) + step) % len(ids)]
        self.select_class(chosen.id)
        self.statusBar().showMessage(f"Class: {chosen.display_name}", 4000)

    def go_to_class(self) -> None:
        """Ask which class to switch to, from every school year, newest first; the page shown stays."""
        order = {term: i for i, term in enumerate(self.roster.list_terms())}
        classes = sorted(self.roster.list_classes(), key=lambda c: order.get(c.term, len(order)))
        if not classes:
            self.statusBar().showMessage("There is no class yet: create one in Manage classes", 4000)
            return
        names = [c.display_name for c in classes]
        ids = [c.id for c in classes]
        current = ids.index(self.class_id) if self.class_id in ids else 0
        name, ok = QInputDialog.getItem(self, "Go to class", "Class:", names, current, False)
        if ok:
            chosen = classes[names.index(name)]
            self.select_class(chosen.id)
            self.statusBar().showMessage(f"Class: {chosen.display_name}", 4000)

    def new_class(self, term: str | None = None) -> None:
        """Ask for a new class, suggesting `term` (default: the newest school year)."""
        terms = self.roster.list_terms()
        if term is None:
            term = terms[0] if terms else ""
        dialog = ClassDialog(self.roster.save_class, parent=self, terms=terms, default_term=term)
        if dialog.exec() and dialog.saved:
            self.select_class(dialog.saved.id)

    def start_new_year(self, from_term: str = "") -> None:
        """Copy classes into a new school year, then switch to the first new class."""
        dialog = NewYearDialog(self.roster, from_term, parent=self)
        if dialog.exec() and dialog.created:
            self.select_class(dialog.created[0].id)

    def rename_year(self, term: str) -> None:
        """Ask for a new name for school year `term` and give it to every class in it."""
        count = len(self.roster.list_classes(term))
        what = f"the {count} class{'' if count == 1 else 'es'} of {term}" if term else "the classes without a school year"
        new, ok = QInputDialog.getText(self, "Rename school year", f"New school year for {what}:", text=term)
        if not ok:
            return
        try:
            changed = self.roster.rename_term(term, new)
        except RosterError as exc:
            QMessageBox.warning(self, "Rename school year", str(exc))
            return
        if changed:
            if self.classes_view.year == term:
                self.classes_view.year = " ".join(new.split())  # keep showing the renamed year
            self.select_class(self.class_id)

    def edit_class(self) -> None:
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if school_class is None:
            return
        dialog = ClassDialog(
            self.roster.save_class, school_class, parent=self, terms=self.roster.list_terms()
        )
        if dialog.exec():
            self.select_class(school_class.id)

    def copy_class(self) -> None:
        """Ask for a name, then set up a class like the current one in the same school year."""
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if school_class is None:
            return
        n = len(self.roster.list_subjects(school_class.id))
        name, ok = QInputDialog.getText(
            self,
            "Copy class",
            f"Name of the new class, which gets the {n} subject{'' if n == 1 else 's'} of "
            f"{school_class.display_name} but no students:",
            text=sister_class_name(school_class.name),
        )
        if not ok:
            return
        try:
            new_class = self.roster.copy_class(school_class.id, name)
        except RosterError as exc:
            QMessageBox.warning(self, "Copy class", str(exc))
            return
        self.select_class(new_class.id)

    def delete_class(self) -> None:
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if school_class is None:
            return
        students = self.roster.list_students(school_class.id, include_inactive=True)
        subjects = self.roster.list_subjects(school_class.id)
        also = [
            f"{len(items)} {noun}{'' if len(items) == 1 else 's'}"
            for items, noun in ((students, "student"), (subjects, "subject"))
            if items
        ]
        question = f"Delete the class {school_class.display_name}"
        question += f" with its {' and '.join(also)}?" if also else "?"
        answer = QMessageBox.question(self, "Delete class", question + "\n\nThis can't be undone.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.roster.delete_class(school_class.id)
        except RosterError as exc:
            QMessageBox.information(self, "Delete class", str(exc))
            return
        same_year = self.roster.list_classes(school_class.term)  # stay in the year being tidied up
        self.select_class(same_year[0].id if same_year else None)

    # --- subjects ------------------------------------------------------------

    def select_subject(self, subject_id: int | None = None) -> None:
        """Make `subject_id` current within the current class.

        Falls back to the subject last picked in this class, then to the first one.
        Call it after any change to the subjects so every page reloads.
        """
        subject_ids = [s.id for s in self.roster.list_subjects(self.class_id)] if self.class_id else []
        for wanted in (subject_id, self._last_subject.get(self.class_id or 0)):
            if wanted in subject_ids:
                self.subject_id = wanted
                break
        else:
            self.subject_id = subject_ids[0] if subject_ids else None
        if self.class_id is not None and self.subject_id is not None:
            self._last_subject[self.class_id] = self.subject_id
        for _name, page in self.pages:
            if set_subject := getattr(page, "set_subject", None):
                set_subject(self.subject_id)
        self._update_title()
        self._save_selection()

    def new_subject(self) -> None:
        if self.class_id is None:
            return
        dialog = SubjectDialog(
            self.roster.save_subject,
            self.class_id,
            parent=self,
            names=self.roster.subject_names(),
            teachers=self.roster.teacher_names(),
        )
        if dialog.exec() and dialog.saved:
            self.select_subject(dialog.saved.id)

    def copy_subjects(self) -> None:
        """Ask which class to copy subjects from, then add the ones this class lacks."""
        if self.class_id is None:
            return
        counts = self.roster.class_counts()
        order = {term: i for i, term in enumerate(self.roster.list_terms())}  # newest year first
        sources = sorted(
            (c for c in self.roster.list_classes() if c.id != self.class_id and counts.get(c.id, (0, 0))[1]),
            key=lambda c: order.get(c.term, len(order)),
        )
        if not sources:
            QMessageBox.information(self, "Copy subjects", "No other class has subjects yet.")
            return
        names = [f"{c.display_name} · {counts[c.id][1]} subject{'' if counts[c.id][1] == 1 else 's'}" for c in sources]
        name, ok = QInputDialog.getItem(self, "Copy subjects", "Copy the subjects and teachers of:", names, 0, False)
        if not ok:
            return
        source = sources[names.index(name)]
        try:
            added = self.roster.copy_subjects(source.id, self.class_id)
        except RosterError as exc:
            QMessageBox.warning(self, "Copy subjects", str(exc))
            return
        if not added:
            QMessageBox.information(
                self, "Copy subjects", f"This class already has every subject of {source.display_name}."
            )
            return
        self.select_subject(added[0].id)
        self.statusBar().showMessage(
            f"Added {len(added)} subject{'' if len(added) == 1 else 's'} from {source.display_name}", 5_000
        )

    def edit_subject(self) -> None:
        subject = self.roster.get_subject(self.subject_id) if self.subject_id is not None else None
        if subject is None:
            return
        dialog = SubjectDialog(
            self.roster.save_subject, subject.class_id, subject, parent=self, teachers=self.roster.teacher_names()
        )
        if dialog.exec():
            self.select_subject(subject.id)

    def delete_subject(self) -> None:
        subject = self.roster.get_subject(self.subject_id) if self.subject_id is not None else None
        if subject is None:
            return
        taught = f" (taught by {subject.teacher})" if subject.teacher else ""
        answer = QMessageBox.question(
            self, "Delete subject", f"Delete the subject {subject.name}{taught}?\n\nThis can't be undone."
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.roster.delete_subject(subject.id)
        except RosterError as exc:
            QMessageBox.information(self, "Delete subject", str(exc))
            return
        self.select_subject()

    def _update_title(self) -> None:
        """Show the current class and subject, now that the sidebar has no pickers."""
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        subject = self.roster.get_subject(self.subject_id) if self.subject_id is not None else None
        context = " · ".join(
            x for x in (school_class and school_class.display_name, subject and subject.name) if x
        )
        self.setWindowTitle(f"Classroom Manager — {context}" if context else "Classroom Manager")
