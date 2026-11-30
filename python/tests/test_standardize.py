"""The standardized address columns. Every address here is invented."""

from __future__ import annotations

import pytest

from extract_text import standardize
from extract_text.standardize import (
    spelled_ordinal,
    standardize_address,
    standardize_unit,
)
from extract_text.usps_tables import SUFFIXES, UNITS


@pytest.mark.parametrize("street, unit, want_street, want_unit", [
    # house number run into the street, a unit the engine split out
    ("1234-EXAMPLE AVE. NE BLDG ZZ Apt # 102", "BLDG ZZ Apt # 102",
     "1234 EXAMPLE AVE NE", "BLDG ZZ APT 102"),
    # spelled-out suffix, directional, and designator; no unit column given
    ("1234 Example Avenue South, Apartment 5", None, "1234 EXAMPLE AVE S", "APT 5"),
    ("12345 Southeast 999th Place", "", "12345 SE 999TH PL", ""),
    # a pound sign alone stays; a fraction stays with the house number
    ("1234 1/2 Sample St #3", "#3", "1234 1/2 SAMPLE ST", "# 3"),
    ("1234 S 999th St Unit B-4", "Unit B-4", "1234 S 999TH ST", "UNIT B-4"),
    ("1234 Example Ave North", None, "1234 EXAMPLE AVE N", ""),
    # a directional that is the street's name stays spelled out
    ("1234 North Street", None, "1234 NORTH ST", ""),
    ("1234 West Avenue", None, "1234 WEST AVE", ""),
    # Pub. 28 233.23: the second of two directionals is part of the name
    ("1234 East West Example Hwy", None, "1234 E WEST EXAMPLE HWY", ""),
    ("1234A Sample Way", None, "1234A SAMPLE WAY", ""),
    # a numbered street run into the house number splits; a range does not
    ("12345-999TH AVE NE", None, "12345 999TH AVE NE", ""),
    ("1234-1236 Sample Way", None, "1234-1236 SAMPLE WAY", ""),
])
def test_street_and_unit(street, unit, want_street, want_unit):
    got = standardize_address(street, unit)
    assert got["street_std"] == want_street
    assert got["unit_std"] == want_unit


def test_one_line_address_and_house_number():
    got = standardize_address("1234 Example Avenue South", "Apt # 5", "Seattle", "Wa", "98100-1234")
    assert got == {"house_number": "1234", "street_std": "1234 EXAMPLE AVE S",
                   "unit_std": "APT 5",
                   "address_std": "1234 EXAMPLE AVE S APT 5, SEATTLE, WA 98100-1234"}


def test_no_street_gives_blanks():
    assert standardize_address(None, "APT 5", "SEATTLE", "WA", "98100") == {
        "house_number": "", "street_std": "", "unit_std": "", "address_std": ""}


def test_tables_came_from_the_publication():
    assert SUFFIXES["AVENUE"] == SUFFIXES["AV"] == "AVE"
    assert SUFFIXES["MEADOWS"] == "MDWS" and SUFFIXES["MDW"] == "MDW"
    assert UNITS["APARTMENT"] == "APT" and UNITS["SUITE"] == "STE"
    assert standardize_unit("Suite # 200") == "STE 200"


