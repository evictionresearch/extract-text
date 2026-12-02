"""Where the engine's addresses went wrong, in counts and masked shapes.

`extract-text misses --out DIR` reads the graded answers in
`DIR/corrections.jsonl` and compares each document's defendant address, as
the scan in `DIR` reads it now, with the grader's. It prints:

1. how many graded addresses are right as printed, the same after
   standardizing (a difference in form only, "ST" against "STREET"), or
   wrong, and of the wrong ones, whether the engine found none, the grader
   said there is none, or both have one and they differ
2. for the documents where both have an address and it differs, which
   parts differ (house number, direction, street name, street type, unit,
   city, ZIP), each document counted in every part, with a difference in
   form only counted apart
3. the reasons graders picked on the review page ("What went wrong with
   the address?"), and the reasons by the engine step that found the
   address (the scan's `defendant_anchor`)
4. the commonest masked shapes of the engine's address beside the
   grader's, for each kind of miss and each part

"Right as printed" ignores case, spacing, periods, and commas; the state
is not compared (the parts list leaves it out). Documents marked "Can't
tell from the page" are counted and left out, as `score` leaves them out.

Every document counts once in the totals, and the documents drawn at
random for the review page are counted again on their own: `review` writes
how each document came to be on the page (`review/sample.json`), each
saved answer keeps it (`sampled_as`), and `score` reads it the same way.
Only the random ones estimate accuracy for the whole scan; flagged and
chosen documents are the hard cases, put first on purpose.

Nothing printed is a name, an address, a case number, a file name, or a
grader's note. Shapes are made by `mask_address`, which writes every
letter as A or a and every digit as 9, keeping as printed only the short
list of address words below (a listed word ahead of a street type word is
masked too, since it may be a street's own name). The notes graders typed
are counted and never printed; `--notes FILE` writes them to a file of
their own, for a person who may read the records.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .corrections import ADDRESS_REASONS, _sha256, load_corrections
from .evaluate import _unit_id
from .pipeline import machine_reading, read_scan
from .standardize import ADDRESS_PARTS, address_parts

#: the address words a masked shape shows as printed; every other word is
#: masked letter by letter. Street type words first
STREET_TYPE_WORDS = frozenset({
    "ST", "STREET", "AVE", "AV", "AVENUE", "RD", "ROAD", "DR", "DRIVE", "LN", "LANE",
    "BLVD", "BOULEVARD", "CT", "COURT", "PL", "PLACE", "WAY", "PKWY", "PARKWAY",
    "HWY", "HIGHWAY", "TER", "TERRACE", "CIR", "CIRCLE", "LOOP", "TRL", "TRAIL", "SQ",
})
DIRECTION_WORDS = frozenset({
    "N", "S", "E", "W", "NE", "NW", "SE", "SW", "NORTH", "SOUTH", "EAST", "WEST",
    "NORTHEAST", "NORTHWEST", "SOUTHEAST", "SOUTHWEST",
})
UNIT_WORDS = frozenset({"APT", "APARTMENT", "UNIT", "STE", "SUITE", "BLDG", "BUILDING", "LOT",
                        "SPACE", "SPC", "TRLR"})
SHOWN_WORDS = STREET_TYPE_WORDS | DIRECTION_WORDS | UNIT_WORDS | {"WA"}
SHAPE_WIDTH = 64

#: the kinds of miss, in the order the report gives them
KINDS = {
    "missed": "the engine returned no address, the grader entered one",
    "extra": "the engine returned an address, the grader said there is none",
    "differ": "both have an address, and they differ",
    "form": "the same after standardizing (a difference in form only)",
}
PART_LABELS = {"house_number": "house number", "direction": "street direction",
               "street_name": "street name", "street_type": "street type",
               "unit": "unit", "city": "city", "zip": "ZIP"}
#: the address finders of the rules engine (`defendant_anchor`), shown by
#: name; a template's own name is not shown, since a person chose it
KNOWN_STEPS = ("to_block", "address_label", "premises_prose", "address_stack",
               "caption_cell", "to_block_text")

_PIECE = re.compile(r"(?P<word>[^\W\d_]+)|(?P<digit>\d)|(?P<other>.)", re.DOTALL)


def mask_address(line, width: int = SHAPE_WIDTH) -> str:
    """The shape of an address line: every letter A or a (case kept), every
    digit 9, punctuation and spacing kept, and only the words of
    `SHOWN_WORDS` as printed. A listed word directly ahead of a street type
    word is masked as well ("COURT ST" is "AAAAA ST"), since it may be the
    street's own name. Long lines are cut."""
    text = " ".join(str(line or "").split())
    pieces = [(m.lastgroup, m.group()) for m in _PIECE.finditer(text)]

    def type_follows(i):
        j = i + 1
        while j < len(pieces) and pieces[j][0] == "other":
            j += 1
        return (j < len(pieces) and pieces[j][0] == "word"
                and pieces[j][1].upper() in STREET_TYPE_WORDS)

    out = []
    for i, (kind, piece) in enumerate(pieces):
        if kind == "word":
            if piece.upper() in SHOWN_WORDS and not type_follows(i):
                out.append(piece)
            else:
                out.append("".join("A" if ch.isupper() else "a" for ch in piece))
        elif kind == "digit":
            out.append("9")
        else:
            out.append(piece)
    shaped = "".join(out)
    return shaped if len(shaped) <= width else shaped[:width - 1] + "…"


