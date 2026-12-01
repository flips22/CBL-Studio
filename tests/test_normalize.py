import pytest

from cblstudio.core.normalize import expand_issue_spec, norm_issue, norm_name, strip_volume, title_case


@pytest.mark.parametrize(
    "a, b",
    [
        ("The Spectacular Spider-Man", "Spectacular Spider-Man"),
        ("G.O.D.S: One World Under Doom", "G.O.D.S.: One World Under Doom"),
        ("Doom’s Division", "Doom's Division"),
        ("Batman & Robin", "Batman and Robin"),
        ("Pokémon Adventures", "Pokemon Adventures"),
    ],
)
def test_norm_name_equivalents(a, b):
    assert norm_name(a) == norm_name(b)


def test_norm_name_keeps_meaningful_words():
    assert norm_name("A-Force") == "a force"
    assert norm_name("X-Men") != norm_name("X-Force")


@pytest.mark.parametrize("raw, want", [("001", "1"), ("1.0", "1"), ("#12", "12"), ("0.1", "0.1"),
                                       ("1.MU", "1.mu"), ("-1", "-1"), ("½", "0.5"),
                                       # Fractions and decimals are the same issue (Avengers #1½ = #1.5).
                                       ("1½", "1.5"), ("1 1/2", "1.5"), ("1/2", "0.5"), ("2¾", "2.75"),
                                       ("1/12", "1/12")])
def test_norm_issue(raw, want):
    assert norm_issue(raw) == want


@pytest.mark.parametrize(
    "spec, want",
    [
        ("1 – #3", ["1", "2", "3"]),          # en dash, as on Marvel Guides
        ("1 — 3", ["1", "2", "3"]),           # em dash
        ("1, 6-10", ["1", "6", "7", "8", "9", "10"]),
        ("119 – #120, #130, #121", ["119", "120", "130", "121"]),
        ("1 & 2", ["1", "2"]),
        ("450", ["450"]),
        ("1.MU", ["1.mu"]),
        ("5 (backup story)", ["5"]),
    ],
)
def test_expand_issue_spec(spec, want):
    assert expand_issue_spec(spec) == want


def test_strip_volume():
    assert strip_volume("Spider-Man Unlimited Vol 1") == ("Spider-Man Unlimited", 1)
    assert strip_volume("Avengers, Vol. 3") == ("Avengers", 3)
    assert strip_volume("Doomed 2099") == ("Doomed 2099", None)


def test_title_case():
    assert title_case("WELCOME TO UNITED LATVERIA") == "Welcome to United Latveria"
    assert title_case("Already Mixed") == "Already Mixed"


def test_issue_spec_stops_at_credits():
    assert expand_issue_spec("1 (Part 1) Written by Joe Kelly, Al Ewing, and Charles Soule.") == ["1"]
    assert expand_issue_spec("251-254Written by Al Ewing.") == ["251", "252", "253", "254"]
    assert expand_issue_spec("1, #Alpha") == ["1", "alpha"]  # a word right after "#" is still an issue


@pytest.mark.parametrize(
    "a, b",
    [
        ("Cloak & Dagger", "Cloak and Dagger"),
        ("Super Spider-Man & Captain Britain", "Super Spider-Man and Captain Britain"),
        ("Captain America & the Falcon", "Captain America and Falcon"),
        ("Batman &amp; Robin", "Batman and Robin"),  # "&amp;" in text copied from a web page
        ("Ka-Zar &#38; Shanna", "Ka-Zar and Shanna"),
    ],
)
def test_ampersand_and_and_match_both_ways(a, b):
    assert norm_name(a) == norm_name(b)


def test_issue_spec_reads_fractions():
    assert expand_issue_spec("1 1/2") == ["1.5"]
    assert expand_issue_spec("1½, 2") == ["1.5", "2"]
    assert expand_issue_spec("1 - 3, 1 1/2") == ["1", "2", "3", "1.5"]
