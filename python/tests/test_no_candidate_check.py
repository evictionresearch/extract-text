"""The no-candidate check, on made-up pages. Every name, address, and case
number here is made up, and no file is opened: each document is built from
positioned words in the test."""

import csv
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from extract_text import evaluate as ev
from extract_text.deterministic import summons as rules
from extract_text.documents import Document
from extract_text.layout import Word, cluster_lines, strip_line_number_rail

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

# made-up values the report must never print
MADE_UP = ("4817", "8135", "6029", "EXAMPLE", "Example", "SPECIMEN", "Specimen", "SAMPLETON",
           "Sampleton", "EXEMPLAR", "SAMPLEFORD", "ROBIN", "25-2-00001-0", "25-2-00002-0",
           "25-2-00003-0", "25-2-00004-0", "made_up")


def _script(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.delitem(sys.modules, "head_to_head", raising=False)
    spec = importlib.util.spec_from_file_location("no_candidate_check", SCRIPTS / "no_candidate_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _doc(rows, n_pages=1, name="made_up_summons.pdf"):
    """A document from (page, y, x, text) rows, each word boxed in turn."""
    words = []
    for page, y, x, text in rows:
        cx = x
        for tok in text.split():
            w = 0.011 * len(tok)
            words.append(Word(page, cx, y, cx + w, y + 0.012, tok))
            cx += w + 0.008
    doc = Document(path=Path(name), n_pages=n_pages, pages_read=list(range(1, n_pages + 1)), words=words)
    doc.lines = cluster_lines(strip_line_number_rail(words))
    return doc


# A service block whose street is printed after a wide gap, at the right of
# the page, so neither the TO: block nor the stack reaches it
GAP = [(1, 0.30, 0.20, "TO: PAT EXEMPLAR"),
       (1, 0.32, 0.20, "AND ALL OTHER OCCUPANTS"),
       (1, 0.45, 0.62, "4817 EXAMPLE AVE S"),
       (1, 0.47, 0.62, "SAMPLETON, WA 98100")]
# an OCR speck glued to the house number: the parser finds no house number
SPECK = [(1, 0.30, 0.20, "TO: ROBIN SAMPLEFORD"),
         (1, 0.32, 0.20, "Xx8135 SPECIMEN DR"),
         (1, 0.34, 0.20, "SAMPLETON, WA 98100")]
# no label, and a street line with no city line under it
NO_CITY = [(1, 0.40, 0.20, "6029 EXEMPLAR PL NE"),
           (1, 0.42, 0.20, "within twenty days of the date"),
           (1, 0.50, 0.20, "SAMPLETON, WA 98100")]
# a clean service block the engine reads
CLEAN = [(1, 0.30, 0.20, "TO: PAT EXEMPLAR"),
         (1, 0.32, 0.20, "4817 EXAMPLE AVE S"),
         (1, 0.34, 0.20, "SAMPLETON, WA 98100")]

TYPED = {
    "25-2-00001-0": ("4817 Example Ave S, Sampleton, WA 98100", GAP),
    "25-2-00002-0": ("8135 Specimen Dr, Sampleton, WA 98100", SPECK),
    "25-2-00003-0": ("6029 Exemplar Pl NE, Sampleton, WA 98100", NO_CITY),
    "25-2-00004-0": ("4817 Example Ave S, Sampleton, WA 98100", CLEAN),
}


def _collect(mod):
    manifest = {c: {"doc_path": f"made_up_{i}.pdf"} for i, c in enumerate(TYPED)}
    docs = {f"made_up_{i}.pdf": rows for i, (_, rows) in enumerate(TYPED.values())}
    truth_rows = {c: {"plainAddress": typed} for c, (typed, _) in TYPED.items()}
    ai = {"25-2-00001-0": {"street": "4817 Example Ave S"}, "25-2-00002-0": {"error": "Timeout"}}
    return mod.collect(list(TYPED), manifest, truth_rows, ai, lambda path: _doc(docs[path.name]))


def test_each_gate_is_named(monkeypatch):
    mod = _script(monkeypatch)
    records, counts = _collect(mod)
    assert counts["right"] == 1 and counts[mod.GROUP] == 3
    gates = sorted(r["gate"] for r in records)
    assert mod.T_GAP in gates
    assert mod.P_NO_HOUSE in gates
    assert f"{mod.NO_LABEL}; {mod.K_NO_CITY}" in gates
    gap = next(r for r in records if r["gate"] == mod.T_GAP)
    assert gap["anchors"]["stack"] == mod.K_BAND and gap["ai"] is True
    assert gap["vs_label"].startswith("the label is above, and its block stops short")
    assert next(r for r in records if r["gate"] == mod.P_NO_HOUSE)["ai"] is None


def test_the_report_prints_no_made_up_value(monkeypatch):
    mod = _script(monkeypatch)
    records, counts = _collect(mod)
    text = "\n".join(mod.report(records, top=10))
    for value in MADE_UP:
        assert value not in text, value
    # the form words are shown, the rest masked
    assert "TO:" in text and "AAAAAAA" in text


def test_masks_show_form_words_only(monkeypatch):
    mod = _script(monkeypatch)
    assert mod.mask_line("TO THE DEFENDANT(S): PAT EXEMPLAR") == "TO THE DEFENDANT(S): AAA AAAAAAAA"
    assert mod.mask_line("4817 Example Ave. N.E. Apt 5") == "9999 Aaaaaaa Ave. N.E. Apt 9"
    assert mod.word_line("4817 Example AVE") == "9 Aa AVE"
    # no word in the list is a spelled-out direction, a state, or a type word that is also a surname
    assert not {"WEST", "WASHINGTON", "KING", "LANE", "WAY", "COURT", "PLACE"} & mod.FORM_WORDS


def test_a_form_word_ahead_of_a_type_word_is_masked(monkeypatch):
    """A form word can be a street's own name; the round 1 report showed one
    as printed (2026-11-30). Ahead of a type word it is masked."""
    mod = _script(monkeypatch)
    assert mod.mask_line("AT: 4817 County St, Sampleton, WA 98100") == "AT: 9999 Aaaaaa St, Aaaaaaaaa, WA 99999"
    assert mod.mask_line("4817 COUNTY RD. 12") == "9999 AAAAAA RD. 99"
    assert mod.word_line("4817 County St") == "9 Aa St"
    # elsewhere the form words show as before
    assert mod.mask_line("STATE OF WASHINGTON") == "STATE OF AAAAAAAAAA"


def test_the_round_2_gates(monkeypatch):
    mod = _script(monkeypatch)
    truth = ev.truth_key("4817 Example Ave S, Sampleton, WA 98100")

    def gate(rows, text):
        lines = _doc(rows).lines
        line = next(ln for ln in lines if ln.text == text)
        return mod.block_gate(lines, line, truth)[0]

    # the AT: label builds the street the spoiled TO: label did not reach
    assert gate(PAGES["spoiled TO label, AT label"], "AT: 4817 EXAMPLE AVE S, SAMPLETON, WA 98100") == mod.BUILT
    # a street printed after a labeled whole address is outside the block
    rows = [(1, 0.30, 0.20, "TO: PAT EXEMPLAR"),
            (1, 0.32, 0.20, "AT: 8135 SPECIMEN DR, SAMPLETON, WA 98100"),
            (1, 0.34, 0.20, "4817 EXAMPLE AVE S")]
    assert gate(rows, "4817 EXAMPLE AVE S") == mod.T_CUT
    # the premises gate knows the new sentences
    rows = [(1, 0.40, 0.20, "the premises commonly known as 4817 EXAMPLE AVE S, SAMPLETON, WA 98100.")]
    lines = _doc(rows).lines
    assert mod.premises_gate(lines, lines[0], truth, "4817 Example Ave S") == mod.BUILT


def test_the_test_part_is_refused(monkeypatch):
    mod = _script(monkeypatch)
    with pytest.raises(SystemExit, match="dev part only"):
        mod.main(["--truth", "t.csv", "--out", "o", "--part", "test"])


def test_main_end_to_end(monkeypatch, tmp_path, capsys):
    mod = _script(monkeypatch)
    out = tmp_path / "out"
    (out / "readings").mkdir(parents=True)
    rows = [{"case_number": c, "county": "King", "year": "2025", "truth_status": "thesis",
             "doc_variant": "summons", "doc_path": str(tmp_path / f"made_up_{i}.pdf"), "part": "dev"}
            for i, c in enumerate(TYPED)]
    with open(out / "manifest.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "split.json").write_text(json.dumps({"status": "thesis"}))
    with open(tmp_path / "truth.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case", "plainAddress", "extractStatus", "county"])
        for case, (typed, _) in TYPED.items():
            w.writerow([case, typed, "thesis", "King"])
    docs = {f"made_up_{i}.pdf": r for i, (_, r) in enumerate(TYPED.values())}
    monkeypatch.setattr("extract_text.documents.cached_document", lambda path, cache: _doc(docs[Path(path).name]))
    save = tmp_path / "report.txt"
    assert mod.main(["--truth", str(tmp_path / "truth.csv"), "--out", str(out), "--save", str(save)]) == 0
    text = capsys.readouterr().out + save.read_text()
    assert "4 drawn cases, 1 right, 3 lost" in text and "and no candidate built from it" in text
    for value in MADE_UP:
        assert value not in text, value


# ---------------------------------------------------------------------------
# the copies of the two line-walking anchors agree with the engine


PAGES = {
    "clean block": CLEAN,
    "attorney words, then a clean block": [
        (1, 0.20, 0.20, "TO: EXAMPLE LAW OFFICE"),
        (1, 0.22, 0.20, "100 SAMPLE STREET WSBA 12345"),
        (1, 0.40, 0.20, "TO: PAT EXEMPLAR"),
        (1, 0.42, 0.20, "4817 EXAMPLE AVE S"),
        (1, 0.44, 0.20, "SAMPLETON, WA 98100")],
    "gap": GAP,
    "two blocks, the first with no type word": [
        (1, 0.20, 0.20, "TO: PAT EXEMPLAR"),
        (1, 0.22, 0.20, "4817 Exemplar"),
        (1, 0.24, 0.20, "Sampleton, WA 98100"),
        (1, 0.40, 0.20, "TO: ROBIN SAMPLEFORD"),
        (1, 0.42, 0.20, "8135 SPECIMEN DR"),
        (1, 0.44, 0.20, "SAMPLETON, WA 98100")],
    "stack under plaintiff words": [
        (1, 0.30, 0.20, "Attorney for Plaintiff"),
        (1, 0.32, 0.20, "8135 SPECIMEN DR"),
        (1, 0.34, 0.20, "SAMPLETON, WA 98100"),
        (1, 0.50, 0.20, "6029 EXEMPLAR PL NE"),
        (1, 0.52, 0.20, "SAMPLETON, WA 98100")],
    "no city": NO_CITY,
    "no-suffix stack, then a strict one": [
        (1, 0.30, 0.20, "4817 Exemplar"),
        (1, 0.32, 0.20, "Sampleton, WA 98100"),
        (1, 0.50, 0.20, "8135 SPECIMEN DR"),
        (1, 0.52, 0.20, "SAMPLETON, WA 98100")],
    # rules round 2 (2026-11-30): the "AT:" label and the block that ends at
    # a labeled whole address
    "spoiled TO label, AT label": [
        (1, 0.30, 0.20, "TO; PAT EXEMPLAR and all other occupants"),
        (1, 0.32, 0.20, "AT: 4817 EXAMPLE AVE S, SAMPLETON, WA 98100"),
        (1, 0.34, 0.20, "THIS IS NOTICE of a lawsuit")],
    "TO label, AT whole address, scrambled prose": [
        (1, 0.30, 0.20, "TO: PAT EXEMPLAR"),
        (1, 0.32, 0.20, "AT: 4817 EXAMPLE AVE S, SAMPLETON, WA 98100"),
        (1, 0.34, 0.20, "your is notice an of the lawsuit attorney for the court to evict you and your")],
    "AT ahead of a time": [
        (1, 0.30, 0.20, "DATE AT: 9:30 A.M."),
        (1, 0.32, 0.20, "8135 SPECIMEN DR"),
        (1, 0.34, 0.20, "SAMPLETON, WA 98100")],
}


@pytest.mark.parametrize("name", list(PAGES))
def test_block_copy_returns_what_the_engine_returns(monkeypatch, name):
    mod = _script(monkeypatch)
    lines = _doc(PAGES[name]).lines
    engine, _ = rules.extract_defendant_block(lines, 1)
    _, copy = mod.block_returns(mod.walk_blocks(lines, 1))
    assert (engine or {}).get("street") == (copy or {}).get("street")


@pytest.mark.parametrize("name", list(PAGES))
def test_stack_copy_returns_what_the_engine_returns(monkeypatch, name):
    mod = _script(monkeypatch)
    lines = _doc(PAGES[name]).lines
    engine, _ = rules.extract_defendant_stack(lines, 1)
    rows = mod.walk_stack(lines, 1)
    strict = next((r["parsed"] for r in rows if r["parsed"]), None)
    loose = next((r["nosuffix"] for r in rows if r["nosuffix"]), None)
    assert (engine or {}).get("street") == (strict or loose or {}).get("street")


def test_block_gates_on_made_up_pages(monkeypatch):
    mod = _script(monkeypatch)
    truth = ev.truth_key("4817 Example Ave S, Sampleton, WA 98100")

    def gate(rows, text):
        lines = _doc(rows).lines
        line = next(ln for ln in lines if ln.text == text)
        return mod.block_gate(lines, line, truth)[0]

    assert gate(CLEAN, "4817 EXAMPLE AVE S") == mod.BUILT
    assert gate(GAP, "4817 EXAMPLE AVE S") == mod.T_GAP
    assert gate([(1, 0.40, 0.20, "4817 EXAMPLE AVE S"), (1, 0.50, 0.20, "TO: PAT EXEMPLAR")],
                "4817 EXAMPLE AVE S") == mod.T_BELOW
    assert gate([(1, 0.30, 0.20, "TO: PAT EXEMPLAR"), (1, 0.32, 0.20, "4817 EXAMPLE AVE S"),
                 (1, 0.34, 0.20, "WSBA 12345")], "4817 EXAMPLE AVE S") == mod.T_VETO
    assert gate([(1, 0.20, 0.20, "TO: ROBIN SAMPLEFORD"), (1, 0.22, 0.20, "8135 SPECIMEN DR"),
                 (1, 0.40, 0.20, "TO: PAT EXEMPLAR"), (1, 0.42, 0.20, "4817 EXAMPLE AVE S")],
                "4817 EXAMPLE AVE S") == mod.T_FIRST
    assert gate([(1, 0.40, 0.20, "4817 EXAMPLE AVE S")], "4817 EXAMPLE AVE S") == mod.NO_LABEL
