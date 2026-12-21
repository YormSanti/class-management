"""Class, subject and student management: validation and rules on top of the repositories."""

import csv
import re
import sqlite3
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date

from app.db.connection import transaction
from app.models import SchoolClass, Student, Subject
from app.repositories.class_repo import ClassRepository
from app.repositories.student_repo import StudentRepository
from app.repositories.subject_repo import SubjectRepository


class RosterError(ValueError):
    """A user-facing validation error; the message is safe to show in the UI."""


NAME_MAX = 60  # characters in a first or last name: room for long double names, not a paragraph
STUDENT_NO_MAX = 20  # characters: a school's ID, not a sentence
STUDENT_NOTES_MAX = 1000  # characters: allergies, who collects them, a few lines more
CLASS_NAME_MAX = 40  # characters: "Grade 7 Blue (afternoon group)" fits
TERM_MAX = 30  # characters in a school year: "2026-2027 second semester" fits
SUBJECT_NAME_MAX = 60  # characters in a subject or teacher name


def _check_length(text: str, limit: int, what: str) -> None:
    """Refuse `text` longer than `limit` characters, e.g. a whole list pasted into one field."""
    if len(text) > limit:
        raise RosterError(f"{what} can be at most {limit} characters; this one has {len(text)}.")


def _clean(text: str | None) -> str:
    """Trimmed, with runs of spaces (e.g. from copying) collapsed: "Ada  Lovelace" -> "Ada Lovelace"."""
    return " ".join((text or "").split())


def fold(text: str) -> str:
    """`text` without accents and case, for searching: "José Ñúñez" -> "jose nunez"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def matches(student: Student, search: str) -> bool:
    """True if `search` is part of the student's number, first name, last name, "first
    last", "last first", "last, first" or notes, ignoring case and accents."""
    wanted = fold(_clean(search))
    s = student
    fields = (s.student_no or "", s.first_name, s.last_name, f"{s.first_name} {s.last_name}",
              f"{s.last_name} {s.first_name}", f"{s.last_name}, {s.first_name}", s.notes)  # fmt: skip
    return any(wanted in fold(field) for field in fields)


def student_tip(student: Student) -> str:
    """The student's full name and number, and their notes, for pointing at their name,
    e.g. "Glasses: sits at the front" on the seating plan."""
    first = student.full_name + (f" · No. {student.student_no}" if student.student_no else "")
    notes = student.notes.strip()
    return f"{first}\n{notes}" if notes else first


def natural_key(text: str) -> tuple:
    """Sorts text as people read it, numbers by value: "7B" before "10A", "S2" before "S10"."""
    parts = re.split(r"(\d+)", text.casefold())
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p)


def number_key(student: Student) -> tuple:
    """Sorts students by number as people read them ("S2" before "S10"); those
    without a number come last, in the usual name order."""
    if not student.student_no:
        return (1, ())
    return (0, natural_key(student.student_no))


def _numbers_after(numbers: list[str]) -> Iterator[str]:
    """The free numbers after the highest of `numbers`, keeping its prefix and zero
    padding: "S007" -> "S008", "S009", ... Nothing if none of them ends in digits."""
    best: tuple[int, str, int] | None = None  # (value, prefix, digit count)
    for number in numbers:
        if m := re.fullmatch(r"(.*?)(\d+)", number):
            candidate = (int(m.group(2)), m.group(1), len(m.group(2)))
            if best is None or candidate[0] > best[0]:
                best = candidate
    if best is not None:
        value, prefix, width = best
        yield from _free_numbers(prefix, value + 1, width, numbers)


def _free_numbers(prefix: str, value: int, width: int, taken: list[str]) -> Iterator[str]:
    """prefix + value, value + 1, ... zero-padded to `width` digits, leaving out the
    numbers in `taken` (ignoring case: "s008" takes "S008" too)."""
    used = {number.casefold() for number in taken}
    while True:
        number = f"{prefix}{value:0{width}d}"
        if number.casefold() not in used:
            yield number
        value += 1


# "2025-26" style: a full year, a dash or slash, then the next year's last two digits.
_SHORT_YEAR_RANGE = r"\b(\d{4})(\s*[-/–]\s*)(\d{2})\b"


