"""The second splitter and the script that scores saved readings with it.
Every address and case number here is made up."""

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from extract_text import evaluate as ev
from extract_text import second_splitter as ss

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def fake_parse(line):
    """A labeling parser good enough for the made-up lines below: a house
    number, a street to its type word, a unit, a city, WA, and a ZIP."""
    out, seen_type, in_unit = [], False, False
    words = line.split()
    for i, w in enumerate(words):
        bare = w.strip(",.").upper()
        if bare == "WA":
            label = "StateName"
        elif bare.isdigit() and len(bare) == 5 and i == len(words) - 1:
            label = "ZipCode"
        elif bare in ("APT", "UNIT", "#"):
            label, in_unit = "OccupancyType", True
        elif in_unit:
            label, in_unit = "OccupancyIdentifier", False
        elif seen_type:
            label = "StreetNamePostDirectional" if bare in ("N", "S", "E", "W", "NE", "SW") else "PlaceName"
        elif bare.isdigit() and not out:
            label = "AddressNumber"
        elif bare in ("ST", "AVE", "PL"):
            label, seen_type = "StreetNamePostType", True
        elif not out:
            label = "Recipient"
        else:
            label = "StreetName"
        out.append((w, label))
    return out


def test_labeled_words_become_street_unit_and_zip():
    got = ss.split_line("1234 Example Ave NE Apt 5, Sampleton, WA 98100", fake_parse)
    assert got == {"street": "1234 Example Ave NE", "unit": "Apt 5", "city": "Sampleton",
                   "state": "WA", "zip": "98100"}
    assert ss.split_line("", fake_parse)["street"] == ""


def test_the_street_starts_at_the_house_number_that_has_a_street_after_it():
    pairs = [("77", "AddressNumber"), ("Pat", "Recipient"), ("1234", "AddressNumber"),
             ("Example", "StreetName"), ("St", "StreetNamePostType"), ("Sampleton", "PlaceName")]
    assert ss.split_labeled(pairs)["street"] == "1234 Example St"
    assert ss.split_labeled([("Sampleton", "PlaceName")])["street"] == ""


def test_resplit_keeps_the_line_and_changes_the_split():
    reading = {"street": "", "unit": "", "zip": "98100", "raw": "1234 Example Ave NE Apt 5, Sampleton, WA"}
    assert ss.resplit(reading, "saved") is reading
    again = ss.resplit(reading, "usaddress", fake_parse)
    assert again["street"] == "1234 Example Ave NE" and again["unit"] == "Apt 5"
    assert again["zip"] == "98100" and again["raw"] == reading["raw"]
    assert ss.resplit(reading, "package")["street"].upper().startswith("1234 EXAMPLE AVE NE")
    assert ss.resplit({"error": "TimeoutError"}, "package") == {"error": "TimeoutError"}
    with pytest.raises(ValueError):
        ss.resplit(reading, "another")


def _made_up():
    truths = {"a": ev.truth_key("1234 Example Ave NE, Sampleton, WA 98100"),
              "b": ev.truth_key("4321 Sample St, Sampleton, WA 98100"),
              "c": ev.truth_key("2468 Other Pl, Sampleton, WA 98100")}
    readings = {
        # saved split right, and the line splits right again
        "a": {"street": "1234 Example Ave NE", "raw": "1234 Example Ave NE, Sampleton, WA 98100"},
        # the line holds the street and the saved split lost it
        "b": {"street": "", "raw": "4321 Sample St, Sampleton, WA 98100"},
        # no line at all
        "c": {"street": "", "raw": ""},
    }
    return truths, readings


def test_compare_splitters_counts_what_the_split_alone_changes():
    truths, readings = _made_up()
    c = ss.compare_splitters(truths, readings, ["a", "b", "c"], "saved", "usaddress", fake_parse)
    assert c["n"] == 3 and c["line"] == 2
    assert (c["first_street"], c["second_street"]) == (1, 2)
    assert (c["first_right"], c["second_right"]) == (1, 2)
    assert (c["both"], c["first_only"], c["second_only"], c["neither"]) == (1, 0, 1, 1)
    assert c["p"] == 1.0
    same = ss.compare_splitters(truths, readings, ["a", "b", "c"], "saved", "package")
    assert same["second_right"] == 2


