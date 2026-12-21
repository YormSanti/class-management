"""The Gradebook page, built in the real window offscreen."""

from PySide6.QtWidgets import QApplication

from app.models import Assignment, Category, SchoolClass, Student, Subject
from app.services.roster import RosterService
from app.ui.main_window import MainWindow
from tests.test_ui_smoke import qapp, window  # noqa: F401  (fixtures)


def test_gradebook_asks_for_a_class_then_a_subject(window: MainWindow, roster: RosterService):
    view = window.gradebook_view
    window.show_page("Gradebook")
    assert view.pages.currentIndex() == 0
    assert "No class selected" in view.empty_label.text()
    assert view.empty_button.isHidden()

    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    window.select_class(class_id)
    assert "No subject yet" in view.empty_label.text()
    view.empty_button.click()
    assert window.stack.currentWidget() is window.classes_view
    assert window.classes_view.tabs.currentWidget() is window.classes_view.subject_box

    maths = roster.save_subject(Subject(class_id=class_id, name="Maths")).id
    window.select_subject(maths)
    assert view.subtitle.text() == "Maths · 7B (2026-2027)"
    assert "How is Maths graded?" in view.empty_label.text()
    assert "Tests 50, Quizzes 20, Homework 20, Participation 10" in view.empty_label.text()
    assert not view.own_categories_button.isHidden()
    view.empty_button.click()
    assert view.pages.currentWidget() is view.sheet_page
    assert len(view.sheet.categories) == 4


def _graded_class(window: MainWindow, roster: RosterService) -> tuple[int, int, int, int]:
    """7B with Ada and Bob, Maths with Test 1 (/ 10) and Homework (/ 5). Returns (subject, ada, test, homework)."""
    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    ada = roster.save_student(Student(class_id, "Ada", "Lovelace")).id
    roster.save_student(Student(class_id, "Bob", "Smith"))
    maths = roster.save_subject(Subject(class_id=class_id, name="Maths")).id
    grades = window.gradebook_view.grades
    tests = grades.save_category(Category(maths, "Tests", 100)).id
    test = grades.save_assignment(Assignment(maths, tests, "Test 1", 10)).id
    homework = grades.save_assignment(Assignment(maths, tests, "Homework", 5)).id
    window.select_class(class_id)
    return maths, ada, test, homework


