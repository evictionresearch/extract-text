"""Human corrections from the review page, saved beside the scan.

`extract-text review --out DIR --serve` builds the review page and serves it
from this computer only (127.0.0.1, never the network). Each Save on the page
appends one line to `DIR/corrections.jsonl` and rewrites `DIR/corrections.csv`
with the latest answer per document.

A correction is a labeled example, and the file is built to be used as one:

- `truth` is what the reviewer says the page prints (plaintiff, defendants,
  the defendant's address in parts, and the plaintiff attorney's names,
  firm, and address). Answers saved before 2026-10-07 have no attorney
  fields, and nothing scores the attorney block on them.
- `machine` is what the main columns said, and `ai` what the AI engine said
  in a both-engine run, each with the fields where it differs from the truth
  (`changed_fields`, `ai.changed_fields`), so either engine can be scored
- `used_ai_fill` says the reviewer started from the AI engine's reading
  (the page's "Use AI engine's reading" button) before saving
- `verdict` is `confirmed` (nothing changed), `corrected` (with the fields
  in `changed_fields`), or `unreadable` (the page does not settle it); a
  blind answer is `answered` or `unreadable`
- `sampled_as` records whether the document was shown because it was
  flagged or drawn at random. Only the random ones estimate accuracy for a
  whole corpus; the flagged ones are the hard cases, which is what a rule fix
  or a model evaluation needs most.
- `sha256` identifies the document itself, so a label survives the file
  being moved or renamed.
- `blind` says the answer was typed into an empty form on a page that
  showed nothing an engine read (from 2026-11-20); only blind answers give
  a fair accuracy figure. `asked` is "address" when the form held the
  defendant's address alone, and the other fields are then empty because
  nobody was asked, not because the page lacks them. `guide_version` is
  the version of GRADING.md the page was built with.
- `address_reason` and `address_note` (from 2026-11-30, present only when
  given) say why the engine got the defendant's address wrong: one code
  from `ADDRESS_REASONS`, and a few words of the grader's own. The page
  offers them only when the address differs from the engine's reading.
  The note is meant to describe a pattern, never to hold a value, but it
  is typed by a person, so nothing prints it; `extract-text misses
  --notes FILE` writes the notes to a file of their own.

The file holds whatever the documents hold, names and addresses included.
It lives in the scan directory, which must be governed storage.
"""

from __future__ import annotations

import csv
import datetime as _dt
import getpass
import hashlib
import json
import re
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .pipeline import ai_reading, machine_reading, page_image_path, read_scan

TRUTH_FIELDS = ("plaintiff", "street", "unit", "city", "state", "zip")
# the plaintiff attorney's block, added 2026-10-07; older answers lack it
ATTORNEY_FIELDS = ("attorney_firm", "attorney_address")
MAX_BODY = 64 * 1024
DOCUMENT_TYPES = {".pdf": "application/pdf", ".tif": "image/tiff", ".tiff": "image/tiff"}
MAX_FIELD = 300
# a caption can name a dozen plaintiffs; at MAX_FIELD the list was cut short
MAX_PLAINTIFF = 3000

#: why the engine got the defendant's address wrong, as the review page
#: offers it: a short stable code (what is saved) and its label (what the
#: grader reads). One pick per document. The codes are stored, counted,
#: and printed by `extract-text misses`; change a label freely, never a code
ADDRESS_REASONS = {
    "wrong_party": "It read the attorney's or the landlord's address",
    "wrong_other": "It read another address on the page",
    "not_read": "The address is on the page where the engine did not read it "
                "(a label, a sentence, a table, another page)",
    "hard_scan": "The scan is hard to read here (faint, skewed, stamped over, handwritten)",
    "odd_form": "The address is printed in an unusual way "
                "(split across lines, unit apart, abbreviations)",
    "no_address": "This document has no address for the defendant",
    "other": "Something else",
}