def _all_masked(text) -> str:
    """Every letter A or a and every digit 9, with no word shown."""
    return "".join("9" if ch.isdigit() else ("A" if ch.isupper() else "a") if ch.isalpha() else ch
                   for ch in " ".join(str(text or "").split()))


def address_shape(reading: dict, width: int = SHAPE_WIDTH) -> str:
    """The masked shape of an address, built the same way for the engine
    and the grader so their shapes compare. The street and unit go through
    `mask_address`. The city is masked whole, because a city's name can end
    in a listed word ("Sample Way"), and so is a unit that is a lone
    direction letter ("APT E"). The state shows only when it is WA."""
    street = mask_address((reading.get("street") or "").strip(), width=10 ** 6)
    unit = mask_address((reading.get("unit") or "").strip(), width=10 ** 6)
    unit = " ".join(_all_masked(w) if w.upper() in DIRECTION_WORDS else w for w in unit.split())
    state = (reading.get("state") or "").strip()
    state = state if state.upper() == "WA" else _all_masked(state)
    place = " ".join(x for x in (state, _all_masked((reading.get("zip") or "").strip())) if x)
    shaped = ", ".join(x for x in (" ".join(x for x in (street, unit) if x),
                                   _all_masked((reading.get("city") or "").strip()), place) if x)
    return shaped if len(shaped) <= width else shaped[:width - 1] + "…"


def _parts(reading: dict) -> dict:
    p = address_parts(reading.get("street"), reading.get("unit"), reading.get("city"),
                      reading.get("zip"))
    # a unit is the same unit with or without its designator ("#5", "APT 5"),
    # as the head-to-head's strict measure has it
    p["standard"]["unit"] = _unit_id(p["standard"]["unit"])
    return p


def _has_address(parts: dict) -> bool:
    return any(parts["printed"][k] for k in ("house_number", "street_name", "unit", "city", "zip"))


def _step(row: dict) -> str:
    """The engine step that produced the address, by the scan's own tag."""
    if (row.get("method") or "") == "ai":
        return "ai engine"
    tag = (row.get("defendant_anchor") or "").strip()
    if not tag:
        return "(no address)"
    base, _, page = tag.partition("@p")
    base = "template" if base.startswith("template:") else base if base in KNOWN_STEPS else "other"
    return base + (" (a later page)" if page else "")


def _blank_counts() -> dict:
    return {"all": 0, "random": 0}


