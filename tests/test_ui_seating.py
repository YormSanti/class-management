"""The Seating page, built in the real window offscreen."""

from app.models import SchoolClass, SeatLayout, Student
from app.services.roster import RosterService
from app.ui.main_window import MainWindow
from tests.test_ui_smoke import qapp, window  # noqa: F401  (fixtures)


def _seated_class(window: MainWindow, roster: RosterService, rows: int = 2, cols: int = 3) -> tuple[int, int, dict[str, int]]:
    """7B with Ada, Bob and Cy and a "Tests" plan of `rows` × `cols`.
    Returns (class id, layout id, {first name: student id})."""
    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    ids = {
        first: roster.save_student(Student(class_id, first, last)).id
        for first, last in (("Ada", "Lovelace"), ("Bob", "Smith"), ("Cy", "Young"))
    }
    layout = window.seating_view.seating.save_layout(SeatLayout(class_id, "Tests", rows, cols)).id
    window.select_class(class_id)
    return class_id, layout, ids


def _grid(window: MainWindow) -> list[list[str]]:
    grid = window.seating_view.grid
    return [[grid.item(r, c).text() for c in range(grid.columnCount())] for r in range(grid.rowCount())]


def _unseated(window: MainWindow) -> list[str]:
    unseated = window.seating_view.unseated
    return [unseated.item(i).text() for i in range(unseated.count())]


def test_seating_asks_for_a_class_then_a_plan(window: MainWindow, roster: RosterService, monkeypatch):
    from app.ui.views import seating_view

    view = window.seating_view
    window.show_page("Seating")
    assert window.stack.currentWidget() is view
    assert "No class selected" in view.empty_label.text()
    assert view.empty_button.isHidden() and not view.new_button.isEnabled()

    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    window.select_class(class_id)
    assert "No seating plan yet" in view.empty_label.text()
    assert not view.empty_button.isHidden()

    class FakeDialog:
        def __init__(self, save, class_id, layout=None, parent=None, default_name=""):
            assert default_name == "Seating plan"
            self.saved = save(SeatLayout(class_id, default_name, 4, 5))

        def exec(self):
            return True

    monkeypatch.setattr(seating_view, "LayoutDialog", FakeDialog)
    view.empty_button.click()
    assert view.pages.currentWidget() is view.plan_page
    assert view.layout_combo.currentText() == "Seating plan (4 × 5)"
    assert (view.grid.rowCount(), view.grid.columnCount()) == (4, 5)


def test_seating_shows_the_room_front_at_the_bottom(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)  # front row, left
    view.seating.place(layout, ids["Bob"], 1, 2)  # back row, right
    view.refresh()
    assert _grid(window) == [["", "", "Bob Smith"], ["Ada Lovelace", "", ""]]
    assert _unseated(window) == ["Cy Young"]
    assert view.unseated_label.text() == "Not seated (1)"
    assert view.summary.text() == "2 of 3 students seated · 4 free seats"
    assert view.grid.verticalHeaderItem(1).text() == "1"  # row 1 is the front


def test_seating_lists_the_class_plans(window: MainWindow, roster: RosterService):
    class_id, layout, _ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.save_layout(SeatLayout(class_id, "Group work", 3, 4))
    view.refresh()
    assert [view.layout_combo.itemText(i) for i in range(view.layout_combo.count())] == [
        "Group work (3 × 4)",
        "Tests (2 × 3)",
    ]
    assert view.layout_id == layout  # still the plan shown
    view.layout_combo.setCurrentIndex(0)
    assert (view.grid.rowCount(), view.grid.columnCount()) == (3, 4)


def test_shrinking_the_room_asks_before_unseating_students(window: MainWindow, roster: RosterService, monkeypatch):
    from dataclasses import replace

    from PySide6.QtWidgets import QMessageBox

    from app.services.seating import SeatingError
    from app.ui.views import seating_view

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Bob"], 1, 2)
    view.refresh()
    asked, answers = [], [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: asked.append(a[2]) or answers.pop(0))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: None)
    results = []

    class FakeDialog:
        def __init__(self, save, class_id, layout=None, parent=None, default_name=""):
            try:
                self.saved = save(replace(layout, rows=1))
                results.append("saved")
            except SeatingError:
                results.append("kept")

        def exec(self):
            return results[-1] == "saved"

    monkeypatch.setattr(seating_view, "LayoutDialog", FakeDialog)
    view.edit_button.click()
    assert results == ["kept"] and "no seat for Bob Smith" in asked[0]
    assert view.grid.rowCount() == 2
    view.edit_button.click()
    assert results == ["kept", "saved"]
    assert view.grid.rowCount() == 1
    assert "Bob Smith" in _unseated(window)