CSV_COLUMNS = [
    "row", "file", "sha256", "sampled_as", "verdict", "changed_fields",
    "plaintiff", "defendants", "street", "unit", "city", "state", "zip",
    "attorneys", "attorney_firm", "attorney_address", "note",
    "machine_method", "machine_plaintiff", "machine_defendants", "machine_street",
    "machine_unit", "machine_city", "machine_state", "machine_zip",
    "machine_attorneys", "machine_attorney_firm", "machine_attorney_address",
    "ai_plaintiff", "ai_defendant_names", "ai_defendant_address",
    "ai_attorneys", "ai_attorney_firm", "ai_attorney_address", "ai_changed_fields",
    "used_ai_fill", "flags", "reviewer", "reviewer_email", "saved_at",
    "blind", "asked", "guide_version",
    # added 2026-11-30 at the end, so a reader that looks columns up by name
    # or by their old positions is unaffected
    "address_reason", "address_note",
]


def _same(a: str, b: str) -> bool:
    squash = lambda s: re.sub(r"\s+", " ", (s or "").strip()).casefold()
    return squash(a) == squash(b)


def _text(value, limit=MAX_FIELD) -> str:
    return str(value or "").strip()[:limit]


def _sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _names_differ(given: list, read: list) -> bool:
    return [n.casefold() for n in given] != [n.casefold() for n in read]


def _changed(truth: dict, reading: dict) -> list:
    """The fields where a reading differs from the reviewer's answer."""
    changed = [k for k in TRUTH_FIELDS if not _same(truth[k], reading.get(k, ""))]
    if _names_differ(truth["defendants"], reading.get("defendants", [])):
        changed.insert(1, "defendants")
    if "attorneys" in truth and "attorney_firm" not in truth:
        # one box for attorneys and firm (from round 2): the reading's names
        # and firm together, in any order; the AI engine reads only the
        # firm, which is right when it is one of the lines
        firm = reading.get("attorney_firm", "")
        if "attorneys" in reading:
            lines = [*reading["attorneys"], firm]
            if sorted(n.casefold() for n in truth["attorneys"]) != sorted(
                    n.casefold() for n in lines if n.strip()):
                changed.append("attorneys")
        elif (firm or truth["attorneys"]) and firm.casefold() not in {
                n.casefold() for n in truth["attorneys"]}:
            changed.append("attorney_firm")
        if not _same(truth["attorney_address"], reading.get("attorney_address", "")):
            changed.append("attorney_address")
    elif "attorneys" in truth:
        # the AI engine does not read attorney names, so it is not wrong on them
        if ("attorneys" in reading
                and _names_differ(truth["attorneys"], reading["attorneys"])):
            changed.append("attorneys")
        changed += [k for k in ATTORNEY_FIELDS if not _same(truth[k], reading.get(k, ""))]
    return changed


def _sampled_as(out: Path, row_no: int, row: dict) -> str:
    """How the review page came to show this row: `random` for a random
    draw, `flagged` for the flagged-first pile. Read from the page's own
    sample record; a page built before that record existed falls back to
    the row's flags."""
    try:
        drawn = json.loads((out / "review" / "sample.json").read_text())
        return drawn[str(row_no)]
    except (OSError, ValueError, KeyError):
        return "flagged" if row.get("flags") else "random"


def _bare(name: str) -> str:
    """A name without the comma or semicolon a caption puts after it; a
    period that ends an abbreviation ("Inc.") stays."""
    return re.sub(r"[\s,;]+$", "", name)


def _name_list(given: dict, key: str) -> list:
    names = given.get(key) or []
    if not isinstance(names, list):
        raise ValueError(f"{key} must be a list")
    return [_bare(_text(n)) for n in names if _bare(_text(n))][:20]


BOX_FIELDS = ("plaintiff", "defendants", "address", "attorney", "case")
# boxes a field may carry: an attorney block repeats on every page's footer,
# a long caption lists defendants over two columns; more than this is a slip
MAX_BOXES = 8


def _box4(box):
    try:
        x0, y0, x1, y1 = (float(v) for v in box)
    except (TypeError, ValueError):
        return None
    if 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1:
        return [round(v, 4) for v in (x0, y0, x1, y1)]
    return None