def tally(out_dir) -> dict:
    """The counts behind the report. Raises LookupError when the folder
    holds no saved answers."""
    out = Path(out_dir)
    latest = load_corrections(out)
    if not latest:
        raise LookupError(f"No graded answers in {out}: corrections.jsonl is missing or empty. "
                          "Grade some with `extract-text review --out DIR --serve` first.")
    rows, details = read_scan(out)
    t = {
        "unreadable": 0, "skipped": 0,
        "graded": _blank_counts(), "right": _blank_counts(),
        "kinds": {k: _blank_counts() for k in KINDS},
        "parts": {p: Counter() for p in ADDRESS_PARTS},   # {"differs": n, "form": n}
        "n_compared": 0,
        "reasons": {}, "reasons_on_right": 0, "steps": {},
        "shapes": {}, "notes": [],
    }
    for row_no, c in sorted(latest.items()):
        if c.get("verdict") == "unreadable":
            t["unreadable"] += 1
            continue
        if not 1 <= row_no <= len(rows):
            t["skipped"] += 1
            continue
        row, detail = rows[row_no - 1], details[row_no - 1]
        if c.get("sha256") and _sha256(Path(detail.get("file", ""))) != c["sha256"]:
            t["skipped"] += 1
            continue
        random_row = c.get("sampled_as") == "random"
        reason = c.get("address_reason", "")
        if c.get("address_note"):
            t["notes"].append((row_no, reason, c["address_note"]))
        engine, grader = machine_reading(row), c.get("truth") or {}
        ep, gp = _parts(engine), _parts(grader)
        same = {p: ep["printed"][p] == gp["printed"][p] for p in ADDRESS_PARTS}
        alike = {p: ep["standard"][p] == gp["standard"][p] for p in ADDRESS_PARTS}
        t["graded"]["all"] += 1
        t["graded"]["random"] += random_row
        if all(same.values()):
            t["right"]["all"] += 1
            t["right"]["random"] += random_row
            t["reasons_on_right"] += bool(reason)
            continue
        e_has, g_has = _has_address(ep), _has_address(gp)
        if not e_has:
            kind = "missed"
        elif not g_has:
            kind = "extra"
        else:
            kind = "form" if all(alike.values()) else "differ"
        t["kinds"][kind]["all"] += 1
        t["kinds"][kind]["random"] += random_row
        pair = (address_shape(engine), address_shape(grader))
        t["shapes"].setdefault(kind, Counter())[pair] += 1
        if kind in ("differ", "form"):
            t["n_compared"] += 1
            for p in ADDRESS_PARTS:
                if same[p]:
                    continue
                how = "form" if alike[p] else "differs"
                t["parts"][p][how] += 1
                if how == "differs":
                    t["shapes"].setdefault(p, Counter())[pair] += 1
        code = reason or "(none given)"
        t["reasons"].setdefault(code, Counter())[kind] += 1
        t["steps"].setdefault(_step(row), Counter())[code] += 1
    return t


def _shape_block(lines: list, title: str, shapes: Counter, top: int) -> None:
    total = sum(shapes.values())
    lines.append(f"  {title} ({total} document{'s' if total != 1 else ''}, "
                 f"{len(shapes)} shape{'s' if len(shapes) != 1 else ''}"
                 + (f", the {top} commonest" if len(shapes) > top else "") + ")")
    for (engine, grader), n in shapes.most_common(top):
        lines.append(f"    {n:>4}  engine  {engine or '(none)'}")
        lines.append(f"          grader  {grader or '(none)'}")