def test_making_the_room_smaller_can_be_undone(window: MainWindow, roster: RosterService, monkeypatch):
    from dataclasses import replace

    from PySide6.QtWidgets import QMessageBox

    from app.ui.views import seating_view

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Bob"], 1, 2)
    view.seating.set_desk(layout, 1, 0, False)
    view.refresh()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)

    class FakeDialog:
        def __init__(self, save, class_id, layout=None, parent=None, default_name=""):
            self.saved = save(replace(layout, rows=1))

        def exec(self):
            return True

    monkeypatch.setattr(seating_view, "LayoutDialog", FakeDialog)
    view.edit_button.click()
    assert view.grid.rowCount() == 1 and "Bob Smith" in _unseated(window)
    view.undo()
    assert view.layout_combo.currentText() == "Tests (2 × 3)"
    assert view.plan.seats == {(1, 2): ids["Bob"]} and view.plan.gaps == {(1, 0)}
    view.redo()
    assert view.grid.rowCount() == 1 and "Bob Smith" in _unseated(window)


def test_a_plan_is_deleted_after_asking(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    class_id, layout, _ids = _seated_class(window, roster)
    view = window.seating_view
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a: answers.pop(0))
    view.delete_button.click()
    assert view.layout_id == layout
    view.delete_button.click()
    assert view.seating.list_layouts(class_id) == []
    assert "No seating plan yet" in view.empty_label.text()
    assert not view.edit_button.isEnabled() and not view.delete_button.isEnabled()


def _click_seat(window: MainWindow, row: int, col: int) -> None:
    """Click seat (row, col) of the room, row 0 being the front."""
    view = window.seating_view
    view.grid.cellClicked.emit(*view.cell_of(row, col))


def test_a_student_is_seated_by_clicking_them_then_a_seat(window: MainWindow, roster: RosterService):
    _class_id, _layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.unseated.itemClicked.emit(view.unseated.item(0))  # Ada
    assert view.picked == ids["Ada"]
    assert view.hint.text() == "Now click a seat for Ada Lovelace · Esc cancels"
    _click_seat(window, 0, 1)
    assert _grid(window)[1] == ["", "Ada Lovelace", ""]
    assert _unseated(window) == ["Bob Smith", "Cy Young"]
    assert view.picked is None


