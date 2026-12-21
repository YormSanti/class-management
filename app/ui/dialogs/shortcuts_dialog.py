from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QLineEdit,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.roster import fold

# (where, keys, what they do); keep in step with the shortcuts set up on each page.
SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    ("Anywhere", "Ctrl+1 … Ctrl+7", "Switch page, in sidebar order"),
    ("Anywhere", "Ctrl+Shift+Page Down  Ctrl+Shift+Page Up", "Next or previous class of the school year"),
    ("Anywhere", "Ctrl+G", "Go to another class, of any school year"),
    ("Anywhere", "Ctrl+Shift+B", "Back up now"),
    ("Anywhere", "F5", "Reload the page shown"),
    ("Anywhere", "Ctrl+P", "Save PDF…: the gradebook, ranking, seating plan, class list, month or history shown, to print"),
    ("Anywhere", "F1", "This list"),
    ("Attendance, Day tab", "P  L  A  E", "Mark present, late, absent or excused and go to the next student"),
    ("Attendance, Day tab", "1  2  3  4, Space", "The same from the number pad; Space marks present"),
    ("Attendance, Day tab", "Delete", "Clear the student's mark"),
    ("Attendance, Day tab", "N or Enter", "Write a note; Enter or Esc to finish, ↑ ↓ for the next note"),
    ("Attendance, Day tab", "H", "Show the student's attendance history"),
    ("Attendance, Day tab", "U", "Go to the next student not marked yet"),
    ("Attendance, Day tab", "Shift+F10", "List what can be done for the selected student, like right-clicking them"),
    ("Attendance, Day tab", "D", "Mark the student for several days, e.g. a sick note"),
    ("Attendance, Day tab", "Alt+Left  Alt+Right", "Previous or next school day"),
    ("Attendance, Day tab", "Alt+Home", "Today"),
    ("Attendance, Day tab", "Ctrl+Enter", "Mark the rest present"),
    ("Attendance, Day tab", "Ctrl+Shift+C", "Copy the day's absences, e.g. for the school office"),
    ("Attendance, Day tab", "Ctrl+Z", "Undo the last change"),
    ("Attendance, Day tab", "Ctrl+Y", "Redo what was undone"),
    ("Attendance, Day tab", "Ctrl+F", "Find a student by name or number; Enter goes back to the list"),
    ("Attendance, Month tab", "Enter", "Open the selected day"),
    ("Attendance, Month tab", "H", "Show the selected student's attendance history"),
    ("Attendance, Month tab", "Shift+F10", "List what can be done with the selected mark or name, like right-clicking it"),
    ("Attendance, Month tab", "Alt+Left  Alt+Right, Page Up  Page Down", "Previous or next month"),
    ("Attendance, Month tab", "Alt+Home", "This month"),
    ("Attendance, Month tab", "Ctrl+C", "Copy the month as a table, to paste into a spreadsheet"),
    ("Attendance, Month tab", "Ctrl+F", "Find a student's row by name or number; Enter goes back to the table"),
    ("Attendance history", "Ctrl+C", "Copy the totals and the days not present, e.g. for a message to parents"),
    ("Attendance history", "Enter", "Open the selected day or month"),
    ("Gradebook", "0-9, ex", "Type a score in the selected cell: points, a percentage (85%), points out of a total (17/20) or ex for exempt"),
    ("Gradebook", "Enter", "Save the score and go to the next student"),
    ("Gradebook", "Shift+Enter", "Save the score and go back to the student before"),
    ("Gradebook", "Delete", "Clear the selected scores"),
    ("Gradebook", "Shift+F10", "List what can be done with the selected scores or name, like right-clicking them"),
    ("Gradebook", "Ctrl+C  Ctrl+V", "Copy the selected scores, or paste scores copied from a spreadsheet"),
    ("Gradebook", "Ctrl+Z", "Undo the last change to the scores"),
    ("Gradebook", "Ctrl+Y", "Redo what was undone"),
    ("Gradebook", "Ctrl+F", "Find a student by name or number"),
    ("Gradebook", "Ctrl+N", "Add an assignment"),
    ("Gradebook", "Ctrl+E", "Edit the assignment of the selected column, e.g. its date or maximum"),
    ("Gradebook", "Ctrl+Page Down  Ctrl+Page Up", "Next or previous subject of the class"),
    ("Gradebook", "Alt+W", "Choose which category's assignments to show, or all of them"),
    ("Grade categories", "Ctrl+N", "Add a category"),
    ("Grade categories", "Enter or F2", "Edit the selected category"),
    ("Grade categories", "Delete", "Delete the selected category, while no assignment is in it"),
    ("Rankings", "Alt+R", "Choose what to rank by: all subjects or one of them"),
    ("Rankings", "Ctrl+F", "Find a student's place by name or number; Enter goes to it"),
    ("Rankings", "Ctrl+C", "Copy the ranking, to paste into a spreadsheet"),
    ("Rankings", "Enter", "Show the selected student's scores in the gradebook (or double-click them)"),
    ("Rankings", "Shift+F10", "List what can be done for the selected student, like right-clicking them"),
    ("Seating", "Enter or Space", "Pick up the selected student, or put the student picked up in the selected seat"),
    ("Seating", "Esc", "Put the student picked up down again"),
    ("Seating", "Delete", "Take the selected student out of their seat"),
    ("Seating", "Shift+F10", "List what can be done with the selected seat, e.g. say there's no desk, or student not seated"),
    ("Seating", "Ctrl+F", "Find a student's seat by name or number; Enter goes to it"),
    ("Seating", "Ctrl+C", "Copy the plan as a table of names, to paste into a spreadsheet"),
    ("Seating", "Ctrl+Page Down  Ctrl+Page Up", "Show the class's next or previous seating plan"),
    ("Seating", "Ctrl+Z", "Undo the last change to the plan"),
    ("Seating", "Ctrl+Y", "Redo what was undone"),
    ("Manage classes", "F2", "Edit the selected class"),
    ("Manage classes", "Delete", "Delete the selected class, while nothing is recorded in it"),
    ("Manage classes", "Shift+F10", "List what can be done with the selected class, like right-clicking it"),
    ("Subjects", "F2", "Edit the selected subject"),
    ("Subjects", "Delete", "Delete the selected subject, while nothing is recorded in it"),
    ("Subjects", "Shift+F10", "List what can be done with the selected subject, like right-clicking it"),
    ("Students", "Ctrl+F", "Search; Enter goes to the first student found, Esc clears the search"),
    ("Students", "Ctrl+N", "Add a student"),
    ("Add student", "Ctrl+Enter", "Save and add another"),
    ("Students", "Enter or F2", "Edit the selected student"),
    ("Students", "Delete", "Delete the selected student, or deactivate them if anything is recorded"),
    ("Students", "Shift+F10", "List what can be done for the selected student, like right-clicking them"),
    ("Students", "Ctrl+C", "Copy the students shown, for a spreadsheet"),
    ("Students", "Ctrl+V", "Add the students copied, e.g. from a spreadsheet, after a preview"),
)