def _boxes(given) -> dict:
    """The boxes a reviewer drew or moved on the page images, checked: for
    each field a list of {"page": N, "box": [x0, y0, x1, y1]}, the box as
    fractions of that page from the top left, or None for "not in this
    document". A bare box (answers saved before 2026-11-10) is one box on
    page 1. Anything malformed is dropped, not guessed at."""
    out = {}
    if not isinstance(given, dict):
        return out
    for field, value in given.items():
        if field not in BOX_FIELDS:
            continue
        if value is None:
            out[field] = None
            continue
        items = value
        if (isinstance(value, (list, tuple)) and len(value) == 4
                and not any(isinstance(v, (dict, list, tuple)) for v in value)):
            items = [{"page": 1, "box": value}]
        if not isinstance(items, (list, tuple)):
            continue
        boxes = []
        for item in items[:MAX_BOXES]:
            if isinstance(item, (list, tuple)):
                item = {"page": 1, "box": item}
            if not isinstance(item, dict):
                continue
            try:
                page = int(item.get("page", 1))
            except (TypeError, ValueError):
                continue
            box = _box4(item.get("box"))
            if box is not None and page >= 1:
                boxes.append({"page": page, "box": box})
        if boxes:
            out[field] = boxes
    return out


def box_list(value) -> list:
    """A saved field's boxes as [(page, box), ...], whichever form they were
    saved in; an empty list for None or anything else."""
    if not value:
        return []
    if isinstance(value, (list, tuple)) and len(value) == 4 and not isinstance(value[0], (dict, list, tuple)):
        value = [{"page": 1, "box": value}]
    out = []
    for item in value:
        if isinstance(item, dict) and _box4(item.get("box")) is not None:
            out.append((int(item.get("page", 1)), [float(v) for v in item["box"]]))
    return out


def build_correction(row_no: int, body: dict, rows: list, details: list,
                     out_dir=None) -> dict:
    """One saved correction, assembled from the reviewer's answer and the
    scan's own record of that document. Only the answer comes from the page;
    the file, the machine's reading, and the flags come from the scan."""
    row, detail = rows[row_no - 1], details[row_no - 1]
    given = body.get("truth") or {}
    truth = {k: _text(given.get(k)) for k in TRUTH_FIELDS}
    truth["plaintiff"] = "; ".join(
        p for p in (_bare(part.strip()) for part in
                    _text(given.get("plaintiff"), MAX_PLAINTIFF).split(";")) if p)
    truth["defendants"] = _name_list(given, "defendants")
    # a page built before the attorney boxes sends none of them, and its
    # answer then says nothing about the attorney block. A page from round 2
    # on sends no firm: its attorney box holds attorneys and firm together,
    # one per line, and the answer has no attorney_firm
    if "attorneys" in given or any(k in given for k in ATTORNEY_FIELDS):
        truth["attorneys"] = _name_list(given, "attorneys")
        truth.update({k: _text(given.get(k)) for k in ATTORNEY_FIELDS if k in given})
        truth.setdefault("attorney_address", "")

    machine = machine_reading(row)
    changed = _changed(truth, machine)
    if body.get("verdict") == "unreadable":
        verdict = "unreadable"
    elif body.get("blind"):
        # the form started empty, so nothing was confirmed or corrected;
        # `changed_fields` still says where the engine differs from the answer
        verdict = "answered"
    else:
        verdict = "corrected" if changed else "confirmed"

    ai = ai_reading(detail)
    if ai is not None:
        ai = {**ai, "backend": row.get("ai_backend", ""),
              "defendant_address": row.get("ai_defendant_address", ""),
              "changed_fields": _changed(truth, ai)}
    src = Path(detail.get("file", ""))
    return {
        "row": row_no,
        "file": str(src),
        "sha256": _sha256(src),
        "sampled_as": _sampled_as(Path(out_dir or "."), row_no, row),
        "verdict": verdict,
        "changed_fields": changed,
        "truth": truth,
        "note": _text(body.get("note")),
        # the reviewer filled the form from the AI engine before saving. The
        # answer is still the reviewer's, but scoring the AI engine on rows
        # where its own reading was the starting point flatters it, so the
        # record keeps the difference
        "used_ai_fill": bool(body.get("used_ai_fill")),
        "machine": {"method": row.get("method", ""), **machine},
        "ai": ai,
        "flags": row.get("flags", ""),
        # the graders' page sends a name and email with every save; a lone
        # reviewer on the plain page is recorded by their login name
        "reviewer": _text(body.get("reviewer")) or getpass.getuser(),
        "reviewer_email": _text(body.get("reviewer_email")),
        "saved_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        # graded blind: an empty form, and no engine reading on the page. A
        # page built before 2026-11-20 sends no guide version
        "blind": bool(body.get("blind")),
        "asked": "address" if body.get("fields") == "address" else "all",
        "guide_version": _text(body.get("guide_version"), 40),
        # saved on the settling page, where graders disagreed; that page
        # shows such a document as done and every other one as still open
        **({"settled": True} if body.get("settled") else {}),
        # where on the pages the reviewer says a value is, for the fields
        # whose boxes they drew, moved, or removed; the engine's own boxes
        # are in the scan's evidence
        **({"boxes": boxes} if (boxes := _boxes(body.get("boxes"))) else {}),
        # why the engine got the address wrong, when the grader said; a code
        # the page does not offer is dropped, not kept as free text
        **({"address_reason": reason} if (reason := _text(body.get("address_reason"), 40))
           in ADDRESS_REASONS else {}),
        **({"address_note": note} if (note := _text(body.get("address_note"))) else {}),
    }