def report(out_dir, top: int = 15, notes=None) -> str:
    """The printed report. With `notes`, the graders' notes on the address
    are written to that file, one per line (the document number, the reason
    code, the note), and never into the report."""
    t = tally(out_dir)
    g, r = t["graded"], t["right"]

    def row(label, counts):
        return f"  {label:<46}{counts['all']:>6}  [{counts['random']:>4}]"

    wrong = {"all": sum(k["all"] for k in (t["kinds"]["missed"], t["kinds"]["extra"],
                                            t["kinds"]["differ"])),
             "random": sum(k["random"] for k in (t["kinds"]["missed"], t["kinds"]["extra"],
                                                  t["kinds"]["differ"]))}
    lines = ["The defendant's address, the engine's reading against the graders' answers.",
             "Counts of documents; the documents drawn at random for the review page alone in "
             "brackets.",
             "Only the bracketed counts estimate accuracy for the whole scan.",
             "",
             row("graded", g),
             row("right as printed", r),
             row("same after standardizing (form only)", t["kinds"]["form"]),
             row("wrong", wrong),
             row("  the engine returned none, the grader one", t["kinds"]["missed"]),
             row("  the engine returned one, the grader none", t["kinds"]["extra"]),
             row("  both have one, and they differ", t["kinds"]["differ"])]
    if t["unreadable"]:
        lines.append(f"  {t['unreadable']} more marked \"Can't tell from the page\", left out.")
    if t["skipped"]:
        lines.append(f"  {t['skipped']} more left out: the document at that row has changed "
                     "since the answer was saved.")

    lines += ["", f"Parts that differ, on the {t['n_compared']} documents where both have an "
                  "address and it is not right as printed",
              "(each document counted in every part that differs)",
              f"  {'':<18}{'differs':>8}  {'same after standardizing':>24}"]
    for p in ADDRESS_PARTS:
        c = t["parts"][p]
        lines.append(f"  {PART_LABELS[p]:<18}{c['differs']:>8}  {c['form']:>24}")

    lines += ["", "What went wrong, as the graders said (documents not right as printed)"]
    if not t["reasons"]:
        lines.append("  nothing to count: every graded address is right as printed")
    else:
        kinds = ("missed", "extra", "differ", "form")
        lines.append(f"  {'':<14}{'all':>5}{'missed':>7}{'extra':>7}{'differ':>8}{'form':>6}")
        order = [*ADDRESS_REASONS, "(none given)"]
        for code in sorted(t["reasons"], key=order.index):
            c = t["reasons"][code]
            lines.append(f"  {code:<14}{sum(c.values()):>5}" + "".join(
                f"{c[k]:>{w}}" for k, w in zip(kinds, (7, 7, 8, 6))))
        lines.append("  (missed: the engine returned no address; extra: the grader said there "
                     "is none; form: a difference in form only)")
        lines += [f"  {code:<14}{label}" for code, label in ADDRESS_REASONS.items()
                  if code in t["reasons"]]
        if t["reasons_on_right"]:
            lines.append(f"  {t['reasons_on_right']} reason(s) were given on addresses counted "
                         "right as printed, and are not counted above.")
        lines += ["", "What went wrong, by the engine step that found the address"]
        for step, c in sorted(t["steps"].items(), key=lambda sc: -sum(sc[1].values())):
            lines.append(f"  {step:<28}{sum(c.values()):>4}:  "
                         + ", ".join(f"{n} {code}" for code, n in c.most_common()))

    n_notes = len(t["notes"])
    lines += ["", f"Notes graders typed about the address: {n_notes}. They are never printed here"
                  + ("; written to the file given with --notes." if notes and n_notes else
                     "; give --notes FILE to write them to a file of your own." if n_notes else ".")]

    if t["shapes"]:
        lines += ["", "Masked shapes, the engine's address line over the grader's (letters A/a, "
                      "digits 9;", "only street types, directions, unit words, and WA as printed)"]
        for kind in ("missed", "extra", "differ", "form"):
            if kind in t["shapes"]:
                _shape_block(lines, KINDS[kind], t["shapes"][kind], top)
        for p in ADDRESS_PARTS:
            if p in t["shapes"]:
                _shape_block(lines, f"{PART_LABELS[p]} differs", t["shapes"][p], top)

    if notes:
        path = Path(notes).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            for row_no, reason, note in t["notes"]:
                f.write(f"{row_no}\t{reason or '-'}\t{' '.join(note.split())}\n")
    return "\n".join(lines)