def test_a_seated_student_is_moved_or_swapped(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.seating.place(layout, ids["Bob"], 1, 0)
    view.refresh()
    _click_seat(window, 0, 0)  # pick up Ada
    assert view.hint.text().startswith("Now click where Ada Lovelace should sit")
    _click_seat(window, 0, 2)
    assert _grid(window) == [["Bob Smith", "", ""], ["", "", "Ada Lovelace"]]
    _click_seat(window, 1, 0)  # Bob onto Ada: they swap
    _click_seat(window, 0, 2)
    assert _grid(window) == [["Ada Lovelace", "", ""], ["", "", "Bob Smith"]]


def test_clicking_an_empty_seat_with_nobody_picked_does_nothing(window: MainWindow, roster: RosterService):
    _class_id, _layout, _ids = _seated_class(window, roster)
    _click_seat(window, 0, 0)
    assert window.seating_view.picked is None
    assert _grid(window) == [["", "", ""], ["", "", ""]]


def test_escape_puts_the_picked_student_down(window: MainWindow, roster: RosterService):
    from app.ui.views.seating_view import HINT

    _class_id, _layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.pick(ids["Bob"])
    view.pick(None)
    assert view.picked is None and view.hint.text() == HINT


def test_leaving_the_page_puts_the_picked_student_down(window: MainWindow, roster: RosterService):
    from app.ui.views.seating_view import HINT

    _class_id, _layout, ids = _seated_class(window, roster)
    view = window.seating_view
    window.show_page("Seating")
    view.pick(ids["Bob"])
    window.show_page("Dashboard")
    window.show_page("Seating")
    assert view.picked is None
    assert view.hint.text() == HINT  # not still asking for a seat for Bob


def test_seat_the_rest_shuffle_clear_and_undo(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Bob"], 1, 2)
    view.refresh()
    view.fill_button.click()
    assert _grid(window) == [["", "", "Bob Smith"], ["Ada Lovelace", "Cy Young", ""]]
    assert not view.fill_button.isEnabled()  # everyone is seated

    view.shuffle_button.click()
    assert _unseated(window) == []
    assert all(name for name in _grid(window)[1])  # the front row is full

    view.clear_button.click()
    assert _grid(window) == [["", "", ""], ["", "", ""]] and len(_unseated(window)) == 3
    assert not view.clear_button.isEnabled()

    view.undo()  # the shuffle is back
    assert _unseated(window) == []
    view.undo()
    view.undo()
    assert _grid(window) == [["", "", "Bob Smith"], ["", "", ""]]
    view.undo()  # nothing more to undo
    view.redo()
    assert _grid(window) == [["", "", "Bob Smith"], ["Ada Lovelace", "Cy Young", ""]]


def test_moves_can_be_undone(window: MainWindow, roster: RosterService):
    _class_id, _layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.pick(ids["Ada"])
    _click_seat(window, 0, 0)
    view.undo()
    assert _unseated(window) == ["Ada Lovelace", "Bob Smith", "Cy Young"]
    view.redo()
    assert _grid(window)[1][0] == "Ada Lovelace"


def test_seat_the_rest_says_who_did_not_fit(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    _seated_class(window, roster, rows=1, cols=2)
    infos = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    window.seating_view.fill_button.click()
    assert infos == ["There's no free seat for Cy Young. Add seats with Edit…"]


def test_a_student_is_taken_out_of_their_seat(window: MainWindow, roster: RosterService):
    from PySide6.QtGui import QKeySequence, QShortcut

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.seating.place(layout, ids["Bob"], 0, 1)
    view.refresh()
    view.grid.setCurrentCell(*view.cell_of(0, 0))
    delete = [x for x in view.grid.findChildren(QShortcut) if x.key() == QKeySequence("Delete")]
    delete[0].activated.emit()  # offscreen, key presses don't reach shortcuts
    assert _grid(window)[1] == ["", "Bob Smith", ""]
    assert "Ada Lovelace" in _unseated(window)
    view.undo()
    assert _grid(window)[1] == ["Ada Lovelace", "Bob Smith", ""]

    menu = view.seat_menu(0, 1)
    assert [a.text() for a in menu.actions() if a.text()] == [
        "&Move Bob Smith…", "&Take out of the seat\tDelete", "Scores in the &gradebook", "&Attendance history…",
        "Edit st&udent…",
    ]  # fmt: skip
    menu.actions()[0].trigger()
    assert view.picked == ids["Bob"]
    view.seat_menu(0, 0).actions()[1].trigger()
    assert _grid(window)[1] == ["", "Bob Smith", ""]


def test_a_plan_is_saved_as_pdf(window: MainWindow, roster: RosterService, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.refresh()
    target = tmp_path / "plan.pdf"
    asked, infos = [], []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: asked.append(a[2]) or (str(target), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: infos.append(a[2]))
    view.pdf_button.click()
    assert asked[0].endswith("7B (2026-2027) Tests seating.pdf")
    assert target.read_bytes().startswith(b"%PDF")
    assert infos[0].startswith("Saved the seating plan to")


def test_each_class_keeps_the_plan_shown_in_it(window: MainWindow, roster: RosterService):
    class_id, tests, _ids = _seated_class(window, roster)
    view = window.seating_view
    groups = view.seating.save_layout(SeatLayout(class_id, "Group work", 3, 4)).id
    view.show_layout(tests)
    assert view.layout_id == tests
    other = roster.save_class(SchoolClass(name="7C", term="2026-2027")).id
    window.select_class(other)
    assert view.layout_id is None
    view.show_layout(groups)  # not a plan of 7C
    assert view.layout_id is None
    window.select_class(class_id)
    assert view.layout_id == tests


def test_the_plan_shown_is_remembered(qapp, conn, roster: RosterService, tmp_path):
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
    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    first.select_class(class_id)
    seating = first.seating_view.seating
    seating.save_layout(SeatLayout(class_id, "A plan", 2, 2))
    tests = seating.save_layout(SeatLayout(class_id, "Tests", 2, 2)).id
    first.seating_view.show_layout(tests)
    first.seating_view.view_box.setChecked(True)
    first.close()
    second = MainWindow(roster, dashboard, _attendance(conn), _grades(conn), AppConfig(data_dir=tmp_path), settings)
    assert second.seating_view.layout_id == tests
    assert second.seating_view.students_view and second.seating_view.view_box.isChecked()  # so is the view
    second.close()


def test_a_plan_is_copied_under_a_new_name(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.refresh()
    asked = []
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: asked.append(k["text"]) or ("Exams", True))
    view.copy_button.click()
    assert asked == ["Tests (copy)"]
    assert view.layout_combo.currentText() == "Exams (2 × 3)"
    assert _grid(window)[1][0] == "Ada Lovelace"


def test_a_desk_is_taken_away_and_put_back(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    menu = view.seat_menu(0, 1)
    assert [a.text() for a in menu.actions()] == ["&No desk here, e.g. an aisle"]
    menu.actions()[0].trigger()
    item = view.grid.item(*view.cell_of(0, 1))
    assert item.toolTip().startswith("No desk here")
    assert view.summary.text().endswith("5 free seats")
    view.pick(ids["Ada"])
    _click_seat(window, 0, 1)  # no desk to sit at
    assert view.picked == ids["Ada"]
    view.fill_button.click()
    assert _grid(window)[1] == ["Ada Lovelace", "", "Bob Smith"]
    view.seat_menu(0, 1).actions()[0].trigger()  # put the desk back
    assert view.plan.gaps == set()
    assert view.grid.item(*view.cell_of(0, 1)).toolTip() == ""


def test_shift_f10_lists_what_can_be_done_with_the_selected_seat(
    window: MainWindow, roster: RosterService, monkeypatch
):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut

    _class_id, _layout, _ids = _seated_class(window, roster)
    view = window.seating_view
    view.resize(900, 600)
    shown = []
    monkeypatch.setattr(view, "seat_menu", lambda row, col: shown.append((row, col)))  # no menu to open
    view.grid.setCurrentCell(*view.cell_of(1, 2))
    keys = {x.key().toString(): x for x in view.grid.findChildren(QShortcut)}
    keys["Shift+F10"].activated.emit()  # offscreen, key presses don't reach shortcuts
    view.grid.setCurrentCell(*view.cell_of(0, 0))
    keys[QKeySequence(Qt.Key.Key_Menu).toString()].activated.emit()
    assert shown == [(1, 2), (0, 0)]


def test_find_selects_a_students_seat_or_them_under_not_seated(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Bob"], 1, 2)
    view.refresh()
    view.search.setText("smi")
    assert view.seat_at(view.grid.currentRow(), view.grid.currentColumn()) == (1, 2)
    assert view.grid.currentItem().isSelected()
    view.search.setText("young")
    assert view.unseated.currentItem().text() == "Cy Young"
    assert not view.grid.selectedItems()
    view.search.setText("nobody")
    assert view.unseated.currentItem().text() == "Cy Young"  # nothing found: stays


def test_undo_after_a_student_was_deleted_seats_the_others(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    window.show_page("Seating")
    view.pick(ids["Ada"])
    _click_seat(window, 0, 0)
    view.pick(ids["Bob"])
    _click_seat(window, 0, 1)
    view.unseat_at(0, 0)
    roster.delete_student(ids["Ada"])  # added by mistake, nothing recorded now
    window.show_page("Classes")
    window.show_page("Seating")
    view.undo()  # Ada's seat was put back before, which failed: she no longer exists
    assert _grid(window)[1] == ["", "Bob Smith", ""]


def test_taking_a_desk_away_can_be_undone(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.refresh()
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warnings.append(a[2]))
    view.set_desk(0, 1, False)
    view.set_desk(0, 0, False)  # Ada sits there: refused, so nothing to undo
    assert warnings == ["Ada Lovelace sits there. Take them out of the seat first."]
    assert view.plan.gaps == {(0, 1)}
    view.undo()
    assert view.plan.gaps == set() and view.plan.seats == {(0, 0): ids["Ada"]}
    view.redo()
    assert view.plan.gaps == {(0, 1)} and view.plan.seats == {(0, 0): ids["Ada"]}


def test_the_students_view_shows_the_front_at_the_top_and_left_and_right_swapped(
    window: MainWindow, roster: RosterService
):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)  # front row, the teacher's left
    view.seating.place(layout, ids["Bob"], 1, 1)
    view.refresh()
    window.show_page("Seating")
    assert _grid(window) == [["", "Bob Smith", ""], ["Ada Lovelace", "", ""]]
    view.grid.setCurrentCell(1, 0)  # Ada

    view.view_box.setChecked(True)
    assert _grid(window) == [["", "", "Ada Lovelace"], ["", "Bob Smith", ""]]
    assert view.room.indexOf(view.front) == 0  # above the desks
    labels = view.grid.verticalHeaderItem(0).text(), view.grid.horizontalHeaderItem(0).text()
    assert labels == ("1", "3")  # the front row; the teacher's right-hand seat
    assert view.seat_at(view.grid.currentRow(), view.grid.currentColumn()) == (0, 0)  # still Ada

    view.grid.cellClicked.emit(0, 2)  # pick Ada up, then the back row's middle seat to swap with Bob
    view.grid.cellClicked.emit(1, 1)
    assert view.plan.seat_of(ids["Ada"]) == (1, 1) and view.plan.seat_of(ids["Bob"]) == (0, 0)

    view.view_box.setChecked(False)
    assert view.room.indexOf(view.front) == 1
    assert _grid(window) == [["", "Ada Lovelace", ""], ["Bob Smith", "", ""]]


def test_ctrl_c_copies_the_plan_as_a_table_of_names(window: MainWindow, roster: RosterService, qapp):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Ada"], 0, 0)
    view.refresh()
    window.show_page("Seating")
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    view.grid.setFocus()
    QTest.keyClick(view.grid, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert qapp.clipboard().text() == "\t\t\nAda Lovelace\t\t\nFront of the room\n"
    assert view.summary.text().startswith("Copied the plan")


def test_pointing_at_a_student_shows_their_number_and_notes(window: MainWindow, roster: RosterService):
    class_id = roster.save_class(SchoolClass(name="7B", term="2026-2027")).id
    ada = roster.save_student(Student(class_id, "Ada", "Lovelace", student_no="12", notes="Glasses: sits at the front"))
    roster.save_student(Student(class_id, "Bob", "Smith"))
    view = window.seating_view
    layout = view.seating.save_layout(SeatLayout(class_id, "Tests", 1, 2)).id
    window.select_class(class_id)
    view.seating.place(layout, ada.id, 0, 0)
    view.refresh()
    assert view.grid.item(0, 0).toolTip() == "Ada Lovelace · No. 12\nGlasses: sits at the front"
    assert view.grid.item(0, 1).toolTip() == ""  # a free seat
    assert view.unseated.item(0).toolTip() == "Bob Smith"


def test_ctrl_page_down_and_up_show_the_next_and_previous_plan(window: MainWindow, roster: RosterService):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    class_id, tests, _ids = _seated_class(window, roster)
    view = window.seating_view
    groups = view.seating.save_layout(SeatLayout(class_id, "Groups", 3, 4)).id
    view.refresh()
    window.show_page("Seating")
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    view.grid.setFocus()
    assert view.layout_id == tests
    ctrl = Qt.KeyboardModifier.ControlModifier
    QTest.keyClick(view.grid, Qt.Key.Key_PageDown, ctrl)
    assert view.layout_id == groups
    assert view.grid.rowCount() == 3
    QTest.keyClick(view.grid, Qt.Key.Key_PageDown, ctrl)  # round to the first
    assert view.layout_id == tests
    QTest.keyClick(view.grid, Qt.Key.Key_PageUp, ctrl)
    assert view.layout_id == groups
    assert window.class_id == class_id


def test_a_seated_students_menu_shows_their_attendance_history(window: MainWindow, roster: RosterService):
    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Cy"], 1, 2)
    view.refresh()
    shown = []
    window.attendance_view.show_student_history = shown.append
    window.show_page("Seating")
    actions = {a.text(): a for a in view.seat_menu(1, 2).actions()}
    actions["&Attendance history…"].trigger()
    assert shown == [ids["Cy"]]
    assert window.stack.currentWidget() is window.attendance_view
    assert "&Attendance history…" not in [a.text() for a in view.seat_menu(0, 0).actions()]  # a free seat


def test_a_seated_students_menu_shows_their_scores_in_the_gradebook(window: MainWindow, roster: RosterService):
    from app.models import Subject

    class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Cy"], 1, 2)
    view.refresh()
    actions = {a.text(): a for a in view.seat_menu(1, 2).actions()}
    assert not actions["Scores in the &gradebook"].isEnabled()  # no subject yet
    roster.save_subject(Subject(class_id=class_id, name="Maths"))
    window.select_class(class_id)
    window.gradebook_view.grades.add_categories(window.gradebook_view.subject_id, [("Tests", 100)])
    window.show_page("Seating")
    actions = {a.text(): a for a in view.seat_menu(1, 2).actions()}
    actions["Scores in the &gradebook"].trigger()
    assert window.stack.currentWidget() is window.gradebook_view
    table = window.gradebook_view.table
    assert table.item(table.currentRow(), 0).text() == "Cy Young"


def test_a_seated_students_menu_edits_them_eg_their_notes(window: MainWindow, roster: RosterService, monkeypatch):
    from app.ui import main_window

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Cy"], 1, 2)
    window.show_page("Seating")

    class FakeDialog:
        def __init__(self, save, _class_id, student, **_kwargs):
            self.save, self.student = save, student

        def exec(self):
            self.student.notes = "Glasses: sits at the front"
            self.save(self.student)
            return 1

    monkeypatch.setattr(main_window, "StudentDialog", FakeDialog)
    {a.text(): a for a in view.seat_menu(1, 2).actions()}["Edit st&udent…"].trigger()
    assert view.grid.item(*view.cell_of(1, 2)).toolTip().endswith("Glasses: sits at the front")


def test_a_student_not_seated_has_a_menu_too(window: MainWindow, roster: RosterService, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeySequence, QShortcut

    _class_id, layout, ids = _seated_class(window, roster)
    view = window.seating_view
    view.seating.place(layout, ids["Cy"], 1, 2)
    view.refresh()
    assert view.unseated_menu(ids["Cy"]) is None  # seated
    actions = {a.text(): a for a in view.unseated_menu(ids["Bob"]).actions() if a.text()}
    assert list(actions) == [
        "&Seat Bob Smith…\tEnter", "Scores in the &gradebook", "&Attendance history…", "Edit st&udent…"
    ]  # fmt: skip
    actions["&Seat Bob Smith…\tEnter"].trigger()
    assert view.picked == ids["Bob"]
    shown = []
    window.attendance_view.show_student_history = shown.append
    window.show_page("Seating")
    {a.text(): a for a in view.unseated_menu(ids["Ada"]).actions()}["&Attendance history…"].trigger()
    assert shown == [ids["Ada"]]

    window.show_page("Seating")
    view.resize(900, 600)
    opened = []
    monkeypatch.setattr(view, "unseated_menu", lambda student_id: opened.append(student_id))  # no menu to open
    keys = {x.key().toString(): x for x in view.unseated.findChildren(QShortcut)}
    view.unseated.setCurrentRow(1)
    keys["Shift+F10"].activated.emit()  # offscreen, key presses don't reach shortcuts
    keys[QKeySequence(Qt.Key.Key_Menu).toString()].activated.emit()
    assert opened == [view.unseated.item(1).data(Qt.ItemDataRole.UserRole)] * 2