def import_answers(out_dir, path) -> tuple[Path, int]:
    """Turn the answers a grader downloaded from the graders' page, opened
    as a plain file, into corrections_NAME.jsonl in the scan folder: the
    same records the server would have saved, built from the scan's own
    record of each document, with the time the grader pressed Save. NAME is
    the downloaded file's name after "answers_". Returns the file written
    and how many answers it holds.

    Each answer carries the name of the scan folder its page was built
    from, so answers from one folder's page cannot land in another's."""
    out = Path(out_dir)
    rows, details = read_scan(out)
    page = out.resolve().name
    built = []
    with open(path) as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            body = json.loads(line)
            if body.get("page") != page:
                raise ValueError(f"{Path(path).name} line {n} was saved on the page of "
                                 f"{body.get('page')!r}, not of {page!r}")
            row_no = int(body.get("row"))
            if not 1 <= row_no <= len(rows):
                raise ValueError(f"{Path(path).name} line {n}: no document numbered {row_no}")
            correction = build_correction(row_no, body, rows, details, out)
            if body.get("saved_at"):
                correction["saved_at"] = _text(body["saved_at"])
            built.append(correction)
    name = Path(path).stem
    name = name[len("answers_"):] if name.startswith("answers_") else name
    dest = out / f"corrections_{name}.jsonl"
    with open(dest, "w") as f:
        for c in built:
            f.write(json.dumps(c) + "\n")
    return dest, len(built)


def scan_files(out_dir):
    """The scan's documents by row, from extracted.jsonl; None when the
    folder holds no scan."""
    path = Path(out_dir) / "extracted.jsonl"
    if not path.exists():
        return None
    files = []
    with open(path) as f:
        for line in f:
            if line.strip():
                files.append(str(Path(json.loads(line).get("file", ""))))
    return files


def belongs(c: dict, files) -> bool:
    """Whether a saved answer is for the document now at its row.

    An answer is keyed by row number, and a folder re-scanned with a
    different draw puts a different document at that row; the answer would
    then be shown, scored, and learned from against the wrong document (it
    was, on 2026-11-09). Each answer records the document's path, so one
    whose path is not the row's is left out everywhere. An answer with no
    path, or a folder with no scan, is taken on trust."""
    if files is None or not c.get("file"):
        return True
    row = c.get("row")
    return isinstance(row, int) and 1 <= row <= len(files) and str(Path(c["file"])) == files[row - 1]


def _read_answers(out_dir):
    path = Path(out_dir) / "corrections.jsonl"
    if path.exists():
        with open(path) as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def load_corrections(out_dir, for_scan: bool = True) -> dict:
    """The latest saved correction for each row, keyed by row number. With
    `for_scan` (the default) only answers for the documents now in the scan
    (see `belongs`); without it, every answer the file holds."""
    latest = {}
    for c in _read_answers(out_dir):
        latest[c["row"]] = c
    if for_scan:
        files = scan_files(out_dir)
        latest = {row: c for row, c in latest.items() if belongs(c, files)}
    return latest


