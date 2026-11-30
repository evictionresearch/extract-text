"""The case-file fallback count, on made-up folders. Every address and
case number here is made up, and no document is opened: a stand-in reads
each file by its name."""

import csv
import importlib.util
import json
import sys
from pathlib import Path

from extract_text import evaluate as ev

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

TYPED = {
    "25-2-00001-0": "1234 Example Avenue South, Sampleton, WA 98100",   # the summons was read
    "25-2-00002-0": "4321 Sample St, Sampleton, WA 98100",              # the complaint holds it
    "25-2-00003-0": "2468 Other Pl, Sampleton, WA 98100",               # nothing else on file
    "25-2-00004-0": "9876 Sample Ave, Sampleton, WA 98100",             # another document, wrong street
}
OTHERS = {
    "25-2-00002-0": ["zz_order.pdf", "complaint.pdf", "declaration_of_service.tif", "notes.txt"],
    "25-2-00004-0": ["order_to_show_cause.pdf"],
}
STREETS = {"complaint.pdf": "4321 Sample St", "order_to_show_cause.pdf": "9999 Elsewhere Rd"}


def _script(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    monkeypatch.delitem(sys.modules, "head_to_head", raising=False)
    spec = importlib.util.spec_from_file_location("case_fallback_check", SCRIPTS / "case_fallback_check.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _folder(tmp_path):
    archive, out = tmp_path / "images", tmp_path / "out"
    (out / "readings").mkdir(parents=True)
    rows = []
    for case in TYPED:
        folder = archive / "King" / "2025" / case
        folder.mkdir(parents=True)
        for name in ["summons.pdf"] + OTHERS.get(case, []):
            (folder / name).write_bytes(b"")
        rows.append({"case_number": case, "county": "King", "year": "2025", "truth_status": "thesis",
                     "doc_variant": "summons", "doc_path": str(folder / "summons.pdf"), "part": "dev"})
    with open(out / "manifest.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    (out / "split.json").write_text(json.dumps({"status": "thesis"}))
    with open(tmp_path / "truth.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case", "plainAddress", "extractStatus", "county"])
        for case, typed in TYPED.items():
            w.writerow([case, typed, "thesis", "King"])
    with open(out / "readings" / "rules.jsonl", "w") as f:
        for case in TYPED:
            street = "1234 Example Ave S" if case.endswith("1-0") else ""
            f.write(json.dumps({"case": case, "lane": "rules", "street": street, "raw": street}) + "\n")
    return tmp_path / "truth.csv", out


def _read(path):
    return {"street": STREETS.get(Path(path).name, ""), "unit": "", "zip": "", "raw": ""}


def test_other_documents_come_in_a_fixed_order(tmp_path, monkeypatch):
    mod = _script(monkeypatch)
    truth, out = _folder(tmp_path)
    chosen = tmp_path / "images" / "King" / "2025" / "25-2-00002-0" / "summons.pdf"
    docs = mod.other_documents(chosen, 0)
    # the text file is not a court document; the complaint comes before the rest
    assert [(p.name, t) for p, t in docs] == [("complaint.pdf", "complaint"),
                                              ("declaration_of_service.tif", "other"),
                                              ("zz_order.pdf", "other")]
    assert len(mod.other_documents(chosen, 1)) == 1
    assert mod.other_documents(tmp_path / "nowhere" / "summons.pdf", 0) == []


def test_the_counts(tmp_path, monkeypatch):
    mod = _script(monkeypatch)
    truth, out = _folder(tmp_path)
    manifest = {r["case_number"]: r for r in mod.h2h.read_manifest(out)}
    readings = mod.h2h.load_readings(out, "rules")
    truths = {c: ev.truth_key(t) for c, t in TYPED.items()}
    c = mod.check(manifest, truths, readings, list(TYPED), _read, max_docs=6)
    assert (c["n"], c["no_street"], c["with_other_documents"]) == (4, 3, 2)
    assert (c["documents_read"], c["address_found"], c["street_right"]) == (2, 2, 1)
    assert c["found_in"] == {"complaint": 1, "other": 1} and c["right_in"] == {"complaint": 1}
    assert c["on_file"] == {"complaint": 1, "other": 2}

    def failing(path):
        raise RuntimeError("unreadable")

    c = mod.check(manifest, truths, readings, list(TYPED), failing, max_docs=6)
    assert c["documents_failed"] == c["documents_read"] == 4 and c["address_found"] == 0


def test_the_script_prints_counts_and_no_value(tmp_path, capsys, monkeypatch):
    mod = _script(monkeypatch)
    truth, out = _folder(tmp_path)
    monkeypatch.setattr(mod.h2h, "make_lane", lambda name, model, cache: _read)
    saved = tmp_path / "report.txt"
    assert mod.main(["--truth", str(truth), "--out", str(out), "--save", str(saved)]) == 0
    printed = capsys.readouterr().out
    assert "the saved rules reading has no street" in printed and " of 4" not in printed.split("\n")[0]
    assert "the address came from: complaint 1, other 1" in printed
    assert "would rise by at most 25.0 points" in printed
    assert saved.read_text().strip() == printed.strip()
    for value in ("Example", "Sample", "Elsewhere", "98100", "4321", "9876", "25-2-0000", ".pdf", "images"):
        assert value not in printed