def test_usaddress_itself_on_made_up_lines():
    usaddress = pytest.importorskip("usaddress")
    got = ss.split_line("1234 Example Ave. S. Apt # 5, Sampleton, WA 98100", usaddress.parse)
    assert got["street"] == "1234 Example Ave. S." and got["zip"] == "98100"
    assert got["unit"].startswith("Apt")
    key = ev.reading_key({"street": got["street"], "unit": got["unit"], "zip": got["zip"]})
    assert key["street"] == "1234 EXAMPLE AVE S" and key["unit"] == "APT 5"


def test_the_script_prints_counts_and_no_value(tmp_path, capsys, monkeypatch):
    truths, readings = _made_up()
    out = tmp_path / "out"
    (out / "readings").mkdir(parents=True)
    cases = {"a": "25-2-00001-0", "b": "25-2-00002-0", "c": "25-2-00003-0"}
    with open(tmp_path / "truth.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case", "plainAddress", "extractStatus", "county"])
        w.writeheader()
        for k, case in cases.items():
            w.writerow({"case": case, "plainAddress": truths[k]["plain"],
                        "extractStatus": "thesis", "county": "King"})
    with open(out / "manifest.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case_number", "county", "year", "truth_status",
                                          "doc_variant", "doc_path", "part"])
        w.writeheader()
        for case in cases.values():
            w.writerow({"case_number": case, "county": "King", "year": "2025",
                        "truth_status": "thesis", "doc_variant": "summons",
                        "doc_path": "unused", "part": "dev"})
    (out / "split.json").write_text(json.dumps({"status": "thesis"}))
    with open(out / "readings" / "ai-v1.jsonl", "w") as f:
        for k, case in cases.items():
            f.write(json.dumps({**readings[k], "case": case, "lane": "ai-v1"}) + "\n")

    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.delitem(sys.modules, "head_to_head", raising=False)
    spec = importlib.util.spec_from_file_location("splitter_check", SCRIPTS / "splitter_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod.ss, "usaddress_parse", lambda: fake_parse)
    saved = tmp_path / "report.txt"
    assert mod.main(["--truth", str(tmp_path / "truth.csv"), "--out", str(out),
                     "--lanes", "ai-v1,ai", "--save", str(saved)]) == 0
    printed = capsys.readouterr().out
    assert "ai-v1: 3 documents" in printed and "No document was read again" in printed
    assert "right under both 1, saved only 0, package only 1, neither 1" in printed
    assert "right under both 1, saved only 0, usaddress only 1, neither 1" in printed
    assert saved.read_text().strip() == printed.strip()
    for value in ("Example", "Sample", "Sampleton", "98100", "1234", "25-2-0000"):
        assert value not in printed

    # a second lane that split every line right, and the two lanes side by side
    with open(out / "readings" / "ai.jsonl", "w") as f:
        for k, case in list(cases.items())[:2]:
            street = readings[k]["raw"].split(",")[0]
            f.write(json.dumps({"street": street, "raw": readings[k]["raw"], "case": case, "lane": "ai"}) + "\n")
    assert mod.main(["--truth", str(tmp_path / "truth.csv"), "--out", str(out),
                     "--lanes", "ai-v1,ai", "--common"]) == 0
    printed = capsys.readouterr().out
    assert "ai-v1: 2 documents" in printed and "ai: 2 documents" in printed
    assert "on the 2 cases that all of them have read" in printed
    # as saved, ai leads by one document; split the same way, the lanes are level
    rows = {line.split()[0]: " ".join(line.split()) for line in printed.split("\n") if " ai-v1 / ai " in line}
    assert rows["saved:"].endswith("both 1, ai-v1 only 0, ai only 1, neither 0; 50.0 points, p = 1.0000")
    assert rows["package:"].endswith("both 2, ai-v1 only 0, ai only 0, neither 0; 0.0 points, p = 1.0000")
    assert rows["usaddress:"] == rows["package:"].replace("package:", "usaddress:")
    for value in ("Example", "Sample", "Sampleton", "98100", "1234", "25-2-0000"):
        assert value not in printed
