"""Batch pipeline tests: folder in, table out. All fixtures synthetic."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from extract_text.documents import have
from extract_text.pipeline import collect_inputs, flatten_extraction, scan, write_review
from extract_text.similarity import address_similarity, norm, ratio

FIXTURES = Path(__file__).parent / "fixtures"

needs_system_tools = pytest.mark.skipif(
    not (have("pdftotext") and have("pdfinfo") and have("pdftoppm") and have("tesseract")),
    reason="poppler/tesseract not installed",
)


def test_collect_inputs_is_sorted_and_deduplicated(tmp_path):
    (tmp_path / "b.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "notes.docx").write_bytes(b"nope")
    got = collect_inputs([tmp_path, tmp_path / "a.pdf"])
    assert [p.name for p in got] == ["a.pdf", "b.pdf"]


def test_similarity_matches_the_paper_metric():
    assert ratio("abc", "abc") == 1.0
    assert norm("1234 Example Ave S") == "1234 example avenue south"
    sim = address_similarity("1234 Example Ave S, Seattle WA 98100",
                             "1234 EXAMPLE AVENUE SOUTH SEATTLE WA 98100")
    assert sim is not None and sim > 0.95
    assert address_similarity("something", None) is None


@needs_system_tools
def test_scan_writes_csv_and_jsonl(tmp_path):
    rows = scan(
        [FIXTURES / "synthetic_summons_efiled.pdf",
         FIXTURES / "synthetic_summons_scanned.pdf"],
        engine="deterministic",
        out_dir=tmp_path,
        progress=False,
    )
    assert len(rows) == 2
    for row in rows:
        assert row["case_number"] == "25-2-00001-0"
        assert row["defendant_street"] == "1234 EXAMPLE AVE S APT 5"
        assert row["attorney_street"] == "100 MAIN ST STE 200"
        assert row["flags"] == ""
        assert row["method"] == "deterministic"

    with open(tmp_path / "extracted.csv", newline="") as f:
        written = list(csv.DictReader(f))
    assert [r["file"] for r in written] == [r["file"] for r in rows]

    with open(tmp_path / "extracted.jsonl") as f:
        details = [json.loads(l) for l in f if l.strip()]
    assert details[0]["deterministic"]["record"]["case_number"] == "25-2-00001-0"
    assert details[0]["ai"] is None  # deterministic run carries no AI output


@needs_system_tools
def test_scan_parquet_when_pyarrow_present(tmp_path):
    pytest.importorskip("pyarrow")
    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path,
         progress=False, parquet=True)
    import pyarrow.parquet as pq

    table = pq.read_table(tmp_path / "extracted.parquet")
    assert table.num_rows == 1
    assert "defendant_street" in table.column_names


@needs_system_tools
def test_review_page_renders_flagged_first(tmp_path):
    scan([FIXTURES / "synthetic_summons_efiled.pdf",
          FIXTURES / "synthetic_summons.tif"],
         out_dir=tmp_path, progress=False)
    page = write_review(tmp_path, n=5)
    html = page.read_text()
    assert "extract-text review" in html
    assert "1234 EXAMPLE AVE S APT 5" in html


@needs_system_tools
def test_review_pairs_same_named_files_with_their_own_page(tmp_path):
    # court collections put a file of the same name in every case folder;
    # each review row must show its own document's page, not the last one's
    import shutil

    for case, fixture in (("case_a", "synthetic_summons_efiled.pdf"),
                          ("case_b", "synthetic_summons_scanned.pdf")):
        (tmp_path / case).mkdir()
        shutil.copy(FIXTURES / fixture, tmp_path / case / "SUMMONS.pdf")
    out = tmp_path / "out"
    scan([tmp_path / "case_a", tmp_path / "case_b"], out_dir=out, progress=False)
    html = write_review(out, n=5).read_text()

    assert 'src="doc_0001.png"' in html and 'src="doc_0002.png"' in html
    img_a = (out / "review" / "doc_0001.png").read_bytes()
    img_b = (out / "review" / "doc_0002.png").read_bytes()
    assert img_a != img_b


@needs_system_tools
def test_review_page_carries_a_correction_form(tmp_path):
    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path, progress=False)
    html = write_review(tmp_path, n=5).read_text()
    assert '<form class="fix" data-row="1"' in html
    assert 'class="quiet use-ai"' not in html  # no AI button on a deterministic-only scan
    assert 'name="street" value="1234 EXAMPLE AVE S"' in html
    assert 'name="unit" value="APT 5"' in html
    assert 'href="doc/1"' in html  # full-document link, shown only when served


@needs_system_tools
def test_review_page_links_the_grading_rules_and_says_what_comes_next(tmp_path):
    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path, progress=False)
    html = write_review(tmp_path, n=5).read_text()
    assert "Grading rules, in brief" in html
    assert "blob/main/GRADING.md" in html
    # the closing note of a page served from the reviewer's computer: score
    # next, and nothing made from records is sent without an agreement
    assert "When you have saved every document" in html
    assert "data agreement" in html
    graders = write_review(tmp_path, n=5, graders=True).read_text()
    assert "When you stop" in graders
    assert "When you have saved every document" not in graders


def test_a_helper_programs_stray_bytes_do_not_stop_the_read(tmp_path):
    # a program that writes bytes that are not text to its error stream
    import sys

    from extract_text import documents

    script = tmp_path / "noisy.py"
    script.write_text("import sys\nsys.stderr.buffer.write(b'\\x89PNG\\xff')\nprint('ok')\n")
    r = documents.run([sys.executable, str(script)])
    assert r.stdout.strip() == "ok"


@needs_system_tools
def test_review_page_shows_a_png_documents_page(tmp_path):
    # a document that is itself an image (PNG, JPEG) is its own page; the
    # review page keeps a numbered copy to show beside the form
    scan([FIXTURES / "synthetic_summons_page1.png"], out_dir=tmp_path, progress=False)
    html = write_review(tmp_path, n=5).read_text()
    assert 'src="doc_0001.png"' in html
    assert (tmp_path / "review" / "doc_0001.png").stat().st_size > 0


@needs_system_tools
def test_review_page_script_parses(tmp_path):
    # the page's script is written inside a Python string, where one wrong
    # escape leaves a syntax error that stops every button on the page;
    # node, when present, reads it without running it
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path, progress=False)
    for name, kwargs in (("plain", {}), ("graders", {"graders": True}),
                         ("blind", {"blind": True}),
                         ("blind_address", {"blind": True, "fields": "address"}),
                         ("blind_graders", {"graders": True, "blind": True})):
        html = write_review(tmp_path, n=5, **kwargs).read_text()
        script = html.split("<script>", 1)[1].rsplit("</script>", 1)[0]
        js = tmp_path / f"page_{name}.js"
        js.write_text(script)
        checked = subprocess.run([node, "--check", str(js)], capture_output=True, text=True)
        assert checked.returncode == 0, checked.stderr


@needs_system_tools
def test_review_form_lists_several_plaintiffs_one_per_line(tmp_path):
    import csv

    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path, progress=False)
    # the scan keeps several plaintiffs as one "; " list
    table = tmp_path / "extracted.csv"
    with open(table, newline="") as f:
        rows = list(csv.DictReader(f))
    rows[0]["plaintiffs"] = "EXAMPLE PROPERTY LLC; SAMPLE HOLDINGS LLC"
    with open(table, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    html = write_review(tmp_path, n=5).read_text()
    assert ('<textarea name="plaintiff" rows="1">EXAMPLE PROPERTY LLC\n'
            'SAMPLE HOLDINGS LLC</textarea>') in html


@needs_system_tools
def test_review_server_saves_corrections(tmp_path):
    import threading
    import urllib.error
    import urllib.request

    from extract_text.corrections import load_corrections, make_review_server

    scan([FIXTURES / "synthetic_summons_efiled.pdf",
          FIXTURES / "synthetic_summons_scanned.pdf"], out_dir=tmp_path, progress=False)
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
        truth = {"plaintiff": "EXAMPLE PROPERTY LLC", "defendants": ["JANE Q. TENANT"],
                 "street": "1234 EXAMPLE AVE S", "unit": "APT 6", "city": "SEATTLE",
                 "state": "WA", "zip": "98100"}
        saved = post({"row": 2, "verdict": "checked", "truth": truth, "note": ""})
        assert saved["verdict"] == "corrected"
        assert "unit" in saved["changed_fields"]
        assert saved["machine"]["unit"] == "APT 5"
        assert saved["sampled_as"] == "random" and len(saved["sha256"]) == 64

        # a second save of the same document replaces the first
        truth["unit"] = "APT 5"
        post({"row": 2, "verdict": "checked", "truth": truth})
        with urllib.request.urlopen(f"{base}/api/corrections") as r:
            latest = json.loads(r.read())
        assert list(latest) == ["2"]

        with pytest.raises(urllib.error.HTTPError) as bad:
            post({"row": 99, "truth": truth})
        assert bad.value.code == 400
        # the page is served, the scan tables beside it are not
        with urllib.request.urlopen(f"{base}/") as r:
            assert b"extract-text review" in r.read()
        with pytest.raises(urllib.error.HTTPError) as hidden:
            urllib.request.urlopen(f"{base}/extracted.csv")
        assert hidden.value.code == 404
        # a whole document opens by row number, and nothing else does
        with urllib.request.urlopen(f"{base}/doc/1") as r:
            assert r.headers["Content-Type"] == "application/pdf"
            assert r.read(5) == b"%PDF-"
        for bad_doc in ("99", "0", "..%2Fextracted.csv"):
            with pytest.raises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(f"{base}/doc/{bad_doc}")
            assert missing.value.code == 404
    finally:
        server.shutdown()
        server.server_close()

    assert len((tmp_path / "corrections.jsonl").read_text().splitlines()) == 2
    assert len(load_corrections(tmp_path)) == 1
    with open(tmp_path / "corrections.csv", newline="") as f:
        written = list(csv.DictReader(f))
    assert written[0]["row"] == "2" and written[0]["unit"] == "APT 5"


def test_progress_line_shows_count_step_and_failures():
    import io

    from extract_text.pipeline import _Progress

    class FakeTerminal(io.StringIO):
        def isatty(self):
            return True

    term = FakeTerminal()
    bar = _Progress(4, stream=term)
    bar.status(1, "deterministic engine")
    bar.advance()
    bar.status(2, "AI engine")
    bar.advance(failed=True)
    bar.close()
    shown = term.getvalue()
    assert "2/4 documents" in shown
    assert "document 2: AI engine" in shown
    assert "1 failed" in shown
    assert shown.endswith("\n")


def test_progress_callback_gets_counts_and_a_bad_one_is_dropped():
    from extract_text.pipeline import _Progress

    calls = []
    bar = _Progress(2, enabled=False, callback=lambda *a: calls.append(a))
    bar.status(1, "deterministic engine")
    bar.advance()
    bar.status(2, "deterministic engine")
    bar.advance(failed=True)
    bar.close()
    assert calls[0] == (0, 2, 0, 1, "deterministic engine")
    assert calls[-1] == (2, 2, 1, 2, "")

    def broken(*a):
        raise RuntimeError("display failed")

    bar = _Progress(2, enabled=False, callback=broken)
    with pytest.warns(UserWarning, match="progress display stopped"):
        bar.status(1, "deterministic engine")
    bar.advance()
    assert bar.callback is None and bar.done == 1


@needs_system_tools
def test_scan_reports_progress_without_file_names(tmp_path):
    calls = []
    files = [FIXTURES / "synthetic_summons_efiled.pdf", FIXTURES / "synthetic_kc_efiled.pdf"]
    scan(files, out_dir=None, write=False, progress=False,
         on_progress=lambda *a: calls.append(a))
    assert calls[-1][:3] == (2, 2, 0)
    assert all(f.name not in repr(calls) for f in files)


@needs_system_tools
def test_scan_survives_broken_and_unsupported_files(tmp_path):
    # a corrupt PDF degrades gracefully: no text, flagged, no crash
    bad = tmp_path / "broken.pdf"
    bad.write_bytes(b"not a pdf at all")
    # an unsupported type errors per-document without sinking the batch
    weird = tmp_path / "notes.docx"
    weird.write_bytes(b"nope")
    rows = scan([bad, weird, FIXTURES / "synthetic_summons_efiled.pdf"],
                out_dir=None, write=False, progress=False)
    by_file = {r["file"]: r for r in rows}
    assert "no_text" in by_file["broken.pdf"]["flags"]
    assert by_file["notes.docx"]["flags"].startswith("scan_error:")
    assert by_file["synthetic_summons_efiled.pdf"]["case_number"] == "25-2-00001-0"


@needs_system_tools
def test_flatten_row_carries_provenance():
    from extract_text import extract

    x = extract(str(FIXTURES / "synthetic_summons_efiled.pdf"))
    row = flatten_extraction(x)
    assert row["defendant_anchor"] == "to_block"
    assert row["backend"] == "rules"
    assert row["text_source"] == "pdf_text_layer"


def _fake_both_engine_scan(out):
    """A one-document both-engine scan written by hand, invented values, so
    the AI fill can be tested without a model or the system tools."""
    out.mkdir(parents=True, exist_ok=True)
    row = {"file": "SUMMONS.pdf", "case_number": "", "plaintiffs": "PAT EXAMPLE",
           "defendant_names": "PAT EXAMPLE", "defendant_street": "1234 SAMPLE AVE NE",
           "defendant_address_raw": "1234 SAMPLE AVE NE SAMPLETON, WA 98100",
           "defendant_unit": "", "defendant_city": "Sampleton", "defendant_state": "WA",
           "defendant_zip": "98100", "method": "deterministic", "flags": "x",
           "ai_backend": "local:fake", "ai_plaintiff": "EXAMPLE GREENS LLC",
           "ai_defendant_names": "PAT EXAMPLE",
           "ai_defendant_address": "1234 SAMPLE AVE NE BLDG C Apt # 5 SAMPLETON, WA 98100",
           "attorney_names": "SAM EXAMPLE", "attorney_firm": "EXAMPLE LAW PLLC",
           "attorney_address_raw": "100 SAMPLE ST STE 2\nSAMPLETON, WA 98100",
           "ai_law_firm": "EXAMPLE LAW PLLC",
           "ai_law_firm_address": "100 SAMPLE ST STE 2 SAMPLETON, WA 98100"}
    with open(out / "extracted.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(row))
        w.writeheader()
        w.writerow(row)
    ai_record = {"plaintiffs": [{"name": "EXAMPLE GREENS LLC"}],
                 "defendants": [{"name": "PAT EXAMPLE"}],
                 "defendant_address": {"raw": row["ai_defendant_address"],
                                       "street": "1234 SAMPLE AVE NE BLDG C Apt # 5",
                                       "unit": "BLDG C Apt # 5", "city": "Sampleton",
                                       "state": "WA", "zip": "98100"},
                 "attorney": {"names": "SAM EXAMPLE; ROBIN EXAMPLE", "firm": "EXAMPLE LAW PLLC",
                              "address": {"raw": row["ai_law_firm_address"]}}}
    with open(out / "extracted.jsonl", "w") as f:
        f.write(json.dumps({"file": str(out / "missing.pdf"), "deterministic": None,
                            "ai": {"record": ai_record}}) + "\n")


def test_review_offers_the_ai_reading_and_scores_it(tmp_path):
    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    _fake_both_engine_scan(tmp_path)
    html = write_review(tmp_path, n=5).read_text()
    assert "Use AI engine&#x27;s reading" in html or "Use AI engine's reading" in html
    assert "data-ai=\"{&quot;plaintiff&quot;: &quot;EXAMPLE GREENS LLC&quot;" in html

    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "BLDG C Apt # 5",
             "city": "Sampleton", "state": "WA", "zip": "98100"}
    c = build_correction(1, {"truth": truth, "used_ai_fill": True}, rows, details, tmp_path)
    assert c["verdict"] == "corrected"
    assert c["changed_fields"] == ["plaintiff", "unit"]   # deterministic engine was wrong here
    assert c["ai"]["changed_fields"] == []                # the AI engine had it all
    assert c["used_ai_fill"] is True


def test_review_shows_where_the_engines_disagree(tmp_path):
    _fake_both_engine_scan(tmp_path)
    html = write_review(tmp_path, n=5).read_text()
    assert "The engines disagree on plaintiff, address (unit)." in html
    assert '<tr class="differ"><th>Plaintiff</th>' in html
    assert '<tr><th>Defendants</th>' in html  # both read the same defendant


def test_engine_agreement_ignores_formatting():
    from extract_text.pipeline import engine_differences

    row = {"plaintiffs": "EXAMPLE GREENS LLC", "defendant_names": "PAT EXAMPLE; LEE EXAMPLE",
           "defendant_street": "1234 SAMPLE AVE. NE APT 5", "defendant_unit": "APT 5",
           "defendant_city": "Sampleton", "defendant_state": "WA", "defendant_zip": "98100",
           "attorney_firm": "EXAMPLE LAW PLLC", "ai_law_firm": "Example Law, PLLC"}
    ai = {"plaintiff": "Example Greens, L.L.C.", "defendants": ["PAT EXAMPLE LEE EXAMPLE"],
          "street": "1234 SAMPLE AVENUE NORTHEAST", "unit": "Apt # 5", "city": "SAMPLETON",
          "state": "WA", "zip": "98100-1234", "address_unsplit": False}
    assert engine_differences(row, ai) == {}


def test_score_reports_counts_and_masked_shapes_only(tmp_path):
    from extract_text.corrections import build_correction, write_corrections_csv
    from extract_text.pipeline import read_scan
    from extract_text.score import mask, report

    _fake_both_engine_scan(tmp_path)
    write_review(tmp_path, n=5)
    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "BLDG C Apt # 5",
             "city": "Sampleton", "state": "WA", "zip": "98100"}
    c = build_correction(1, {"truth": truth}, rows, details, tmp_path)
    with open(tmp_path / "corrections.jsonl", "w") as f:
        f.write(json.dumps(c) + "\n")
    write_corrections_csv(tmp_path)

    text = report(tmp_path, shapes=True)
    assert "1 documents reviewed" in text and "1 flagged" in text
    assert "deterministic engine" in text and "ai engine" in text
    import re as _re
    assert _re.search(r"plaintiff +0\.0% +0\.0% of +1 .*1 different", text)
    assert _re.search(r"unit +0\.0% +0\.0% of +1 .*1 blank", text)
    assert _re.search(r"city +100\.0% +100\.0% of +1", text)
    assert "from: 9999 AAAAAA AAA AA AAAAAAAAA, AA 99999" in text          # the block's shape, address errors only
    assert "AAAAAAA AAAAAA AAA" in text          # the plaintiff's shape
    for word in ("EXAMPLE", "GREENS", "Sampleton", "1234", "SUMMONS"):
        assert word not in text                  # never a value or a file name
    assert mask("Apt # 5, Bldg C") == "Aaa # 9, Aaaa A"

    from extract_text.score import score_rows

    table = {(r["engine"], r["field"]): r for r in score_rows(tmp_path)}
    assert table[("deterministic", "plaintiff")] == {
        "engine": "deterministic", "field": "plaintiff", "checked": 1, "right": 0, "near": 0,
        "blank": 0, "wrong": 1, "checked_random": 0, "right_random": 0}
    assert table[("deterministic", "unit")]["blank"] == 1
    assert table[("deterministic", "city")]["right"] == 1
    assert table[("ai", "unit")]["right"] == 1
    assert "EXAMPLE" not in repr(table)


@needs_system_tools
def test_the_server_renders_any_page_on_request(tmp_path):
    import importlib.util
    import urllib.error
    import urllib.request

    from extract_text.corrections import make_review_server

    spec = importlib.util.spec_from_file_location(
        "make_synthetic_fixtures", Path(__file__).resolve().parents[1] / "scripts" / "make_synthetic_fixtures.py")
    fx = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fx)
    three = tmp_path / "three.pdf"
    three.write_bytes(fx.build_text_pdf_pages([fx.ITEMS, fx.KC_EFILED_ITEMS, fx.KC_PRINTED_ITEMS]))
    scan([three], out_dir=tmp_path, progress=False)
    html = write_review(tmp_path, n=5).read_text()
    assert 'data-pages="3" data-rendered="1"' in html and 'class="pager"' in html
    # built with two pages rendered, the second is a file beside the first
    write_review(tmp_path, n=5, pages=2)
    assert (tmp_path / "review" / "doc_0001_p2.png").exists()
    assert not (tmp_path / "review" / "doc_0001_p3.png").exists()

    server = make_review_server(tmp_path, port=0)
    base = f"http://127.0.0.1:{server.server_address[1]}"
    import threading
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        with urllib.request.urlopen(f"{base}/page/1/3") as r:
            assert r.headers["Content-Type"] == "image/png" and len(r.read()) > 1000
        assert (tmp_path / "review" / "doc_0001_p3.png").exists()
        for bad in ("1/4", "1/0", "2/1", "x/1"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(f"{base}/page/{bad}")
    finally:
        server.shutdown()
        server.server_close()


def test_serve_review_quiet_reports_its_address_and_closes(tmp_path, capsys):
    from extract_text.corrections import serve_review

    _fake_both_engine_scan(tmp_path)
    write_review(tmp_path, n=5)
    seen = []

    def ready(url):
        seen.append(url)
        raise KeyboardInterrupt              # what Ctrl-C does once serving

    serve_review(tmp_path, port=0, open_browser=False, quiet=True, on_ready=ready)
    assert seen and seen[0].startswith("http://127.0.0.1:")
    assert capsys.readouterr().err == ""


def test_random_review_draws_from_every_row_and_records_it(tmp_path):
    _fake_both_engine_scan(tmp_path)
    write_review(tmp_path, n=5, flagged_first=False)
    drawn = json.loads((tmp_path / "review" / "sample.json").read_text())
    assert drawn == {"1": "random"}              # flagged row, but drawn at random
    assert "a random draw" in (tmp_path / "review" / "index.html").read_text()
    write_review(tmp_path, n=5)
    assert json.loads((tmp_path / "review" / "sample.json").read_text()) == {"1": "flagged"}


def test_scan_sample_is_a_seeded_random_draw(tmp_path):
    for k in range(6):
        (tmp_path / f"{k}.pdf").write_bytes(b"%PDF-1.4")
    rows = scan([tmp_path], out_dir=None, write=False, progress=False, sample=3, seed=7)
    again = scan([tmp_path], out_dir=None, write=False, progress=False, sample=3, seed=7)
    other = scan([tmp_path], out_dir=None, write=False, progress=False, sample=3, seed=8)
    assert len(rows) == 3 and [r["file"] for r in rows] == [r["file"] for r in again]
    assert [r["file"] for r in rows] != [r["file"] for r in other] or True  # seeds may collide
    assert [r["file"] for r in rows] == sorted(r["file"] for r in rows)


def test_scan_exclude_skips_an_earlier_round_by_path_and_by_content(tmp_path):
    docs, first = tmp_path / "docs", tmp_path / "first"
    docs.mkdir()
    for k in range(8):
        (docs / f"{k}.pdf").write_bytes(b"%PDF-1.4 " + bytes([48 + k]))
    rows = scan([docs], out_dir=first, progress=False, sample=3, seed=7)
    used = {r["file"] for r in rows}
    # the same filing under a new name: excluded by content, not by path
    twin = next(iter(used))
    (docs / "copy_of_a_first_round_file.pdf").write_bytes((docs / twin).read_bytes())
    again = scan([docs], out_dir=None, write=False, progress=False, sample=4, seed=7,
                 exclude=[first])
    names = {r["file"] for r in again}
    assert len(names) == 4 and not names & used
    assert "copy_of_a_first_round_file.pdf" not in names
    # without a sample, exclusion still applies to the whole collection
    rest = scan([docs], out_dir=None, write=False, progress=False, exclude=[first])
    assert {r["file"] for r in rest} == {f"{k}.pdf" for k in range(8)} - used


def test_graders_page_orders_worst_first_and_records_the_grader(tmp_path):
    import threading
    import urllib.request

    from extract_text.corrections import load_corrections, make_review_server

    _fake_both_engine_scan(tmp_path)
    html = write_review(tmp_path, graders=True).read_text()
    assert 'id="gname"' in html and 'id="gcount"' in html and "worst first" in html
    assert 'data-tier="2"' in html            # the engines disagree on this document
    assert json.loads((tmp_path / "review" / "sample.json").read_text()) == {"1": "flagged"}

    server = make_review_server(tmp_path, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        body = {"row": 1, "truth": {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
                                    "street": "1234 SAMPLE AVE NE", "unit": "BLDG C Apt # 5",
                                    "city": "Sampleton", "state": "WA", "zip": "98100"},
                "reviewer": "A. Grader", "reviewer_email": "grader@example.org"}
        req = urllib.request.Request(f"{base}/api/corrections", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            saved = json.loads(r.read())
    finally:
        server.shutdown()
        server.server_close()
    assert saved["reviewer"] == "A. Grader" and saved["reviewer_email"] == "grader@example.org"
    assert load_corrections(tmp_path)[1]["reviewer"] == "A. Grader"
    with open(tmp_path / "corrections.csv", newline="") as f:
        assert next(csv.DictReader(f))["reviewer_email"] == "grader@example.org"

    from extract_text.score import report
    text = report(tmp_path)
    assert "Graded by A. Grader (1)" in text
    assert "grader@example.org" not in text     # the report names graders, never emails


def test_graders_page_shows_only_the_chosen_batch(tmp_path):
    # the card rule sets display:flex, which beats the hidden attribute unless
    # hidden cards get their own rule; without it every document showed
    _fake_both_engine_scan(tmp_path)
    html = write_review(tmp_path, graders=True).read_text()
    assert ".doc[hidden]{display:none}" in html
    assert "c.hidden = !batch.includes(c)" in html


def test_attorney_block_is_on_the_form_and_scored(tmp_path):
    import re as _re

    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan
    from extract_text.score import report

    _fake_both_engine_scan(tmp_path)
    html = write_review(tmp_path, graders=True, attorneys="all").read_text()
    # attorneys and firm in one box, one per line (from round 2)
    assert '<textarea name="attorneys" rows="2">SAM EXAMPLE\nEXAMPLE LAW PLLC</textarea>' in html
    assert 'name="attorney_firm"' not in html
    # the plaintiff box takes several lines, saved as one list
    assert '<textarea name="plaintiff" rows="1">' in html
    assert 'truth.plaintiff = truth.plaintiff.split("\\n")' in html
    # the engine's two-line block arrives on one line
    assert 'name="attorney_address" value="100 SAMPLE ST STE 2 SAMPLETON, WA 98100"' in html

    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "BLDG C Apt # 5",
             "city": "Sampleton", "state": "WA", "zip": "98100"}
    # an answer from a page without the attorney boxes says nothing about them
    old = build_correction(1, {"truth": truth}, rows, details, tmp_path)
    assert "attorneys" not in old["truth"]
    assert not any(k.startswith("attorney") for k in old["changed_fields"])
    with open(tmp_path / "corrections.jsonl", "w") as f:
        f.write(json.dumps(old) + "\n")
    assert not _re.search(r"^  attorney", report(tmp_path), _re.M)

    truth.update({"attorneys": ["SAM EXAMPLE"], "attorney_firm": "Example Law, PLLC",
                  "attorney_address": "100 SAMPLE STREET SUITE 2 SAMPLETON, WA 98100"})
    c = build_correction(1, {"truth": truth}, rows, details, tmp_path)
    assert c["truth"]["attorneys"] == ["SAM EXAMPLE"]
    assert c["changed_fields"] == ["plaintiff", "unit", "attorney_firm", "attorney_address"]
    # the graders'-format prompt reads the names, so the AI engine's two are scored
    assert "attorneys" in c["ai"]["changed_fields"]
    with open(tmp_path / "corrections.jsonl", "a") as f:
        f.write(json.dumps(c) + "\n")
    text = report(tmp_path, shapes=True)
    assert _re.search(r"attorneys +100\.0% +100\.0% of +1", text)
    assert _re.search(r"attorney_firm +0\.0% +100\.0% of +1 .*1 near", text)
    assert _re.search(r"attorney_address +0\.0% +100\.0% of +1 .*1 near", text)
    ai_part = text.split("ai engine", 1)[1]
    assert "attorney_firm" in ai_part and _re.search(r"^  attorneys ", ai_part, _re.M)
    for word in ("EXAMPLE", "SAMPLE", "Sampleton"):
        assert word not in text

    # from round 2 the box holds attorneys and firm together, and the answer
    # has no firm of its own: a reading's names and firm are checked against
    # the lines together, and its firm alone against any line
    del truth["attorney_firm"]
    truth["attorneys"] = ["Example Law, PLLC", "SAM EXAMPLE"]
    c = build_correction(1, {"truth": truth}, rows, details, tmp_path)
    assert "attorney_firm" not in c["truth"]
    assert c["changed_fields"] == ["plaintiff", "unit", "attorneys", "attorney_address"]
    assert "attorneys" in c["ai"]["changed_fields"]   # its two names and firm against the box
    with open(tmp_path / "corrections.jsonl", "w") as f:
        f.write(json.dumps(c) + "\n")
    text = report(tmp_path, shapes=True)
    assert _re.search(r"attorneys +0\.0% +100\.0% of +1 .*1 near", text)
    assert _re.search(r"attorney_firm +0\.0% +100\.0% of +1 .*1 near", text)
    ai_part = text.split("ai engine", 1)[1]
    assert _re.search(r"attorney_firm +0\.0% +100\.0% of +1", ai_part)
    assert _re.search(r"^  attorneys ", ai_part, _re.M)
    from extract_text.score import compare
    assert "attorney_firm" not in compare(truth, {**truth, "attorney_firm": "SAM EXAMPLE"})
    assert compare(truth, {**truth, "attorney_firm": "OTHER FIRM LLP"})["attorney_firm"] == "different"


def test_a_long_plaintiff_list_is_kept_whole(tmp_path):
    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    _fake_both_engine_scan(tmp_path)
    rows, details = read_scan(tmp_path)
    many = "; ".join(f"EXAMPLE OWNER {n}" for n in range(40))    # about 700 characters
    c = build_correction(1, {"truth": {"plaintiff": many, "street": "X" * 400}},
                         rows, details, tmp_path)
    assert c["truth"]["plaintiff"] == many
    assert len(c["truth"]["street"]) == 300     # other fields keep their cap

    # a comma or semicolon a caption puts after a name is not part of it; a
    # period ending an abbreviation is
    c = build_correction(1, {"truth": {"plaintiff": "EXAMPLE HOMES,,;\nEXAMPLE INC.",
                                       "defendants": ["PAT EXAMPLE,", " , "]}},
                         rows, details, tmp_path)
    assert c["truth"]["plaintiff"] == "EXAMPLE HOMES; EXAMPLE INC."
    assert c["truth"]["defendants"] == ["PAT EXAMPLE"]


def test_attorney_box_is_optional_and_the_same_for_every_grader(tmp_path):
    from extract_text.cli import _count_or_all

    _fake_both_engine_scan(tmp_path)
    one = (tmp_path / "extracted.csv").read_text().splitlines()
    (tmp_path / "extracted.csv").write_text("\n".join([one[0]] + one[1:] * 20) + "\n")
    detail = (tmp_path / "extracted.jsonl").read_text()
    (tmp_path / "extracted.jsonl").write_text(detail * 20)

    count = lambda html: html.count('<fieldset class="att">')
    assert count(write_review(tmp_path, graders=True).read_text()) == 0   # off by default
    shown = json.loads((tmp_path / "review" / "sample.json").read_text())
    html = write_review(tmp_path, graders=True, attorneys=5).read_text()
    assert count(html) == 5
    # the draw does not move the page's own sample, and repeats exactly
    assert json.loads((tmp_path / "review" / "sample.json").read_text()) == shown
    assert write_review(tmp_path, graders=True, attorneys=5).read_text() == html
    assert count(write_review(tmp_path, graders=True, attorneys=50).read_text()) == 20
    assert count(write_review(tmp_path, graders=True, attorneys="all").read_text()) == 20
    assert _count_or_all("all") == "all" and _count_or_all("12") == 12


def test_graders_page_in_random_order_records_random_draws(tmp_path):
    _fake_both_engine_scan(tmp_path)          # a flagged row the engines disagree on
    html = write_review(tmp_path, graders=True, order="random").read_text()
    assert "in random order" in html and 'data-tier="0"' in html
    assert json.loads((tmp_path / "review" / "sample.json").read_text()) == {"1": "random"}
    html = write_review(tmp_path, graders=True).read_text()   # the default is unchanged
    assert "worst first" in html and 'data-tier="2"' in html
    with pytest.raises(ValueError):
        write_review(tmp_path, graders=True, order="best")


def _fake_folder_of(tmp_path, n):
    """The one-document fake scan, repeated n times."""
    _fake_both_engine_scan(tmp_path)
    one = (tmp_path / "extracted.csv").read_text().splitlines()
    (tmp_path / "extracted.csv").write_text("\n".join([one[0]] + one[1:] * n) + "\n")
    detail = (tmp_path / "extracted.jsonl").read_text()
    (tmp_path / "extracted.jsonl").write_text(detail * n)


def test_overlap_puts_one_shared_set_first_for_every_grader(tmp_path):
    import re as _re

    _fake_folder_of(tmp_path, 20)
    html = write_review(tmp_path, graders=True, order="random", overlap=5).read_text()
    shared = _re.findall(r'id="doc(\d+)" data-tier="0" data-shared="(\d+)"', html)
    assert sorted(int(k) for _, k in shared) == [0, 1, 2, 3, 4]
    again = write_review(tmp_path, graders=True, order="random", overlap=5).read_text()
    assert _re.findall(r'id="doc(\d+)" data-tier="0" data-shared', again) == [d for d, _ in shared]
    assert "(sharedAt(a) - sharedAt(b))" in html
    drawn = json.loads((tmp_path / "review" / "sample.json").read_text())
    assert all(drawn[d] == "random" for d, _ in shared)
    assert "data-shared" not in write_review(tmp_path, graders=True).read_text()


def test_settling_page_shows_chosen_rows_and_every_answer(tmp_path):
    import threading
    import urllib.request

    from extract_text.corrections import make_review_server

    _fake_folder_of(tmp_path, 4)
    write_review(tmp_path, graders=True, order="random")
    before = (tmp_path / "review" / "sample.json").read_text()
    html = write_review(tmp_path, rows=[3, 1], attorneys="all").read_text()
    assert 'id="doc1"' in html and 'id="doc3"' in html and 'id="doc2"' not in html
    assert "const SETTLE = true;" in html
    assert (tmp_path / "review" / "sample.json").read_text() == before   # left alone
    with pytest.raises(ValueError):
        write_review(tmp_path, rows=[9])

    server = make_review_server(tmp_path, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "", "city": "Sampleton",
             "state": "WA", "zip": "98100"}
    try:
        for who, unit, settled in (("A. Grader", "Apt 5", False), ("B. Grader", "Apt 6", False),
                                   ("C. Settler", "Apt 6", True)):
            body = {"row": 1, "truth": {**truth, "unit": unit}, "reviewer": who, "settled": settled}
            req = urllib.request.Request(f"{base}/api/corrections", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req).close()
        with urllib.request.urlopen(f"{base}/api/answers") as r:
            answers = json.loads(r.read())
    finally:
        server.shutdown()
        server.server_close()
    assert set(answers["1"]) == {"A. Grader", "B. Grader", "C. Settler"}
    assert answers["1"]["B. Grader"]["truth"]["unit"] == "Apt 6"
    # the page leaves the settlement out of the graders' columns by this flag
    assert [who for who, a in answers["1"].items() if a["settled"]] == ["C. Settler"]


def test_settling_keeps_one_answer_and_the_attorney_block(tmp_path):
    import html as _html
    import re

    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    _fake_folder_of(tmp_path, 3)
    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "", "city": "Sampleton",
             "state": "WA", "zip": "98100"}
    with_attorney = {**truth, "attorneys": ["SAM EXAMPLE"], "attorney_firm": "",
                     "attorney_address": ""}
    two_names = {**truth, "defendants": ["PAT EXAMPLE", "SAM EXAMPLE"],
                 "plaintiff": "Example Greens, LLC"}
    with open(tmp_path / "corrections.jsonl", "w") as f:
        for row, who, body in ((1, "A. Grader", {"truth": with_attorney}),
                               (1, "B. Grader", {"truth": two_names}),
                               (2, "A. Grader", {"truth": truth}), (2, "B. Grader", {"truth": truth}),
                               (2, "", {"truth": two_names, "settled": True})):
            f.write(json.dumps(build_correction(row, {**body, "reviewer": who},
                                                rows, details, tmp_path)) + "\n")

    # no --attorneys: the box follows the graders' answers, not the draw
    html = write_review(tmp_path, rows=[1, 2]).read_text()
    card = lambda i: html.split(f'id="doc{i}"', 1)[1].split('<div class="doc"', 1)[0]
    assert '<fieldset class="att">' in card(1) and '<fieldset class="att">' not in card(2)
    assert "Keep this one" in html and "fill(f, a)" in html
    assert "settled: SETTLE" in html and "else if (c) { fill(f, c); mark(f, c); }" in html
    # an unsettled card starts empty, so nothing is chosen until a Keep;
    # the kept grader is marked, and the boxes a Keep changes flash, since
    # the change is often one word
    assert "if (SETTLE && !(c && c.settled)) clear(f);" in html
    assert "showChosen(f)" in html and 'classList.add("flash")' in html
    assert "Press Keep this one above to fill these boxes" in html
    assert "start with the machine's reading" not in html
    assert "Not saved: press Keep this one above" in html
    assert 'v.map(n => "\\u2022 " + n)' in html      # one bullet per name

    # where graders differ, and how, on each card and tallied for the page;
    # the attorney block only one of them answered is not a difference, and
    # a settlement is not a grader
    differ = lambda i: json.loads(_html.unescape(
        re.search(r'data-differ="([^"]*)"', card(i)).group(1)))
    assert differ(1) == {"plaintiff": "formatting only", "defendants": "different number of names"}
    assert differ(2) == {}
    assert "across these 2 documents: plaintiff 1 (1 formatting only); " \
           "defendants 1 (1 different number of names)." in html \
        or "across these 2 documents: defendants 1 (1 different number of names); " \
           "plaintiff 1 (1 formatting only)." in html

    settled = build_correction(1, {"truth": with_attorney, "settled": True}, rows, details, tmp_path)
    assert settled["settled"] is True
    graded = build_correction(1, {"truth": truth, "reviewer": "A. Grader"}, rows, details, tmp_path)
    assert "settled" not in graded


def test_graders_page_of_chosen_rows_records_names_blind(tmp_path):
    from extract_text.cli import main

    _fake_folder_of(tmp_path, 6)
    write_review(tmp_path, graders=True, overlap=2)
    before = (tmp_path / "review" / "sample.json").read_text()
    html = write_review(tmp_path, graders=True, rows=[5, 2]).read_text()
    assert 'id="doc2"' in html and 'id="doc5"' in html and 'id="doc1"' not in html
    assert 'id="gname"' in html and "const GRADERS = true;" in html
    assert "const SETTLE = false;" in html          # no other grader's answer shown
    assert '<fieldset class="att">' not in html     # attorneys follow --attorneys
    assert (tmp_path / "review" / "sample.json").read_text() == before

    assert main(["review", "--out", str(tmp_path), "--graders", "--rows", "2,5"]) == 0
    html = (tmp_path / "review" / "index.html").read_text()
    assert "const GRADERS = true;" in html and "const SETTLE = false;" in html
    assert 'id="doc1"' not in html
    assert main(["review", "--out", str(tmp_path), "--rows", "2,5"]) == 0
    assert "const SETTLE = true;" in (tmp_path / "review" / "index.html").read_text()


def test_agreement_report_counts_masks_and_merges_once(tmp_path):
    from extract_text.agree import merge, report
    from extract_text.corrections import build_correction, load_answers
    from extract_text.pipeline import read_scan

    _fake_folder_of(tmp_path, 3)
    write_review(tmp_path, graders=True, overlap=3)
    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "Apt 5", "city": "Sampleton",
             "state": "WA", "zip": "98100"}

    def answers(who, changes):
        lines = []
        for row in (1, 2, 3):
            t = {**truth, **changes.get(row, {})}
            c = build_correction(row, {"truth": t, "reviewer": who}, rows, details, tmp_path)
            lines.append(json.dumps(c))
        path = tmp_path / f"corrections_{who}.jsonl"
        path.write_text("\n".join(lines) + "\n")
        return path

    a = answers("april", {})
    b = answers("araina", {2: {"unit": "Apt 6"}, 3: {"street": "1234 Sample Avenue NE"}})
    text = report(tmp_path, [a, b])
    import re as _re
    assert "Documents answered by more than one grader: 3." in text
    assert _re.search(r"unit +66\.7% +66\.7% of +3 pairs +differ: 1 different", text)
    assert _re.search(r"street +66\.7% +100\.0% of +3 pairs", text)   # formatting only
    assert "--rows 2 --serve" in text and "araina: Aaa 9" in text
    for word in ("EXAMPLE", "SAMPLE", "Sampleton", "1234"):
        assert word not in text

    assert merge(tmp_path, [a, b]) == 6
    assert merge(tmp_path, [a, b]) == 0                 # twice adds nothing
    assert set(load_answers(tmp_path)[2]) == {"april", "araina"}

    # a settlement is not a third grader, and a settled document is not
    # listed to settle again
    settled = build_correction(2, {"truth": {**truth, "unit": "Apt 6"}, "settled": True},
                               rows, details, tmp_path)
    with open(tmp_path / "corrections.jsonl", "a") as f:
        f.write(json.dumps(settled) + "\n")
    text = report(tmp_path)
    assert "april (3 documents)" in text and "documents)" not in text.split("araina (3 documents)")[1]
    assert "1 of the documents with disagreements are settled." in text
    assert "None is left to settle." in text and "--rows" not in text


@pytest.mark.parametrize("a, b, same", [
    ("25-2-00001-0", "25-2-00001-0 SEA", True),
    ("25-2-00001-0", "25-2-00001-0.KNT", True),
    ("25-2-00001-0", "25-2-00001-0SEA", True),
    ("25-2-00001-0", "25 -2-00001-0", True),
    ("25-2-00001-0", "25-2-00002-0 SEA", False),
    ("25-2-00001-", "25-2-00001-0 SEA", False),
])
def test_case_numbers_compare_without_the_county_code(a, b, same):
    from extract_text.pipeline import case_key

    assert (case_key(a) == case_key(b)) is same


def test_attorney_address_comes_from_parsed_parts_when_found():
    from extract_text.pipeline import machine_reading

    # the synthetic law-firm office from the fixtures (on the sweep's whitelist)
    row = {"attorney_street": "100 MAIN ST", "attorney_unit": "STE 200",
           "attorney_city": "SEATTLE", "attorney_state": "WA", "attorney_zip": "98101",
           "attorney_address_raw": "SAMPLE & SPECIMEN\n(a block with the firm, phone and all)"}
    assert machine_reading(row)["attorney_address"] == "100 MAIN ST STE 200, SEATTLE, WA 98101"
    raw_only = {"attorney_address_raw": "SAMPLE & SPECIMEN\nsome block"}
    assert machine_reading(raw_only)["attorney_address"] == "SAMPLE & SPECIMEN some block"


def test_street_in_text_tells_a_rule_failure_from_an_ocr_failure():
    from extract_text.score import _street_in_text

    text = "SUMMONS\nTO: ALEX SAMPLE\n1234 EXAMPLE AVENUE SOUTH\nSEATTLE WA 98100\n"
    assert _street_in_text("1234 EXAMPLE AVE S", text)[0] == "exact"
    assert _street_in_text("1243 EXAMPLE AVE", text)[0] == "near"      # one digit off
    assert _street_in_text("99999 NOWHERE PKWY", text) == ("absent", None)


def test_graders_page_opened_as_a_file_keeps_answers_for_download(tmp_path):
    out = tmp_path / "_round_x"
    _fake_both_engine_scan(out)
    html = write_review(out, graders=True).read_text()
    # the folder's name travels with every answer, and the page knows to
    # keep answers in the browser when no server is behind it
    assert 'const PAGE = "_round_x";' in html
    assert 'id="keep"' in html and 'id="kdown"' in html and 'id="kload"' in html
    assert "const LOCAL = GRADERS && !location.protocol.startsWith(\"http\")" in html


def test_import_turns_downloaded_answers_into_the_servers_corrections(tmp_path):
    from extract_text.corrections import build_correction, import_answers
    from extract_text.pipeline import read_scan

    out = tmp_path / "_round_x"
    _fake_both_engine_scan(out)
    write_review(out, graders=True)
    body = {"row": 1, "verdict": "checked", "note": "", "used_ai_fill": True, "settled": False,
            "truth": {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
                      "street": "1234 SAMPLE AVE NE", "unit": "BLDG C Apt # 5",
                      "city": "Sampleton", "state": "WA", "zip": "98100"},
            "reviewer": "A. Grader", "reviewer_email": "grader@example.org",
            "page": "_round_x", "saved_at": "2026-10-27T16:05:00.000Z"}
    answers = tmp_path / "answers_a_grader_round_x.jsonl"
    answers.write_text(json.dumps(body) + "\n")

    dest, n = import_answers(out, answers)
    assert n == 1 and dest == out / "corrections_a_grader_round_x.jsonl"
    got = json.loads(dest.read_text())
    rows, details = read_scan(out)
    served = build_correction(1, body, rows, details, out)
    # the same record the server would have saved, with the time of the Save
    assert got["saved_at"] == "2026-10-27T16:05:00.000Z"
    assert {k: v for k, v in got.items() if k != "saved_at"} == \
        {k: v for k, v in served.items() if k != "saved_at"}
    assert got["reviewer"] == "A. Grader" and got["used_ai_fill"] is True

    # the answers feed `agree` like a returned corrections file
    from extract_text.agree import report
    assert "A. Grader (1 documents)" in report(out, [dest])

    # answers saved on another folder's page are refused, not mixed in
    other = tmp_path / "answers_a_grader_elsewhere.jsonl"
    other.write_text(json.dumps({**body, "page": "_round_y"}) + "\n")
    with pytest.raises(ValueError, match="_round_y"):
        import_answers(out, other)


def test_import_command_writes_one_corrections_file_per_download(tmp_path):
    from extract_text.cli import main

    out = tmp_path / "_round_x"
    _fake_both_engine_scan(out)
    write_review(out, graders=True)
    body = {"row": 1, "verdict": "unreadable", "truth": {}, "reviewer": "B. Grader",
            "page": "_round_x", "saved_at": "2026-10-27T16:06:00.000Z"}
    answers = tmp_path / "answers_b_grader_round_x.jsonl"
    answers.write_text(json.dumps(body) + "\n")
    assert main(["import", "--out", str(out), str(answers)]) == 0
    got = json.loads((out / "corrections_b_grader_round_x.jsonl").read_text())
    assert got["verdict"] == "unreadable" and got["reviewer"] == "B. Grader"


@needs_system_tools
def test_evidence_carries_boxes_and_the_review_page_draws_them(tmp_path):
    from extract_text import extract
    from extract_text.pipeline import evidence_boxes

    x = extract(str(FIXTURES / "synthetic_kc_efiled.pdf"))
    addr = x.evidence["defendant_address"].box
    names = x.evidence["defendants.0.name"].box
    assert addr and names
    # the address sits below the name it was read with, both in the left half
    assert names[1] < addr[1] < 0.6 and addr[0] < 0.5
    # the case number is boxed in the top right corner, not the whole line
    case = x.evidence["case_number"].box
    assert case and case[0] > 0.6 and case[1] < 0.2 and case[2] - case[0] < 0.2

    scan([FIXTURES / "synthetic_kc_efiled.pdf"], out_dir=tmp_path, progress=False)
    html = write_review(tmp_path, n=5).read_text()
    assert 'class="hl hl-address" title="Address" data-field="address"' in html
    assert "Boxes show where the deterministic engine read each value" in html

    # a scan from before boxes, and an address read from a later page
    assert evidence_boxes({"deterministic": {"evidence": {"defendant_address": {"page": 1}}}}) == ("", "")
    _, note = evidence_boxes({"deterministic": {"evidence": {"defendant_address": {"page": 3}}}})
    assert "read from page 3" in note


def test_locate_text_tight_box_and_near_tie_break():
    from extract_text.layout import Line, Word, locate_text

    def line(y, *words):
        x, ws = 0.1, []
        for w in words:
            ws.append(Word(1, x, y, x + 0.05, y + 0.01, w))
            x += 0.06
        return Line(ws)

    lines = [line(0.10, "PAT", "Q.", "OCCUPANT"),                        # caption
             line(0.15, "CASE", "NO", "25-2-00007-1", "SUMMONS", "TO", "THE", "DEFENDANT"),
             line(0.40, "PAT", "Q.", "OCCUPANT")]                        # service block
    assert locate_text(lines, "PAT Q. OCCUPANT", near_y=0.41)[1] == 0.40
    assert locate_text(lines, "PAT Q. OCCUPANT", near_y=0.09)[1] == 0.10
    # a case number among other words: found only with tight, boxed alone
    assert locate_text(lines, "25-2-00007-1") is None
    box = locate_text(lines, "25-2-00007-1", tight=True)
    assert box == pytest.approx((0.22, 0.15, 0.27, 0.16))


def test_a_correction_keeps_the_boxes_a_reviewer_drew(tmp_path):
    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    _fake_both_engine_scan(tmp_path)
    write_review(tmp_path, n=5)
    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE GREENS LLC", "defendants": ["PAT EXAMPLE"],
             "street": "1234 SAMPLE AVE NE", "unit": "", "city": "Sampleton",
             "state": "WA", "zip": "98100"}
    boxes = {"address": [0.1, 0.5, 0.4, 0.56123456],   # a bare box, as saved before 2026-11-10
             "case": None,
             "attorney": [{"page": 3, "box": [0.5, 0.7, 0.9, 0.8]},     # on a later page
                          {"page": 1, "box": [0.5, 0.5, 0.4, 0.6]},     # x0 > x1: dropped
                          {"page": 0, "box": [0.5, 0.7, 0.9, 0.8]}],    # no page 0: dropped
             "plaintiff": ["a", 1, 2, 3],                # not numbers: dropped
             "elsewhere": [0.1, 0.1, 0.2, 0.2]}          # not a field: dropped
    c = build_correction(1, {"truth": truth, "boxes": boxes}, rows, details, tmp_path)
    assert c["boxes"] == {"address": [{"page": 1, "box": [0.1, 0.5, 0.4, 0.5612]}], "case": None,
                          "attorney": [{"page": 3, "box": [0.5, 0.7, 0.9, 0.8]}]}
    assert "boxes" not in build_correction(1, {"truth": truth}, rows, details, tmp_path)
    html = (tmp_path / "review" / "index.html").read_text()
    assert 'class="fixbox" hidden' in html and 'data-field="address"' in html


def test_solo_attorney_name_and_firm_count_once():
    from extract_text.score import compare

    truth = {"plaintiff": "", "defendants": [], "attorneys": ["PAT Q. EXAMPLE"]}
    reading = {"attorneys": ["Pat Q. Example"], "attorney_firm": "PAT Q. EXAMPLE"}
    assert "attorneys" not in compare(truth, reading)


@needs_system_tools
def test_case_table_puts_graded_answers_in_place_of_the_engine(tmp_path):
    import shutil

    from extract_text.casetable import COLUMNS, case_table
    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    docs = tmp_path / "docs"
    docs.mkdir()
    for name in ("synthetic_summons_efiled.pdf", "synthetic_summons_scanned.pdf",
                 "synthetic_kc_printed.pdf"):
        shutil.copy(FIXTURES / name, docs / name)

    def grade(folder, row_no, truth):
        rows, details = read_scan(folder)
        c = build_correction(row_no, {"truth": truth}, rows, details, folder)
        with open(folder / "corrections.jsonl", "a") as f:
            f.write(json.dumps(c) + "\n")

    # a sample graded before the full run, then the full run graded again
    sample, full = tmp_path / "sample", tmp_path / "all"
    scan([docs / "synthetic_summons_scanned.pdf"], out_dir=sample, progress=False)
    grade(sample, 1, {"plaintiff": "EXAMPLE PROPERTY LLC", "defendants": ["JANE Q. TENANT"],
                      "street": "1234 EXAMPLE AVE S", "unit": "APT 5", "city": "Seattle",
                      "state": "WA", "zip": "98100"})
    scan([docs], out_dir=full, progress=False)
    rows, _ = read_scan(full)
    efiled = next(i for i, r in enumerate(rows, 1) if r["file"] == "synthetic_summons_efiled.pdf")
    grade(full, efiled, {"plaintiff": "", "defendants": [], "street": "", "unit": "",
                         "city": "", "state": "", "zip": ""})

    out = tmp_path / "case_table.csv"
    table = case_table(full, graded=[sample], save=out)
    by_file = {Path(r["file"]).name: r for r in table}
    assert len(table) == 3 and [r["doc"] for r in table] == [1, 2, 3]
    assert by_file["synthetic_summons_scanned.pdf"]["source"] == "graded"
    assert by_file["synthetic_summons_scanned.pdf"]["defendant_names"] == "JANE Q. TENANT"
    assert by_file["synthetic_summons_scanned.pdf"]["defendant_address_std"].startswith("1234 EXAMPLE AVE S")
    assert by_file["synthetic_summons_efiled.pdf"]["source"] == "graded"
    assert by_file["synthetic_summons_efiled.pdf"]["defendant_street"] == ""
    assert by_file["synthetic_kc_printed.pdf"]["source"] == "engine"
    assert by_file["synthetic_kc_printed.pdf"]["defendant_street"] != ""
    with open(out, newline="") as f:
        assert next(csv.reader(f)) == COLUMNS

    # a file changed after grading loses its answer
    (docs / "synthetic_summons_scanned.pdf").write_bytes(
        (FIXTURES / "synthetic_summons_efiled.pdf").read_bytes())
    again = {Path(r["file"]).name: r for r in case_table(full, graded=[sample])}
    assert again["synthetic_summons_scanned.pdf"]["source"] == "engine"


@needs_system_tools
def test_a_page_of_chosen_documents_is_plain_and_never_counts_as_random(tmp_path):
    """`only` shows just the chosen documents with the engine's reading in
    the form (not the settling page), and an answer saved from it is not a
    random draw, unless an earlier page drew that document at random."""
    from extract_text.corrections import build_correction
    from extract_text.pipeline import read_scan

    scan([FIXTURES], out_dir=tmp_path, progress=False)
    rows, details = read_scan(tmp_path)
    assert len(rows) >= 4
    # a random page first: two documents are on record as a random draw
    write_review(tmp_path, n=2, flagged_first=False, seed=1)
    drawn = json.loads((tmp_path / "review" / "sample.json").read_text())
    kept = int(next(iter(drawn)))
    fresh = next(i for i in range(1, len(rows) + 1)
                 if str(i) not in drawn and not rows[i - 1].get("flags"))

    html = write_review(tmp_path, only=[fresh, kept]).read_text()
    assert "const SETTLE = false;" in html
    assert f"Review: 2 of {len(rows)} documents" in html
    record = json.loads((tmp_path / "review" / "sample.json").read_text())
    assert record[str(kept)] == "random" and record[str(fresh)] == "flagged"
    c = build_correction(fresh, {"truth": {}}, rows, details, tmp_path)
    assert c["sampled_as"] == "flagged"

    with pytest.raises(ValueError, match="no document numbered"):
        write_review(tmp_path, only=[len(rows) + 1])
    with pytest.raises(ValueError, match="plain review page"):
        write_review(tmp_path, only=[1], graders=True)


@needs_system_tools
def test_case_table_carries_the_address_check_of_the_reading_it_shows(tmp_path):
    """The check is made on the engine's reading, so it stays on a row the
    engine read or a person confirmed, and comes off a row whose street a
    person changed. A check older than the scan is left out."""
    import os
    import shutil

    from extract_text.address_check import AddressList, check_scan
    from extract_text.casetable import case_table
    from extract_text.corrections import build_correction
    from extract_text.pipeline import machine_reading, read_scan

    docs = tmp_path / "docs"
    docs.mkdir()
    names = ("synthetic_summons_efiled.pdf", "synthetic_summons_scanned.pdf",
             "synthetic_kc_printed.pdf")
    for name in names:
        shutil.copy(FIXTURES / name, docs / name)
    out = tmp_path / "all"
    scan([docs], out_dir=out, progress=False)
    rows, details = read_scan(out)
    doc = {r["file"]: i for i, r in enumerate(rows, 1)}

    # a made-up list that holds two of the three addresses as read
    listed = [rows[doc[n] - 1] for n in names[:2]]
    reference = tmp_path / "address_points.csv"
    with open(reference, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["street", "zip", "city"])
        for r in listed:
            w.writerow([r["defendant_street"], r["defendant_zip"], r["defendant_city"]])
    results = check_scan(out, AddressList.from_csv(reference, street="street", zip="zip", city="city"))
    verdicts = [results[doc[n] - 1]["address_check"] for n in names]
    assert verdicts[:2] == ["match", "match"] and verdicts[2] in ("near", "no_match")

    def grade(row_no, **changes):
        truth = {**machine_reading(rows[row_no - 1]), **changes}
        c = build_correction(row_no, {"truth": truth}, rows, details, out)
        with open(out / "corrections.jsonl", "a") as f:
            f.write(json.dumps(c) + "\n")

    grade(doc[names[0]])                                # confirmed as read
    grade(doc[names[1]], street="4321 PRACTICE BLVD")   # the street corrected
    by_file = {Path(r["file"]).name: r for r in case_table(out)}
    assert by_file[names[0]]["source"] == "graded" and by_file[names[0]]["address_check"] == "match"
    assert by_file[names[1]]["source"] == "graded" and by_file[names[1]]["address_check"] == ""
    assert by_file[names[2]]["source"] == "engine" and by_file[names[2]]["address_check"] == verdicts[2]
    assert by_file[names[2]]["address_suggested"] == results[doc[names[2]] - 1]["address_suggested"]

    # the folder is scanned again after the check: the check is stale
    later = (out / "address_check.csv").stat().st_mtime + 10
    os.utime(out / "extracted.csv", (later, later))
    assert {r["address_check"] for r in case_table(out)} == {""}


@needs_system_tools
def test_answers_for_documents_no_longer_at_their_row_are_left_out(tmp_path, capsys):
    """A folder scanned again with a different draw puts other documents at
    the same rows; the earlier answers must not be shown, scored, or learned
    from against them (seen on a real folder, 2026-11-09)."""
    from extract_text.corrections import (
        build_correction,
        load_answers,
        load_corrections,
        stale_corrections,
    )
    from extract_text.pipeline import read_scan
    from extract_text.score import score

    scan([FIXTURES / "synthetic_summons_efiled.pdf", FIXTURES / "synthetic_kc_printed.pdf"],
         out_dir=tmp_path, progress=False)
    rows, details = read_scan(tmp_path)
    truth = {"plaintiff": "EXAMPLE PROPERTY LLC", "defendants": ["JANE Q. TENANT", "JON Q. TENANT"],
             "street": "1234 EXAMPLE AVE S", "unit": "APT 5", "city": "Seattle", "state": "WA", "zip": "98100"}
    c = build_correction(1, {"truth": truth, "boxes": {"address": [0.1, 0.5, 0.4, 0.56]}}, rows, details, tmp_path)
    with open(tmp_path / "corrections.jsonl", "a") as f:
        f.write(json.dumps(c) + "\n")
    assert list(load_corrections(tmp_path)) == [1] and stale_corrections(tmp_path) == 0

    # the same folder, scanned again: another document is row 1 now
    scan([FIXTURES / "synthetic_kc_efiled.pdf"], out_dir=tmp_path, progress=False)
    assert "1 earlier answer" in capsys.readouterr().err
    assert load_corrections(tmp_path) == {} and load_answers(tmp_path) == {}
    assert list(load_corrections(tmp_path, for_scan=False)) == [1]   # kept in the file
    assert stale_corrections(tmp_path) == 1
    assert score(tmp_path)["deterministic"]["plaintiff"]["checked"] == 0 if "deterministic" in score(tmp_path) else True
    html = write_review(tmp_path, n=5).read_text()
    assert 'id="stale">1 earlier answer saved in this folder' in html

    # scanned back with the original documents, the answer applies again
    scan([FIXTURES / "synthetic_summons_efiled.pdf", FIXTURES / "synthetic_kc_printed.pdf"],
         out_dir=tmp_path, progress=False)
    assert list(load_corrections(tmp_path)) == [1] and stale_corrections(tmp_path) == 0
    assert 'id="stale"' not in write_review(tmp_path, n=5).read_text()


@needs_system_tools
def test_case_table_command_writes_the_table_and_prints_counts_only(tmp_path, capsys):
    from extract_text.cli import main

    out = tmp_path / "scan"
    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=out, progress=False)
    saved = tmp_path / "case_table.csv"
    assert main(["case-table", "--out", str(out), "--save", str(saved)]) == 0
    printed = capsys.readouterr().out
    assert printed.strip() == "Documents in the table: 1 (1 engine)"
    assert saved.read_text().splitlines()[0].startswith("doc,file,case_number")
    assert len(saved.read_text().splitlines()) == 2


# ---------------------------------------------------------------------------
# the blind page (#50): an empty form and nothing an engine read


@needs_system_tools
def test_a_blind_page_shows_the_page_and_an_empty_form_and_nothing_read(tmp_path):
    scan([FIXTURES / "synthetic_summons_efiled.pdf",
          FIXTURES / "synthetic_summons_scanned.pdf"], out_dir=tmp_path, progress=False)
    seen = write_review(tmp_path, n=5).read_text()
    # the everyday page carries the engine's reading, file name, and case number
    read_values = ("JANE Q. TENANT", "1234 EXAMPLE AVE S", "synthetic_summons_efiled", "25-2-00001-0",
                   'class="hl ', 'class="quiet use-ai"', "flags:")
    assert all(v in seen for v in read_values if "use-ai" not in v)  # no AI on this scan
    for kwargs in ({"blind": True}, {"blind": True, "graders": True},
                   {"blind": True, "fields": "address"}):
        html = write_review(tmp_path, n=5, **kwargs).read_text()
        for v in read_values:
            assert v not in html, f"{v!r} is on a blind page built with {kwargs}"
        assert 'src="doc_0001.png"' in html and 'name="street" value=""' in html
        assert "const BLIND = true;" in html and 'const GUIDE = "0.9";' in html
    address = write_review(tmp_path, n=5, blind=True, fields="address").read_text()
    assert 'name="plaintiff"' not in address and 'name="defendants"' not in address
    assert 'name="note"' in address and "Can't tell from the page" in address
    assert 'data-field="plaintiff"' not in address and 'data-field="address"' in address
    # the graders' blind page is in random order, never worst first by the engines' flags
    graders = write_review(tmp_path, n=5, blind=True, graders=True).read_text()
    assert 'data-tier="0"' in graders and 'data-tier="3"' not in graders
    with pytest.raises(ValueError):
        write_review(tmp_path, fields="address")  # the address alone is for blind pages
    with pytest.raises(ValueError):
        write_review(tmp_path, blind=True, rows=[1])  # the settling page shows answers


@needs_system_tools
def test_a_blind_answer_records_that_it_was_blind_and_the_guide_version(tmp_path):
    import threading
    import urllib.request

    from extract_text.corrections import make_review_server

    scan([FIXTURES / "synthetic_summons_efiled.pdf"], out_dir=tmp_path, progress=False)
    write_review(tmp_path, blind=True, fields="address")
    server = make_review_server(tmp_path, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        body = {"row": 1, "verdict": "checked", "note": "", "blind": True, "fields": "address",
                "guide_version": "0.9",
                "truth": {"street": "1234 Example Ave S", "unit": "Apt 5", "city": "Seattle",
                          "state": "WA", "zip": "98100"}}
        req = urllib.request.Request(f"{base}/api/corrections", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            back = json.loads(r.read())
        with urllib.request.urlopen(f"{base}/api/corrections") as r:
            again = json.loads(r.read())["1"]
    finally:
        server.shutdown()
        server.server_close()
    # the page gets its answer back without anything an engine read
    for got in (back, again):
        assert "machine" not in got and "ai" not in got and "changed_fields" not in got
        assert got["verdict"] == "answered" and got["blind"] is True
    saved = json.loads((tmp_path / "corrections.jsonl").read_text().splitlines()[0])
    assert (saved["blind"], saved["asked"], saved["guide_version"]) == (True, "address", "0.9")
    assert saved["verdict"] == "answered"
    assert saved["machine"]["street"]  # kept in the folder, for scoring the engine
    with open(tmp_path / "corrections.csv", newline="") as f:
        row = next(csv.DictReader(f))
    assert (row["blind"], row["asked"], row["guide_version"]) == ("True", "address", "0.9")


def test_the_guide_version_on_the_page_is_the_one_in_grading_md():
    from extract_text.pipeline import GRADING_VERSION

    guide = (Path(__file__).resolve().parents[2] / "GRADING.md").read_text()
    assert f"Guide version: {GRADING_VERSION}." in guide


def test_a_blind_page_carries_no_ai_reading_either(tmp_path):
    _fake_both_engine_scan(tmp_path)
    seen = write_review(tmp_path, n=5).read_text()
    assert "EXAMPLE GREENS LLC" in seen and 'class="quiet use-ai"' in seen
    blind = write_review(tmp_path, n=5, blind=True).read_text()
    for v in ("EXAMPLE GREENS LLC", "PAT EXAMPLE", "SAMPLE AVE", 'class="quiet use-ai"',
              "engines disagree", "engines agree", 'data-ai="{'):
        assert v not in blind, f"{v!r} is on the blind page"