def next_term(term: str) -> str:
    """Suggest the school year after `term`: "2025-2026" -> "2026-2027", "2026" -> "2027",
    "2025-26" -> "2026-27".

    Every year in the text moves on by one, keeping the rest as typed.
    Returns "" when there is no year to move on.
    """
    if not re.search(r"\b\d{4}\b", term):
        return ""

    def bump(m: re.Match[str]) -> str:
        if m.group(1) is None:
            return str(int(m.group()) + 1)
        return f"{int(m.group(1)) + 1}{m.group(2)}{(int(m.group(3)) + 1) % 100:02d}"

    return re.sub(_SHORT_YEAR_RANGE + r"|\b\d{4}\b", bump, term)


def example_school_year(today: date) -> str:
    """A school year written the usual way, for placeholder text: the one that has
    started by `today` if school years start in the second half of the calendar year."""
    first = today.year if today.month >= 7 else today.year - 1
    return f"{first}-{first + 1}"


TERM_YEARS_AWAY = 5  # a school year further from today than this was probably mistyped


def term_warning(term: str, today: date) -> str | None:
    """Why `term` looks mistyped, to ask before saving it: a year far from today
    ("2062-2063") or a cut-off second year ("2026-207"). None when it looks fine."""
    if m := re.search(r"\b\d{4}\s*[-/–]\s*(\d{3})\b", term):
        return f"The second year in {term} has only three digits ({m.group(1)})."
    for year in map(int, re.findall(r"\b\d{4}\b", term)):
        if abs(year - today.year) > TERM_YEARS_AWAY:
            return f"{term} is more than {TERM_YEARS_AWAY} years away from {today.year}."
    return None


def move_up(name: str) -> str:
    """The class name one grade up: "7B" -> "8B", "Grade 7 Blue" -> "Grade 8 Blue".

    Only the first number changes; a name without one stays as it is.
    """
    return re.sub(r"\d+", lambda m: str(int(m.group()) + 1), name, count=1)


def sister_class_name(name: str) -> str:
    """A name for another class like `name` in the same year: "7B" -> "7C"; "" when
    there is no letter to move on ("Year 7", "7Z")."""
    if len(name) >= 2 and name[-1].isalpha() and name[-1].lower() != "z" and name[-1].isascii():
        return name[:-1] + chr(ord(name[-1]) + 1)
    return ""


@dataclass
class PastedStudent:
    """One student read from a pasted list; `line` is 1-based, for error messages."""

    line: int
    first_name: str
    last_name: str
    student_no: str | None = None
    notes: str = ""


_STUDENT_NO = re.compile(r"[A-Za-z]{0,3}[-_]?\d+")  # 7, 007, S007, S-007
_LIST_NUMBER = re.compile(r"\d+[.)]")  # "1." or "1)" from a numbered list
_BULLET = re.compile(r"[-*•·◦▪–]\s*")  # "- " or "• " from a bulleted list


def _unquote(text: str) -> str:
    """`text` without the double quotes a CSV file puts around a cell: '"Ada"' -> "Ada"."""
    text = text.strip()
    return text[1:-1].replace('""', '"').strip() if len(text) >= 2 and text[0] == text[-1] == '"' else text


def _parse_name(text: str) -> tuple[str, str] | None:
    """(first, last) from "Last, First", "LAST First" or "First [Middle] Last"; None if
    there is one word."""
    if "," in text:
        last, _, first = text.partition(",")
        first, last = first.strip(), last.strip()
        return (first, last) if first and last else None
    words = text.split()
    if len(words) < 2:
        return None
    # "LOVELACE Ada" or "VAN DER BERG Anna": the surname first, in capitals, as some
    # school systems print it. Only when the rest isn't in capitals too.
    capitals = 0
    while capitals < len(words) and words[capitals].isupper() and len(words[capitals]) > 1:
        capitals += 1
    if 0 < capitals < len(words):
        return " ".join(words[capitals:]), " ".join(words[:capitals])
    return " ".join(words[:-1]), words[-1]