def shortcut_matches(row: tuple[str, str, str], text: str) -> bool:
    """True if every word of `text` is in the place, the keys or what they do, e.g.
    "seating undo" or "ctrl+f", ignoring case and accents."""
    wanted = fold(text).split()
    haystack = fold(" ".join(row))
    return all(word in haystack for word in wanted)


class ShortcutsDialog(QDialog):
    """Every keyboard shortcut of the app, by page, with a box to find one."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        self.setMinimumSize(620, 480)

        self.table = QTableWidget(len(SHORTCUTS), 3)
        self.table.setHorizontalHeaderLabels(["Where", "Keys", "What it does"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        head = self.table.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setStretchLastSection(True)
        for row, values in enumerate(SHORTCUTS):
            for col, text in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(text))

        self.search = QLineEdit()
        self.search.setPlaceholderText("Find a key or what it does, e.g. undo or seating")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        self.none_found = QLabel()
        self.none_found.hide()

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.table)
        layout.addWidget(self.none_found)
        layout.addWidget(buttons)
        self.setTabOrder(self.search, self.table)
        self.search.setFocus()  # type straight away to find a shortcut

    def filter(self, text: str) -> None:
        """Show only the shortcuts matching what is typed in the find box."""
        for row, values in enumerate(SHORTCUTS):
            self.table.setRowHidden(row, not shortcut_matches(values, text))
        found = sum(not self.table.isRowHidden(r) for r in range(self.table.rowCount()))
        self.none_found.setText(f"No shortcut matches “{text.strip()}”.")
        self.none_found.setVisible(not found)
