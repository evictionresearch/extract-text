"""The "what went wrong" pick-list on the review page, and the count-only
misses report. Every value is invented; the scans are written by hand or
read from the synthetic fixtures."""

from __future__ import annotations

import csv
import json
import random
import re
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from extract_text.corrections import (
    ADDRESS_REASONS,
    build_correction,
    import_answers,
    load_corrections,
    make_review_server,
    write_corrections_csv,
)
from extract_text.documents import have
from extract_text.misses import (
    SHOWN_WORDS,
    STREET_TYPE_WORDS,
    mask_address,
    report,
    tally,
)
from extract_text.pipeline import read_scan, scan, write_review

FIXTURES = Path(__file__).parent / "fixtures"

needs_system_tools = pytest.mark.skipif(
    not (have("pdftotext") and have("pdfinfo") and have("pdftoppm") and have("tesseract")),
    reason="poppler/tesseract not installed",
)

# invented values, chosen to be easy to find if any of them leaked
NAMES = ("ZEBEDIAH QUILLFEATHER", "MORWENNA VASQUELLE")
NOTE = "PLINTHWARBLE pattern under the caption"
CITY = "QUIBBLETON"
ZIP = "98765"
HOUSE = "7531"
STREET_NAME = "ZQXVORT"
UNIT = "APT 4417"

# the engine's readings of a hand-written scan: (street with unit, unit,
# city, zip, anchor, method)
READINGS = [
    (f"{HOUSE} {STREET_NAME} ST {UNIT}", UNIT, CITY, ZIP, "to_block", "deterministic"),
    (f"{HOUSE} {STREET_NAME} STREET", "", CITY, ZIP, "to_block", "deterministic"),
    ("", "", "", "", "", "deterministic"),
    (f"{HOUSE} {STREET_NAME} ST", "", CITY, ZIP, "caption_cell@p2", "deterministic"),
    (f"{HOUSE} {STREET_NAME} ST", "", CITY, ZIP, "template:a_form_name", "deterministic"),
]