_HEADING_WORDS = (  # how a spreadsheet's heading names each column, without accents or case
    ("first", r"\b(first|given|fore)"),
    ("last", r"\b(last|sur|family)"),
    ("notes", r"\b(note|comment|remark)"),
    ("number", r"#|\b(no|nr|num|number|id)\b"),
)
_USUAL_COLUMNS = {  # the column orders read without a heading, by how many columns there are
    2: {"first": 0, "last": 1},
    3: {"number": 0, "first": 1, "last": 2},
    4: {"number": 0, "first": 1, "last": 2, "notes": 3},
}


def _named_columns(cells: list[str]) -> dict[str, int] | None:
    """{"first", "last", "number", "notes": column} as a heading row names them, e.g.
    "Surname;First name;Class"; None if it doesn't name both name columns."""
    columns: dict[str, int] = {}
    for i, cell in enumerate(cells):
        text = fold(cell)
        role = next((role for role, pattern in _HEADING_WORDS if re.search(pattern, text)), None)
        if role is not None:
            columns.setdefault(role, i)
    return columns if "first" in columns and "last" in columns else None


def _heading_columns(cells: list[str]) -> dict[str, int] | None:
    """_named_columns(), or None when they are in a usual order, which is read without a
    heading anyway."""
    columns = _named_columns(cells)
    return None if columns == _USUAL_COLUMNS.get(len([c for c in cells if c])) else columns


def _from_columns(line_no: int, cells: list[str], heading: dict[str, int] | None) -> PastedStudent | None:
    """The student in a row of cells, in the columns `heading` names or else in a usual
    order. Its names may be empty; None if the row fits no usual order."""
    if heading is not None and any(cells):

        def cell(role: str) -> str:
            i = heading.get(role)
            return cells[i] if i is not None and i < len(cells) else ""

        return PastedStudent(line_no, cell("first"), cell("last"), cell("number") or None, cell("notes"))
    # Empty cells keep their column, so a missing first name doesn't turn the number
    # into one. Only empty columns at the end, or more than any order has at the
    # start, are dropped.
    cells = cells.copy()
    while cells and not cells[-1]:
        cells.pop()
    while len(cells) > 4 and not cells[0]:
        cells.pop(0)
    if len(cells) == 2:
        return PastedStudent(line_no, cells[0], cells[1])
    if len(cells) == 3:
        return PastedStudent(line_no, cells[1], cells[2], cells[0] or None)
    if len(cells) == 4:
        return PastedStudent(line_no, cells[1], cells[2], cells[0] or None, cells[3])
    return None


def parse_student_list(text: str) -> tuple[list[PastedStudent], list[str]]:
    """Read students from pasted text, one per line. Returns (students, problems).

    A line can be "First Last", "Last, First", either one after a student number
    ("007 Ada Lovelace"), or columns copied from a spreadsheet or a CSV file
    separated by tabs, semicolons or (two or more) commas: first and last name;
    number, first and last name; or number, first and last name and notes. Blank lines
    are skipped, and so is a heading row (containing "name"); one that names the columns
    in another order ("Surname", "First name", "Class") says where each one is.
    """
    students: list[PastedStudent] = []
    problems: list[str] = []
    columns: dict[str, int] | None = None  # from a heading row in another order than usual
    commas = 2  # in a line of CSV columns; one comma is "Last, First"
    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        heading = "name" in line.casefold() and not students and not problems
        if heading and line.count(",") == 1 and _named_columns(line.split(",")):
            commas = 1  # "First name,Last name": a CSV file of two columns follows
        separator = "\t" if "\t" in line else ";" if ";" in line else "," if line.count(",") >= commas else None
        if separator:
            if separator == ",":  # a quoted cell may hold a comma: "Lovelace, Ada" in a CSV line
                cells = [c.strip() for c in next(csv.reader([raw], skipinitialspace=True))]
            else:
                cells = [_unquote(c) for c in raw.split(separator)]
            if heading:
                columns = _heading_columns(cells)
                continue  # header row
            student = _from_columns(line_no, cells, columns)
            if student is None:
                problems.append(f"Line {line_no}: expected first and last name columns: {line}")
            elif student.first_name and student.last_name:
                students.append(student)
            else:
                problems.append(f"Line {line_no}: needs a first and a last name: {line}")
            continue

        student_no = None
        line = _unquote(_BULLET.sub("", line, count=1) if _BULLET.match(line) else line)
        first_word, _, rest = line.partition(" ")
        if _LIST_NUMBER.fullmatch(first_word):
            line = rest.strip()
        elif _STUDENT_NO.fullmatch(first_word) and rest.strip():
            student_no, line = first_word, rest.strip()
        name = _parse_name(line)
        if name is None:
            problems.append(f"Line {line_no}: needs a first and a last name: {raw.strip()}")
        else:
            students.append(PastedStudent(line_no, name[0], name[1], student_no))
    return students, problems


