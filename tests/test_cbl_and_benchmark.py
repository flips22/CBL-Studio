from pathlib import Path

from cblstudio.core import benchmark
from cblstudio.core.cbl import read_cbl, safe_filename, to_xml, write_cbl
from cblstudio.core.models import Book, ReadingList
from cblstudio.core.validate import check

from .conftest import issue_id


def _books() -> list[Book]:
    return [
        Book("Fantastic Four", "29", "2022", "2025", 145912, issue_id(145912, "29")),
        Book("One World Under Doom", "1", "2025", "2025", 162403, issue_id(162403, "1")),
        Book("One World Under Doom", "2", "2025", "2025", 162403, issue_id(162403, "2")),
        Book("Fantastic Four", "1", "2025", "2025", 170000, issue_id(170000, "1")),
    ]


def test_cbl_roundtrip_and_escaping(tmp_path: Path):
    rl = ReadingList('Tom & Jerry "<Special>"', _books())
    path = write_cbl(rl, tmp_path / "x.cbl")
    xml = path.read_text(encoding="utf-8")
    assert xml.startswith('<?xml version="1.0" encoding="utf-8"?>\n<ReadingList')
    assert "<NumIssues>4</NumIssues>" in xml
    back = read_cbl(path)
    assert back.name == rl.name
    assert [(b.series_id, b.issue_id) for b in back.books] == [(b.series_id, b.issue_id) for b in rl.books]


def test_numissues_counts_after_dedupe():
    books = _books()
    xml = to_xml(ReadingList("Dupes", books + [books[0]]))
    assert "<NumIssues>4</NumIssues>" in xml


def test_validate_flags_duplicates_and_jumps():
    books = _books() + [_books()[0], Book("Fantastic Four", "1", "1961", "1961", 2045, issue_id(2045, "1"))]
    kinds = [p.kind for p in check(ReadingList("x", books))]
    assert "duplicate" in kinds and "time_jump" in kinds


def test_safe_filename():
    assert safe_filename("[Marvel] Part 3.1: Welcome?") == "[Marvel] Part 3.1- Welcome"


def test_books_to_text_groups_runs():
    text = benchmark.books_to_text(_books())
    assert text.splitlines() == [
        "Fantastic Four (2022) #29",
        "One World Under Doom (2025) #1, #2",
        "Fantastic Four (2025) #1",
    ]


def test_benchmark_on_verified_list(tmp_path: Path, matcher, learned):
    folder = tmp_path / "lists"
    write_cbl(ReadingList("OWUD sample", _books()), folder / "OWUD sample.cbl")
    learned.seed_from_folder(folder)
    res = benchmark.run(folder, matcher, with_years=False, holdout=True)
    t = res.totals()
    assert t["total"] == 4
    assert t["correct"] == 4, res.mistakes


import pytest  # noqa: E402

from cblstudio.core.export import sheet_title  # noqa: E402


@pytest.mark.parametrize(
    "name, want",
    [
        ("Spider-Man/Venom: Death Spiral", "Spider-Man-Venom- Death Spiral"),
        ("[DC Comics] Superman: Doomed (CBRO)", "[DC Comics] Superman- Doomed (CBRO)"),
        ('What If...? "Miles" <Morales> *|' + "\\", "What If... Miles Morales --"),
        ("Trailing dots...", "Trailing dots"),
        ("CON", "CON_"),
        ("nul.cbl", "nul.cbl_"),
        ("", "Reading List"),
    ],
)
def test_safe_filename_works_on_every_os(name, want):
    assert safe_filename(name) == want


def test_long_names_are_shortened():
    name = safe_filename("[Marvel] " + "Very Long Title " * 30)
    assert len(name.encode("utf-8")) <= 180 and not name.endswith(" ")


def test_sheet_titles_are_valid_and_unique():
    taken = {"checks"}
    a = sheet_title("[Marvel] 2025-2026 Part 3.1 Welcome to United Latveria (MG)", taken)
    b = sheet_title("[Marvel] 2025-2026 Part 3.1 Welcome to United Latveria (MG) again", taken)
    assert a == "(Marvel) 2025-2026 Part 3.1 Wel" and len(a) <= 31
    assert b != a and len(b) <= 31
    assert sheet_title("Checks", taken) == "Checks 2"


def test_review_sheet_accepts_default_names(tmp_path, matcher):
    from cblstudio.core.export import export_cbl, export_xlsx
    from cblstudio.core.parsers import parse_text

    lm = matcher.match_list(parse_text("The Amazing Spider-Man (1963) #1").lists[0])
    names = ["[Marvel] 1963 Spider-Man/Venom: One (MG)", "[Marvel] 1963 Spider-Man/Venom: One (MG)"]
    path = export_xlsx([(n, lm) for n in names], tmp_path / "out.xlsx")
    assert path.exists()
    cbl = export_cbl(lm, tmp_path, names[0])
    assert cbl.name == "[Marvel] 1963 Spider-Man-Venom- One (MG).cbl"
    assert "<Name>[Marvel] 1963 Spider-Man-Venom- One (MG)</Name>" in cbl.read_text(encoding="utf-8")