def test_gradebook_shows_scores_and_averages(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    grades.enter_score(test, ada, "8")
    grades.enter_score(homework, ada, "ex")
    view = window.gradebook_view
    view.refresh()
    table = view.table
    assert table.columnCount() == 4
    assert table.horizontalHeaderItem(1).text() == "Test 1\n/ 10"
    assert [table.item(r, 0).text() for r in range(2)] == ["Ada Lovelace", "Bob Smith"]
    assert [table.item(0, c).text() for c in range(1, 4)] == ["8", "ex", "80% B"]
    assert [table.item(1, c).text() for c in range(1, 4)] == ["", "", "—"]
    assert view.summary.text() == "2 assignments · class average 80%"


def test_typing_a_score_saves_it_and_updates_the_average(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("7,5")
    assert view.grades.sheet(maths).score(test, ada) == 7.5
    assert view.table.item(0, 1).text() == "7.5"
    assert view.table.item(0, 3).text() == "75% C"
    view.table.item(0, 2).setText("EX")
    assert view.table.item(0, 2).text() == "ex"

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    view.table.item(0, 1).setText("seven")
    assert "isn't a score" in warnings[0]
    assert view.table.item(0, 1).text() == "7.5"  # the saved score is back
    view.table.item(0, 1).setText("")
    assert not view.grades.sheet(maths).is_entered(test, ada)
    assert view.table.item(0, 3).text() == "—"


def test_category_dialog_saves_a_new_category(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.ui.dialogs.category_dialog import CategoryDialog

    maths, *_ = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    dialog = CategoryDialog(grades.save_category, maths)
    dialog.name.setText(" Homework ")
    dialog.weight.setValue(20)
    dialog.accept()
    assert dialog.saved.name == "Homework" and dialog.saved.weight == 20

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    again = CategoryDialog(grades.save_category, maths)
    again.name.setText("tests")
    again.accept()
    assert "already has a category called Tests" in warnings[0]
    assert again.saved is None


def test_categories_dialog_adds_edits_and_deletes(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.ui.dialogs import categories_dialog
    from app.ui.dialogs.categories_dialog import CategoriesDialog

    maths, *_ = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    dialog = CategoriesDialog(grades, maths)
    assert dialog.windowTitle() == "Categories of Maths"
    assert [dialog.table.item(0, c).text() for c in range(4)] == ["Tests", "100", "100%", "2"]
    assert not dialog.delete_button.isEnabled()

    class FakeDialog:  # stands in for CategoryDialog: saves straight away
        def __init__(self, save, subject_id, category=None, parent=None):
            from app.models import Category

            self.saved = save(Category(subject_id, "Homework", 25) if category is None else category)

        def exec(self):
            return True

    monkeypatch.setattr(categories_dialog, "CategoryDialog", FakeDialog)
    dialog.add_category()
    assert dialog.changed
    assert [dialog.table.item(1, c).text() for c in range(4)] == ["Homework", "25", "20%", "0"]
    assert dialog.selected_id() == dialog.table.item(1, 0).data(categories_dialog.CATEGORY_ID)

    infos = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    dialog.table.selectRow(0)
    dialog.delete_category()
    assert "Tests can't be deleted: it has 2 assignments" in infos[0]
    dialog.table.selectRow(1)
    dialog.delete_category()
    assert dialog.table.rowCount() == 1


def test_categories_dialog_keys_add_edit_and_delete(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtGui import QKeySequence, QShortcut

    from app.ui.dialogs.categories_dialog import CategoriesDialog

    maths, *_ = _graded_class(window, roster)
    dialog = CategoriesDialog(window.gradebook_view.grades, maths)
    done = []
    for name in ("add_category", "edit_category", "delete_category"):
        monkeypatch.setattr(dialog, name, lambda name=name: done.append(name))
    keys = {s.key().toString(): s for s in dialog.findChildren(QShortcut)}
    for key in ("Return", "Enter", "F2", "Del", QKeySequence(QKeySequence.StandardKey.New).toString()):
        keys[key].activated.emit()
    assert done == ["edit_category"] * 3 + ["delete_category", "add_category"]
    assert not any(b.autoDefault() for b in (dialog.add_button, dialog.edit_button, dialog.delete_button))


def test_assignment_dialog_saves_a_new_assignment(window: MainWindow, roster: RosterService):
    from datetime import date

    from app.ui.dialogs.assignment_dialog import AssignmentDialog

    maths, *_ = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    categories = grades.list_categories(maths)
    dialog = AssignmentDialog(grades.save_assignment, maths, categories, default_max=20, today=date(2026, 11, 24))
    dialog.title.setText("Quiz 3")
    assert dialog.max_score.value() == 20
    dialog.max_score.setValue(15)
    dialog.accept()
    assert dialog.saved.title == "Quiz 3"
    assert dialog.saved.max_score == 15
    assert dialog.saved.date == date(2026, 11, 24)
    assert dialog.saved.category_id == categories[0].id

    edit = AssignmentDialog(grades.save_assignment, maths, categories, dialog.saved)
    assert edit.title.text() == "Quiz 3"
    edit.dated.setChecked(False)
    edit.accept()
    assert grades.get_assignment(dialog.saved.id).date is None


def test_new_assignment_opens_its_column(window: MainWindow, roster: RosterService, monkeypatch):
    from app.ui.views import gradebook_view

    maths, *_ = _graded_class(window, roster)
    view = window.gradebook_view
    seen = {}

    class FakeDialog:
        def __init__(self, save, subject_id, categories, parent=None, **defaults):
            seen.update(defaults)
            from app.models import Assignment

            self.saved = save(Assignment(subject_id, categories[0].id, "Quiz 3", 5))

        def exec(self):
            return True

    monkeypatch.setattr(gradebook_view, "AssignmentDialog", FakeDialog)
    assert view.new_button.isEnabled()
    view.new_button.click()
    assert seen["default_max"] == 5  # like the latest assignment, Homework / 5
    assert seen["default_title"] == ""  # "Homework" has no number to count on
    assert view.table.horizontalHeaderItem(3).text() == "Quiz 3\n/ 5"
    assert (view.table.currentRow(), view.table.currentColumn()) == (0, 3)


def test_new_assignment_is_like_the_latest_of_the_category_shown(window: MainWindow, roster: RosterService, monkeypatch):
    from app.models import Assignment, Category
    from app.ui.views import gradebook_view

    maths, *_ = _graded_class(window, roster)
    view = window.gradebook_view
    quizzes = view.grades.save_category(Category(maths, "Quizzes", 20)).id
    view.grades.save_assignment(Assignment(maths, quizzes, "Quiz 2", 4))
    empty = view.grades.save_category(Category(maths, "Projects", 10)).id
    view.refresh()
    seen = {}

    class FakeDialog:
        def __init__(self, save, subject_id, categories, parent=None, **defaults):
            seen.update(defaults)
            self.saved = None

        def exec(self):
            return False

    monkeypatch.setattr(gradebook_view, "AssignmentDialog", FakeDialog)
    view.category_filter.setCurrentIndex(view.category_filter.findData(quizzes))
    view.new_assignment()
    assert (seen["default_category"], seen["default_max"], seen["default_title"]) == (quizzes, 4, "Quiz 3")
    view.category_filter.setCurrentIndex(view.category_filter.findData(empty))
    view.new_assignment()
    assert (seen["default_category"], seen["default_max"], seen["default_title"]) == (empty, 10, "")


def test_double_clicking_a_header_edits_its_assignment(window: MainWindow, roster: RosterService, monkeypatch):
    from dataclasses import replace
    from datetime import date

    from app.ui.views import gradebook_view

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view

    class FakeDialog:
        def __init__(self, save, subject_id, categories, assignment, parent=None):
            self.saved = save(replace(assignment, title="Test 1 (fractions)", date=date(2026, 9, 1)))

        def exec(self):
            return True

    monkeypatch.setattr(gradebook_view, "AssignmentDialog", FakeDialog)
    view.table.horizontalHeader().sectionDoubleClicked.emit(2)  # Homework, now dated, moves first
    assert view.table.horizontalHeaderItem(1).text() == "Test 1 (fractions)\n/ 5"
    assert view.table.currentColumn() == 1
    view.table.horizontalHeader().sectionDoubleClicked.emit(0)  # the names: nothing to edit


def test_ctrl_e_edits_the_assignment_of_the_selected_column(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtGui import QShortcut

    from app.ui.views import gradebook_view

    _maths, _ada, test, _homework = _graded_class(window, roster)
    view = window.gradebook_view
    edited = []

    class FakeDialog:
        def __init__(self, save, subject_id, categories, assignment, parent=None):
            edited.append(assignment.title)

        def exec(self):
            return False

    monkeypatch.setattr(gradebook_view, "AssignmentDialog", FakeDialog)
    [ctrl_e] = [x for x in view.table.findChildren(QShortcut) if x.key().toString() == "Ctrl+E"]
    view.table.setCurrentCell(1, next(c for c in range(1, 3) if view.assignment_at(c) == test))
    ctrl_e.activated.emit()  # offscreen, key presses don't reach shortcuts
    view.table.setCurrentCell(1, 0)  # a name: nothing to edit
    ctrl_e.activated.emit()
    assert edited == ["Test 1"]


def test_header_menu_deletes_an_assignment_after_asking(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("9")
    assert view.header_menu(0) is None and view.header_menu(3) is None
    menu = view.header_menu(1)
    assert [a.text() for a in menu.actions()] == [
        "&Edit…\tCtrl+E", "&Fill empty cells…", "Copy the &names without a score", "&Delete…"
    ]  # fmt: skip

    questions = []
    answer = QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", lambda *a: questions.append(a[2]) or answer)
    menu.actions()[3].trigger()
    assert questions == ["Delete Test 1 with its 1 score?\n\nThis can't be undone."]
    assert view.table.columnCount() == 4
    answer = QMessageBox.StandardButton.Yes
    menu.actions()[3].trigger()
    assert view.table.columnCount() == 3
    assert view.table.horizontalHeaderItem(1).text() == "Homework\n/ 5"


def test_header_tooltip_describes_the_assignment(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    assert view.table.horizontalHeaderItem(1).toolTip().splitlines()[:2] == [
        "Tests · out of 10", "0 of 2 scores entered"]  # fmt: skip
    view.table.item(0, 1).setText("7")
    assert view.table.horizontalHeaderItem(1).toolTip().splitlines()[1] == "Class average 70% · 1 of 2 scores entered"


def test_enter_saves_a_score_and_goes_to_the_next_student(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    maths, ada, test, homework = _graded_class(window, roster)
    window.show_page("Gradebook")
    view = window.gradebook_view
    view.table.setFocus()
    view.table.setCurrentCell(0, 1)
    QTest.keyClicks(view.table, "9")  # starts editing with the 9
    QTest.keyClick(view.table.viewport().findChild(QLineEdit), Qt.Key.Key_Return)
    QApplication.processEvents()  # the editor is closed by a queued call
    assert view.grades.sheet(maths).score(test, ada) == 9
    assert (view.table.currentRow(), view.table.currentColumn()) == (1, 1)
    QTest.keyClick(view.table, Qt.Key.Key_Up)
    QTest.keyClick(view.table, Qt.Key.Key_Return)  # not editing: just moves down
    assert view.table.currentRow() == 1


def test_shift_enter_saves_a_score_and_goes_back_a_student(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLineEdit

    maths, ada, test, homework = _graded_class(window, roster)
    window.show_page("Gradebook")
    view = window.gradebook_view
    view.table.setFocus()
    view.table.setCurrentCell(1, 1)
    QTest.keyClicks(view.table, "7")
    editor = view.table.viewport().findChild(QLineEdit)
    QTest.keyClick(editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QApplication.processEvents()
    bob = view.student_at(1)
    assert view.grades.sheet(maths).score(test, bob) == 7
    assert (view.table.currentRow(), view.table.currentColumn()) == (0, 1)
    QTest.keyClick(view.table, Qt.Key.Key_Return)  # not editing: down again
    assert view.table.currentRow() == 1
    QTest.keyClick(view.table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert view.table.currentRow() == 0
    QTest.keyClick(view.table, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)  # the first: stays
    assert view.table.currentRow() == 0


def test_delete_clears_the_selected_scores(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    maths, ada, test, homework = _graded_class(window, roster)
    window.show_page("Gradebook")
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    view.table.item(0, 2).setText("4")
    view.table.item(1, 1).setText("6")
    view.table.setRangeSelected(QTableWidgetSelectionRange(0, 0, 0, 3), True)  # Ada's whole row
    view.clear_selected()
    assert [view.table.item(0, c).text() for c in range(1, 4)] == ["", "", "—"]
    assert view.table.item(1, 1).text() == "6"
    assert view.table.item(0, 0).text() == "Ada Lovelace"  # names and averages aren't scores


def test_pasted_block_of_scores_is_entered(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: messages.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: messages.append(a[2]))

    view.table.setCurrentCell(0, 0)
    view.paste_scores("8")
    assert messages.pop() == "Select the score cell to paste into first."

    view.table.setCurrentCell(0, 1)
    view.paste_scores("8\tx\r\n6\t3\r\n")
    assert [view.table.item(0, c).text() for c in range(1, 4)] == ["8", "ex", "80% B"]
    assert [view.table.item(1, c).text() for c in range(1, 4)] == ["6", "3", "60% D"]
    assert messages == []

    view.paste_scores("1\n2\n3")  # one student too many
    assert view.table.item(1, 1).text() == "2"
    assert "1 value didn't fit" in messages.pop()

    view.paste_scores("5\nfive")
    assert messages.pop().startswith("Nothing was pasted.\n\nBob Smith, Test 1: 'five' isn't a score")
    assert view.table.item(0, 1).text() == "1"


def test_one_value_pasted_goes_in_every_selected_cell(window: MainWindow, roster: RosterService):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.setCurrentCell(0, 1)
    view.table.setRangeSelected(QTableWidgetSelectionRange(0, 1, 1, 2), True)  # both students, both assignments
    view.paste_scores("ex\n")
    sheet = view.grades.sheet(maths)
    assert all(sheet.is_entered(a, s.id) and sheet.score(a, s.id) is None
               for a in (test, homework) for s in sheet.students)  # fmt: skip
    view.undo()
    assert view.grades.sheet(maths).scores == {}


def test_paste_skips_students_and_assignments_not_shown(window: MainWindow, roster: RosterService):
    from app.models import Assignment, Category, Student

    maths, ada, test, homework = _graded_class(window, roster)
    class_id = roster.get_subject(maths).class_id
    dan = roster.save_student(Student(class_id, "Dan", "Zed")).id
    view = window.gradebook_view
    grades = view.grades
    quizzes = grades.save_category(Category(maths, "Quizzes", 20)).id
    quiz = grades.save_assignment(Assignment(maths, quizzes, "Quiz 1", 10)).id
    view.refresh()
    view.search.setText("a")  # Ada Lovelace and Dan Zed, not Bob Smith between them
    view.category_filter.setCurrentIndex(view.category_filter.findData(quizzes))
    view.table.setCurrentCell(0, view.average_column() - 1)  # Quiz 1, after the hidden tests
    view.paste_scores("4\n7\n")
    sheet = grades.sheet(maths)
    assert sheet.score(quiz, ada) == 4 and sheet.score(quiz, dan) == 7
    assert sheet.entered(test) == sheet.entered(homework) == 0
    bob = next(s.id for s in sheet.students if s.first_name == "Bob")
    assert not sheet.is_entered(quiz, bob)


def test_selected_cells_are_copied_for_a_spreadsheet(window: MainWindow, roster: RosterService):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.setCurrentCell(0, 1)
    view.table.item(0, 1).setText("8")
    view.table.clearSelection()
    view.table.setRangeSelected(QTableWidgetSelectionRange(0, 1, 1, 1), True)
    assert view.selection_text() == "8\n\n"
    view.table.selectAll()
    assert view.selection_text() == (
        "Student\tTest 1\tHomework\tAverage\nAda Lovelace\t8\t\t80% B\nBob Smith\t\t\t—\n")


def test_copy_leaves_out_students_and_assignments_not_shown(window: MainWindow, roster: RosterService):
    from app.models import Assignment, Category, Student

    maths, ada, test, homework = _graded_class(window, roster)
    roster.save_student(Student(roster.get_subject(maths).class_id, "Dan", "Zed"))
    view = window.gradebook_view
    quizzes = view.grades.save_category(Category(maths, "Quizzes", 20)).id
    view.grades.save_assignment(Assignment(maths, quizzes, "Quiz 1", 10))
    view.refresh()
    view.table.item(0, 1).setText("8")
    view.table.item(0, 3).setText("4")
    view.table.item(1, 3).setText("9")  # Bob, hidden below
    view.search.setText("a")  # Ada Lovelace and Dan Zed
    view.category_filter.setCurrentIndex(view.category_filter.findData(quizzes))
    view.table.selectAll()
    assert view.selection_text() == "Student\tQuiz 1\tAverage\nAda Lovelace\t4\t73% C\nDan Zed\t\t—\n"


def test_score_changes_can_be_undone_and_redone(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    view.table.setCurrentCell(0, 1)
    view.paste_scores("5\n6")
    assert [view.table.item(r, 1).text() for r in range(2)] == ["5", "6"]
    view.undo()
    assert [view.table.item(r, 1).text() for r in range(2)] == ["8", ""]
    assert view.summary.text().startswith("Undid 2 scores")
    view.undo()
    assert view.table.item(0, 1).text() == ""
    view.undo()  # nothing more to undo
    view.redo()
    view.redo()
    assert [view.table.item(r, 1).text() for r in range(2)] == ["5", "6"]
    view.undo()
    view.table.item(1, 2).setText("4")  # a new change forgets what was undone
    view.redo()
    assert view.table.item(0, 1).text() == "8"


def test_deleting_an_assignment_keeps_the_undo_of_other_scores(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 2).setText("4")  # Homework
    view.table.item(0, 1).setText("8")  # Test 1
    view.table.setCurrentCell(0, 1)
    view.paste_scores("9\t3")  # both
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    view.delete_assignment(test)
    view.undo()  # the paste, now only its Homework score
    assert view.grades.sheet(maths).score(homework, ada) == 4
    view.undo()  # typing 8 in Test 1 is gone with it; next is the 4 in Homework
    assert not view.grades.sheet(maths).is_entered(homework, ada)
    assert warnings == []


def test_replaced_data_forgets_the_score_undo(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    window._data_replaced()  # e.g. after Restore
    view.undo()
    assert view.table.item(0, 1).text() == "8"


def test_failing_average_is_shown_in_the_danger_colour(window: MainWindow, roster: RosterService):
    from app.ui import style

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("4")
    average = view.table.item(0, 3)
    assert average.text() == "40% F"
    assert average.foreground().color() == style.color(view, "danger")
    assert average.toolTip() == "Under the pass mark of 60%\nTests (weight 100): 40%"
    view.table.item(0, 1).setText("6")
    assert average.toolTip() == "Tests (weight 100): 60%"
    assert average.foreground().color() != style.color(view, "danger")


def test_pass_mark_set_in_settings_is_used_by_the_gradebook(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("6")
    assert view.table.item(1, 3).toolTip() == "Nothing scored yet"
    window.select_class(window.class_id)  # the dashboard shows it too
    assert not view.table.item(0, 3).toolTip().startswith("Under")
    window.settings_view.pass_mark.setValue(65)
    assert window.config.pass_mark == 65
    assert view.table.item(0, 3).toolTip().startswith("Under the pass mark of 65%")
    summary = window.dashboard_view.dashboard.summary(window.class_id)
    assert summary.subjects[0].below_pass == 1


def test_bonus_and_exempt_scores_are_explained(window: MainWindow, roster: RosterService):
    from app.ui import style

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    cell = view.table.item(0, 1)
    cell.setText("12")
    assert cell.foreground().color() == style.color(view, "info")
    assert cell.toolTip() == "2 bonus points above the maximum of 10"
    cell.setText("ex")
    assert cell.toolTip() == "Exempt: left out of the average"
    cell.setText("10")
    assert cell.toolTip() == ""


def test_empty_cells_of_an_assignment_can_be_filled(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    prompts = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: prompts.append((a[2], k["text"])) or ("0", True))
    view.ask_fill_empty(test)
    assert prompts[0][1] == "10"
    assert prompts[0][0].startswith("Score for the 1 student without one in Test 1")
    assert [view.table.item(r, 1).text() for r in range(2)] == ["8", "0"]
    assert not view.header_menu(1).actions()[1].isEnabled()  # nothing left to fill
    view.undo()
    assert view.table.item(1, 1).text() == ""


def test_assignments_can_be_filtered_by_category(window: MainWindow, roster: RosterService):
    from app.models import Assignment, Category

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    quizzes = view.grades.save_category(Category(maths, "Quizzes", 20)).id
    view.grades.save_assignment(Assignment(maths, quizzes, "Quiz 1", 5))
    view.refresh()
    combo = view.category_filter
    assert [combo.itemText(i) for i in range(combo.count())] == ["All categories", "Tests", "Quizzes"]
    combo.setCurrentIndex(2)
    assert [view.table.isColumnHidden(c) for c in range(5)] == [False, True, True, False, False]
    view.refresh()  # the choice is kept
    assert combo.currentText() == "Quizzes" and view.table.isColumnHidden(1)
    combo.setCurrentIndex(0)
    assert not any(view.table.isColumnHidden(c) for c in range(5))


def test_going_to_a_hidden_assignment_shows_every_category(window: MainWindow, roster: RosterService):
    from app.models import Category

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.grades.save_category(Category(maths, "Quizzes", 20))
    view.refresh()
    view.category_filter.setCurrentIndex(2)  # Quizzes: Test 1 is hidden
    view.go_to_assignment(test)
    assert view.category_filter.currentIndex() == 0
    assert not view.table.isColumnHidden(1) and view.table.currentColumn() == 1


def test_going_to_an_assignment_starts_at_the_first_student_found(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.search.setText("smi")  # Ada, on the first row, is hidden
    view.go_to_assignment(homework)
    assert (view.table.currentRow(), view.table.currentColumn()) == (1, 2)


def test_find_shows_only_matching_students(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.search.setText("smi")
    assert [view.table.isRowHidden(r) for r in range(2)] == [True, False]
    view.refresh()  # kept after reloading
    assert view.table.isRowHidden(0)
    view.search.clear()
    assert not view.table.isRowHidden(0)


def test_enter_skips_students_hidden_by_find(window: MainWindow, roster: RosterService):
    from app.models import Student

    maths, ada, test, homework = _graded_class(window, roster)
    roster.save_student(Student(roster.get_subject(maths).class_id, "Dan", "Zed"))
    view = window.gradebook_view
    view.refresh()
    view.search.setText("a")  # Ada Lovelace and Dan Zed, not Bob Smith between them
    view.table.setCurrentCell(0, 1)
    view.table._next_row()
    assert view.table.currentRow() == 2
    view.table._next_row()  # the last one: stays
    assert view.table.currentRow() == 2


def test_clicking_average_ranks_students_and_student_puts_names_back(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("6")  # Ada 60 %
    view.table.item(1, 1).setText("9")  # Bob 90 %
    view.table.horizontalHeader().sectionClicked.emit(3)
    assert [view.table.item(r, 0).text() for r in range(2)] == ["Bob Smith", "Ada Lovelace"]
    view.table.item(1, 1).setText("7")  # edits still reach Ada, now on the second row
    assert view.grades.sheet(maths).score(test, ada) == 7
    view.search.setText("ada")
    assert [view.table.isRowHidden(r) for r in range(2)] == [True, False]
    view.table.horizontalHeader().sectionClicked.emit(1)  # an assignment: no change
    assert view.by_average
    view.table.horizontalHeader().sectionClicked.emit(0)
    assert [view.table.item(r, 0).text() for r in range(2)] == ["Ada Lovelace", "Bob Smith"]


def test_gradebook_order_is_remembered(qapp, conn, roster: RosterService, tmp_path):
    from PySide6.QtCore import QSettings

    from app.config import AppConfig
    from app.repositories.dashboard_repo import DashboardRepository
    from app.repositories.student_repo import StudentRepository
    from app.repositories.subject_repo import SubjectRepository
    from app.services.dashboard import DashboardService
    from tests.test_ui_smoke import _attendance, _grades

    dashboard = DashboardService(DashboardRepository(conn), StudentRepository(conn), SubjectRepository(conn))
    settings = QSettings(str(tmp_path / "window.ini"), QSettings.Format.IniFormat)
    first = MainWindow(roster, dashboard, _attendance(conn), _grades(conn), AppConfig(data_dir=tmp_path), settings)
    first.gradebook_view.set_order(by_average=True)
    first.close()
    second = MainWindow(roster, dashboard, _attendance(conn), _grades(conn), AppConfig(data_dir=tmp_path), settings)
    assert second.gradebook_view.by_average
    second.close()


def test_export_saves_the_gradebook_as_csv(window: MainWindow, roster: RosterService, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    asked, infos = [], []
    target = tmp_path / "grades.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: asked.append(a[2]) or (str(target), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    assert view.export_button.isEnabled()
    view.export_button.click()
    assert asked[0].endswith("7B (2026-2027) Maths grades.csv")
    assert target.read_text(encoding="utf-8-sig").splitlines()[1] == ",Lovelace,Ada,8,,80.0,80.0,B"
    assert infos[0].startswith("Saved the grades of 2 students")


def test_export_saves_the_gradebook_as_an_excel_workbook_if_chosen(
    window: MainWindow, roster: RosterService, tmp_path, monkeypatch
):
    from openpyxl import load_workbook
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("8")
    filters = []
    target = tmp_path / "grades"  # the Excel filter adds .xlsx

    def ask(*args):
        filters.append(args[3].split(";;"))
        return str(target), "Excel workbooks (*.xlsx)"

    monkeypatch.setattr(QFileDialog, "getSaveFileName", ask)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    view.export_button.click()
    assert filters[0] == ["CSV files (*.csv)", "Excel workbooks (*.xlsx)"]
    rows = list(load_workbook(tmp_path / "grades.xlsx").active.values)
    assert rows[1] == (None, "Lovelace", "Ada", 8, None, 80, 80, "B")


def test_lowering_a_maximum_below_scores_says_they_are_bonus(window: MainWindow, roster: RosterService, monkeypatch):
    from dataclasses import replace

    from PySide6.QtWidgets import QMessageBox

    from app.ui.views import gradebook_view

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.table.item(0, 1).setText("9")
    view.table.item(1, 1).setText("5")

    class FakeDialog:
        def __init__(self, save, subject_id, categories, assignment, parent=None):
            self.saved = save(replace(assignment, max_score=8))

        def exec(self):
            return True

    infos = []
    monkeypatch.setattr(gradebook_view, "AssignmentDialog", FakeDialog)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    view.edit_assignment(test)
    assert infos == ["1 score is now above the maximum of 8 and counts as bonus points."]


def test_keyboard_shortcuts_list_the_gradebook_keys():
    from app.ui.dialogs.shortcuts_dialog import SHORTCUTS

    gradebook = {keys for where, keys, _what in SHORTCUTS if where == "Gradebook"}
    assert {"Enter", "Delete", "Ctrl+Z", "Ctrl+N", "Ctrl+F", "Ctrl+Page Down  Ctrl+Page Up"} <= gradebook


def test_gradebook_names_its_keys_under_the_table(window: MainWindow, roster: RosterService):
    _graded_class(window, roster)
    hint = window.gradebook_view.keys_hint.text()
    assert "Enter goes to the next student" in hint and "F1 lists every key" in hint


def test_gradebook_lists_students_added_on_another_page(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    window.show_page("Gradebook")
    assert window.gradebook_view.table.rowCount() == 2
    window.show_page("Manage classes")
    roster.save_student(Student(roster.get_subject(maths).class_id, "Cy", "Young"))
    window.show_page("Gradebook")
    assert window.gradebook_view.table.rowCount() == 3


def test_work_due_before_today_with_nothing_entered_is_shaded_as_missing(window: MainWindow, roster: RosterService):
    from datetime import date, timedelta

    from PySide6.QtCore import Qt

    maths, ada, test, homework = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    tests = grades.list_categories(maths)[0].id
    past = date.today() - timedelta(days=3)
    late = grades.save_assignment(Assignment(maths, tests, "Essay", 10, past)).id
    grades.save_assignment(Assignment(maths, tests, "Today's quiz", 10, date.today()))  # not due until tomorrow
    grades.enter_score(late, ada, "ex")
    view = window.gradebook_view
    view.refresh()
    columns = {view.table.horizontalHeaderItem(c).text().split("\n")[0]: c for c in range(1, 5)}
    essay, quiz = columns["Essay"], columns["Today's quiz"]
    missing = view.table.item(1, essay)  # Bob
    assert missing.background().style() != Qt.BrushStyle.NoBrush
    assert missing.toolTip() == f"Missing: due {past.day} {past:%b %Y} and nothing entered yet"
    assert view.table.item(0, essay).background().style() == Qt.BrushStyle.NoBrush  # exempt isn't missing
    assert view.table.item(1, quiz).background().style() == Qt.BrushStyle.NoBrush
    assert view.table.item(1, columns["Test 1"]).background().style() == Qt.BrushStyle.NoBrush  # undated
    assert view.summary.text() == "4 assignments · 1 missing, shaded"

    missing.setText("7")
    assert view.table.item(1, essay).background().style() == Qt.BrushStyle.NoBrush
    assert "missing" not in view.summary.text()


def test_pointing_at_a_student_shows_their_number_and_notes(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    class_id = window.class_id
    roster.save_student(Student(class_id, "Ada", "Lovelace", "12", notes="Extra time in tests", id=ada))
    view = window.gradebook_view
    view.refresh()
    assert view.table.item(0, 0).toolTip() == "Ada Lovelace · No. 12\nExtra time in tests"
    assert view.table.item(1, 0).toolTip() == "Bob Smith"


def test_summary_says_how_many_students_are_under_the_pass_mark(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.grades.enter_score(test, ada, "5")
    view.refresh()
    assert view.summary.text() == "2 assignments · class average 50% · 1 under the pass mark of 60%"
    view.pass_mark = 50
    view.refresh()
    assert view.summary.text() == "2 assignments · class average 50%"


def test_ctrl_page_down_and_up_go_to_the_next_and_previous_subject(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    maths, ada, test, homework = _graded_class(window, roster)
    science = roster.save_subject(Subject(class_id=window.class_id, name="Science")).id
    window.select_subject(maths)
    view = window.gradebook_view
    window.show_page("Gradebook")
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    view.table.setCurrentCell(0, 1)
    view.table.setFocus()
    ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(view.table, Qt.Key.Key_PageDown, ctrl)
    assert window.subject_id == science
    assert view.subtitle.text() == "Science · 7B (2026-2027)"
    QTest.keyClick(view.table, Qt.Key.Key_PageDown, ctrl)  # round to the first
    assert window.subject_id == maths
    QTest.keyClick(view.table, Qt.Key.Key_PageUp, ctrl)
    assert window.subject_id == science


def test_going_to_another_subject_keeps_a_score_being_typed(window: MainWindow, roster: RosterService):
    from PySide6.QtWidgets import QAbstractItemView

    maths, ada, test, homework = _graded_class(window, roster)
    science = roster.save_subject(Subject(class_id=window.class_id, name="Science")).id
    window.select_subject(maths)
    view = window.gradebook_view
    window.show_page("Gradebook")
    view.table.setCurrentCell(0, 1)
    view.table.editItem(view.table.item(0, 1))
    from PySide6.QtWidgets import QLineEdit

    editor = next(w for w in view.table.viewport().findChildren(QLineEdit) if w.isVisible())
    editor.setText("9")
    assert view.table.state() == QAbstractItemView.State.EditingState
    view.step_subject(1)
    assert window.subject_id == science
    assert view.grades.sheet(maths).score(test, ada) == 9


def test_save_pdf_saves_the_gradebook_to_print(window: MainWindow, roster: RosterService, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    view = window.gradebook_view
    class_id = roster.save_class(SchoolClass(name="7A", term="2026-2027")).id
    window.select_class(class_id)
    assert not view.pdf_button.isEnabled()  # no subject yet
    maths, ada, test, homework = _graded_class(window, roster)
    assert view.pdf_button.isEnabled()
    target = tmp_path / "grades.pdf"
    asked, infos = [], []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: asked.append(a[2]) or (str(target), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    view.pdf_button.click()
    assert asked[0].endswith("7B (2026-2027) Maths grades.pdf")
    assert target.read_bytes().startswith(b"%PDF")
    assert infos[0].startswith("Saved the gradebook to")


def test_right_clicking_scores_offers_to_exempt_clear_copy_or_paste_them(window: MainWindow, roster: RosterService):
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    view.grades.enter_score(test, ada, "8")
    view.refresh()
    assert view.cell_menu() is None  # nothing selected
    view.table.setRangeSelected(QTableWidgetSelectionRange(0, 1, 1, 1), True)  # Test 1 of Ada and Bob
    actions = {a.text().split("\t")[0]: a for a in view.cell_menu().actions() if a.text()}
    assert list(actions) == ["&Exempt all 2", "C&lear", "&Copy", "&Paste"]
    actions["&Exempt all 2"].trigger()
    assert [view.table.item(r, 1).text() for r in range(2)] == ["ex", "ex"]
    assert view.table.item(0, 3).text() == "—"  # nothing left to average
    exempt = {a.text().split("\t")[0]: a for a in view.cell_menu().actions() if a.text()}["&Exempt all 2"]
    assert not exempt.isEnabled()  # both are exempt already
    view.undo()
    assert [view.table.item(r, 1).text() for r in range(2)] == ["8", ""]

    view.table.clearSelection()
    view.table.setCurrentCell(1, 2)
    actions = {a.text().split("\t")[0]: a for a in view.cell_menu().actions() if a.text()}
    assert "&Exempt" in actions and not actions["C&lear"].isEnabled()  # Bob has no Homework score
    view.table.setCurrentCell(0, 0)
    assert view.cell_menu() is None  # a name, not a score


def test_right_clicking_a_name_offers_the_students_attendance_history(window: MainWindow, roster: RosterService):
    maths, ada, test, homework = _graded_class(window, roster)
    view = window.gradebook_view
    window.show_page("Gradebook")
    assert view.student_menu(5) is None
    shown = []
    window.attendance_view.show_student_history = shown.append
    action, edit = view.student_menu(0).actions()
    assert [action.text(), edit.text()] == ["&Attendance history…", "Edit &student…"]
    action.trigger()
    assert shown == [ada]
    assert window.stack.currentWidget() is window.attendance_view


def test_alt_w_chooses_the_category_shown(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from app.ui.dialogs.shortcuts_dialog import SHORTCUTS

    _graded_class(window, roster)
    view = window.gradebook_view
    window.show_page("Gradebook")
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    view.table.setFocus()
    QTest.keyClick(view.table, Qt.Key.Key_W, Qt.KeyboardModifier.AltModifier)
    assert view.category_filter.hasFocus()
    assert ("Gradebook", "Alt+W") in {(where, keys) for where, keys, _what in SHORTCUTS}


def test_shift_f10_lists_what_can_be_done_with_the_selected_scores_or_name(
    window: MainWindow, roster: RosterService, monkeypatch
):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut

    _graded_class(window, roster)
    view = window.gradebook_view
    view.resize(900, 600)
    view.refresh()
    shown = []
    monkeypatch.setattr(view, "cell_menu", lambda: shown.append("scores"))  # no menu to open
    monkeypatch.setattr(view, "student_menu", lambda row: shown.append(row))
    keys = {x.key().toString(): x for x in view.table.findChildren(QShortcut)}
    view.table.setCurrentCell(1, 2)
    keys["Shift+F10"].activated.emit()  # offscreen, key presses don't reach shortcuts
    view.table.setCurrentCell(1, 0)
    keys[QKeySequence(Qt.Key.Key_Menu).toString()].activated.emit()
    assert shown == ["scores", 1]


def test_a_names_menu_edits_the_student_eg_their_notes(window: MainWindow, roster: RosterService, monkeypatch):
    from app.ui import main_window

    _maths, ada, _test, _homework = _graded_class(window, roster)
    opened = []

    class FakeDialog:
        def __init__(self, save, class_id, student, **_kwargs):
            opened.append(student.full_name)
            self.save, self.student = save, student

        def exec(self):
            self.student.notes = "Extra time in tests"
            self.save(self.student)
            return 1

    monkeypatch.setattr(main_window, "StudentDialog", FakeDialog)
    view = window.gradebook_view
    window.show_page("Gradebook")
    {a.text(): a for a in view.student_menu(0).actions()}["Edit &student…"].trigger()
    assert opened == ["Ada Lovelace"]
    assert view.table.item(0, 0).toolTip().endswith("Extra time in tests")  # read again
    assert window.stack.currentWidget() is view


def test_header_menu_copies_the_names_without_a_score(window: MainWindow, roster: RosterService):
    _maths, ada, test, homework = _graded_class(window, roster)
    grades = window.gradebook_view.grades
    grades.enter_score(test, ada, "8")
    grades.enter_score(homework, ada, "ex")
    view = window.gradebook_view
    view.refresh()
    QApplication.clipboard().setText("")
    column = next(c for c in range(1, 3) if view.assignment_at(c) == test)
    {a.text(): a for a in view.header_menu(column).actions()}["Copy the &names without a score"].trigger()
    assert QApplication.clipboard().text() == "Bob Smith"
    assert view.summary.text().startswith("Copied 1 name without a score · ")
    grades.enter_score(test, view.sheet.students[1].id, "5")
    view.refresh()
    assert not {a.text(): a for a in view.header_menu(column).actions()}["Copy the &names without a score"].isEnabled()