def stale_corrections(out_dir) -> int:
    """How many rows' latest answers are for documents no longer at that
    row of the scan: kept in corrections.jsonl, shown and scored nowhere."""
    files = scan_files(out_dir)
    latest = load_corrections(out_dir, for_scan=False)
    return sum(1 for c in latest.values() if not belongs(c, files))


def load_answers(out_dir) -> dict:
    """Every grader's latest answer for each row: {row: {reviewer: correction}}.
    Unlike load_corrections, a second grader does not replace the first.
    Answers for documents no longer at their row are left out, as above."""
    files = scan_files(out_dir)
    answers = {}
    for c in _read_answers(out_dir):
        if belongs(c, files):
            answers.setdefault(c["row"], {})[c.get("reviewer", "")] = c
    return answers


def write_corrections_csv(out_dir) -> Path:
    """Flatten the latest correction per row into corrections.csv."""
    out = Path(out_dir)
    path = out / "corrections.csv"
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        w.writeheader()
        for _, c in sorted(load_corrections(out).items()):
            t, m, ai = c["truth"], c["machine"], c.get("ai") or {}
            w.writerow({
                "row": c["row"], "file": c["file"], "sha256": c["sha256"],
                "sampled_as": c["sampled_as"], "verdict": c["verdict"],
                "changed_fields": ";".join(c["changed_fields"]),
                **{k: t[k] for k in TRUTH_FIELDS},
                "defendants": "; ".join(t["defendants"]),
                "attorneys": "; ".join(t.get("attorneys", [])),
                **{k: t.get(k, "") for k in ATTORNEY_FIELDS},
                "note": c["note"],
                "machine_method": m.get("method", ""),
                **{f"machine_{k}": m[k] for k in TRUTH_FIELDS},
                "machine_defendants": "; ".join(m["defendants"]),
                "machine_attorneys": "; ".join(m.get("attorneys", [])),
                **{f"machine_{k}": m.get(k, "") for k in ATTORNEY_FIELDS},
                "ai_plaintiff": ai.get("plaintiff", ""),
                # records saved before 2026-09-30's AI fill carry names as one string
                "ai_defendant_names": (
                    "; ".join(ai["defendants"]) if "defendants" in ai
                    else ai.get("defendant_names", "")),
                "ai_defendant_address": ai.get("defendant_address", ""),
                "ai_attorneys": "; ".join(ai.get("attorneys", [])),
                **{f"ai_{k}": ai.get(k, "") for k in ATTORNEY_FIELDS},
                "ai_changed_fields": ";".join(ai.get("changed_fields", [])),
                "used_ai_fill": c.get("used_ai_fill", False),
                "flags": c["flags"], "reviewer": c["reviewer"],
                "reviewer_email": c.get("reviewer_email", ""), "saved_at": c["saved_at"],
                "blind": c.get("blind", False), "asked": c.get("asked", "all"),
                "guide_version": c.get("guide_version", ""),
                "address_reason": c.get("address_reason", ""),
                "address_note": c.get("address_note", ""),
            })
    return path


def _for_page(c: dict) -> dict:
    """A saved answer as the review page gets it back. A blind answer goes
    back without the engines' readings or the fields they got wrong: the
    page shows neither, and a blind page should not hold them at all."""
    if not c.get("blind"):
        return c
    return {k: v for k, v in c.items() if k not in ("machine", "ai", "changed_fields", "verdict")} | {
        "verdict": "unreadable" if c.get("verdict") == "unreadable" else "answered"}