def repeated_names(students: list[PastedStudent]) -> list[str]:
    """Names that appear more than once in a pasted list, ignoring case, each named once
    as first written."""
    first_seen: dict[tuple[str, str], str] = {}
    repeated: dict[tuple[str, str], str] = {}
    for s in students:
        key = (s.first_name.casefold(), s.last_name.casefold())
        if key in first_seen:
            repeated.setdefault(key, first_seen[key])
        else:
            first_seen[key] = f"{s.first_name} {s.last_name}"
    return list(repeated.values())


def too_long(students: list[PastedStudent]) -> list[str]:
    """Why save_student() would refuse a pasted name, number or note as too long, one
    line each, e.g. when a whole paragraph landed in the notes column."""
    problems = []
    for s in students:
        for text, limit, what in ((_clean(s.student_no), STUDENT_NO_MAX, "A student number"),
                                  (_clean(s.first_name), NAME_MAX, "A first name"),
                                  (_clean(s.last_name), NAME_MAX, "A last name"),
                                  (s.notes.strip(), STUDENT_NOTES_MAX, "The notes")):  # as save_student() cleans them  # fmt: skip
            try:
                _check_length(text, limit, what)
            except RosterError as exc:
                problems.append(f"Line {s.line}: {exc}")
    return problems


def fix_name_case(name: str) -> str:
    """A name typed all in capitals or all in lowercase, written the usual way:
    "LOVELACE" -> "Lovelace", "anne-marie o'brien" -> "Anne-Marie O'Brien".

    A name that already mixes cases is left as typed ("McDonald", "van Gogh").
    """
    if name.upper() != name and name.lower() != name:
        return name
    return re.sub(r"(^|[\s\-'’])(\w)", lambda m: m.group(1) + m.group(2).upper(), name.lower())


def fix_pasted_case(students: list[PastedStudent]) -> list[PastedStudent]:
    """The pasted students with fix_name_case() applied to their first and last names."""
    return [
        replace(s, first_name=fix_name_case(s.first_name), last_name=fix_name_case(s.last_name))
        for s in students
    ]


_RECORD_WORDS = {  # what recorded() counts, in words: (one, many)
    "attendance": ("attendance mark", "attendance marks"),
    "scores": ("score", "scores"),
    "assignments": ("assignment", "assignments"),
    "seating": ("seating plan", "seating plans"),
}


def describe_records(counts: dict[str, int]) -> str:
    """e.g. "120 attendance marks, 4 assignments and 1 seating plan"; "" if all are 0."""
    parts = [
        f"{n} {_RECORD_WORDS[key][0] if n == 1 else _RECORD_WORDS[key][1]}"
        for key, n in counts.items()
        if n and key in _RECORD_WORDS
    ]
    return ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else "".join(parts)


_YOURSELF = {"me", "myself", "you", "i"}  # typed as a subject's teacher: the app's user


