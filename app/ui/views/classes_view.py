from PySide6.QtCore import QPoint, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.export import write_year_roster_csv, write_year_roster_xlsx
from app.services.roster import RosterService
from app.ui.files import ask_save_path
from app.ui.views.roster_view import RosterView

ALL_YEARS = "\0all"  # year-filter value meaning "show every school year"


def _table(headers: tuple[str, ...]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.verticalHeader().setVisible(False)
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    header.setStretchLastSection(True)
    return table


def _item(text: str, data: int | None = None, align_right: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    if data is not None:
        item.setData(Qt.ItemDataRole.UserRole, data)
    if align_right:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return item


class ClassesView(QWidget):
    """Classes by school year, and the students and subjects of the selected class.

    The Students tab is the full roster (search, add, edit, deactivate). This is where the app's current class and subject are chosen: clicking a row
    makes it current for every page, and switching the school year switches to a
    class of that year. The buttons only emit requests; the main window runs the
    dialogs and owns the current selection.
    """

    class_selected = Signal(int)
    subject_selected = Signal(int)
    new_class_requested = Signal(str)  # school year to suggest for the new class
    new_year_requested = Signal(str)  # school year to copy classes from
    rename_year_requested = Signal(str)  # school year to rename ("" = classes without one)
    edit_class_requested = Signal()
    copy_class_requested = Signal()
    delete_class_requested = Signal()
    new_subject_requested = Signal()
    copy_subjects_requested = Signal()
    edit_subject_requested = Signal()
    delete_subject_requested = Signal()

    def __init__(self, roster: RosterService, parent: QWidget | None = None):
        super().__init__(parent)
        self.roster = roster
        self.class_id: int | None = None
        self.subject_id: int | None = None
        self.year: str | None = None  # school year shown; "" = classes without one

        # --- school year ---
        self.year_combo = QComboBox()
        self.year_combo.setMinimumContentsLength(14)
        self.year_combo.activated.connect(self._on_year_picked)
        year_row = QHBoxLayout()
        year_row.addWidget(QLabel("School year:"))
        year_row.addWidget(self.year_combo)
        year_row.addStretch()
        self.new_year_button = QPushButton("New school year…")
        self.new_year_button.setToolTip("Create next year's classes from this year's")
        self.new_year_button.clicked.connect(
            lambda: self.new_year_requested.emit("" if self.year == ALL_YEARS else self.year or "")
        )
        self.rename_year_button = QPushButton("Rename year…")
        self.rename_year_button.setToolTip("Change the school year of every class in it, e.g. to fix a typo")
        self.rename_year_button.clicked.connect(self._rename_year)
        self.export_year_button = QPushButton("Export year…")
        self.export_year_button.setToolTip(
            "Save the students of every class shown in one CSV file, or an Excel workbook with a sheet per class"
        )
        self.export_year_button.clicked.connect(self.export_year)
        year_row.addWidget(self.export_year_button)
        year_row.addWidget(self.rename_year_button)
        year_row.addWidget(self.new_year_button)

        # --- classes ---
        self.class_table = _table(("Class", "School year", "Students", "Subjects"))
        self.class_table.horizontalHeader().setStretchLastSection(False)
        self.class_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.class_table.itemSelectionChanged.connect(self._on_class_clicked)
        self.class_table.doubleClicked.connect(lambda _index: self.edit_class_requested.emit())
        self.class_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.class_table.customContextMenuRequested.connect(self._show_class_menu)
        new_class = QPushButton("New class…")
        new_class.clicked.connect(
            lambda: self.new_class_requested.emit("" if self.year == ALL_YEARS else self.year or "")
        )
        self.edit_class_button = QPushButton("Edit…")
        self.edit_class_button.clicked.connect(self.edit_class_requested)
        self.delete_class_button = QPushButton("Delete")
        self.delete_class_button.clicked.connect(self.delete_class_requested)
        self.copy_class_button = QPushButton("Copy…")
        self.copy_class_button.setToolTip("A new class in the same school year with this class's subjects, e.g. 7C like 7B")
        self.copy_class_button.clicked.connect(self.copy_class_requested)

        class_buttons = QHBoxLayout()
        class_buttons.addWidget(new_class)
        class_buttons.addWidget(self.copy_class_button)
        class_buttons.addStretch()
        class_buttons.addWidget(self.edit_class_button)
        class_buttons.addWidget(self.delete_class_button)
        class_box = QGroupBox("Classes")
        class_layout = QVBoxLayout(class_box)
        class_layout.addWidget(self.class_table)
        class_layout.addLayout(class_buttons)

        # --- subjects of the selected class ---
        self.subject_table = _table(("Subject", "Teacher"))
        self.subject_table.itemSelectionChanged.connect(self._on_subject_clicked)
        self.subject_table.doubleClicked.connect(lambda _index: self.edit_subject_requested.emit())
        self.subject_table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.subject_table.customContextMenuRequested.connect(self._show_subject_menu)
        self.new_subject_button = QPushButton("Add subject…")
        self.new_subject_button.clicked.connect(self.new_subject_requested)
        self.copy_subjects_button = QPushButton("Copy from class…")
        self.copy_subjects_button.setToolTip("Add the subjects and teachers of another class")
        self.copy_subjects_button.clicked.connect(self.copy_subjects_requested)
        self.edit_subject_button = QPushButton("Edit…")
        self.edit_subject_button.clicked.connect(self.edit_subject_requested)
        self.delete_subject_button = QPushButton("Delete")
        self.delete_subject_button.clicked.connect(self.delete_subject_requested)
        self.subject_hint = QLabel()
        self.subject_hint.setWordWrap(True)
        self.subject_hint.setForegroundRole(QPalette.ColorRole.PlaceholderText)

        subject_buttons = QHBoxLayout()
        subject_buttons.addWidget(self.new_subject_button)
        subject_buttons.addWidget(self.copy_subjects_button)
        subject_buttons.addStretch()
        subject_buttons.addWidget(self.edit_subject_button)
        subject_buttons.addWidget(self.delete_subject_button)
        self.subject_box = QWidget()
        subject_layout = QVBoxLayout(self.subject_box)
        subject_layout.addWidget(self.subject_table)
        subject_layout.addWidget(self.subject_hint)
        subject_layout.addLayout(subject_buttons)

        # --- students and subjects of the selected class ---
        self.roster_view = RosterView(roster)
        self.roster_view.students_changed.connect(self.refresh)  # student counts
        self.tabs = QTabWidget()
        self.tabs.addTab(self.roster_view, "Students")
        self.tabs.addTab(self.subject_box, "Subjects")

        intro = QLabel(
            "<h2>Manage classes</h2><p>Click a class to see its students and subjects; the "
            "class and subject you pick are used on the other pages. A class is a group of "
            "students in one school year; each subject taught to it has its own gradebook. "
            "A class or subject can only be deleted while nothing is recorded in it.</p>"
        )
        intro.setWordWrap(True)

        columns = QHBoxLayout()
        columns.addWidget(class_box, stretch=1)
        columns.addWidget(self.tabs, stretch=2)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(year_row)
        layout.addLayout(columns, stretch=1)

        remove = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.class_table, activated=self._delete_class_by_key)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.subject_table, activated=self._delete_subject_by_key)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        # F2 edits, as in a file manager (Enter is taken by the class list beside them).
        edit = QShortcut(QKeySequence(Qt.Key.Key_F2), self.class_table, activated=self._edit_class_by_key)
        edit.setContext(Qt.ShortcutContext.WidgetShortcut)
        edit = QShortcut(QKeySequence(Qt.Key.Key_F2), self.subject_table, activated=self._edit_subject_by_key)
        edit.setContext(Qt.ShortcutContext.WidgetShortcut)
        # Shift+F10 or the menu key, like a right-click on the selected row
        for keys in ("Shift+F10", QKeySequence(Qt.Key.Key_Menu)):
            menu_key = QShortcut(QKeySequence(keys), self.class_table, activated=self._show_current_class_menu)
            menu_key.setContext(Qt.ShortcutContext.WidgetShortcut)
            menu_key = QShortcut(QKeySequence(keys), self.subject_table, activated=self._show_current_subject_menu)
            menu_key.setContext(Qt.ShortcutContext.WidgetShortcut)

        self.refresh()

    # --- page protocol -----------------------------------------------------

    def set_class(self, class_id: int | None) -> None:
        self.class_id = class_id
        self.roster_view.set_class(class_id)
        self.refresh()

    def set_subject(self, subject_id: int | None) -> None:
        self.subject_id = subject_id
        self.refresh()  # the class list shows subject counts too

    def showEvent(self, event) -> None:
        # Attendance or grades recorded meanwhile can change what may be deleted.
        super().showEvent(event)
        self.refresh()

    # --- helpers -------------------------------------------------------------

    def refresh(self) -> None:
        current = self.roster.get_class(self.class_id) if self.class_id is not None else None
        terms = self.roster.list_terms()
        classes = self.roster.list_classes()
        if self.year != ALL_YEARS and current is not None:
            self.year = current.term  # show the year of the class being worked on
        elif self.year is None or (self.year != ALL_YEARS and self.year not in terms):
            self.year = terms[0] if terms else ALL_YEARS

        with QSignalBlocker(self.year_combo):
            self.year_combo.clear()
            for term in terms:
                self.year_combo.addItem(term, term)
            if any(not c.term for c in classes):
                self.year_combo.addItem("No school year", "")
            self.year_combo.addItem("All years", ALL_YEARS)
            self.year_combo.setCurrentIndex(max(0, self.year_combo.findData(self.year)))

        self.new_year_button.setEnabled(bool(classes))
        self.export_year_button.setEnabled(bool(classes))
        self.rename_year_button.setEnabled(self._year_to_rename() is not None)
        shown = classes if self.year == ALL_YEARS else [c for c in classes if c.term == self.year]
        self.class_table.setColumnHidden(1, self.year != ALL_YEARS)
        counts = self.roster.class_counts()
        inactive = self.roster.inactive_counts()
        with QSignalBlocker(self.class_table):
            self.class_table.setRowCount(0)
            for school_class in shown:
                row = self.class_table.rowCount()
                self.class_table.insertRow(row)
                students, subjects = counts.get(school_class.id, (0, 0))
                self.class_table.setItem(row, 0, _item(school_class.name, school_class.id))
                self.class_table.setItem(row, 1, _item(school_class.term))
                students_item = _item(str(students), align_right=True)
                tip = f"{students} active student{'' if students == 1 else 's'}"
                if n := inactive.get(school_class.id, 0):
                    tip += f" · {n} inactive, kept for their records"
                students_item.setToolTip(tip)
                self.class_table.setItem(row, 2, students_item)
                subjects_item = _item(str(subjects), align_right=True)
                if subjects:
                    names = [s.name for s in self.roster.list_subjects(school_class.id)]
                    subjects_item.setToolTip(", ".join(names))
                self.class_table.setItem(row, 3, subjects_item)
                if school_class.id == self.class_id:
                    self.class_table.selectRow(row)
        has_class = self.class_id is not None
        self.edit_class_button.setEnabled(has_class)
        self.copy_class_button.setEnabled(has_class)
        self.delete_class_button.setEnabled(has_class)
        self._refresh_subjects()
        if self.roster_view.class_id == self.class_id:  # set_class() hands a new class over itself
            self.roster_view.refresh()

    def _refresh_subjects(self) -> None:
        school_class = self.roster.get_class(self.class_id) if self.class_id is not None else None
        subjects = self.roster.list_subjects(school_class.id) if school_class else []
        with QSignalBlocker(self.subject_table):
            self.subject_table.setRowCount(0)
            for row, subject in enumerate(subjects):
                self.subject_table.insertRow(row)
                self.subject_table.setItem(row, 0, _item(subject.name, subject.id))
                self.subject_table.setItem(row, 1, _item(subject.teacher or "You"))
                if subject.id == self.subject_id:
                    self.subject_table.selectRow(row)

        students = len(self.roster.list_students(school_class.id)) if school_class else 0
        self.tabs.setTabText(0, f"Students ({students})" if school_class else "Students")
        self.tabs.setTabText(1, f"Subjects ({len(subjects)})" if school_class else "Subjects")
        self.subject_box.setEnabled(school_class is not None)
        if school_class is None:
            self.subject_hint.setText("Create a class first.")
        elif not subjects:
            self.subject_hint.setText("No subjects yet. Add the subjects taught to this class.")
        else:
            self.subject_hint.setText("")
        self.subject_hint.setVisible(bool(self.subject_hint.text()))
        has_subject = self.subject_id is not None and bool(subjects)
        self.edit_subject_button.setEnabled(has_subject)
        self.delete_subject_button.setEnabled(has_subject)

    def _delete_class_by_key(self) -> None:
        if self.delete_class_button.isEnabled():
            self.delete_class_requested.emit()  # the main window asks first

    def _show_class_menu(self, pos) -> None:
        self._open_class_menu(self.class_table.rowAt(pos.y()), pos)

    def _show_current_class_menu(self) -> None:
        row = self.class_table.currentRow()
        self._open_class_menu(row, self.class_table.visualRect(self.class_table.currentIndex()).center())

    def _open_class_menu(self, row: int, pos) -> None:
        if row < 0:
            return
        self.class_table.selectRow(row)  # makes it the current class
        if menu := self.class_menu():
            menu.exec(self.class_table.viewport().mapToGlobal(pos))
            menu.deleteLater()  # a new one is made for each right-click

    def class_menu(self) -> QMenu:
        """What can be done with the current class, for a right-click on its row."""
        menu = QMenu(self)
        edit = menu.addAction("Edit…\tF2", self.edit_class_requested.emit)
        edit.setEnabled(self.edit_class_button.isEnabled())
        menu.addAction("Copy…", self.copy_class_requested.emit)
        delete = menu.addAction("Delete…\tDelete", self.delete_class_requested.emit)
        delete.setEnabled(self.delete_class_button.isEnabled())
        menu.addSeparator()
        menu.addAction("Subjects", lambda: self.tabs.setCurrentWidget(self.subject_box))
        menu.addAction("Students", lambda: self.tabs.setCurrentWidget(self.roster_view))
        return menu

    def _show_subject_menu(self, pos) -> None:
        self._open_subject_menu(self.subject_table.rowAt(pos.y()), pos)

    def _show_current_subject_menu(self) -> None:
        """Also with no subject yet, to offer Add subject…."""
        row = self.subject_table.currentRow()
        rect = self.subject_table.visualRect(self.subject_table.currentIndex()) if row >= 0 else None
        self._open_subject_menu(row, rect.center() if rect else QPoint(0, 0))

    def _open_subject_menu(self, row: int, pos) -> None:
        if row >= 0:
            self.subject_table.selectRow(row)  # makes it the current subject
        if menu := self.subject_menu():
            menu.exec(self.subject_table.viewport().mapToGlobal(pos))
            menu.deleteLater()

    def subject_menu(self) -> QMenu:
        """What can be done with the current subject, or in the empty list, for a right-click."""
        menu = QMenu(self)
        menu.addAction("Add subject…", self.new_subject_requested.emit)
        menu.addAction("Copy from class…", self.copy_subjects_requested.emit)
        menu.addSeparator()
        edit = menu.addAction("Edit…\tF2", self.edit_subject_requested.emit)
        edit.setEnabled(self.edit_subject_button.isEnabled())
        delete = menu.addAction("Delete…\tDelete", self.delete_subject_requested.emit)
        delete.setEnabled(self.delete_subject_button.isEnabled())
        return menu

    def _edit_class_by_key(self) -> None:
        if self.edit_class_button.isEnabled():
            self.edit_class_requested.emit()

    def _edit_subject_by_key(self) -> None:
        if self.edit_subject_button.isEnabled():
            self.edit_subject_requested.emit()

    def _delete_subject_by_key(self) -> None:
        if self.delete_subject_button.isEnabled():
            self.delete_subject_requested.emit()  # the main window asks first

    def export_year(self) -> None:
        """Save the active students of every class shown, class by class, in one CSV."""
        classes = self.roster.list_classes(None if self.year == ALL_YEARS else self.year or "")
        if not classes:
            return
        name = {ALL_YEARS: "All years", "": "No school year"}.get(self.year, self.year)
        path = ask_save_path(
            self, "Export year", f"{name} students", "CSV files", ".csv", others=(("Excel workbooks", ".xlsx"),)
        )
        if path is None:
            return
        rows = [(c.display_name if self.year == ALL_YEARS else c.name, self.roster.list_students(c.id))
                for c in classes]  # fmt: skip
        try:
            if path.suffix.lower() == ".xlsx":  # a sheet per class
                write_year_roster_xlsx(path, rows)
            else:
                write_year_roster_csv(path, rows)
        except OSError as exc:
            QMessageBox.warning(self, "Export year", f"The file could not be saved:\n{exc}")
            return
        n = sum(len(students) for _name, students in rows)
        QMessageBox.information(
            self, "Export year",
            f"Saved {n} student{'' if n == 1 else 's'} of {len(classes)} class{'' if len(classes) == 1 else 'es'} to\n{path}",
        )  # fmt: skip

    def _year_to_rename(self) -> str | None:
        """The school year shown, or the current class's while all years are shown."""
        if self.year != ALL_YEARS:
            return self.year if self.roster.list_classes(self.year or "") else None
        current = self.roster.get_class(self.class_id) if self.class_id is not None else None
        return current.term if current is not None else None

    def _rename_year(self) -> None:
        if (year := self._year_to_rename()) is not None:
            self.rename_year_requested.emit(year)

    def _selected_id(self, table: QTableWidget) -> int | None:
        rows = table.selectionModel().selectedRows()
        return table.item(rows[0].row(), 0).data(Qt.ItemDataRole.UserRole) if rows else None

    def _on_class_clicked(self) -> None:
        class_id = self._selected_id(self.class_table)
        if class_id is not None and class_id != self.class_id:
            self.class_selected.emit(class_id)

    def _on_subject_clicked(self) -> None:
        subject_id = self._selected_id(self.subject_table)
        if subject_id is not None and subject_id != self.subject_id:
            self.subject_selected.emit(subject_id)

    def _on_year_picked(self, _index: int) -> None:
        """Show another school year, and switch to one of its classes so every page follows."""
        self.year = self.year_combo.currentData()
        current = self.roster.get_class(self.class_id) if self.class_id is not None else None
        if self.year != ALL_YEARS and (current is None or current.term != self.year):
            in_year = self.roster.list_classes(self.year)
            if in_year:
                self.class_selected.emit(in_year[0].id)
                return
        self.refresh()