# Form 2: four spellings that form 1 scored as different streets. The lines
# are the made-up ones the 2026-11-25 probes used, and each form-1 result
# is what the standardizer returned through 0.4.2.
@pytest.mark.parametrize("street, form_1, form_2", [
    # "SO." and "SO" where a directional goes, before or after the type
    ("1234 SO. 999TH ST", "1234 SO 999TH ST", "1234 S 999TH ST"),
    ("1234 SO 999TH ST", "1234 SO 999TH ST", "1234 S 999TH ST"),
    ("1234 EXAMPLE AVENUE SO.", "1234 EXAMPLE AVENUE SO", "1234 EXAMPLE AVE S"),
    # "NO." is North there; before a unit number it is "number", and the
    # bare word is left alone
    ("1234 NO. 999TH ST", "1234 NO 999TH ST", "1234 N 999TH ST"),
    ("1234 EXAMPLE AVE NO.", "1234 EXAMPLE AVE NO", "1234 EXAMPLE AVE N"),
    ("1234 EXAMPLE AVE NO. 5", "1234 EXAMPLE AVE NO 5", "1234 EXAMPLE AVE NO 5"),
    ("1234 NO NAME RD", "1234 NO NAME RD", "1234 NO NAME RD"),
    # an ordinal spelled as a word, when it is the whole street name
    ("123 Fourth Street", "123 FOURTH ST", "123 4TH ST"),
    ("1234 S. Twenty-First St", "1234 S TWENTY-FIRST ST", "1234 S 21ST ST"),
    ("123 Fourth Street South", "123 FOURTH ST S", "123 4TH ST S"),
    ("1234 FIRST HILL PL", "1234 FIRST HILL PL", "1234 FIRST HILL PL"),
    # a quoted letter street, and an apostrophe in a name
    ('1234 "A" ST SW', '1234 "A" ST SW', "1234 A ST SW"),
    ("1234 O'EXAMPLE RD", "1234 O'EXAMPLE RD", "1234 OEXAMPLE RD"),
    # a period run into the next word; initials stay together
    ("1234 S.999TH ST", "1234 S999TH ST", "1234 S 999TH ST"),
    ("1234 N.EXAMPLE ST", "1234 NEXAMPLE ST", "1234 N EXAMPLE ST"),
    ("1234 EXAMPLE AVE. N.E.", "1234 EXAMPLE AVE NE", "1234 EXAMPLE AVE NE"),
    ("1234 EXAMPLE PL S.W", "1234 EXAMPLE PL SW", "1234 EXAMPLE PL SW"),
])
def test_form_2_spellings(street, form_1, form_2):
    assert standardize_address(street, form=1)["street_std"] == form_1
    assert standardize_address(street, form=2)["street_std"] == form_2
    assert standardize_address(street)["street_std"] == form_2      # form 2 is the default


@pytest.mark.parametrize("words, want", [
    (["FIRST"], "1ST"), (["SECOND"], "2ND"), (["THIRD"], "3RD"), (["ELEVENTH"], "11TH"),
    (["TWELFTH"], "12TH"), (["THIRTEENTH"], "13TH"), (["TWENTIETH"], "20TH"),
    (["TWENTY", "SECOND"], "22ND"), (["NINETY-NINTH"], "99TH"),
    (["EXAMPLE"], ""), (["FIRST", "HILL"], ""), ([], ""),
])
def test_spelled_ordinal(words, want):
    assert spelled_ordinal(words) == want


def test_form_1_is_unchanged_on_every_earlier_line():
    # each line of the first test, under form 1 and form 2 alike: form 2
    # changes only the four spellings
    lines = ["1234-EXAMPLE AVE. NE BLDG ZZ Apt # 102", "1234 Example Avenue South, Apartment 5",
             "12345 Southeast 999th Place", "1234 1/2 Sample St #3", "1234 S 999th St Unit B-4",
             "1234 North Street", "1234 East West Example Hwy", "12345-999TH AVE NE",
             "1234-1236 Sample Way"]
    for line in lines:
        assert standardize_address(line, form=1) == standardize_address(line, form=2)


def test_a_period_before_a_unit_number_no_longer_hides_the_unit():
    assert standardize_address("1234 EXAMPLE ST APT.5", form=1)["unit_std"] == ""
    assert standardize_address("1234 EXAMPLE ST APT.5", form=2)["unit_std"] == "APT 5"


def test_the_module_form_decides_when_none_is_named(monkeypatch):
    monkeypatch.setattr(standardize, "FORM", 1)
    assert standardize_address("123 Fourth Street")["street_std"] == "123 FOURTH ST"
    with pytest.raises(ValueError):
        standardize_address("123 Fourth Street", form=3)
