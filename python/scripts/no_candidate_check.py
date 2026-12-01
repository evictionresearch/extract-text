"""Why the rules built no address candidate from a street the page holds.

`head_to_head.py loss` sorts each street the rules lose into four groups.
In one of them, "in the text, no candidate", the typed street is in the
page text the engine read and no address candidate was built from it. This
script says why, for every document in that group, by walking the line
that holds the street through the stages the engine's candidate builder
(`extract_text.deterministic.summons`) puts it through, and naming the
first stage that turned it away.

    python scripts/no_candidate_check.py --truth TRUTH.csv --out OUT --part dev --n 0 \\
                                         [--top 15] [--save REPORT.txt]

It takes the arguments of `head_to_head.py loss` and, like `loss
--shapes`, reads the dev part only. Each document is read the way `loss`
reads it (the rules engine through the head-to-head's cache), so a run
takes about as long as `loss`.

What it prints, in counts:

1. the gate that turned the street line away, one per document, with how
   many of those documents the saved `ai` reading has right; then each
   anchor's own gate, every document counted once per anchor
2. where the line sits: the page, whether the anchors scanned that page,
   the band of the page, and where it sits against the address the engine
   chose and against the "TO:" label
3. masked shapes of the line and of the two lines above and below it,
   letters as A or a and digits as 9. A word is shown as printed only when
   it is in FORM_WORDS below, a fixed list of court-form words written
   from the engine's own anchor patterns, never taken from a document, and
   is not directly ahead of a street type word, where it may be a street's
   own name ("COUNTY ST"; masked since 2026-11-30)

OUT is the head-to-head's folder in governed storage. Nothing printed is a
name, an address, a case number, or a file name.

What is exact and what is approximate. The page gate, the premises gate,
and the caption gate call the engine's own functions. The "TO:" block and
the address stack are walked by copies of `extract_defendant_block` and
`extract_defendant_stack` that record where they stop; a test holds each
copy to the engine's result on made-up pages, and a document where the
copy builds a candidate the engine did not is counted apart, not hidden.
Which line holds the street is found by text: the first line that holds
the typed street and that the address parser can read is used, so when a
street is printed twice the line chosen may not be the one the reviewer
would pick. The parser's sub-reasons (no type word, type word too far)
are read from the line's words and are a description, not the parser's
own branch.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import head_to_head as h2h  # noqa: E402

from extract_text import evaluate as ev  # noqa: E402
from extract_text import standardize  # noqa: E402
from extract_text.deterministic import summons as rules  # noqa: E402
from extract_text.similarity import norm  # noqa: E402

GROUP = "in the text, no candidate"
SHAPE_WIDTH = 64

#: words shown as printed in the masked shapes. Written from the engine's
#: anchor patterns (TO_ANCHOR_RE, ADDRESS_LABEL_RE, PREMISES_RE,
#: OCCUPANT_NOISE_RE, PLAINTIFF_SIDE_RE, the street-type, direction, and
#: unit vocabularies) and the ordinary words of a summons form. It holds no
#: word that is a common surname or a street's name: no spelled-out
#: direction (WEST), no state name (WASHINGTON), no county (KING), and no
#: type word that is also a surname (LANE, WAY, COURT, PLACE).
FORM_WORDS = frozenset("""
TO THE DEFENDANT DEFENDANTS TENANT TENANTS RESIDENT RESIDENTS OCCUPANT OCCUPANTS
ALL OTHER OTHERS AND OR OF AT IN FOR ON A AN BY IS YOU YOUR ARE
PREMISES LOCATED SITUATED ADDRESS RESIDING
PLAINTIFF PLAINTIFFS ATTORNEY ATTORNEYS VS SUMMONS NOTICE UNLAWFUL DETAINER EVICTION
RESIDENTIAL SUPERIOR COUNTY STATE CASE NO SO DOES ET AL LLC INC
ST STREET AVE AVENUE RD ROAD DR DRIVE BLVD CT PL PKWY HWY CIR TER LN
NE NW SE SW APT APARTMENT UNIT STE SUITE BLDG LOT SPACE TRLR WA
""".split())

# gates, in the order the engine works. Each is printed as it stands here.
PAGE_SKIPPED = "page not scanned: an earlier page already gave a complete address"
P_NO_HOUSE = "parser: no house number on the line"
P_STOPWORD = "parser: every street on the line starts with a word the parser skips"
P_NO_TYPE = "parser: no street type word the engine knows, and no city line to confirm one without"
P_TOO_FAR = "parser: the type word sits more than five words after the house number"
P_OTHER_SHAPE = "parser: a number and a type word, but the street pattern refuses the line"
P_OTHER = "parser: reads another street from the line"
NO_LABEL = "no TO: or ADDRESS: label on the page"
LABEL_REFUSED = "a TO: label refused (90 characters or longer, or outside the 0.15 to 0.85 band)"
T_BELOW = "TO: block: the line sits above the label"
T_GAP = "TO: block: the block stopped at a gap before the line"
T_PROSE = "TO: block: the block stopped at notice prose before the line"
T_LIMIT = "TO: block: the line is past the block's nine-line limit"
T_CUT = "TO: block: the block ended at a labeled line holding a whole address, before the line"
T_VETO = "TO: block: the block holds attorney words and is skipped"
T_NAMES = "TO: block: the line was taken as a name line"
T_FIRST = "TO: block: an earlier labeled block on the page gave an address first"
T_OTHER = "TO: block: the block reads another street"
T_NONE = "TO: block: the block's address part does not parse"
T_DEFERRED = "TO: block: read only without a type word, and outranked on the page"
K_BAND = "stack: the line is outside the body band (y 0.22 to 0.72, x below 0.60)"
K_LONG = "stack: the line is longer than 70 characters"
K_SHAPE = "stack: the line is not street-shaped for the stack"
K_PROSE = "stack: notice prose on the line"
K_DECL = "stack: a process-server label on the line"
K_PLAINTIFF = "stack: plaintiff, attorney, or deliver-to words within three lines above"
K_REACH = "stack: no line within reach below (a gap over 0.05)"
K_CITY_LONG = "stack: the city line below is 50 characters or longer"
K_NO_CITY = "stack: no city and state on the two lines below"
K_NONE = "stack: the street and city lines do not parse"
K_OTHER = "stack: the street and city lines read another street"
K_FIRST = "stack: an earlier stack on the page gave an address first"
K_DEFERRED = "stack: read only without a type word, and outranked on the page"
M_NONE = "premises: no premises sentence on the page (PREMISES_RE or PREMISES_MORE_RE)"
M_ELSEWHERE = "premises: the sentence does not hold the street"
M_OTHER = "premises: the sentence reads another street, or none"
C_NONE = "caption: no 'vs.' line in the left half"
C_OUTSIDE = "caption: the line is outside the caption's defendant cell"
C_OTHER = "caption: the cell reads another street, or none"
BUILT = "built"
DROPPED = "built, then dropped: the names begin with a plaintiff-side word"
OUT_OF_STEP = "built by this check's copy of the rules but not by the engine (the copy is out of step)"
NOT_FOUND = "the street line could not be found again in the page lines"

ANCHOR_NAMES = ("TO: block", "premises", "stack", "caption")

_TYPE_WORD_RE = re.compile(rf"(?<!\w){rules.STREET_SUFFIX}\.?(?!\w)", re.IGNORECASE)
_HOUSE_RE = re.compile(r"(?<![\w-])\d{1,6}(?:-?[A-Za-z])?(?![\w])")


# ---------------------------------------------------------------------------
# masks


def _shown(token: str, after: str = "") -> bool:
    """Whether a token is shown as printed: a form word, unless the next
    token is a street type word. A form word can be a street's own name
    ("COUNTY ST"), and the round 1 report showed one that way (2026-11-30);
    a form word directly ahead of a type word is masked like any other."""
    letters = re.sub(r"[^A-Za-z]", "", token)
    if not letters or re.search(r"\d", token) or letters.upper() not in FORM_WORDS:
        return False
    return not rules._TYPE_WORD_RE.fullmatch(after.strip(",;:()"))


def _pairs(text: str):
    toks = (text or "").split()
    return zip(toks, [*toks[1:], ""])


def mask_line(text: str) -> str:
    """A line's shape, letter by letter: a form word as printed, every other
    letter A or a, every digit 9, punctuation kept. Long lines are cut."""
    out = []
    for tok, after in _pairs(text):
        if _shown(tok, after):
            out.append(tok)
        else:
            out.append(re.sub(r"[0-9]", "9", re.sub(r"[A-Z]", "A", re.sub(r"[a-z]", "a", tok))))
    shaped = " ".join(out)
    return shaped if len(shaped) <= SHAPE_WIDTH else shaped[:SHAPE_WIDTH - 1] + "…"


def word_line(text: str) -> str:
    """A coarser shape (`evaluate.word_shape`), each run of letters or
    digits one mark, with the form words as printed."""
    out = [tok if _shown(tok, after) else ev.word_shape(tok) for tok, after in _pairs(text)]
    shaped = " ".join(out)
    return shaped if len(shaped) <= SHAPE_WIDTH else shaped[:SHAPE_WIDTH - 1] + "…"


# ---------------------------------------------------------------------------
# the street line, and the parser


def _right(truth: dict, parsed: dict | None) -> bool:
    if not parsed or not parsed.get("street"):
        return False
    reading = {"street": parsed["street"], "unit": parsed.get("unit") or "", "zip": parsed.get("zip") or ""}
    return bool(ev.compare_address(truth, reading)["street"])


def street_lines(lines, typed_street: str) -> list:
    """The page lines that hold the typed street: every line that holds it
    word for word, or failing that the closest line, as `score._street_in_text`
    finds it."""
    from extract_text.score import _street_in_text

    want = norm(typed_street)
    exact = [ln for ln in lines if want and want in norm(ln.text)]
    if exact:
        return exact
    where, text = _street_in_text(typed_street, "\n".join(ln.text for ln in lines))
    return [ln for ln in lines if ln.text == text] if where != "absent" else []


def _next_on_page(lines, line):
    page = [ln for ln in lines if ln.page == line.page]
    i = _index(page, line)
    return page[i + 1] if i is not None and i + 1 < len(page) else None


def _index(seq, item):
    for i, x in enumerate(seq):
        if x is item:
            return i
    return None


def parser_gate(truth: dict, line, nxt) -> str | None:
    """None when the address parser reads the typed street from the line
    (alone, with the next line, or as a street with no type word that the
    next line's city confirms); otherwise why it does not."""
    text = line.text
    joined = f"{text} {nxt.text}" if nxt is not None else text
    if (_right(truth, rules.parse_address(text)) or _right(truth, rules.parse_address(joined))
            or _right(truth, rules.parse_address_nosuffix(joined))):
        return None
    got = rules.parse_address(text) or rules.parse_address(joined)
    if got and got.get("street"):
        have = ev.reading_key({"street": got["street"], "unit": got.get("unit") or ""})
        if have["house"] != truth["house"]:
            return f"{P_OTHER} (the house number differs)"
        if truth["street"].startswith(have["street"]):
            return f"{P_OTHER} (it stops short of the typed street)"
        if have["street"].startswith(truth["street"]):
            return f"{P_OTHER} (it runs past the typed street)"
        return f"{P_OTHER} (the name, type, or direction differs)"
    house = _HOUSE_RE.search(text)
    if not house:
        return P_NO_HOUSE
    if rules.STREET_RE.search(text) and not rules._first_street_match(text):
        return P_STOPWORD
    rest = text[house.end():]
    kind = _TYPE_WORD_RE.search(rest)
    if not kind:
        return P_NO_TYPE
    if len(rest[:kind.start()].split()) > 5:
        return P_TOO_FAR
    return P_OTHER_SHAPE


# ---------------------------------------------------------------------------
# copies of the two anchors that walk lines, recording where they stop


def _label(ln) -> tuple[bool, bool, bool]:
    """(is a TO: label, is an ADDRESS: label, is a TO:-like line refused)."""
    t = ln.text.strip()
    to_like = bool(rules.TO_ANCHOR_RE.match(t))
    is_to = to_like and len(t) < 90 and 0.15 < ln.y0 < 0.85
    is_addr = rules.starts_address_block(t) and 0.15 < ln.y0 < 0.90
    return is_to, is_addr, to_like and not (is_to or is_addr)


def walk_blocks(lines, pg: int) -> list[dict]:
    """Every labeled block on a page as `extract_defendant_block` builds it,
    with where it stopped and what it read. The engine returns the first
    block with a strict reading; this walks them all, and `block_gate` says
    which the engine reached."""
    p1 = [ln for ln in lines if ln.page == pg]
    blocks = []
    for i, ln in enumerate(p1):
        is_to, is_addr, _ = _label(ln)
        if not (is_to or is_addr):
            continue
        t = ln.text.strip()
        block, names, rows = [], [], []
        first = rules.TO_ANCHOR_RE.sub("", t) if is_to else rules.ADDRESS_LABEL_RE.sub("", t)
        # a labeled line that holds a whole address ends the block (round 2)
        cut = None
        if first.strip():
            block.append(first.strip())
            rows.append(i)
            if is_addr and rules.whole_address(first):
                cut = len(block)
        j, last_y, stop = i + 1, ln.y1, "end of page"
        while j < len(p1):
            nxt = p1[j]
            if nxt.y0 - last_y > 0.055:
                stop = "gap"
                break
            if rules.PROSE_STOP_RE.search(nxt.text):
                stop = "prose"
                break
            if rules.ADDRESS_LABEL_RE.match(nxt.text):
                part = rules.ADDRESS_LABEL_RE.sub("", nxt.text).strip()
                block.append(part)
                if cut is None and rules.whole_address(part):
                    cut = len(block)
            else:
                block.append(nxt.text.strip())
            rows.append(j)
            last_y = nxt.y1
            j += 1
            if len(block) > 8:
                stop = "limit"
                break
        tail = []
        if cut is not None:
            block, tail, rows = block[:cut], block[cut:], rows[:cut]
            j, stop = rows[-1] + 1, "a labeled whole address"
        if is_addr and not is_to and not rules._ADDRESS_WORD_RE.match(t):
            names = rules.names_above(p1, i)
        addr_started, addr_parts, name_rows = False, [], set()
        for part, row in zip(block, rows):
            clean = rules.OCCUPANT_NOISE_RE.sub("", part).strip(" ,;")
            if not addr_started and clean and (
                    rules.looks_like_name_line(clean) or not any(ch.isdigit() for ch in clean)):
                names.append(clean)
                name_rows.add(row)
                continue
            if part.strip():
                addr_started = True
                addr_parts.append(part.strip())
        if len(names) > 1:
            names = names[:1] + [n for n in names[1:] if not rules.BUILDING_LINE_RE.search(n)]
        vetoed = rules.block_vetoed(block, tail)
        parsed = nosuffix = None
        if not vetoed and addr_parts:
            joined = " ".join(addr_parts)
            sm0 = rules._first_street_match(joined)
            if sm0 and sm0.start() > 0:
                head = rules.OCCUPANT_NOISE_RE.sub("", joined[:sm0.start()]).strip(" ,;:")
                if re.search(r"[A-Za-z]{2}", head) and not rules.ADDRESS_LABEL_RE.match(head):
                    names.append(head)
                joined = joined[sm0.start():]
            parsed = rules.parse_address(joined)
            if not parsed:
                nosuffix = rules.parse_address_nosuffix(joined)
        blocks.append({"label": i, "end": j, "rows": set(rows), "name_rows": name_rows, "stop": stop,
                       "vetoed": vetoed, "parsed": parsed, "nosuffix": nosuffix,
                       "names": "; ".join(n for n in names if n)[:200]})
    return blocks


def block_returns(blocks: list[dict]):
    """The block `extract_defendant_block` returns, as (index into blocks,
    reading), or (None, None)."""
    deferred = None
    for k, b in enumerate(blocks):
        if b["parsed"]:
            return k, b["parsed"]
        if b["nosuffix"] and deferred is None:
            deferred = (k, b["nosuffix"])
    return deferred if deferred else (None, None)


def block_gate(lines, line, truth: dict) -> tuple[str, str, str]:
    """(gate, where the line sits against the label, the names the block
    read) for the "TO:" block anchor on the line's page."""
    pg = line.page
    p1 = [ln for ln in lines if ln.page == pg]
    ti = _index(p1, line)
    blocks = walk_blocks(lines, pg)
    if not blocks:
        refused = any(_label(ln)[2] for ln in p1)
        return (LABEL_REFUSED if refused else NO_LABEL), "no label on the page", ""
    returned, _ = block_returns(blocks)
    covering = next((k for k, b in enumerate(blocks) if b["label"] <= ti < b["end"]), None)
    if covering is None:
        above = [b for b in blocks if b["label"] < ti]
        if not above:
            return T_BELOW, "the label is below the line", ""
        stop = above[-1]["stop"]
        gate = {"gap": T_GAP, "prose": T_PROSE, "limit": T_LIMIT,
                "a labeled whole address": T_CUT}.get(stop, T_GAP)
        return gate, "the label is above, and its block stops short of the line", ""
    where = "the label is above, and the line is in its block"
    b = blocks[covering]
    if returned is not None and returned < covering and blocks[returned]["parsed"]:
        return T_FIRST, where, ""
    if b["vetoed"]:
        return T_VETO, where, ""
    if ti in b["name_rows"]:
        return T_NAMES, where, ""
    if b["parsed"]:
        return (BUILT if _right(truth, b["parsed"]) else T_OTHER), where, b["names"]
    if b["nosuffix"]:
        if not _right(truth, b["nosuffix"]):
            return T_OTHER, where, ""
        return (BUILT if returned == covering else T_DEFERRED), where, b["names"]
    return T_NONE, where, ""


def walk_stack(lines, pg: int) -> list[dict]:
    """Every line of a page's body band as `extract_defendant_stack` tests
    it, with the first test it fails or what it read."""
    p1 = [ln for ln in lines if ln.page == pg and 0.22 < ln.y0 < 0.72 and ln.x0 < 0.60]
    out = []
    for i, ln in enumerate(p1):
        t = ln.text.strip()
        row = {"line": ln, "gate": None, "parsed": None, "nosuffix": None}
        out.append(row)
        streetish = rules.STREET_RE.search(t) or rules.NOSUFFIX_LINE_RE.match(t)
        if len(t) > 70:
            row["gate"] = K_LONG
            continue
        if not streetish:
            row["gate"] = K_SHAPE
            continue
        if rules.PROSE_STOP_RE.search(t):
            row["gate"] = K_PROSE
            continue
        if rules.SERVER_DECL_RE.search(t):
            row["gate"] = K_DECL
            continue
        context = p1[max(0, i - 3): i + 1]
        if any(rules.PLAINTIFF_SIDE_RE.search(c.text) or rules.DELIVER_TO_RE.search(c.text) for c in context):
            row["gate"] = K_PLAINTIFF
            continue
        reached = city_long = city_seen = False
        for nxt in p1[i + 1: i + 3]:
            if nxt.y0 - ln.y1 > 0.05:
                break
            reached = True
            if not rules.CITY_WA_RE.search(nxt.text):
                continue
            if len(nxt.text.strip()) >= 50:
                city_long = True
                continue
            city_seen = True
            joined = f"{t} {nxt.text.strip()}"
            parsed = rules.parse_address(joined)
            nosuffix = None if parsed else rules.parse_address_nosuffix(joined)
            if parsed:
                row["parsed"] = parsed
                break
            if nosuffix and row["nosuffix"] is None:
                row["nosuffix"] = nosuffix
        if row["parsed"] or row["nosuffix"]:
            continue
        row["gate"] = (K_NONE if city_seen else K_CITY_LONG if city_long
                       else K_NO_CITY if reached else K_REACH)
    return out


def stack_gate(lines, line, truth: dict) -> tuple[str, str]:
    """(gate, the names the stack read) for the address-stack anchor."""
    rows = walk_stack(lines, line.page)
    ti = next((k for k, r in enumerate(rows) if r["line"] is line), None)
    if ti is None:
        return K_BAND, ""
    row = rows[ti]
    if row["gate"]:
        return row["gate"], ""
    first_strict = next((k for k, r in enumerate(rows) if r["parsed"]), None)
    if first_strict is not None and first_strict < ti:
        return K_FIRST, ""
    cand = row["parsed"] or row["nosuffix"]
    if not _right(truth, cand):
        return K_OTHER, ""
    if row["parsed"]:
        return BUILT, _stack_names(rows, ti)
    first_loose = next((k for k, r in enumerate(rows) if r["nosuffix"]), None)
    if first_strict is not None or first_loose != ti:
        return K_DEFERRED, ""
    return BUILT, _stack_names(rows, ti)


def _stack_names(rows, ti) -> str:
    ln, names = rows[ti]["line"], []
    for prev in reversed([r["line"] for r in rows[max(0, ti - 2): ti]]):
        if ln.y0 - prev.y1 > 0.05 or not rules.looks_like_name_line(prev.text):
            break
        names.insert(0, rules.OCCUPANT_NOISE_RE.sub("", prev.text).strip(" ,;"))
    return "; ".join(n for n in names if n)[:200]


def premises_gate(lines, line, truth: dict, typed_street: str) -> str:
    text = "\n".join(ln.text for ln in lines if ln.page == line.page)
    found = list(rules.premises_sentences(text))
    if not found:
        return M_NONE
    windows = [re.sub(r"\s+", " ", text[m.start(1): m.start(1) + 200]) for m in found]
    if not any(norm(typed_street) in norm(w) for w in windows):
        return M_ELSEWHERE
    parsed, _ = rules.extract_defendant_premises(lines, line.page)
    return BUILT if _right(truth, parsed) else M_OTHER


def caption_gate(lines, line, truth: dict) -> str:
    p1 = [ln for ln in lines if ln.page == line.page and ln.x0 < 0.60]
    vs_y = def_y = None
    for ln in p1:
        t = ln.text.strip().rstrip(".,")
        if vs_y is None and re.fullmatch(r"vs?\.?", t, re.IGNORECASE):
            vs_y = ln.y0
        if vs_y is not None and re.search(r"\bDEFENDANTS?\b", t, re.IGNORECASE) and len(t) < 30:
            def_y = ln.y0
            break
    if vs_y is None:
        return C_NONE
    hi = def_y if def_y is not None else vs_y + 0.25
    if not (line.x0 < 0.60 and vs_y < line.y0 < hi):
        return C_OUTSIDE
    parsed, _ = rules.extract_defendant_caption(lines, line.page)
    return BUILT if _right(truth, parsed) else C_OTHER


def scanned_pages(lines, pages) -> list[int]:
    """The pages `try_defendant` runs the anchors on, in order: it stops
    after the first page that leaves a complete candidate."""
    seen, found = [], []
    for pg in pages:
        seen.append(pg)
        for fn in rules.DEFENDANT_ANCHORS:
            parsed, _ = fn(lines, pg)
            if parsed:
                found.append(parsed)
        if any(p.get("city") or p.get("zip") for p in found):
            break
    return seen


# ---------------------------------------------------------------------------
# one document


def _band(line) -> str:
    y = ("above the body band (y below 0.22)" if line.y0 <= 0.22
         else "below the body band (y over 0.72)" if line.y0 >= 0.72 else "in the body band")
    return f"{y}, {'left of' if line.x0 < 0.60 else 'right of'} x 0.60"


def _page_name(pg: int, n_pages: int) -> str:
    if pg == 1:
        return "page 1"
    if pg == 2:
        return "page 2"
    return "the last page" if pg == n_pages else "an interior page"


def _vs_chosen(lines, line, extraction) -> str:
    evid = extraction.evidence.get("defendant_address") if extraction else None
    if evid is None or not evid.page:
        return "the engine chose no address"
    if evid.page != line.page:
        return "the chosen address is on another page"
    if not evid.box:
        return "the chosen address is on this page (its line not located)"
    page = [ln for ln in lines if ln.page == line.page]
    y = evid.box[1]
    between = sum(1 for ln in page if min(y, line.y0) < ln.y0 < max(y, line.y0))
    side = "above" if y < line.y0 else "below"
    if abs(y - line.y0) < 0.004:
        return "the chosen address is on the same line"
    span = "1 or 2" if between < 2 else "3 to 5" if between < 5 else "6 or more"
    return f"the chosen address is {side} the street line, {span} lines away"


def examine(doc, extraction, candidates: list[dict], truth: dict) -> dict:
    """Why no candidate was built from the typed street on one document, as
    categories and masked shapes only (nothing in the result is a value
    from the document)."""
    from extract_text.documents import pages_to_read

    lines = doc.lines
    typed_street = ev.split_address(truth["plain"])["street"]
    found = street_lines(lines, typed_street)
    rec = {"match": "exact" if found and norm(typed_street) in norm(found[0].text) else "near",
           "copies": "on one line" if len(found) == 1 else
                     f"on {len(found)} lines" if len(found) < 4 else "on 4 or more lines"}
    if not found:
        rec.update(gate=NOT_FOUND, anchors={}, shape_line="", window=())
        return rec
    readable = [ln for ln in found if parser_gate(truth, ln, _next_on_page(lines, ln)) is None]
    line = readable[0] if readable else found[0]
    scanned = scanned_pages(lines, doc.pages_read)
    p_gate = parser_gate(truth, line, _next_on_page(lines, line))
    t_gate, vs_label, t_names = block_gate(lines, line, truth)
    k_gate, k_names = stack_gate(lines, line, truth)
    anchors = {"TO: block": t_gate, "premises": premises_gate(lines, line, truth, typed_street),
               "stack": k_gate, "caption": caption_gate(lines, line, truth)}
    if line.page not in scanned:
        gate = PAGE_SKIPPED
    elif p_gate:
        gate = p_gate
    elif BUILT in anchors.values():
        names = t_names if t_gate == BUILT else k_names if k_gate == BUILT else ""
        gate = DROPPED if rules.PLAINTIFF_SIDE_RE.search(names[:60]) else OUT_OF_STEP
    elif t_gate in (NO_LABEL, LABEL_REFUSED):
        gate = f"{t_gate}; {k_gate}"
    else:
        gate = t_gate
    page = [ln for ln in lines if ln.page == line.page]
    i = _index(page, line)
    window = tuple(word_line(page[k].text) if 0 <= k < len(page) else "(none)" for k in range(i - 2, i + 3))
    rec.update(
        gate=gate, anchors=anchors,
        page=_page_name(line.page, doc.n_pages),
        first_pass="read in the first pass (pages 1, 2, and last)"
                   if line.page in pages_to_read(doc.n_pages) else "read by the interior-page fallback",
        scanned="the anchors scanned this page" if line.page in scanned else "the anchors never scanned this page",
        band=_band(line), vs_chosen=_vs_chosen(lines, line, extraction), vs_label=vs_label,
        shape_line=mask_line(line.text), window=window,
        candidates="the engine built other candidates" if candidates else "the engine built no candidate at all",
    )
    return rec


# ---------------------------------------------------------------------------
# the report


def report(records: list[dict], top: int) -> list[str]:
    n = len(records)
    lines = []

    def table(title, key):
        counts = Counter(key(r) for r in records)
        lines.extend(["", title,
                      f"  {'documents':>9}  {'share':<20}{'ai read':>8}{'ai right':>9}  gate"])
        for value, k in counts.most_common():
            group = [r for r in records if key(r) == value]
            read = sum(r["ai"] is not None for r in group)
            right = sum(bool(r["ai"]) for r in group)
            lines.append(f"  {k:>9}  {h2h._pct(k, n):<20}{read:>8}{right:>9}  {value}")

    table("1. The gate that turned the street line away, one per document "
          "(ai read: the saved ai lane read it; ai right: and has the strict street)", lambda r: r["gate"])
    lines += ["  Gates are tried in the engine's order and the first that holds is named: the page "
              "(did the anchor ladder scan it), the address parser (can it read the typed street from "
              "the line, alone, with the next line, or as a street with no type word that the next "
              "line's city confirms), then the TO: block; on a page with no TO: or ADDRESS: label, the "
              "label gate and the address stack's gate are named together. The parser's sub-reasons "
              "describe the line's words and are approximate. The TO: block and stack gates come from "
              "copies of the engine's two line-walking anchors; a document the copy builds and the "
              "engine does not is counted as out of step."]
    lines += ["", "1b. Each anchor's own gate (every document counted once per anchor; "
                  "'built' means that anchor builds the typed street from the line)"]
    for name in ANCHOR_NAMES:
        counts = Counter(r["anchors"].get(name, NOT_FOUND) for r in records)
        lines.append(f"  {name}:")
        for value, k in counts.most_common():
            lines.append(f"    {k:>5}  {value}")
    lines += ["", "2. Where the line holding the street sits"]
    for title, key in (("how the street is in the text", lambda r: f"{r['match']}, {r['copies']}"),
                       ("page", lambda r: r.get("page", NOT_FOUND)),
                       ("when that page was read", lambda r: r.get("first_pass", NOT_FOUND)),
                       ("whether the anchor ladder reached the page", lambda r: r.get("scanned", NOT_FOUND)),
                       ("band of the page", lambda r: r.get("band", NOT_FOUND)),
                       ("against the address the engine chose", lambda r: r.get("vs_chosen", NOT_FOUND)),
                       ("against the TO: label", lambda r: r.get("vs_label", NOT_FOUND)),
                       ("other candidates", lambda r: r.get("candidates", NOT_FOUND))):
        counts = Counter(key(r) for r in records)
        lines.append(f"  {title}:")
        for value, k in counts.most_common():
            lines.append(f"    {k:>5}  {value}")
    lines += ["", f"3. Masked shapes (letters A or a, digits 9; the words of FORM_WORDS as printed), "
                  f"the {top} most common"]
    shapes = Counter(r["shape_line"] for r in records if r["shape_line"])
    lines.append(f"  the line holding the street, letter by letter ({len(shapes)} different):")
    lines += [f"    {k:>5}  {s}" for s, k in shapes.most_common(top)]
    for gate in [g for g, _ in Counter(r["gate"] for r in records).most_common()]:
        group = [r for r in records if r["gate"] == gate and r["window"]]
        if not group:
            continue
        lines += ["", f"  {gate} ({len(group)} {'document' if len(group) == 1 else 'documents'})"]
        line_shapes = Counter(r["shape_line"] for r in group)
        lines.append("    the street line, letter by letter:")
        lines += [f"      {k:>5}  {s}" for s, k in line_shapes.most_common(top)]
        windows = Counter(r["window"] for r in group)
        lines.append("    the street line with two lines above and two below, by words "
                     "(the street line marked >):")
        for window, k in windows.most_common(top):
            lines.append(f"      {k:>5}    {window[0]}")
            for pos, row in enumerate(window[1:], 1):
                lines.append(f"      {'':>5}  {'>' if pos == 2 else ' '} {row}")
    return lines


def collect(cases, manifest, truth_rows, ai, load) -> tuple[list[dict], dict]:
    """Examine each drawn case the rules lose in the no-candidate group.
    `load` reads a document from its manifest path (the head-to-head's
    cache in a real run). Returns the records and the run's counts."""
    from extract_text.deterministic import extract_from_document
    from extract_text.pipeline import flatten_extraction
    from extract_text.score import _street_in_text

    counts, records = Counter(), []
    for case in cases:
        truth = ev.truth_key(truth_rows[case]["plainAddress"])
        try:
            doc = load(Path(manifest[case]["doc_path"]))
            extraction = extract_from_document(doc)
            reading = h2h._reading(flatten_extraction(extraction))
            candidates = rules.extract_summons_fields(doc)[0]["candidates"]
        except Exception:  # one document must not stop the run
            counts["failed"] += 1
            continue
        if ev.compare_address(truth, reading)["street"]:
            counts["right"] += 1
            continue
        typed_street = ev.split_address(truth["plain"])["street"]
        in_text = _street_in_text(typed_street, doc.text)[0]
        streets = [(c.get("street") or "", c.get("unit") or "") for c in candidates]
        kind = ev.loss_category(truth, in_text, streets, reading["raw"])
        counts[kind] += 1
        if kind != GROUP:
            continue
        rec = examine(doc, extraction, candidates, truth)
        got = ai.get(case)
        rec["ai"] = None if not got or got.get("error") else bool(ev.compare_address(truth, got)["street"])
        records.append(rec)
    return records, dict(counts)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--truth", required=True, help="the CSV of typed addresses")
    p.add_argument("--out", required=True, help="the head-to-head's folder in governed storage")
    p.add_argument("--part", choices=("test", "dev"), default="dev")
    p.add_argument("--n", type=int, default=0, help="how many cases of the part to draw (0 for all)")
    p.add_argument("--seed", type=int, default=h2h.DEFAULT_SEED)
    p.add_argument("--top", type=int, default=15, help="shapes shown per table")
    p.add_argument("--standardizer", type=int, choices=standardize.FORMS, default=None)
    p.add_argument("--save", default=None, help="also write the report here")
    args = p.parse_args(argv)
    if args.part == "test":
        raise SystemExit("this check reads the dev part only: no shape from the test part may "
                         "inform a rule, or the test part stops being a test")
    if args.standardizer:
        standardize.FORM = args.standardizer
    from extract_text.documents import cached_document

    out = Path(args.out).expanduser()
    manifest = {r["case_number"]: r for r in h2h.read_manifest(out)}
    status = json.loads((out / "split.json").read_text())["status"]
    truth_rows = h2h.load_truth(args.truth, status)
    cases = [c for c in h2h.drawn_cases(list(manifest.values()), args.part, args.n, args.seed) if c in truth_rows]
    ai = h2h.load_readings(out, "ai")
    records, counts = collect(cases, manifest, truth_rows, ai,
                              lambda path: cached_document(path, out / "_cache"))
    text = "\n".join(header(args, len(cases), counts, len(records)) + report(records, args.top))
    print(text)
    if args.save:
        Path(args.save).expanduser().write_text(text + "\n")
    return 0


def header(args, n_cases: int, counts: dict, n_group: int) -> list[str]:
    lost = sum(v for k, v in counts.items() if k in ev.LOSS_KINDS)
    return [f"No-candidate check on the {args.part} part (seed {args.seed}): {n_cases} drawn cases, "
            f"{counts.get('right', 0)} right, {lost} lost"
            + (f", {counts['failed']} failed to read" if counts.get("failed") else "")
            + f"; {n_group} lost with the street in the text and no candidate built from it. "
            f"Standardizer form {standardize.FORM}.",
            "Lost by group: " + ", ".join(f"{k} {counts.get(k, 0)}" for k in ev.LOSS_KINDS) + "."]


if __name__ == "__main__":
    raise SystemExit(main())