def make_review_server(out_dir, port=8765):
    """A server for the review folder, plus /api/corrections for saving,
    /doc/N for opening document N in full, and /page/N/P for an image of
    page P of document N, rendered on first request and kept in the review
    folder, so a reviewer can look at and draw on any page.

    Bound to 127.0.0.1, so nothing is reachable from another machine. It
    serves the review folder (page images and the page) and the scanned
    documents by row number, never the scan tables beside them."""
    from .documents import render_page

    out = Path(out_dir)
    rev = out / "review"
    rows, details = read_scan(out)
    lock = threading.Lock()
    render_lock = threading.Lock()

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(rev), **kwargs)

        def log_message(self, *args):
            pass  # request lines would scroll the terminal with page-image names

        def _json(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _refuse(self, status, message):
            data = message.encode()
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/corrections":
                with lock:
                    saved = load_corrections(out)
                return self._json(200, {str(k): _for_page(v) for k, v in saved.items()})
            if path == "/api/answers":
                with lock:
                    every = load_answers(out)
                # `settled` marks an answer saved on the settling page, which
                # that page leaves out of the graders' columns. A grader's
                # reason and note for the address go with the answer, so
                # keeping it keeps them
                return self._json(200, {str(k): {who: {"truth": c["truth"], "verdict": c["verdict"],
                                                       "settled": bool(c.get("settled")),
                                                       **{key: c[key] for key in
                                                          ("address_reason", "address_note")
                                                          if c.get(key)}}
                                                 for who, c in v.items()}
                                        for k, v in every.items()})
            if path.startswith("/doc/"):
                return self._document(path[len("/doc/"):])
            if path.startswith("/page/"):
                return self._page_image(path[len("/page/"):])
            return super().do_GET()

        def _page_image(self, spec):
            # page P of document N as a PNG, rendered the first time it is
            # asked for; looked up by row number, never by path
            number, _, page = spec.partition("/")
            if not (number.isdigit() and page.isdigit()) or not 1 <= int(number) <= len(rows):
                return self._refuse(404, "no such document")
            n, p = int(number), int(page)
            try:
                n_pages = int(rows[n - 1].get("n_pages") or 1)
            except ValueError:
                n_pages = 1
            if not 1 <= p <= n_pages:
                return self._refuse(404, "no such page")
            png = page_image_path(rev, n, p)
            with render_lock:
                if not png.is_file():
                    src = Path(details[n - 1].get("file", ""))
                    if not src.is_file() or render_page(src, page=p, dpi=150, out_path=png) is None:
                        return self._refuse(404, "page not available")
            data = png.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _document(self, number):
            # the original file, all pages, for the browser's own viewer.
            # Looked up by row number from the scan's record, so the page
            # can only ask for documents the scan read, never a path.
            if not number.isdigit() or not 1 <= int(number) <= len(rows):
                return self._refuse(404, "no such document")
            src = Path(details[int(number) - 1].get("file", ""))
            kind = DOCUMENT_TYPES.get(src.suffix.lower())
            if not kind or not src.is_file():
                return self._refuse(404, "document not available")
            data = src.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Disposition", "inline")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path.split("?")[0] != "/api/corrections":
                return self._refuse(404, "not found")
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MAX_BODY:
                return self._refuse(413, "empty or too large")
            try:
                body = json.loads(self.rfile.read(length))
                row_no = int(body.get("row"))
                if not 1 <= row_no <= len(rows):
                    raise ValueError(f"no document numbered {row_no}")
                correction = build_correction(row_no, body, rows, details, out)
            except (ValueError, TypeError, AttributeError) as e:
                return self._refuse(400, f"bad correction: {e}")
            with lock:
                # a later answer to a document keeps the draw it came from: a
                # settling page or a re-built page must not turn a random draw
                # into a flagged one, or the reverse
                earlier = load_corrections(out).get(row_no)
                if earlier:
                    correction["sampled_as"] = earlier["sampled_as"]
                with open(out / "corrections.jsonl", "a") as f:
                    f.write(json.dumps(correction) + "\n")
                write_corrections_csv(out)
            return self._json(200, _for_page(correction))

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve_review(out_dir, port=8765, open_browser=True, quiet=False, on_ready=None):
    """Serve the review page until Ctrl-C, saving corrections as they come.

    `on_ready(url)` is called once the server is listening, before it starts
    serving; with `quiet` the function prints nothing, so a caller such as
    the R package can say what to press in its own console."""
    import sys
    import webbrowser

    try:
        server = make_review_server(out_dir, port)
    except OSError:
        server = make_review_server(out_dir, 0)  # port taken; any free one
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    if not quiet:
        print(f"Review page: {url}\nCorrections save to {Path(out_dir) / 'corrections.jsonl'}"
              "\nPress Ctrl-C here when finished.", file=sys.stderr)
    try:
        if on_ready is not None:
            on_ready(url)
        if open_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    saved = load_corrections(out_dir)
    if not quiet:
        print(f"\n{len(saved)} documents reviewed so far, in corrections.csv.", file=sys.stderr)