def _fake_scan(out: Path) -> None:
    """A five-document scan written by hand, without the system tools."""
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for k, (street, unit, city, zip_code, anchor, method) in enumerate(READINGS, 1):
        rows.append({"file": f"case_{k}_SUMMONS.pdf", "case_number": f"25-2-0000{k}-0",
                     "plaintiffs": "EXAMPLE PROPERTY LLC", "defendant_names": NAMES[0],
                     "defendant_street": street, "defendant_unit": unit,
                     "defendant_address_raw": f"{street} {city} {zip_code}".strip(),
                     "defendant_anchor": anchor, "defendant_city": city,
                     "defendant_state": "WA" if street else "", "defendant_zip": zip_code,
                     "method": method, "flags": "" if street else "no_defendant_address"})
    with open(out / "extracted.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    with open(out / "extracted.jsonl", "w") as f:
        for k in range(1, len(rows) + 1):
            f.write(json.dumps({"file": str(out / f"missing_{k}.pdf"), "deterministic": None,
                                "ai": None}) + "\n")


def _truth(**changes) -> dict:
    t = {"plaintiff": "EXAMPLE PROPERTY LLC", "defendants": list(NAMES),
         "street": f"{HOUSE} {STREET_NAME} ST", "unit": UNIT, "city": CITY, "state": "WA",
         "zip": ZIP}
    return {**t, **changes}


# what the graders said about each of the five documents
ANSWERS = {
    1: {"truth": _truth()},                                           # right
    2: {"truth": _truth(unit=""), "reason": "odd_form"},              # form only (STREET)
    3: {"truth": _truth(), "reason": "hard_scan", "note": NOTE},      # the engine found none
    4: {"truth": _truth(street=f"{HOUSE} N {STREET_NAME} ST", zip="98766"),
        "reason": "wrong_other"},                                     # direction, unit, ZIP
    5: {"truth": _truth(street="", unit="", city="", state="", zip=""),
        "reason": "no_address", "note": "no service block at all"},  # the grader says none
}


def _grade(out: Path, with_reasons: bool = True) -> None:
    rows, details = read_scan(out)
    with open(out / "corrections.jsonl", "w") as f:
        for n, a in ANSWERS.items():
            body = {"truth": a["truth"], "reviewer": "A. Grader"}
            if with_reasons:
                body |= {"address_reason": a.get("reason", ""), "address_note": a.get("note", "")}
            f.write(json.dumps(build_correction(n, body, rows, details, out)) + "\n")
    write_corrections_csv(out)


# ---------------------------------------------------------------------------
# part 1: the page and the saved answer


def test_the_page_offers_the_reasons_and_a_note_beside_the_address(tmp_path):
    _fake_scan(tmp_path)
    html = write_review(tmp_path, n=5).read_text()
    assert html.count('<select name="address_reason">') == 5
    for code, label in ADDRESS_REASONS.items():
        assert f'<option value="{code}">{label}</option>' in html
    assert html.count('name="address_note"') == 5
    assert "Do not type a name, an address, or a case number here." in html
    # hidden until the address differs from the engine's, which the form carries
    assert html.count('<div class="why" hidden>') == 5
    assert 'data-engine="{&quot;street&quot;: &quot;7531 ZQXVORT ST&quot;' in html
    assert "<b>What went wrong.</b>" in html
    # the graders' page carries them too: its answers travel the same way
    graders = write_review(tmp_path, graders=True).read_text()
    assert graders.count('<select name="address_reason">') == 5


def test_a_blind_page_has_no_reasons(tmp_path):
    # its grader does not see the engine's reading, so cannot say why it was wrong
    _fake_scan(tmp_path)
    for kwargs in ({"blind": True}, {"blind": True, "fields": "address"},
                   {"blind": True, "graders": True}):
        html = write_review(tmp_path, n=5, **kwargs).read_text()
        assert 'name="address_reason"' not in html and 'name="address_note"' not in html
        assert "data-engine=" not in html and "What went wrong." not in html


def test_every_page_script_still_parses(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    _fake_scan(tmp_path)
    for name, kwargs in (("plain", {}), ("graders", {"graders": True}),
                         ("settle", {"rows": [1, 2]}), ("only", {"only": [2]}),
                         ("blind", {"blind": True})):
        html = write_review(tmp_path, n=5, **kwargs).read_text()
        js = tmp_path / f"page_{name}.js"
        js.write_text(html.split("<script>", 1)[1].rsplit("</script>", 1)[0])
        checked = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stderr


def test_a_saved_reason_and_note_round_trip(tmp_path):
    _fake_scan(tmp_path)
    write_review(tmp_path, n=5)
    server = make_review_server(tmp_path, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def post(body):
        req = urllib.request.Request(f"{base}/api/corrections", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    try:
        saved = post({"row": 4, "truth": ANSWERS[4]["truth"], "address_reason": "wrong_other",
                      "address_note": NOTE})
        assert saved["address_reason"] == "wrong_other" and saved["address_note"] == NOTE
        # a code the page does not offer is dropped, not kept as free text
        other = post({"row": 2, "truth": ANSWERS[2]["truth"], "address_reason": "made up"})
        assert "address_reason" not in other and "address_note" not in other
        with urllib.request.urlopen(f"{base}/api/corrections") as r:
            back = json.loads(r.read())
        with urllib.request.urlopen(f"{base}/api/answers") as r:
            answers = json.loads(r.read())
    finally:
        server.shutdown()
        server.server_close()
    assert back["4"]["address_reason"] == "wrong_other" and back["4"]["address_note"] == NOTE
    # the settling page keeps a grader's reason with the answer it keeps
    assert next(iter(answers["4"].values()))["address_reason"] == "wrong_other"
    assert "address_reason" not in next(iter(answers["2"].values()))
    with open(tmp_path / "corrections.csv", newline="") as f:
        table = {r["row"]: r for r in csv.DictReader(f)}
    assert (table["4"]["address_reason"], table["4"]["address_note"]) == ("wrong_other", NOTE)
    assert (table["2"]["address_reason"], table["2"]["address_note"]) == ("", "")


def test_an_answer_saved_before_the_reasons_still_loads(tmp_path):
    _fake_scan(tmp_path)
    _grade(tmp_path, with_reasons=False)
    latest = load_corrections(tmp_path)
    assert len(latest) == 5 and not any("address_reason" in c for c in latest.values())
    with open(tmp_path / "corrections.csv", newline="") as f:
        assert {r["address_reason"] for r in csv.DictReader(f)} == {""}


def _without_reasons(path: Path) -> None:
    kept = []
    for line in path.read_text().splitlines():
        c = json.loads(line)
        c.pop("address_reason", None)
        c.pop("address_note", None)
        kept.append(json.dumps(c))
    path.write_text("\n".join(kept) + "\n")


def test_score_agree_import_and_case_table_ignore_the_new_keys(tmp_path):
    from extract_text.agree import report as agree_report
    from extract_text.casetable import case_table
    from extract_text.score import report as score_report
    from extract_text.score import score_rows

    _fake_scan(tmp_path)
    write_review(tmp_path, n=5)
    _grade(tmp_path)
    assert sum("address_reason" in c for c in load_corrections(tmp_path).values()) == 4
    second = tmp_path / "corrections_b.jsonl"
    rows, details = read_scan(tmp_path)
    second.write_text("".join(json.dumps(build_correction(
        n, {"truth": a["truth"], "reviewer": "B. Grader", "address_reason": "other",
            "address_note": NOTE}, rows, details, tmp_path)) + "\n" for n, a in ANSWERS.items()))

    def results():
        return (score_report(tmp_path, shapes=True), score_rows(tmp_path),
                agree_report(tmp_path, [second]),
                [{k: v for k, v in r.items()} for r in case_table(tmp_path)])

    before = results()
    _without_reasons(tmp_path / "corrections.jsonl")
    _without_reasons(second)
    assert results() == before

    # an answer downloaded from the graders' page imports the same with or without them
    out = tmp_path / "_round_x"
    _fake_scan(out)
    write_review(out, graders=True)
    body = {"row": 4, "verdict": "checked", "truth": ANSWERS[4]["truth"], "reviewer": "A. Grader",
            "page": "_round_x", "saved_at": "2026-11-30T10:00:00.000Z"}
    plain = tmp_path / "answers_plain.jsonl"
    plain.write_text(json.dumps(body) + "\n")
    reasoned = tmp_path / "answers_reasoned.jsonl"
    reasoned.write_text(json.dumps({**body, "address_reason": "wrong_other",
                                    "address_note": NOTE}) + "\n")
    a = json.loads(import_answers(out, plain)[0].read_text())
    b = json.loads(import_answers(out, reasoned)[0].read_text())
    assert (b.pop("address_reason"), b.pop("address_note")) == ("wrong_other", NOTE)
    assert a == b


# ---------------------------------------------------------------------------
# part 2: the mask and the report


def test_the_mask_keeps_only_the_listed_address_words():
    assert mask_address("1234 Example Ave S Apt # 5, Sampleton, WA 98100") == \
        "9999 Aaaaaaa Ave S Apt # 9, Aaaaaaaaa, WA 99999"
    # a listed word ahead of a street type may be the street's own name
    assert mask_address("1234 COURT ST") == "9999 AAAAA ST"
    assert mask_address("1234 N ST") == "9999 A ST"
    assert mask_address("1234 WEST AVE NE") == "9999 AAAA AVE NE"
    assert mask_address("1234 N. AVE") == "9999 A. AVE"
    assert mask_address("1234 S MAIN ST") == "9999 S AAAA ST"
    # names, cities, ZIP codes, and letters of other alphabets never survive
    for value in (*NAMES, CITY, ZIP, HOUSE, STREET_NAME, "Ñandú Šárka", "Zoë 4417"):
        shaped = mask_address(f"{value}, {value}")
        assert value not in shaped and value.split()[0] not in shaped


def test_no_letter_or_digit_survives_outside_the_list():
    rng = random.Random(20261130)
    words = [*SHOWN_WORDS, *(w.lower() for w in SHOWN_WORDS), *(w.title() for w in SHOWN_WORDS),
             "Example", "QUIBBLETON", "Sampleton", "ÉCOLE", "straße", "Ñu", "98100", "4417",
             "12B", "#12", "1/2", "Apt5", "S.123RD", "N.E.", "O'NEIL", "x", "WA98100"]
    marks = [" ", ", ", ". ", "-", " # ", "/", "  ", "\n"]
    for _ in range(3000):
        line = "".join(rng.choice(words) + rng.choice(marks) for _ in range(rng.randint(1, 9)))
        assert _only_listed(mask_address(line, width=10_000)), line


def _only_listed(shaped: str) -> bool:
    """Every run of letters in a shape is all A/a or a listed word, every
    digit is 9, and a listed word never stands just ahead of a type word."""
    if re.search(r"\d", shaped.replace("9", "")):
        return False
    runs = list(re.finditer(r"[^\W\d_]+", shaped))
    for k, m in enumerate(runs):
        word = m.group()
        if re.fullmatch(r"[Aa]+", word):
            continue
        if word.upper() not in SHOWN_WORDS:
            return False
        nxt = runs[k + 1] if k + 1 < len(runs) else None
        between = shaped[m.end():nxt.start()] if nxt else "9"
        if nxt and not re.search(r"[\w]", between) and nxt.group().upper() in STREET_TYPE_WORDS:
            return False
    return True


def test_the_report_counts_each_kind_part_reason_and_step(tmp_path):
    _fake_scan(tmp_path)
    write_review(tmp_path, n=5)
    _grade(tmp_path)
    t = tally(tmp_path)
    assert t["graded"] == {"all": 5, "random": 4}          # row 3 is flagged
    assert t["right"]["all"] == 1
    assert {k: v["all"] for k, v in t["kinds"].items()} == {
        "missed": 1, "extra": 1, "differ": 1, "form": 1}
    assert t["parts"]["street_type"] == {"form": 1}         # ST against STREET
    assert t["parts"]["direction"]["differs"] == 1 and t["parts"]["zip"]["differs"] == 1
    assert t["parts"]["unit"] == {"differs": 1}             # row 4 drops the unit
    assert t["parts"]["house_number"] == {} and t["parts"]["street_name"] == {}
    assert t["reasons"]["hard_scan"] == {"missed": 1}
    assert t["reasons"]["no_address"] == {"extra": 1}
    assert set(t["steps"]) == {"to_block", "(no address)", "caption_cell (a later page)",
                               "template"}
    assert len(t["notes"]) == 2


def test_the_report_is_safe_to_paste(tmp_path, capsys):
    from extract_text.cli import main

    _fake_scan(tmp_path)
    write_review(tmp_path, n=5)
    _grade(tmp_path)
    saved, notes = tmp_path / "misses.txt", tmp_path / "notes.txt"
    assert main(["misses", "--out", str(tmp_path), "--save", str(saved),
                 "--notes", str(notes)]) == 0
    printed = capsys.readouterr()
    text = printed.out
    assert saved.read_text() == text
    assert printed.err == ""                     # the report, and nothing else
    assert "Notes graders typed about the address: 2." in text
    _assert_nothing_leaks(text, ["case_", "SUMMONS", "25-2-0000"])
    # the notes go to their own file, with the reason, never to the report
    assert notes.read_text().splitlines() == [f"3\thard_scan\t{NOTE}",
                                              "5\tno_address\tno service block at all"]


def _assert_nothing_leaks(text: str, more=()) -> None:
    for value in (*NAMES, *(n.split()[1] for n in NAMES), NOTE, NOTE.split()[0], "service block",
                  CITY, CITY.title(), ZIP, "98766", HOUSE, STREET_NAME, "4417", "A. Grader",
                  "EXAMPLE", *more):
        assert value not in text, value
        assert value.lower() not in text.lower() or value.isdigit(), value


def test_no_answers_is_one_line_and_a_failure(tmp_path, capsys):
    from extract_text.cli import main

    _fake_scan(tmp_path)
    with pytest.raises(SystemExit) as stop:
        main(["misses", "--out", str(tmp_path)])
    assert stop.value.code not in (0, None)
    assert len(str(stop.value.code).splitlines()) == 1
    assert capsys.readouterr().out == ""


@needs_system_tools
def test_the_report_on_a_scan_of_the_fixtures_shows_no_value(tmp_path, capsys):
    from extract_text.cli import main

    docs = tmp_path / "docs"
    docs.mkdir()
    names = ("synthetic_summons_efiled.pdf", "synthetic_kc_efiled.pdf", "synthetic_kc_printed.pdf")
    for name in names:
        shutil.copy(FIXTURES / name, docs / name)
    out = tmp_path / "scan"
    scan([docs], out_dir=out, progress=False)
    write_review(out, n=5, flagged_first=False)
    rows, details = read_scan(out)
    with open(out / "corrections.jsonl", "w") as f:
        for n, reason in ((1, "hard_scan"), (2, "wrong_party"), (3, "odd_form")):
            body = {"truth": _truth(), "address_reason": reason, "address_note": NOTE,
                    "reviewer": "A. Grader"}
            f.write(json.dumps(build_correction(n, body, rows, details, out)) + "\n")
    assert main(["misses", "--out", str(out)]) == 0
    text = capsys.readouterr().out
    assert re.search(r"graded +3 +\[ +3\]", text)
    assert re.search(r"wrong +3 +\[ +3\]", text)
    read = [rows[k][c] for k in range(3) for c in ("defendant_street", "defendant_city",
                                                      "defendant_zip", "case_number")]
    _assert_nothing_leaks(text, [*names, "synthetic", "SAMPLE", "Seattle", "1234", "5678",
                                 "98100", *(v for v in read if v)])
    assert report(out) == text.rstrip("\n")


def test_a_city_or_a_unit_letter_that_is_a_listed_word_is_masked():
    from extract_text.misses import address_shape
    shape = address_shape({"street": "1234 EXAMPLE AVE S", "unit": "APT E", "city": "Sample Way",
                           "state": "WA", "zip": "98100"})
    assert shape == "9999 AAAAAAA AVE S APT A, Aaaaaa Aaa, WA 99999"
    other_state = address_shape({"street": "1234 EXAMPLE AVE", "city": "Sampleton", "state": "OR",
                                 "zip": "97000"})
    assert other_state == "9999 AAAAAAA AVE, Aaaaaaaaa, AA 99999"