class RosterService:
    def __init__(
        self, classes: ClassRepository, students: StudentRepository, subjects: SubjectRepository
    ):
        self.classes = classes
        self.students = students
        self.subjects = subjects

    # --- classes ---------------------------------------------------------

    def list_classes(self, term: str | None = None) -> list[SchoolClass]:
        """All classes, or only those of one school year when `term` is given, sorted
        as people read the names ("7B" before "10A")."""
        classes = sorted(self.classes.list_all(), key=lambda c: (natural_key(c.name), c.term, c.id))
        return classes if term is None else [c for c in classes if c.term == term]

    def list_terms(self) -> list[str]:
        """The school years in use, newest first by the years written in them: "Fall
        2026" before "Spring 2025", which sorted as text would come first."""
        def years_first(term: str) -> tuple:
            return tuple(int(y) for y in re.findall(r"\d{4}", term)), natural_key(term)

        return sorted(self.classes.list_terms(), key=years_first, reverse=True)

    def class_counts(self) -> dict[int, tuple[int, int]]:
        """{class id: (active students, subjects)}."""
        return self.classes.counts()

    def inactive_counts(self) -> dict[int, int]:
        """{class id: inactive students}; classes without any are left out."""
        return self.classes.inactive_counts()

    def describe_data(self) -> str:
        """What the data file holds, e.g. "4 classes · 98 students · 1,203 attendance marks · 310 scores".
        Scores are named once there are any."""
        t = self.classes.totals()
        return " · ".join(
            f"{t[key]:,} {one if t[key] == 1 else many}"
            for key, one, many in (("classes", "class", "classes"), ("students", "student", "students"),
                                   ("attendance", "attendance mark", "attendance marks"), ("scores", "score", "scores"))
            if key != "scores" or t[key]
        )  # fmt: skip

    def get_class(self, class_id: int) -> SchoolClass | None:
        return self.classes.get(class_id)

    def save_class(self, school_class: SchoolClass, first_subject: str = "") -> SchoolClass:
        """Create the class if it has no id yet, otherwise update it.

        `first_subject`, if given for a new class, is created with it in one step.
        """
        school_class = replace(
            school_class, name=_clean(school_class.name), term=_clean(school_class.term)
        )
        if not school_class.name:
            raise RosterError("Class name is required.")
        _check_length(school_class.name, CLASS_NAME_MAX, "A class name")
        _check_length(school_class.term, TERM_MAX, "A school year")
        self._check_name_free(school_class.name, school_class.term, school_class.id)
        if school_class.id is not None:
            self.classes.update(school_class)
            return school_class
        with transaction(self.classes.conn):
            school_class = self.classes.add(school_class)
            if _clean(first_subject):
                self.save_subject(Subject(class_id=school_class.id, name=first_subject))
        return school_class

    def start_new_year(
        self, new_term: str, plan: list[tuple[int, str]], copy_students: bool = True
    ) -> list[SchoolClass]:
        """Create next year's classes from existing ones, all at once or not at all.

        `plan` lists (existing class id, name for the new class), e.g. (7B's id, "8B").
        Each new class gets the old class's subjects, teachers and grade categories and, if
        `copy_students`, its active students (as new records, so last year's
        attendance and grades stay with last year's class). Nothing else is copied.
        """
        new_term = _clean(new_term)
        if not new_term:
            raise RosterError("Enter the new school year, e.g. 2026-2027.")
        if not plan:
            raise RosterError("Choose at least one class to copy.")
        names = [_clean(name) for _id, name in plan]
        if not all(names):
            raise RosterError("Every new class needs a name.")
        seen: set[str] = set()
        for name in names:
            if name.casefold() in seen:
                raise RosterError(f"The name {name} is used twice.")
            seen.add(name.casefold())

        created = []
        with transaction(self.classes.conn):
            for (source_id, _), name in zip(plan, names):
                source = self.classes.get(source_id)
                if source is None:
                    raise RosterError("One of the classes to copy no longer exists.")
                if source.term.casefold() == new_term.casefold():
                    example = f", e.g. {next_term(new_term)}" if next_term(new_term) else ""
                    raise RosterError(
                        f"{source.name} is already in {source.term}. Enter the new school year{example}; "
                        "to set up another class in this year, use Copy… under Classes."
                    )
                new_class = self.save_class(SchoolClass(name=name, term=new_term))
                for subject in self.subjects.list_for_class(source_id):
                    added = self.subjects.add(
                        Subject(class_id=new_class.id, name=subject.name, teacher=subject.teacher)
                    )
                    self.subjects.copy_categories(subject.id, added.id)
                if copy_students:
                    for student in self.students.list_for_class(source_id):
                        self.students.add(replace(student, id=None, class_id=new_class.id))
                created.append(new_class)
        return created

    def copy_class(self, source_id: int, name: str) -> SchoolClass:
        """A new class in the same school year as `source_id`, with its subjects and
        teachers but no students, e.g. 7C set up like 7B."""
        source = self.classes.get(source_id)
        if source is None:
            raise RosterError("The class to copy no longer exists.")
        with transaction(self.classes.conn):
            new_class = self.save_class(SchoolClass(name=name, term=source.term))
            self.copy_subjects(source_id, new_class.id)
        return new_class

    def rename_term(self, old: str, new: str) -> int:
        """Change the school year of every class in `old` to `new`, e.g. to fix a typo
        ("2026-207"), or give the classes without a school year (`old` "") one.
        Returns how many classes changed. All or nothing: a class name already used
        in `new` stops the whole rename."""
        new = _clean(new)
        if not new:
            raise RosterError("Enter the school year, e.g. 2026-2027.")
        _check_length(new, TERM_MAX, "A school year")
        if new == old:
            return 0
        classes = self.list_classes(old)
        if not classes:
            raise RosterError("There are no classes in that school year any more.")
        with transaction(self.classes.conn):
            for school_class in classes:
                self._check_name_free(school_class.name, new, school_class.id)
            return self.classes.rename_term(old, new)

    def _check_name_free(self, name: str, term: str, class_id: int | None) -> None:
        existing = self.classes.find_by_name(name, term)
        if existing and existing.id != class_id:
            year = f" in {term}" if term else " without a school year"
            raise RosterError(f"There is already a class called {existing.name}{year}.")

    def delete_class(self, class_id: int) -> None:
        """Delete a class with its students and subjects, but only while nothing is
        recorded for them: no attendance, assignments, grades or students seated. Grade
        categories and seating plans nobody sits in are setup and go with the class.

        This is for undoing a mistake, e.g. a class created in the wrong school year.
        """
        try:
            self.classes.delete(class_id)
        except sqlite3.IntegrityError:
            what = describe_records(self.classes.recorded(class_id)) or "attendance, grades or seating"
            raise RosterError(
                f"This class can't be deleted: it has {what} recorded. Its school year keeps it "
                "as it is; to start a new year, use New school year."
            ) from None

    # --- subjects --------------------------------------------------------

    def list_subjects(self, class_id: int) -> list[Subject]:
        return self.subjects.list_for_class(class_id)

    def get_subject(self, subject_id: int) -> Subject | None:
        return self.subjects.get(subject_id)

    def save_subject(self, subject: Subject) -> Subject:
        """Validate and create (id is None) or update a subject."""
        teacher = _clean(subject.teacher)
        if teacher.casefold() in _YOURSELF:
            teacher = ""  # the app's own user, shown as "You"
        subject = replace(subject, name=_clean(subject.name), teacher=teacher)
        if not subject.name:
            raise RosterError("Subject name is required.")
        _check_length(subject.name, SUBJECT_NAME_MAX, "A subject name")
        _check_length(subject.teacher, SUBJECT_NAME_MAX, "A teacher's name")
        if self.classes.get(subject.class_id) is None:
            raise RosterError("The selected class no longer exists.")
        existing = self.subjects.find_by_name(subject.class_id, subject.name)
        if existing and existing.id != subject.id:
            raise RosterError(f"This class already has a subject called {existing.name}.")

        if subject.id is None:
            return self.subjects.add(subject)
        self.subjects.update(subject)
        return subject

    def copy_subjects(self, from_class_id: int, to_class_id: int) -> list[Subject]:
        """Give `to_class_id` each subject of `from_class_id` it doesn't have yet (by name,
        ignoring case), with its teacher and grade categories. Grades and attendance aren't copied.
        Returns the subjects added, which may be none."""
        if self.classes.get(to_class_id) is None or self.classes.get(from_class_id) is None:
            raise RosterError("The selected class no longer exists.")
        added = []
        with transaction(self.subjects.conn):
            for subject in self.subjects.list_for_class(from_class_id):
                if self.subjects.find_by_name(to_class_id, subject.name) is None:
                    added.append(self.subjects.add(Subject(to_class_id, subject.name, subject.teacher)))
                    self.subjects.copy_categories(subject.id, added[-1].id)
        return added

    def subject_names(self) -> list[str]:
        """Subject names used in any class, to offer while typing a new one."""
        return self.subjects.distinct_values("name")

    def teacher_names(self) -> list[str]:
        """Teachers named on any subject, to offer while typing one."""
        return self.subjects.distinct_values("teacher")

    def delete_subject(self, subject_id: int) -> None:
        """Delete a subject only if it has no grades or attendance yet."""
        try:
            self.subjects.delete(subject_id)
        except sqlite3.IntegrityError:
            what = describe_records(self.subjects.recorded(subject_id)) or "grades or attendance"
            raise RosterError(f"This subject can't be deleted: it has {what} recorded.") from None

    # --- students --------------------------------------------------------

    def list_students(
        self, class_id: int, search: str = "", include_inactive: bool = False
    ) -> list[Student]:
        """The class's students in name order; with `search`, only those matching()."""
        students = self.students.list_for_class(class_id, include_inactive)
        return [s for s in students if matches(s, search)] if _clean(search) else students

    def save_student(self, student: Student) -> Student:
        """Validate and create (id is None) or update a student."""
        student = replace(
            student,
            first_name=_clean(student.first_name),
            last_name=_clean(student.last_name),
            student_no=_clean(student.student_no) or None,
            notes=(student.notes or "").strip(),
        )
        if not student.first_name or not student.last_name:
            raise RosterError("First and last name are required.")
        _check_length(student.first_name, NAME_MAX, "A first name")
        _check_length(student.last_name, NAME_MAX, "A last name")
        if student.student_no:
            _check_length(student.student_no, STUDENT_NO_MAX, "A student number")
        _check_length(student.notes, STUDENT_NOTES_MAX, "The notes")
        if self.classes.get(student.class_id) is None:
            raise RosterError("The selected class no longer exists.")
        if student.student_no:
            existing = self.students.find_by_student_no(student.class_id, student.student_no)
            if existing and existing.id != student.id:
                who = existing.full_name
                if not existing.active:  # hidden from the list, so say why the number is taken
                    who += ", who is inactive but keeps it"
                raise RosterError(f"Student number {student.student_no} is already used by {who}.")

        if student.id is None:
            return self.students.add(student)
        self.students.update(student)
        return student

    def add_students(self, class_id: int, pasted: list[PastedStudent]) -> list[Student]:
        """Add several students at once, all or none. A problem in any one of them
        raises RosterError naming its line, and nothing is added."""
        added = []
        with transaction(self.students.conn):
            for p in pasted:
                student = Student(
                    class_id=class_id,
                    first_name=p.first_name,
                    last_name=p.last_name,
                    student_no=p.student_no,
                    notes=p.notes,
                )
                try:
                    added.append(self.save_student(student))
                except RosterError as exc:
                    raise RosterError(f"Line {p.line}: {exc}") from None
        return added

    def already_in_class(self, class_id: int, pasted: list[PastedStudent]) -> list[PastedStudent]:
        """The pasted students whose name a student of the class already has (ignoring
        case, inactive students included), e.g. when an updated list is pasted again."""
        return [
            p
            for p in pasted
            if self.students.find_by_name(class_id, _clean(p.first_name), _clean(p.last_name))
        ]

    def number_problems(self, class_id: int, pasted: list[PastedStudent]) -> list[str]:
        """Why add_students() would refuse the pasted numbers, one line each, so the list
        can be fixed before adding: a number another student of the class has, or one
        the list gives twice (ignoring case)."""
        problems = []
        first_line: dict[str, int] = {}
        for p in pasted:
            if not p.student_no:
                continue
            if p.student_no.casefold() in first_line:
                earlier = first_line[p.student_no.casefold()]
                problems.append(f"Line {p.line}: student number {p.student_no} is also on line {earlier}.")
            elif owner := self.students.find_by_student_no(class_id, p.student_no):
                problems.append(f"Line {p.line}: student number {p.student_no} is already used by {owner.full_name}.")
            first_line.setdefault(p.student_no.casefold(), p.line)
        return problems

    def transfer_student(self, student_id: int, class_id: int) -> Student:
        """Move a student to another class, e.g. after a change of homeroom.

        A student with nothing recorded yet simply moves. Otherwise their
        attendance and grades stay with the old class: that record is made
        inactive and a new, active one is created in `class_id`. The student
        number is kept unless another student in the new class has it; then
        they get the new class's next free number.
        Returns the student as they are in the new class.
        """
        student = self.students.get(student_id)
        if student is None:
            raise RosterError("This student no longer exists.")
        if self.classes.get(class_id) is None:
            raise RosterError("The selected class no longer exists.")
        if student.class_id == class_id:
            raise RosterError(f"{student.full_name} is already in this class.")

        student_no = student.student_no
        if student_no and self.students.find_by_student_no(class_id, student_no):
            student_no = self.suggest_student_no(class_id) or None  # taken: the next free one
        with transaction(self.students.conn):
            if not self.students.has_records(student.id):
                self.students.set_class(student.id, class_id, student_no)
                moved = replace(student, class_id=class_id, student_no=student_no, active=True)
                self.students.update(moved)
                return moved
            self.students.set_active(student.id, False)
            return self.students.add(
                replace(student, id=None, class_id=class_id, student_no=student_no, active=True)
            )

    def suggest_student_no(self, class_id: int) -> str:
        """The number after the highest one in the class, keeping its prefix and
        zero padding: "S007" -> "S008". "" if the class uses no numbers yet."""
        numbers = self._numbers(class_id)
        return next(_numbers_after(numbers), "")

    def number_pasted(self, class_id: int, pasted: list[PastedStudent]) -> list[PastedStudent]:
        """`pasted`, with the next free numbers of the class given, in list order, to
        those without one. Unchanged if neither the class nor the list uses numbers."""
        numbers = self._numbers(class_id) + [p.student_no for p in pasted if p.student_no]
        free = _numbers_after(numbers)
        return [p if p.student_no else replace(p, student_no=next(free, None)) for p in pasted]

    def _numbers(self, class_id: int) -> list[str]:
        """Every number used in the class, inactive students' too."""
        return [s.student_no for s in self.students.list_for_class(class_id, include_inactive=True) if s.student_no]

    def unnumbered_students(self, class_id: int) -> list[Student]:
        """The class's active students without a student number, in name order."""
        return [s for s in self.students.list_for_class(class_id) if not s.student_no]

    def number_students(self, class_id: int, first: str) -> list[Student]:
        """Give each active student without a number one, in name order, counting up
        from `first` ("S031", "S032", ...) and skipping numbers already used.
        Returns the students numbered."""
        m = re.fullmatch(r"(.*?)(\d+)", _clean(first))
        if m is None:
            raise RosterError("The first number has to end in digits, e.g. 31 or S031.")
        prefix, digits = m.groups()
        free = _free_numbers(prefix, int(digits), len(digits), self._numbers(class_id))
        numbered = []
        with transaction(self.students.conn):
            for student in self.unnumbered_students(class_id):
                student = replace(student, student_no=next(free))
                self.students.update(student)
                numbered.append(student)
        return numbered

    def same_name_students(self, student: Student) -> list[Student]:
        """Other students in the same class with the same name, so the UI can ask
        before adding a second one. Two students may share a name, so this isn't an error."""
        matches = self.students.find_by_name(
            student.class_id, _clean(student.first_name), _clean(student.last_name)
        )
        return [s for s in matches if s.id != student.id]

    def can_delete_student(self, student_id: int) -> bool:
        """True while no attendance, score or seat refers to the student."""
        return not self.students.has_records(student_id)

    def recorded_for_student(self, student_id: int) -> str:
        """What is recorded for the student, e.g. "12 attendance marks and 3 scores"; "" if nothing."""
        return describe_records(self.students.recorded(student_id))

    def delete_student(self, student_id: int) -> None:
        """Delete a student added by mistake, but only while nothing is recorded for
        them; otherwise they can only be deactivated, so their history is kept."""
        with transaction(self.students.conn):
            if self.students.has_records(student_id):
                what = self.recorded_for_student(student_id) or "attendance, grades or a seat"
                raise RosterError(
                    f"This student has {what} recorded and can't be deleted. Deactivate them instead."
                )
            try:
                self.students.delete(student_id)
            except sqlite3.IntegrityError:
                raise RosterError("This student has records and can't be deleted.") from None

    def deactivate_student(self, student_id: int) -> None:
        """Hide a student from day-to-day lists. Their history is kept."""
        self.students.set_active(student_id, False)

    def reactivate_student(self, student_id: int) -> None:
        self.students.set_active(student_id, True)
