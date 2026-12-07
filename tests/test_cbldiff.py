from cblstudio.core.cbldiff import cbl_changes


def cbl(name, *books):
    rows = "".join(
        f'<Book Series="{s}" Number="{n}" Volume="{v}" Year="{v}">'
        + (f'<Database Name="cv" Series="1" Issue="{i}" />' if i else "") + "</Book>"
        for s, n, v, i in books)
    return f'<?xml version="1.0"?><ReadingList><Name>{name}</Name><Books>{rows}</Books><Matchers /></ReadingList>'


A1 = ("Avengers", "1", "1963", "101")
A2 = ("Avengers", "2", "1963", "102")
A3 = ("Avengers", "3", "1963", "103")
X1 = ("X-Men", "1", "1963", "201")


def test_no_change():
    assert cbl_changes(cbl("L", A1, A2), cbl("L", A1, A2)) == []


def test_added_removed_and_count():
    out = cbl_changes(cbl("L", A1, A2, A3), cbl("L", A1, X1, A3))
    assert "- Added (1):" in out and "  - X-Men (1963) #1 (at 2)" in out
    assert "- Removed (1):" in out and "  - Avengers (1963) #2" in out
    assert not any("Issues:" in line for line in out)  # still three
    assert not any("Reordered" in line for line in out)


def test_rematched_is_not_remove_and_add():
    fixed = ("Avengers", "2", "1998", "902")
    out = cbl_changes(cbl("L", A1, A2), cbl("L", A1, fixed))
    assert out == ["- Matched to a different ComicVine issue (1):",
                   "  - Avengers #2: volume 1963 → 1998, ComicVine issue 102 → 902"]


def test_reordered_and_renamed():
    out = cbl_changes(cbl("Old", A1, A2, A3), cbl("New", A2, A3, A1))
    assert out[0] == "- Name: “Old” → “New”"
    assert "- Reordered: 1 issue moved to a new place" in out


def test_count_change_and_not_a_cbl():
    out = cbl_changes(cbl("L", A1), cbl("L", A1, A2))
    assert "- Issues: 1 → 2" in out
    assert cbl_changes("not xml", cbl("L", A1)) == []


def test_duplicate_taken_out_is_not_a_move():
    out = cbl_changes(cbl("L", A1, A2, A3, A2), cbl("L", A1, A2, A3))
    assert out == ["- Issues: 4 → 3", "- Duplicates taken out (1):", "  - Avengers (1963) #2"]


def test_cbl_keeps_its_own_name_under_its_file_name(matcher):
    from cblstudio.core.parsers import parse_text
    lm = matcher.match_list(parse_text("Fantastic Four (2023) #28").lists[0], (2025, 2026))
    lm.cbl_file = ("[Marvel] 1971 Kree-Skrull War (WEB-CBRO)", "[Marvel] Kree-Skrull War (WEB-CBRO)")
    assert lm.to_reading_list("[Marvel] 1971 Kree-Skrull War (WEB-CBRO)").name == "[Marvel] Kree-Skrull War (WEB-CBRO)"
    assert lm.to_reading_list("Renamed").name == "Renamed"  # a new name is a new list


def test_compare_rows_line_up_side_by_side():
    from cblstudio.core.cbldiff import compare_rows, read_books
    fixed = ("Avengers", "2", "1998", "902")
    _, old = read_books(cbl("L", A1, A2, A3, X1))
    _, new = read_books(cbl("L", A1, fixed, X1, A3, ("Hulk", "1", "1962", "301")))
    got = [(r.status, r.old_pos, r.new_pos) for r in compare_rows(old, new)]
    assert got == [("same", 1, 1), ("changed", 2, 2), ("moved", None, 3), ("same", 3, 4),
                   ("moved", 4, None), ("added", None, 5)]


def test_compare_command(tmp_path, capsys):
    from cblstudio.cli import main
    a, b = tmp_path / "a.cbl", tmp_path / "b.cbl"
    a.write_text(cbl("L", A1, A2), encoding="utf-8")
    b.write_text(cbl("L", A1), encoding="utf-8")
    main(["compare", str(a), str(b), "--rows"])
    out = capsys.readouterr().out
    assert "a.cbl (2 books) -> b.cbl (1 books)" in out and "- Removed (1):" in out
    assert "removed" in out and "Avengers (1963) #2" in out and "→" not in out
