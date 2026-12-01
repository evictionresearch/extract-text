"""Positional extraction for eviction summons pages.

This is the validated core of the deterministic engine, ported from the
Eviction Research Network's Washington scanner (`wa_doc_scan.py`; method
lineage Thomas, Ramiller, Ren & Toomet 2024, *Cityscape* 26(1):241-259, and
scored against 5,100+ hand-labeled addresses in July 2026). It reads two
things off a summons that matter most and are easiest to get wrong:

- the **defendant service address**, the mid-page block where the tenant is
  named and served, found by an anchor ladder (first hit wins):
  `to_block` → `premises_prose` → `address_stack` → `caption_cell`
- the **plaintiff attorney block**, bottom-right, found geometrically and
  scored on firm keyword, street, city, and phone

Keeping the two separate is the whole game: the classic failure of flat-text
extraction is returning the attorney's address as the tenant's. Every rule
here exists to prevent that, and the residual case is flagged
(`defendant_equals_attorney`) rather than passed through silently.

Documents that fail a check are flagged, never guessed. The review queue and
the optional AI lane exist for those.

The geometry is tuned on Washington unlawful detainer documents from four
counties in three formats. Most anchors are plain American-court conventions
(service blocks, bottom-right signature blocks) and travel reasonably well,
but treat results in a new jurisdiction as unvalidated until you have scored
them against hand-labeled truth. See docs/manual.md, "Using this outside
Washington".
"""

from __future__ import annotations

import re
from collections import defaultdict

from ..layout import cluster_lines, locate_text
from ..parties import (
    _GROUP_TERM_RE,
    _LEADING_JUNK_RE,
    _party_key,
    _strip_group_terms,
    clean_party_name,
    drop_plaintiff_matches,
    finish_party_names,
    split_listed_names,
)
from ..schema import Address, Attorney, Evidence, Party

# ---------------------------------------------------------------------------
# constants and patterns (ported verbatim from wa_doc_scan.py)
# ---------------------------------------------------------------------------

# WA superior court case number, e.g. 25-2-00001-0 (the "2" = civil)
# The check digit is followed by (?!\d) rather than \b: King County stamps
# the courthouse code straight onto it ("...-3SEA"), and a word boundary
# there fails, which lost the case number on every stamped older summons in
# the 2026-09-30 new-user test.
WA_CASE_NO_RE = re.compile(r"\b(\d{2})[- ]?2[- ]?(\d{5})[- ]?(\d)(?!\d)")

# CRT is a court abbreviation King County forms actually print ("80TH CRT
# NE"); PI is OCR's l->I misread of "Pl." — both found by truth-set mining,
# where each cost the whole address.
STREET_SUFFIX = (
    r"(?:AVE(?:NUE)?|ST(?:REET)?|STR|RD|ROAD|DR(?:IVE)?|LN|LANE|BLVD|BOULEVARD|"
    r"WAY|CT|CRT|COURT|CIR(?:CLE)?|PL(?:ACE)?|PI|PKWY|PARKWAY|HWY|HIGHWAY|"
    r"TER(?:RACE)?|LOOP|TRL|TRAIL|XING|CROSSING)"
)
# Longest alternatives first: the regex engine takes the first branch that
# matches, so with N before NE the direction "NE" ends at "N" and the stray
# "E" corrupts whatever follows. Measured on 268 real extracted addresses,
# the forms the shorter vocabulary lost: dotted pairs "N.E."/"S.W." (6.0%),
# the "SO." abbreviation (3.7%), spelled compounds "SOUTHWEST" (0.7%) — about
# one address in ten carrying a truncated or dropped direction. "SO" is
# accepted only with its period, so the word "SO" in prose stays untouched.
DIRECTION = (
    r"(?:NORTHEAST|NORTHWEST|SOUTHEAST|SOUTHWEST|NORTH|SOUTH|EAST|WEST"
    r"|[NS]\.?[EW]|SO\.|[NSEW])"
)
# Unit keywords tolerate an optional "#" before the identifier: forms print
# "Apt. # 201" as readily as "Apt. 201", and the first human rating round
# found dropped units to be the single largest correction category (11 of 24).
# The identifier may be quoted — fill-in forms print 'unit "O"'.
_UNIT_ID = r"[\"']?[\w/-]+[\"']?"
UNIT = (
    rf"(?:#\s?{_UNIT_ID}|APARTMENT\s?#?\s?{_UNIT_ID}|APT\.?\s?#?\s?{_UNIT_ID}|UNIT\s?#?\s?{_UNIT_ID}|"
    rf"STE\.?\s?#?\s?{_UNIT_ID}|SUITE\s?#?\s?{_UNIT_ID}|SPACE\s?#?\s?{_UNIT_ID}|"
    rf"TRLR\s?#?\s?{_UNIT_ID}|LOT\s?#?\s?{_UNIT_ID}|"
    # a building, alone ("BLDG C") or ahead of the apartment ("BLDG C Apt # 5").
    # Before this the building stopped the unit match and the whole unit was
    # dropped from both the street and unit columns (new-user test,
    # 2026-09-30). The apartment slot needs a word boundary after its keyword
    # so a city such as "Steilacoom" is never read as "STE ilacoom".
    rf"(?:BLDG|BUILDING)\.?\s?#?\s?{_UNIT_ID}"
    rf"(?:\s*,?\s*(?:#\s?{_UNIT_ID}|(?:APT|UNIT|STE|SUITE)\b\.?\s?#?\s?{_UNIT_ID}))?)"
)

# street line: house number + words + suffix, optionally followed by direction/unit
# street-name tokens allow %/°/™ and straight/curly quotes — all OCR misreads
# of superscript ordinals: "150ᵀᴴ ST" arrives as "150™ ST", and "100ᵗʰ Avenue"
# as '100" Avenue' (found by mining the truth set; that one character cost the
# whole address).
# Port note: the trailing direction carries a (?!\w) guard the original
# wa_doc_scan pattern lacked, so "ST STE 200" no longer loses its unit to a
# phantom direction "S" and "AVE SEATTLE" no longer becomes "AVE S" + city
# "Eattle". Strictly narrower; behavior is otherwise identical to the
# validated original.
# The unit group accepts a comma separator ("Commercial St., Suite 460") —
# found by human rating, where a comma-led suite was unreachable because the
# group required whitespace immediately after the street.
# Compound suffixes: Pierce County names streets "115th St Ct SW" and
# "88th Street Court SW" — a second type word directly after the first. The
# lazy name expansion stops at the first suffix, so without the optional
# compound tail the street truncates at "St" and the court and direction are
# lost. The compound list is tight (court/place/circle) because the common
# suffixes would eat the following city ("TERRACE SPRINGFIELD").
# "NO." ahead of the street name is North ("1234 NO. 123RD ST"). It is not
# in DIRECTION, so before 2026-11-30 it was read as the first word of the
# name, and the stopword test below then threw the whole address away: the
# parser returned nothing (found on a made-up line, 2026-11-25). Only the
# dotted form counts; a bare "NO" is also a word.
# Rules round 2 (2026-11-30, masked no-candidate report). Three more OCR
# readings of a superscript ordinal are name characters: an opening curly
# quote ('56“ Avenue'), a registered sign ('145® Street'), and a cent sign
# after a quote ('5"¢ Street'). The opening curly quote also lets a quoted
# one-letter street through ('101 “B” St. S.E.'), which the pattern refused
# when only the closing quote was in the class. And an en or em dash may
# stand between the house number and the name ("1234 — 56th Avenue"), but
# not ahead of a bare number, so "2 — 1234 EXAMPLE AVE" is never read as
# house 2 on a street that starts with 1234.
_NAME_TOKEN = r"[\w'\"’”“.\-%°™®¢]+"
STREET_RE = re.compile(
    rf"\b(\d{{1,6}})\.?(?:[\s-]+|\s*[–—]+\s*(?!\d+\s))"
    rf"((?:(?:{DIRECTION}\.?|NO\.)\s+)?{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,4}}?"
    rf"\s+{STREET_SUFFIX}\.?(?:\s+(?:CT|COURT|PL|PLACE|CIR|CIRCLE)\.?)?"
    rf"(?:\s+(?:{DIRECTION}|NO\.(?!\s*[#\d]))\.?(?!\w))?)((?:\s+|\s*,\s*){UNIT})?",
    re.IGNORECASE,
)
# city, state zip — the state token is configurable per jurisdiction; the
# Washington forms ship as the default the engine was validated on
CITY_WA_RE = re.compile(
    r"\b([A-Za-z][A-Za-z .'-]{2,30}?)[,.]?\s+(?:WA|WASH\.?|WASHINGTON)\b[,.]?\s*(\d{5}(?:-\d{4})?)?",
    re.IGNORECASE,
)
ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")
PHONE_RE = re.compile(r"\(?\b(\d{3})\)?[\s.\-/]?(\d{3})[\s.\-]?(\d{4})\b")
WSBA_RE = re.compile(r"WSBA\s*#?\s*(\d{3,6})", re.IGNORECASE)

FIRM_KEYWORDS = re.compile(
    r"\b(LAW|LEGAL|PLLC|P\.?\s?L\.?\s?L\.?\s?C|P\.?\s?S\.?|L\.?\s?L\.?\s?P|INC|"
    r"ATTORNEY|ATTORNEYS|ASSOCIATES|LAW\s+OFFICES?|FIRM|GROUP)\b",
    re.IGNORECASE,
)
GENERIC_ROLE_RE = re.compile(r"^\s*Attorneys?\s+for\s+", re.IGNORECASE)
# a solo attorney's title, printed under the name: not a firm. The masked
# round-2 development rows (2026-11-03) had it as the firm on 11 of 34
# attorney blocks, where the graders' box held the attorney's name
AT_LAW_RE = re.compile(r"^\W*Attorneys?\s+at\s+Law\W*$", re.IGNORECASE)
PROSE_WORDS_RE = re.compile(
    r"\b(landlord|notice|deadline|respond|lawsuit|tenancy|belongings|sheriff)\b",
    re.IGNORECASE,
)
ATTY_NAME_RE = re.compile(
    r"([A-Z][\w.'-]+(?:\s+[A-Z][\w.'-]+){1,3})\s*[,/]?\s*WSBA", re.IGNORECASE
)
# blank-form publisher footers that must not be mistaken for a law firm
FORM_PUBLISHER_RE = re.compile(
    r"LEGAL\s+BLANK|REPRODUCED|MATERIAL\s+©?\s*\d{4}|©", re.IGNORECASE
)

# anchors for the defendant service block. Up to two short junk tokens may
# precede "TO:" — OCR sometimes reads the rail digits as letters ("nN No TO:").
# The junk-lead tolerance is {1,4} because OCR renders a rail digit plus the
# pleading rule as tokens like "19||" (four characters); "TO THE DEFENDANT(S):"
# is a common King County label the original vocabulary lacked — mining the
# truth set found whole documents failing on that one missing word.
#: process-server declaration labels; an address on such a line is the
#: server's, found grabbed by the stack anchor on a real page-3 declaration
SERVER_DECL_RE = re.compile(
    r"\(\s*(?:printed\s+name|address|signature|date)\s*\)", re.IGNORECASE)

#: the "deliver your notice of appearance or answer to:" instruction — the
#: address under it is plaintiff counsel's, printed as a freestanding stack
#: that the stack anchor otherwise reads as the defendant's. Found on two
#: truth-set filings where it displaced the true service block.
# Deliberately narrow: "notice of appearance" and "answer must" also occur in
# ordinary body paragraphs, and matching them vetoed true service stacks that
# happened to sit below such prose (87 documents lost yield before this was
# tightened). Only the instruction's own tail phrase is safe.
DELIVER_TO_RE = re.compile(
    r"(must\s+be\s+delivered\s+to|delivered?\s+to\s*:\s*$)", re.IGNORECASE)

TO_ANCHOR_RE = re.compile(
    r"^\s*(?:\S{1,4}\s+){0,2}TO\s*:\s*(DEFENDANT\S*\s*:?)?"
    r"|^\s*(?:\S{1,4}\s+){0,2}TO\s+(?:THE\s+)?DEFENDANT\S*\s*:?",
    re.IGNORECASE,
)
# "AT:" is a label too (rules round 2, 2026-11-30): many service blocks print
# "TO: names" over "AT: 1234 Example Ave S, Apt. 5, Sampleton, Washington,
# 98100", a whole address on one line. Only "AT" or "At" at the head of the
# line, behind up to two short junk tokens as the TO: anchor allows; never
# "at" in prose, and never "OCCUPANTS AT 1234 ...", which has no colon and
# a long word ahead of it. "ADDRESS:" is unchanged: at the head of the line,
# in any case, with no junk ahead.
ADDRESS_LABEL_RE = re.compile(r"^\s*(?:(?i:ADDRESS)\s*:|(?:\S{1,4}\s+){0,2}A[Tt]\s*:)")
_ADDRESS_WORD_RE = re.compile(r"^\s*ADDRESS\s*:", re.IGNORECASE)


def starts_address_block(text) -> bool:
    """Whether a line is an address label that starts a block: "ADDRESS:"
    as before, or "AT:" with a house number right after it (up to three
    marks first, as in "AT: — 1234"), so "DATE AT: 9:30 A.M." and an "AT:"
    with nothing after it start nothing."""
    m = ADDRESS_LABEL_RE.match(text)
    if not m:
        return False
    return bool(_ADDRESS_WORD_RE.match(text) or re.match(r"[\W_]{0,3}\d{1,6}\s", text[m.end():]))
PREMISES_RE = re.compile(
    r"PREMISES\s+(?:LOCATED|SITUATED)\s+AT\s+(.{8,140}?)(?:[.;]\s|\n|$)",
    re.IGNORECASE | re.DOTALL,
)
# The premises sentence in other words (rules round 2, 2026-11-30, masked
# no-candidate report, about 35 documents by shape across four gates):
# "premises (“Premises”) located at: 1234 ...", "premises commonly known as
# 1234 ..." (three masked words of 8, 5, and 2 letters; the words are
# inferred from their lengths), "premises at 1234 ...", "premises (the
# “Premises”) in Sample County, Washington, located at 1234 ...", and
# "located in Sample County, Washington, commonly known as 1234 ...".
# Tried only where PREMISES_RE finds nothing it can read. Three guards: the
# address must start within three characters of the phrase (a house number,
# so "the premises at the time of service" is no anchor); the words between
# "premises" (or "located in") and the phrase stay inside one sentence and
# hold no plaintiff, attorney, office, or counsel word, so a plaintiff's or
# attorney's address named later in the sentence is not taken; and that
# stretch is 120 characters at most.
_PREMISES_SPAN = r"(?:(?![.;]\s|\b(?:plaintiff|attorney|office|counsel)).){0,120}?"
PREMISES_MORE_RE = re.compile(
    rf"(?:PREMISES\b{_PREMISES_SPAN}\b(?:(?:LOCATED|SITUATED)\s+AT|(?:COMMONLY\s+)?KNOWN\s+AS)"
    rf"|PREMISES\s+AT"
    rf"|LOCATED\s+IN\b{_PREMISES_SPAN}\bCOMMONLY\s+KNOWN\s+AS)"
    r"\s*:?\s*(?=[\W_]{0,3}\d)(.{8,140}?)(?:[.;]\s|\n|$)",
    re.IGNORECASE | re.DOTALL,
)


def premises_sentences(text):
    """The premises sentences of a page's text, as matches whose group 1 is
    the address part: PREMISES_RE's first, then PREMISES_MORE_RE's in
    order."""
    m = PREMISES_RE.search(text)
    if m:
        yield m
    yield from PREMISES_MORE_RE.finditer(text)
# prose that ends the TO: block
PROSE_STOP_RE = re.compile(
    r"(this is (a )?notice|a lawsuit has been started|your landlord is asking|"
    r"if you want to defend|the deadline for)",
    re.IGNORECASE,
)
# a block labeled/attributed to the plaintiff's side is not the defendant's.
# "landlord" is deliberately absent — it saturates the notice prose and
# over-triggers; role labels say "Plaintiff" / "attorney for".
PLAINTIFF_SIDE_RE = re.compile(r"\b(plaintiff|attorney)\b", re.IGNORECASE)
# boilerplate co-defendant phrasing that is not part of the mailing address
OCCUPANT_NOISE_RE = re.compile(
    r"(and\s+)?all\s+other\s+occupants.*|(and\s+)?all\s+occupants.*|"
    r"(and\s+)?any\s+other\s+occupants.*|does\s+1.*|john\s+doe.*|jane\s+doe.*",
    re.IGNORECASE,
)

SUMMONS_NAME_RE = re.compile(r"summons", re.IGNORECASE)

# words that name a building or complex rather than a person. Deliberately
# without COURT, PLACE, PARK, and HOUSE, which are surnames too.
BUILDING_LINE_RE = re.compile(
    r"\b(APARTMENTS?|APTS\.?|MANOR|VILLAGE|TERRACE|PLAZA|TOWERS?|ARMS|ESTATES|"
    r"GARDENS?|COMMONS|LODGE|VILLAS?|HEIGHTS|CONDOMINIUMS?|CONDOS?|RESIDENCES?|"
    r"SENIOR\s+(?:HOUSING|LIVING)|HOUSING\s+AUTHORITY|MOBILE\s+HOME|MHP|"
    r"TRAILER\s+(?:PARK|COURT)|RV\s+PARK|C/O)\b",
    re.IGNORECASE,
)

STREET_STOPWORDS = {
    "the", "a", "an", "of", "on", "in", "to", "and", "or", "for", "this",
    "at", "is", "be", "you", "your", "if", "no", "any", "with", "by",
}

# OCR digit-confusion repair for house numbers. Some scanned-then-e-filed
# summonses carry their own (bad) OCR in the text layer — "L234 EXAMPLE ST"
# for 1234 — and the digit-led street pattern then drops the whole address.
# A token repairs only when it is mostly digits already and becomes all
# digits under the classic confusions; "123B"-style true alphanumeric house
# numbers are left alone. Applied only after the strict pass found nothing,
# and surfaced as a house_number_repaired flag for audit.
OCR_DIGIT_MAP = str.maketrans("OoIiLl|SsZzBG", "0011111552286")


def repair_house_numbers(t):
    """Return (repaired_text, n_repaired)."""
    out, n = [], 0
    for tok in t.split(" "):
        if 2 <= len(tok) <= 6 and not tok.isdigit() \
                and not re.fullmatch(r"\d+[A-Za-z]", tok):
            fixed = tok.translate(OCR_DIGIT_MAP)
            if fixed.isdigit() and sum(c.isdigit() for c in tok) * 2 >= len(tok):
                out.append(fixed)
                n += 1
                continue
        out.append(tok)
    return " ".join(out), n


def _a_street(m, t) -> bool:
    """Whether a match whose name is the stopword "A" is the street named A.

    "1234 A STREET SE #B-12" was thrown away whole because "a" is a
    stopword (rules round 2, 2026-11-30: about 10 documents in the masked
    no-candidate report, every one printed with a direction after the type
    word). The name must be the capital letter A alone, directly ahead of a
    type word, and the type word must be followed by a direction, a unit,
    or a comma. That keeps out prose in capitals such as "ON MAY 5 A COURT
    WILL HEAR", where a verb follows the type word. A street named A
    printed with nothing after its type word ("1234 A ST" at the end of a
    line) is still refused."""
    toks = m.group(2).split()
    if toks[0] != "A" or len(toks) < 2 or not _TYPE_WORD_RE.fullmatch(toks[1]):
        return False
    direction_after = len(toks) >= 3 and re.fullmatch(rf"{DIRECTION}\.?", toks[-1], re.IGNORECASE)
    return bool(direction_after or m.group(3) or t[m.end():].lstrip().startswith(","))


def _first_street_match(t):
    """First STREET_RE hit whose street name doesn't lead with a stopword
    (stopword-led matches are OCR scrambles, e.g. "98387 the enter court")."""
    for m in STREET_RE.finditer(t):
        toks = m.group(2).split()
        # a leading "NO." is North when a name and a type word follow it
        # ("NO. 123RD ST"); "NO. ST" alone is still a scramble
        if toks[0].upper() == "NO." and len(toks) >= 3:
            toks = toks[1:]
        if toks[0].rstrip(".").lower() in STREET_STOPWORDS and not _a_street(m, t):
            continue
        return m
    return None


def _skip_rail_house_number(t, sm):
    """Reject a house number that is really a pleading line number.

    When the line-number rail drifts out of the margin band, OCR reads its
    digit as the first word of the address line and the street pattern takes it
    as the house number: "13 39 Sudden Valley Drive" for a house at 39, and
    "18 1234 Example Ave S" for one at 1234. Both were found by a human rating
    real extractions, and both are silently wrong rather than obviously broken,
    which is the dangerous kind: a geocoder will happily place number 13.

    The tell is a short integer in rail range sitting immediately before
    another number that starts a perfectly good address of its own. A genuine
    "13 39th Ave" is safe, because "39th Ave" has no whitespace after its
    digits and so cannot start a match.

    The correction is made here rather than by dropping the rail word earlier.
    Removing those words at the word level was tried: it detected the rails
    correctly, but changed which block the extractor selected on one filing in
    250, once swapping a correct defendant address for the plaintiff
    attorney's. Fixing it at parse time cannot move a block boundary.

    Other numbers printed ahead of the house number get the same treatment
    on narrower terms (2026-11-30): "123 4567 12TH AVENUE NE" was read as
    house 123 on the street "4567 12TH AVENUE NE", a shape the masked
    development losses of 2026-11-25 show about 10 times (a three- or
    five-digit number ahead of a four- or five-digit house). Outside rail
    range the second number must have three digits or more, so "1234 5
    MILE DR" keeps its house, and the street it starts must not open with
    a type word, so a numbered street printed without its ordinal ("1234
    128 ST CT SW") is never cut down to "128 ST CT SW".
    """
    if sm is None:
        return sm
    house = sm.group(1)
    rail = len(house) <= 2 and 1 <= int(house) <= 28
    after = sm.start(1) + len(house)
    second = re.match(r"\s+(\d{1,6})\s", t[after:])
    if not second or (not rail and len(second.group(1)) < 3):
        return sm
    alt = _first_street_match(t[after:])
    if alt is None or alt.start() > 2:
        return sm
    if not rail and _TYPE_WORD_RE.fullmatch(alt.group(2).split()[0]):
        return sm
    shifted = STREET_RE.search(t, after)
    return shifted if shifted is not None else sm


_TYPE_WORD_RE = re.compile(rf"{STREET_SUFFIX}\.?", re.IGNORECASE)


# Words that end up in front of "WA"/"Washington" without being a city.
# "and all others residing at ... Washington" makes a city of "Residing";
# a signature block makes one of "Swanson Pllc". No Washington place name
# contains any of these, so one of them anywhere in the captured city means
# the capture is prose or a firm name, and an empty city (with the ZIP kept)
# is the honest answer. Found by human rating of real extractions.
CITY_VETO = {
    "residing", "resident", "residents", "occupant", "occupants", "others",
    "pllc", "llc", "llp", "inc", "ps", "esq", "wsba", "attorney", "attorneys",
    "law", "office", "offices", "firm", "associates", "plaintiff", "plaintiffs",
    "defendant", "defendants", "county", "superior", "court",
    # courtroom vocabulary that reaches the no-suffix street parser, where a
    # case-caption fragment ("9 EVICTIONS SUMMONS Residential") would
    # otherwise read as house + street + city
    "summons", "eviction", "evictions", "residential", "notice", "lawsuit",
    "deadline", "response", "washington", "judge", "clerk", "cause",
}


def _clean_city(raw_city):
    """The city as CITY_WA_RE captured it, cleaned of OCR junk and prose.

    Margin/OCR junk glues onto the city's head ("Ny Oo Seattle", "W Federal
    Way" from an absorbed direction letter, "C Bellingham" from a "#C" that
    lost its #) — lead tokens without a true vowel are not city names (y alone
    doesn't clear "Yn"), and neither are 1-2 letter fragments ("Oo", "Ob")
    except the genuine "La" of La Center / La Conner."""
    toks = raw_city.strip(" ,.").title().split()
    while toks and (
            not re.search(r"[aeiou]", toks[0], re.IGNORECASE)
            or (len(toks[0]) <= 2 and toks[0].lower() != "la")):
        toks.pop(0)
    if any(tk.rstrip(".,").lower() in CITY_VETO for tk in toks):
        return ""
    return " ".join(toks)


# OCR reads a superscript ordinal as a quote or a degree sign: 150TH ST
# arrives as 150" ST or 150° ST. The street pattern accepts those characters
# so the address is found; the street column should still say 150TH.
# The opening curly quote, the registered sign, and the cent sign were added
# in rules round 2 (2026-11-30), with STREET_RE's name characters.
_ORDINAL_MISREAD_RE = re.compile(r"(\d+)[\"'\u2019\u201c\u201d%\u00b0\u2122\u00ae\u00a2]+(?=\s|$)")


def _ordinal(n: int) -> str:
    if n % 100 in (11, 12, 13):
        return "TH"
    return {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")


def _fix_ordinals(street: str) -> str:
    return _ORDINAL_MISREAD_RE.sub(lambda m: m.group(1) + _ordinal(int(m.group(1))), street)


# OCR splits a numbered street's ordinal off its number: "12th" arrives as
# "12 th", and the street pattern then takes 12 for the house number (the
# random 50 of 2026-10-29: one street read wrong, one house number lost).
# Rejoined only right after a house number (and a direction), only when the
# letters are that number's own ordinal, so "100 St Helens Ave" (Saint)
# stays as printed, and only when a word follows that is not a direction, so
# "1234 21 ST NE" keeps ST as its street type.
_SPLIT_ORDINAL_RE = re.compile(
    rf"\b(\d{{1,6}}\.?[\s-]+(?:{DIRECTION}\.?\s+)?)(\d{{1,3}})\s+(st|nd|rd|th)\b\.?"
    rf"(?=\s+(?!{DIRECTION}\.?(?:\s|,|$))[A-Za-z])",
    re.IGNORECASE,
)


def _join_split_ordinals(text: str) -> str:
    def join(m):
        n, letters = m.group(2), m.group(3)
        if _ordinal(int(n)) != letters.upper():
            return m.group(0)
        return f"{m.group(1)}{n}{letters}"
    return _SPLIT_ORDINAL_RE.sub(join, text)


# Two OCR shapes after a street type, from the masked round-2 development
# rows (2026-11-03): a direction glued on ("PL.SW # 12"), which hid the
# direction and the unit after it, and "S" read as a section sign ("AVE §").
# "NO." after the type is North, and STREET_RE takes it there only, and not
# before "#" or a digit, where it is "number" ("AVE. NO. # 9", round 1).
_GLUED_DIRECTION_RE = re.compile(rf"\b({STREET_SUFFIX})\.({DIRECTION})(?!\w)", re.IGNORECASE)
_SECTION_SIGN_RE = re.compile(r"(?<=\s)\u00a7(?=[\s,]|$)")


def _repair_after_suffix(text: str) -> str:
    return _SECTION_SIGN_RE.sub("S", _GLUED_DIRECTION_RE.sub(r"\1. \2", text))


# A direction glued to the house number: "AT: 1234S. 200th Street" is house
# 1234, South 200th (rules round 2, 2026-11-30, masked no-candidate report).
# Split only when the letters are a direction in capitals and a period or a
# numbered street follows, so a lettered house number ("1234B Example St",
# "1234A Sample St") is left as printed; the street pattern does not read
# those, as before.
_GLUED_HOUSE_DIRECTION_RE = re.compile(
    r"\b(\d{1,6})([NS]\.?[EW]|[NSEW])(?=\.\s|\.?\s+\d{1,3}(?i:st|nd|rd|th)\b)")

# a one-letter street name in quotes, right after the house number and any
# direction ('101 “B” St. S.E.'); the quotes go from the street column,
# which is how standardizer form 2 writes it (quotation marks dropped)
_QUOTED_LETTER_RE = re.compile(
    rf"^(\d+\s+(?:{DIRECTION}\.?\s+)?)[\"'‘’“”]([A-Za-z])[\"'‘’“”](?=\s)",
    re.IGNORECASE)


def parse_address(text):
    """Split a joined address string into components; returns None if no
    street pattern is present. Keeps the raw string alongside components."""
    # Dot leaders first: fill-in forms print ".....4815 115th St....." and the
    # runs of dots glue onto the tokens. Two or more dots never occur inside a
    # legitimate address, so they collapse to a space; single periods (St.,
    # N.E., et. al.) are untouched.
    t = _join_split_ordinals(re.sub(r"\s+", " ", re.sub(r"\.{2,}", " ", text)).strip(" ,.;"))
    t = _repair_after_suffix(t)
    repaired = False
    sm = _skip_rail_house_number(t, _first_street_match(t))
    t2, n_fix = repair_house_numbers(t)
    if n_fix:
        # the repaired text competes by POSITION: the true address sits at the
        # head of the block, so a repaired match there must win over a strict
        # match that only exists because scrambled prose later in the block
        # happens to look digit-led ("47 zv ... ST"). Strictly earlier only:
        # an equal-start match means the house number was already clean, and
        # adopting the rewrite would corrupt genuine letter-led unit
        # designators downstream ("# L205" is building L, not 1205)
        sm2 = _first_street_match(t2)
        if sm2 and (sm is None or sm2.start() < sm.start()):
            t, sm, repaired = t2, sm2, True
    # a direction glued to the house number competes the same way: by
    # position, strictly earlier only
    t3 = _GLUED_HOUSE_DIRECTION_RE.sub(r"\1 \2", t)
    if t3 != t:
        sm3 = _skip_rail_house_number(t3, _first_street_match(t3))
        if sm3 and (sm is None or sm3.start() < sm.start()):
            t, sm = t3, sm3
    if not sm:
        return None
    # the unit group carries its separator, so a comma-led unit
    # (", #12") used to reach the unit column comma and all, and the same
    # comma sat inside the street; half the street and unit errors in the
    # 2026-09-30 corrections were this one comma
    street = _fix_ordinals(re.sub(r"\s*,\s*", " ", re.sub(r"\s+", " ", sm.group(0))).strip(" ,."))
    # a street that ends in "NO." (North, after the type word) keeps its
    # period: the standardizer reads "NO." as N and leaves a bare "NO" as a
    # word, so "1234 EXAMPLE AVE NO." stripped to "...AVE NO" never matched
    # a typed "AVE N" (made-up line, 2026-11-30)
    if re.search(r"\sNO\.$", sm.group(0).rstrip(" ,"), re.IGNORECASE):
        street += "."
    # a run of dashes printed between the number and the name ("1234 -- 12th"),
    # or one en or em dash ("1234 — 56th", rules round 2)
    street = re.sub(r"^(\d+)\s*(?:-{2,}|[–—]+)\s*", r"\1 ", street)
    street = _QUOTED_LETTER_RE.sub(r"\1\2", street)
    unit = re.sub(r"\s*,\s*", " ", re.sub(r"\s+", " ", sm.group(3))).strip(" ,") if sm.group(3) else ""
    rest = t[sm.end():]
    city = state = zipc = ""
    end = min(len(t), sm.end() + 45)  # raw trim point when no city/zip found
    # First city match whose capture survives cleaning. Stopping at the first
    # match regardless loses real cities: in "...all others residing at ...
    # BELLINGHAM, WA" the first thing before a state token is the prose word
    # "residing", and the genuine city sits one match further on.
    cm = None
    for c in CITY_WA_RE.finditer(rest):
        cm = cm or c                        # fallback: first match's zip/trim
        if _clean_city(c.group(1)):
            cm = c
            break
    if cm:
        city = _clean_city(cm.group(1))
        state = "WA"
        zipc = cm.group(2) or ""
        end = sm.end() + cm.end()
    else:
        zm = ZIP_RE.search(rest)
        if zm:
            zipc = zm.group(1)
            end = sm.end() + zm.end()
    # trim trailing prose the block over-collected; keep any leading context
    return {
        "address_raw": t[:end].strip(" ,.;"),
        "street": street,
        "unit": unit,
        "city": city,
        "state": state,
        "zip": zipc,
        "house_repaired": repaired,
    }


# Streets with no type word at all: "5037 So. Orchard", "1949 S. Sprague",
# "112 West Meeker", "1419-A South Ainsworth". Tacoma in particular names many
# streets this way, and STREET_RE requires a suffix, so these were the single
# largest cause of no_defendant_address in a hand-inspected failure sample.
# The pattern is deliberately tight: house number (optionally "-A"), an
# optional direction, then at most TWO name tokens, then an optional unit —
# and it is only consulted where a city/state line confirms the reading.
NOSUFFIX_LINE_RE = re.compile(
    rf"^\s*\d{{1,6}}(?:-[A-Za-z])?\s+(?:{DIRECTION}\.?\s+)?[A-Za-z][\w'.\-]*"
    rf"(?:\s+[A-Za-z][\w'.\-]*)?(?:(?:\s+|\s*,\s*){UNIT})?\s*$",
    re.IGNORECASE,
)


# The whole no-suffix address as ONE pattern, so the regex engine's
# backtracking settles the street/city split. Matching street and city
# separately fails on exactly the hard inputs: the lazy city capture in
# "112 West Meeker Puyallup, WA" starts at "West" and eats the street, and in
# "...Orchard, #C University Place, WA" it starts at the unit's letter. With
# a single pattern the engine tries allocations until street, optional unit,
# and city are all satisfied at once.
# The separator before the city is MANDATORY ([\s,.;]+, not *): with an
# optional separator the engine, having failed to place a city before "WA",
# will shrink the last street token mid-word and split "Puyallup" into street
# "Puyal" + city "lup". A required separator makes a mid-word split
# unsatisfiable, so backtracking drops the whole optional token instead.
NOSUFFIX_ADDR_RE = re.compile(
    rf"\b(\d{{1,6}})(-[A-Za-z])?\s+((?:{DIRECTION}\.?\s+)?[A-Za-z][\w'.\-]*"
    rf"(?:\s+[A-Za-z][\w'.\-]*)?)((?:\s+|\s*,\s*){UNIT})?[\s,.;]+"
    rf"([A-Za-z][A-Za-z .'-]{{2,30}}?)[,.]?\s+(?:WA|WASH\.?|WASHINGTON)\b[,.]?"
    rf"\s*(\d{{5}}(?:-\d{{4}})?)?",
    re.IGNORECASE,
)


def parse_address_nosuffix(text):
    """Parse an address whose street has no type word, on stricter terms.

    Runs only after the strict pass found nothing, and only accepts a street
    that sits immediately before a city/state line — the city is the
    confirmation that replaces the missing suffix. Every use is surfaced as a
    street_no_suffix flag, because this rule is newer than the validated
    original and its output should be reviewable as a class.
    """
    t = _join_split_ordinals(re.sub(r"\s+", " ", re.sub(r"\.{2,}", " ", text)).strip(" ,.;"))
    if _first_street_match(t):
        return None                          # the strict pass owns this text
    dir_only = re.compile(rf"^{DIRECTION}\.?$", re.IGNORECASE)
    for m in NOSUFFIX_ADDR_RE.finditer(t):
        name_toks = m.group(3).split()
        if name_toks[0].rstrip(".,").lower() in STREET_STOPWORDS:
            continue
        if any(tok.rstrip(".,").lower() in CITY_VETO for tok in name_toks):
            continue                         # caption fragment, not a street
        # a name that is nothing but suffix words is a form that dropped the
        # actual street name ("3116 Street #11" printed by the clerk) —
        # rejecting it lets the anchor ladder fall through to the caption,
        # which usually carries the full address
        suffix_only = re.compile(rf"^{STREET_SUFFIX}\.?$", re.IGNORECASE)
        if all(suffix_only.match(tok) or dir_only.match(tok) for tok in name_toks):
            continue
        if all(dir_only.match(tok) for tok in name_toks):
            continue                         # "1502 SOUTH" alone is not a street
        city = _clean_city(m.group(5))
        if not city:
            continue                         # confirmation gone, reading unsafe
        street = re.sub(r"\s+", " ", m.group(1) + (m.group(2) or "") + " "
                        + m.group(3) + (m.group(4) or "")).strip(" ,.")
        unit = re.sub(r"\s+", " ", m.group(4)).strip(" ,") if m.group(4) else ""
        return {
            "address_raw": t[m.start():m.end()].strip(" ,.;"),
            "street": street,
            "unit": unit,
            "city": city,
            "state": "WA",
            "zip": m.group(6) or "",
            "house_repaired": False,
            "street_no_suffix": True,
        }
    return None


def looks_like_name_line(text):
    t = text.strip()
    if not t or STREET_RE.search(t) or CITY_WA_RE.search(t):
        return False
    return bool(re.search(r"[A-Za-z]{2}", t)) and not re.search(r"\d{3}", t)


# ---------------------------------------------------------------------------
# the defendant anchor ladder
# ---------------------------------------------------------------------------


#: words that mark a block as an attorney's: the whole set inside the block,
#: and the two a notice paragraph never prints in what follows a labeled
#: whole address (see `block_vetoed`)
ATTORNEY_BLOCK_RE = re.compile(r"TELEPHONE\s+NO|WSBA|ATTORNEYS?\s+(AT\s+LAW|FOR)|LAW\s+OFFICE",
                               re.IGNORECASE)
_ATTORNEY_STRONG_RE = re.compile(r"TELEPHONE\s+NO|WSBA", re.IGNORECASE)


def whole_address(text) -> bool:
    """A street with a ZIP, or a street with a city and state, on one line."""
    p = parse_address(text) if text else None
    return bool(p and p["street"] and (p["zip"] or (p["city"] and p["state"])))


def block_vetoed(block, tail) -> bool:
    """Whether a labeled block is an attorney's.

    `block` is the block's lines, `tail` the lines the walk would have
    taken after a labeled whole address, which ends the block (rules round
    2, 2026-11-30). Before that rule the tail was part of the block, and
    when the notice paragraph under an "AT:" line was scrambled, its
    attorney words skipped the whole block (10 documents in the masked
    no-candidate report). The tail still vetoes on "WSBA" or "TELEPHONE
    NO." on any line, and on the other attorney words on a short line (under
    60 characters, the width of a signature block, where a notice
    paragraph's lines run the page's width), so an "ADDRESS:" line in a
    signature block with "Attorneys for Plaintiff" under it is still
    skipped."""
    if ATTORNEY_BLOCK_RE.search(" ".join(block)):
        return True
    return any(_ATTORNEY_STRONG_RE.search(x) or (len(x.strip()) < 60 and ATTORNEY_BLOCK_RE.search(x))
               for x in tail)


# A TO: label spoiled by OCR ("TO;", "A: —"): a word of one to three letters
# and a colon or semicolon, behind up to two short junk tokens
_SPOILED_TO_RE = re.compile(r"^\W*(?:\S{1,4}\s+){0,2}?[A-Za-z]{1,3}\s*[:;]\s+[–—-]?\s*")


def names_above(p1, i) -> list[str]:
    """Names for an "AT:" or "ADDRESS:" label reached without a TO: label.

    When OCR spoils the TO: label ("TO; — PAT EXAMPLE and all other
    occupants"), or prints it 90 characters or longer, the address label
    starts the block alone and the names sit on the line or two above it
    (rules round 2, 2026-11-30). Up to two lines are read upward, each
    within a line's reach of the one below; the walk stops, with no names,
    at a line holding three digits in a row, notice prose, a plaintiff or
    attorney word, or another address label. The names are what follows a
    TO-like label (spoiled or refused) on one of those lines; with no such
    label within two lines, there are no names."""
    taken, below = [], p1[i]
    for k in range(i - 1, max(-1, i - 3), -1):
        prev = p1[k]
        t = prev.text.strip()
        if below.y0 - prev.y1 > 0.055 or re.search(r"\d{3}", t) or PROSE_STOP_RE.search(t) \
                or PLAINTIFF_SIDE_RE.search(t) or ADDRESS_LABEL_RE.match(t):
            return []
        lead = TO_ANCHOR_RE.match(t) or _SPOILED_TO_RE.match(t)
        if lead:
            joined = " ".join([t[lead.end():], *taken])
            name = OCCUPANT_NOISE_RE.sub("", joined).strip(" ,;:–—-")
            return [name] if re.search(r"[A-Za-z]{2}", name) else []
        taken.insert(0, t)
        below = prev
    return []


def extract_defendant_block(lines, pg=1):
    """Anchor A: the mid-page service block ('TO:' / 'TO DEFENDANT(S):',
    the labeled 'ADDRESS:' and 'AT:' variants). Returns (result, anchor_tag)."""
    p1 = [l for l in lines if l.page == pg]
    deferred = None
    for i, ln in enumerate(p1):
        t = ln.text.strip()
        is_to = bool(TO_ANCHOR_RE.match(t)) and len(t) < 90 and 0.15 < ln.y0 < 0.85
        is_addr_label = starts_address_block(t) and 0.15 < ln.y0 < 0.90
        if not (is_to or is_addr_label):
            continue
        # collect the anchored block: this line's remainder + following lines
        block, names, rows = [], [], []
        first = TO_ANCHOR_RE.sub("", t) if is_to else ADDRESS_LABEL_RE.sub("", t)
        # a labeled line that holds a whole address ends the block there
        cut = None
        if first.strip():
            block.append(first.strip())
            rows.append(i)
            if is_addr_label and whole_address(first):
                cut = len(block)
        j = i + 1
        last_y = ln.y1
        while j < len(p1):
            nxt = p1[j]
            if nxt.y0 - last_y > 0.055 or PROSE_STOP_RE.search(nxt.text):
                break
            if ADDRESS_LABEL_RE.match(nxt.text):
                part = ADDRESS_LABEL_RE.sub("", nxt.text).strip()
                block.append(part)
                if cut is None and whole_address(part):
                    cut = len(block)
            else:
                block.append(nxt.text.strip())
            rows.append(j)
            last_y = nxt.y1
            j += 1
            if len(block) > 8:
                break
        tail = []
        if cut is not None:
            block, tail, rows = block[:cut], block[cut:], rows[:cut]
        if is_addr_label and not is_to and not _ADDRESS_WORD_RE.match(t):
            names = names_above(p1, i)
        # split names from address inside the block. Before the address has
        # begun, any line WITHOUT a digit is a name or building line: the
        # address's first line always carries the house number, and the old
        # looks-like-a-name test wrongly started the address at "STEVE E.
        # WASHINGTON" because the surname tripped the city/state pattern,
        # gluing the parties into the address itself.
        addr_started = False
        addr_parts = []
        for part in block:
            clean = OCCUPANT_NOISE_RE.sub("", part).strip(" ,;")
            if not addr_started and clean and (
                    looks_like_name_line(clean)
                    or not any(ch.isdigit() for ch in clean)):
                names.append(clean)
                continue
            if part.strip():
                addr_started = True
                addr_parts.append(part.strip())
        # the complex's name printed between the tenant and the street
        # ("EXAMPLE COURT APARTMENTS") is part of where they live, not a
        # party; it was the most common phantom defendant in the 2026-09-30
        # corrections. Only a line after the first name line counts, so a
        # block that names nobody but a building still yields that line.
        if len(names) > 1:
            names = names[:1] + [n for n in names[1:] if not BUILDING_LINE_RE.search(n)]
        # an "ADDRESS:"/"TO:" label inside an attorney signature block is the
        # firm's address (Suite + TELEPHONE NO. + WSBA) — not the defendant's
        if block_vetoed(block, tail):
            continue
        # When the label's own line carries names AND the address ("TO THE
        # DEFENDANT(S): JOHN DOE; All Occupants ... 6200 EXAMPLE AVE S ..."),
        # the digit test starts the address at that line and the party names
        # ride along into address_raw. The street match marks the boundary:
        # everything before it is attribution and belongs in names.
        joined = " ".join(addr_parts)
        sm0 = _first_street_match(joined)
        if sm0 and sm0.start() > 0:
            head = OCCUPANT_NOISE_RE.sub("", joined[:sm0.start()]).strip(" ,;:")
            if re.search(r"[A-Za-z]{2}", head) and not ADDRESS_LABEL_RE.match(head):
                names.append(head)
            joined = joined[sm0.start():]
        parsed = parse_address(joined) if addr_parts else None
        nosuffix = None
        if not parsed and addr_parts:
            # the confirmed-by-city fallback for streets with no type word
            nosuffix = parse_address_nosuffix(joined)
        for cand in (parsed, nosuffix):
            if cand:
                cand["defendant_names"] = "; ".join(n for n in names if n)[:200]
                used = p1[i:(rows[-1] + 1 if rows else i + 1)]
                cand["block_conf"] = round(sum(l.conf for l in used) / len(used), 1)
                tag = "to_block" if is_to else "address_label"
                if cand is parsed:
                    return cand, tag
                # A no-suffix reading never outranks a strict one anywhere in
                # this anchor: it is remembered and only returned if the whole
                # scan finds no strict block. Letting it win immediately was
                # measured to change block selection — a scrambled caption
                # fragment preempted the true service block lower on the page.
                if deferred is None:
                    deferred = (cand, tag)
    return deferred if deferred else (None, None)


def extract_defendant_premises(lines, pg=1):
    """Anchor B: prose '...PREMISES LOCATED AT 1234 Example Avenue South,
    Seattle, WA 98100.' anywhere on the page."""
    p1_text = "\n".join(l.text for l in lines if l.page == pg)
    for m in premises_sentences(p1_text):
        parsed = _premises_reading(p1_text, m)
        # a sentence found by PREMISES_MORE_RE counts only when the street
        # read starts at the phrase: its house number is one of the first two
        # numbers after it, so the wide retry cannot reach a later address
        if parsed and m.re is PREMISES_MORE_RE:
            house = parsed["street"].split()[0]
            if house not in re.findall(r"\d+", m.group(1)[:40])[:2]:
                parsed = None
        if parsed:
            return parsed, "premises_prose"
    return None, None


def _premises_reading(p1_text, m):
    """The address of one premises sentence, or None."""
    parsed = parse_address(m.group(1))
    # a line wrap inside the sentence truncates the lazy capture before the
    # city/zip ("1234 115th St Ct E" / newline / "Puyallup, WA 98374").
    # Retry on a wider flattened window; accept the wider parse only when it
    # anchors on the SAME street and genuinely completes the address (a zip,
    # or a city found within a line's reach) — otherwise distant prose like
    # "…Pierce County, Washington" would masquerade as the city.
    wide = re.sub(r"\s+", " ", p1_text[m.start(1): m.start(1) + 200])
    if not parsed:
        parsed = parse_address(wide)
    elif not parsed["city"] and not parsed["zip"]:
        p2 = parse_address(wide)
        if p2 and p2["street"] == parsed["street"] and (
                p2["zip"] or
                (p2["city"] and len(p2["address_raw"]) <= len(parsed["address_raw"]) + 45)):
            parsed = p2
    return parsed


def extract_defendant_stack(lines, pg=1):
    """Anchor D: a freestanding street-line + city/state-line stack in the
    body band (some older summonses print the service block with no 'TO:'
    label). Left-of-center, above the attorney zone; topmost stack wins."""
    p1 = [l for l in lines if l.page == pg and 0.22 < l.y0 < 0.72 and l.x0 < 0.60]
    deferred = None
    for i, ln in enumerate(p1):
        t = ln.text.strip()
        streetish = STREET_RE.search(t) or NOSUFFIX_LINE_RE.match(t)
        if len(t) > 70 or not streetish or PROSE_STOP_RE.search(t):
            continue
        # a return-of-service declaration prints the SERVER's address next to
        # "(Printed Name)"/"(Address)" labels — never the defendant's
        if SERVER_DECL_RE.search(t):
            continue
        # a signature/service block attributed to the plaintiff's side is
        # the landlord's return address, not the defendant's — skip it.
        # Attribution lines sit ABOVE the address ("Plaintiff, or Attorney
        # for Plaintiff"); lines below are notice prose, don't test them.
        context = p1[max(0, i - 3): i + 1]
        if any(PLAINTIFF_SIDE_RE.search(c.text) or DELIVER_TO_RE.search(c.text)
               for c in context):
            continue
        # a city/state line must follow within ~2 line heights
        for nxt in p1[i + 1: i + 3]:
            if nxt.y0 - ln.y1 > 0.05:
                break
            if CITY_WA_RE.search(nxt.text) and len(nxt.text.strip()) < 50:
                joined = f"{t} {nxt.text.strip()}"
                parsed = parse_address(joined)
                nosuffix = None if parsed else parse_address_nosuffix(joined)
                cand = parsed or nosuffix
                if not cand:
                    continue
                # names: up to two immediately preceding short name-ish lines
                names = []
                for prev in reversed(p1[max(0, i - 2): i]):
                    if ln.y0 - prev.y1 > 0.05 or not looks_like_name_line(prev.text):
                        break
                    names.insert(0, OCCUPANT_NOISE_RE.sub("", prev.text).strip(" ,;"))
                cand["defendant_names"] = "; ".join(n for n in names if n)[:200]
                cand["block_conf"] = round((ln.conf + nxt.conf) / 2, 1)
                if parsed:
                    return cand, "address_stack"
                # a no-suffix stack never preempts a strict stack further down
                # the page; it is only returned when the whole scan finds none
                if deferred is None:
                    deferred = (cand, "address_stack")
    return deferred if deferred else (None, None)


def extract_defendant_caption(lines, pg=1):
    """Anchor C: address inside the caption's defendant cell (between the
    'vs.' line and the 'Defendant(s).' label, left half of the page)."""
    p1 = [l for l in lines if l.page == pg and l.x0 < 0.60]
    vs_y = def_y = None
    for ln in p1:
        t = ln.text.strip().rstrip(".,")
        if vs_y is None and re.fullmatch(r"vs?\.?", t, re.IGNORECASE):
            vs_y = ln.y0
        if vs_y is not None and re.search(r"\bDEFENDANTS?\b", t, re.IGNORECASE) and len(t) < 30:
            def_y = ln.y0
            break
    if vs_y is None:
        return None, None
    hi = def_y if def_y is not None else vs_y + 0.25
    cell = " ".join(l.text for l in p1 if vs_y < l.y0 < hi)
    parsed = parse_address(cell)
    return (parsed, "caption_cell") if parsed else (None, None)


DEFENDANT_ANCHORS = (extract_defendant_block, extract_defendant_premises,
                     extract_defendant_stack, extract_defendant_caption)

# "Plaintiff(s)," is how the pre-printed King County form labels the cell
_PLAINTIFF_LABEL_RE = re.compile(r"^Plaintiff(?:s|\(s\))?[,.]?(?:\s|$)", re.IGNORECASE)
_VS_LINE_RE = re.compile(r"^-?vs?\.?,?-?(?:\s|$)", re.IGNORECASE)
# the notice sentence that names the plaintiff in prose: "...started against
# you in the above entitled Court by EXAMPLE PROPERTY LLC, Plaintiff."
_PLAINTIFF_PROSE_RE = re.compile(
    r"\bby\s+(.{3,90}?),?\s+(?:the\s+)?Plaintiff\b", re.IGNORECASE)


def _left_cell_text(line, cutoff=0.55):
    """A caption is two columns; the case number lives in the right one.
    Rebuild the line from words left of the divider so 'EXAMPLE LLC,' and
    'Case No. 25-2-00001-0' stop being one string."""
    return " ".join(w.text for w in line.words if w.x0 < cutoff).strip()


def _caption_cell_lines(lines, pg=1, cutoff=0.48):
    """The caption's left cell, one string per printed row.

    Rebuilt from words rather than taken from the page's lines, for two
    reasons found on King County forms (2026-09-30). A case-number stamp in
    large type on the right spans two printed rows, and line clustering
    glued the plaintiff's two rows into one interleaved string; clustering
    only the left cell's words keeps the rows apart. And the right column
    starts further left than the fixed cutoff assumed, so "NO." and the
    box's ")" rule were riding along on name lines; each row is now cut at
    the first wide gap between words, which is where the column divider
    sits whatever its position."""
    region = [w for l in lines if l.page == pg and l.y0 < 0.55
              for w in l.words if w.x0 < cutoff]
    if not region:
        return []
    heights = sorted(w.y1 - w.y0 for w in region)
    median = heights[len(heights) // 2]
    # stamps are set in larger type than the caption; they are not its text.
    # 1.8 rather than a tighter ratio, because OCR boxes a word with
    # parentheses and descenders ("Plaintiff(s),") 1.7 times taller than
    # its capitals-only neighbours
    region = [w for w in region if (w.y1 - w.y0) <= 1.8 * median]
    rows = []
    for ln in cluster_lines(region):
        kept = []
        for w in ln.words:
            if kept and w.x0 - kept[-1].x1 > 0.06 and w.x0 > 0.30:
                break
            kept.append(w)
        rows.append(" ".join(w.text for w in kept).strip())
    return rows


def extract_plaintiff_caption(lines, pg=1):
    """Plaintiff name(s) from the caption's upper-left cell.

    Newer than the address anchors and not part of the July 2026 address
    validation; treat output as a convenience to be reviewed, not a
    validated field. Looks for the 'Plaintiff,' designator line (or the
    'vs.' line) and takes the name lines directly above it.
    """
    rows = _caption_cell_lines(lines, pg)
    label_idx = None
    for i, cell in enumerate(rows):
        if _PLAINTIFF_LABEL_RE.match(cell) or _VS_LINE_RE.match(cell):
            label_idx = i
            break
    if label_idx is None:
        return []
    above = []
    for cell in reversed(rows[max(0, label_idx - PLAINTIFF_ROWS): label_idx]):
        # the court's header ends the name; so does an address (a street, or
        # digits). Not a city and state alone: "HOUSING AUTHORITY OF THE CITY
        # OF SAMPLETON, WASHINGTON" wraps onto one. OCR debris does not end
        # it either: plaintiff_names_from_rows skips it
        if _CAPTION_NOISE_RE.search(cell) or STREET_RE.search(cell) \
                or re.search(r"\d{3}", cell):
            break
        above.insert(0, cell)
    return plaintiff_names_from_rows(above)


# Plaintiff rows, from the masked caption rows of the round-2 random
# development half (2026-11-03). A name wraps: "EXAMPLE MANAGEMENT GROUP" over
# "LLC,", or "HOUSING AUTHORITY OF THE CITY OF" over "SAMPLETON, WASHINGTON, a
# public body ...". OCR specks from the box rule sit between the name and the
# label. The court's "IN AND FOR" row has no court word in it. And a "DBA"
# names the trade name, which GRADING.md leaves out of the plaintiff box: the
# graders kept the owner's name only.
PLAINTIFF_ROWS = 5
_ENTITY_WORD = (r"(?:L\.?\s?L\.?\s?C|L\.?\s?L\.?\s?P|P\.?\s?L\.?\s?L\.?\s?C|L\.?\s?P|INC|LTD"
                r"|CORP(?:ORATION)?|CO(?:MPANY)?|LIMITED|PARTNERSHIP|ASSOCIATION|TRUST)\.?")
_SUFFIX_ONLY_RE = re.compile(rf"^[\s,]*{_ENTITY_WORD}(?:[\s,]+{_ENTITY_WORD})*[\s,.;]*$",
                             re.IGNORECASE)
_ENDS_ENTITY_RE = re.compile(rf"(?:^|[\s,]){_ENTITY_WORD}[\s,.;]*$", re.IGNORECASE)
_DANGLING_RE = re.compile(r"(?:\b(?:of|the|and|for)|&)[\s,]*$", re.IGNORECASE)
_CAPTION_NOISE_RE = re.compile(
    r"\b(?:COURT|SUPERIOR|DISTRICT|JUSTICE|STATE\s+OF|IN\s+THE|IN\s+AND\s+FOR"
    r"|COUNTY\s+OF|THE\s+COUNTY)\b"
    r"|^\W*(?:(?:OF|KING)\s+)?(?:COUNTY|WASHINGTON)\W*$",
    re.IGNORECASE,
)
# ", a Washington limited liability company", ", a public body corporate":
# a comma, then an article and lowercase words, the state's name allowed
# after the article (it was not until 2026-11-09, when a graded King County
# caption kept "a Washington limited liability company" as part of the
# name). Not ", llc" or ", inc".
_DESCRIPTION_RE = re.compile(
    r",\s+(?:an?\s+)?(?!(?:llc|inc|lp|ltd|co|corp)\b)(?:[A-Z][a-z]+\s+)?[a-z]{3,}\b.*$")
# the same description with no comma before the article ("INC a Washington
# corporation"): what follows the company word goes
_DESCRIPTION_AFTER_ENTITY_RE = re.compile(
    rf"({_ENTITY_WORD}),?\s+an?\s+(?:[A-Z][a-z]+\s+)?[a-z]{{3,}}\b.*$", re.IGNORECASE)
# "SAMPLE, LLC" on a row of its own is a whole company, a second plaintiff,
# not the tail of the row above (round 1, two documents)
# ("LP, L.L.C." and "NW, L.L.C." are still a tail: the word before the comma
# is a company word or too short to name a company)
_OWN_COMPANY_RE = re.compile(
    rf"(?:^|\s)(?!{_ENTITY_WORD},)[A-Za-z][\w'&-]{{2,}},\s*{_ENTITY_WORD}[\s,.;]*$", re.IGNORECASE)
_DBA_ANYWHERE_RE = re.compile(r"(?:^|[\s,]+)(?:d/?b/?a|dba)\b.*$", re.IGNORECASE)


def _letters(text: str) -> int:
    return sum(ch.isalpha() for ch in text)


def _split_plaintiffs(name: str) -> list[str]:
    """'A and B' as two plaintiffs, unless the "and" is inside one company's
    name ('SMITH & JONES, LLC'): split only when every piece, or none, ends
    in a company word."""
    pieces = [p.strip(" ,;") for p in re.split(r"\s+(?:and|&)\s+", name, flags=re.IGNORECASE)]
    pieces = [p for p in pieces if len(p) >= 2]
    if len(pieces) < 2:
        return [name]
    ends = [bool(_ENDS_ENTITY_RE.search(p)) for p in pieces]
    return pieces if all(ends) or not any(ends) else [name]


def plaintiff_names_from_rows(rows: list[str]) -> list[str]:
    """Plaintiff names from the caption rows above the 'Plaintiff,' label,
    top to bottom, the court header already cut away."""
    merged: list[str] = []
    for raw in rows:
        row = _LEADING_JUNK_RE.sub("", raw.strip().lstrip("\u201c\u201d\u2018\u2019\"'`")).strip()
        if _letters(row) < 3 and not _SUFFIX_ONLY_RE.match(row):
            continue  # a speck of the box rule, or a stray bracket
        if row[:1].islower():
            continue  # the rest of a description: "corporate and politic,"
        dba = _DBA_ANYWHERE_RE.search(row)
        if dba:
            row = row[: dba.start()].strip(" ,;")
        if row and merged and (
                _SUFFIX_ONLY_RE.match(row)
                or _DANGLING_RE.search(merged[-1])
                or (_ENDS_ENTITY_RE.search(row) and len(row.split()) <= 2
                    and not _OWN_COMPANY_RE.search(row)
                    and not merged[-1].rstrip().endswith(",")
                    and not _ENDS_ENTITY_RE.search(merged[-1]))):
            merged[-1] = f"{merged[-1].rstrip()} {row}"
        elif row and _letters(row) >= 3:
            merged.append(row)
        if dba:
            break  # what follows a DBA is the trade name, wrapped
    names = []
    for row in merged:
        row = _DESCRIPTION_AFTER_ENTITY_RE.sub(r"\1", _DESCRIPTION_RE.sub("", row)).strip(" ,;")
        names += _split_plaintiffs(row)
    return finish_party_names(names)


def extract_plaintiff(lines, pg=1):
    """Plaintiff names and the anchor that found them: the caption cell
    first, then the notice sentence that names the plaintiff in prose."""
    names = extract_plaintiff_caption(lines, pg)
    if names:
        return names, "caption_plaintiff"
    text = " ".join(l.text for l in lines if l.page == pg)
    m = _PLAINTIFF_PROSE_RE.search(text)
    if m:
        names = finish_party_names(
            re.split(r"\s+(?:and|&)\s+", clean_party_name(m.group(1)), flags=re.IGNORECASE))
        if names:
            return names, "prose_plaintiff"
    return [], ""


def try_defendant(lines, pages, first=()):
    """Run the anchor ladder over the given pages; first hit wins but all
    candidates are kept for the audit trail.

    `first` holds anchors tried before the ladder on every page: a form
    template's address region (`templates.Match.defendant_anchor`), tagged
    `template:<name>`. A template that reads nothing on a page simply
    leaves the ladder to run as it always has.

    The page scan stops early only once a COMPLETE candidate (city or ZIP
    present) exists. An incomplete page-1 fragment used to end the scan and
    shadow a complete service block on a later page — measured on a real
    filing where a garbled caption cell (no city, no ZIP) beat the true
    premises paragraph on page 3. Incomplete candidates are still returned,
    and still win when nothing complete ever appears."""
    candidates = []
    for pg in pages:
        for fn in (*first, *DEFENDANT_ANCHORS):
            parsed, anchor = fn(lines, pg)
            if parsed:
                candidates.append((f"{anchor}@p{pg}" if pg != 1 else anchor, parsed, pg))
        if any(p.get("city") or p.get("zip") for _, p, _ in candidates):
            break
    return candidates


# ---------------------------------------------------------------------------
# the attorney block
# ---------------------------------------------------------------------------


def _solo_attorney(zlines) -> str:
    """The name printed above "ATTORNEY AT LAW" in a solo attorney's block,
    which is the office's name as well as the attorney's; "" if none."""
    for i, l in enumerate(zlines):
        if not AT_LAW_RE.match(l.text.strip(" |")) or i == 0:
            continue
        name = re.sub(r"\s+", " ", zlines[i - 1].text).strip(" |,;_~-")
        words = name.split()
        if (2 <= len(words) <= 5 and not re.search(r"\d", name)
                and sum(ch.isalpha() for ch in name) >= 5
                and not STREET_RE.search(name) and not GENERIC_ROLE_RE.match(name)):
            return name
    return ""


def extract_attorney(lines, words):
    """Bottom-right block scoring across the pages read. The per-page footer
    (firm + address + phone) and the last-page signature block both land
    here; the highest-scoring cluster wins. The zone is built from WORDS
    (spatial filter first, then cluster) so a left page-footer at the same
    height cannot merge with the attorney block and widen it past the
    filters; centered body prose is excluded by the x0 threshold."""
    zone_words = [w for w in words if w.y0 > 0.68 and w.x0 > 0.40]
    zones = defaultdict(list)
    for ln in cluster_lines(zone_words):
        if (ln.x1 - ln.x0) < 0.55 and not PROSE_WORDS_RE.search(ln.text) \
                and not FORM_PUBLISHER_RE.search(ln.text):
            zones[ln.page].append(ln)
    # split each page's zone into contiguous vertical runs — the attorney
    # block is a tight stack; stray right-half fragments of body lines are
    # isolated and score low on their own
    best, best_score = None, 0
    for page, zlines in sorted(zones.items()):
        zlines = sorted(zlines, key=lambda l: l.y0)
        runs, cur = [], []
        for l in zlines:
            if cur and l.y0 - cur[-1].y1 > 0.035:
                runs.append(cur)
                cur = []
            cur.append(l)
        if cur:
            runs.append(cur)
        for run in runs:
            joined = " ".join(l.text for l in run)
            score = 0
            if FIRM_KEYWORDS.search(joined):
                score += 2
            if STREET_RE.search(joined):
                score += 2
            if CITY_WA_RE.search(joined):
                score += 1
            if PHONE_RE.search(joined):
                score += 1
            if score > best_score:
                best, best_score = (page, run, joined), score
    if not best or best_score < 3:
        return None
    page, zlines, joined = best
    return attorney_fields(zlines, lines, page)


def attorney_fields(zlines, lines, page):
    """The attorney block's fields from the lines chosen as the block, by
    `extract_attorney` or by a form template's attorney region."""
    joined = " ".join(l.text for l in zlines)
    text = " | ".join(l.text for l in zlines)
    # firm line: shortest keyword line that isn't a street/phone/role line
    firm, fallback = "", ""
    for l in sorted(zlines, key=lambda l: len(l.text)):
        lt = re.sub(r"\s+", " ", l.text.strip(" |"))
        if not FIRM_KEYWORDS.search(lt) or STREET_RE.search(lt) or PHONE_RE.search(lt):
            continue
        if AT_LAW_RE.match(lt):
            continue
        if GENERIC_ROLE_RE.match(lt):
            fallback = fallback or lt
            continue
        firm = lt
        break
    solo = _solo_attorney(zlines) if not firm else ""
    firm = firm or solo or fallback
    parsed = parse_address(joined) or {}
    phone = PHONE_RE.search(joined)
    # names + bar numbers often sit outside the footer (signature block)
    wsba, atty_names = [], []
    for ln in lines:
        for m in WSBA_RE.finditer(ln.text):
            wsba.append(m.group(1))
        nm = ATTY_NAME_RE.search(ln.text)
        if nm:
            atty_names.append(re.sub(r"\s+", " ", nm.group(1)))
    if solo and solo.casefold() not in {n.casefold() for n in atty_names}:
        atty_names.insert(0, solo)
    return {
        "attorney_names": "; ".join(dict.fromkeys(atty_names))[:150],
        "attorney_firm": firm[:120],
        "attorney_address_raw": parsed.get("address_raw", ""),
        "attorney_street": parsed.get("street", ""),
        "attorney_unit": parsed.get("unit", ""),
        "attorney_city": parsed.get("city", ""),
        "attorney_state": parsed.get("state", ""),
        "attorney_zip": parsed.get("zip", ""),
        "attorney_phone": "-".join(phone.groups()) if phone else "",
        "attorney_wsba": ";".join(dict.fromkeys(wsba))[:60],
        "attorney_page": page,
        "attorney_zone_text": text[:400],
    }


def extract_case_number(lines, expected=None, prefer_text=None):
    """WA-format case number from page 1; `expected` (e.g. from a folder or
    docket list) enables the mismatch check without ever overriding what the
    document itself says. `prefer_text`, a form template's case region, is
    searched first; the whole page is the fallback."""
    p1_text = " ".join(l.text for l in lines if l.page == 1)
    m = WA_CASE_NO_RE.search(prefer_text) if prefer_text else None
    m = m or WA_CASE_NO_RE.search(p1_text)
    doc_case = f"{m.group(1)}-2-{m.group(2)}-{m.group(3)}" if m else ""
    match = (doc_case == expected) if (doc_case and expected) else None
    return doc_case, match


# ---------------------------------------------------------------------------
# assembly into the shared schema
# ---------------------------------------------------------------------------


def _to_address(parsed) -> Address:
    return Address(
        raw=parsed.get("address_raw") or parsed.get("attorney_address_raw") or "",
        street=parsed.get("street") or None,
        unit=parsed.get("unit") or None,
        city=parsed.get("city") or None,
        state=parsed.get("state") or None,
        zip=parsed.get("zip") or None,
    )


def _split_defendant_names(joined: str) -> list[str]:
    """The service block joins names with '; ' per line; a single line can
    still hold 'A and B'. Split conservatively and keep names as printed."""
    names = []
    for part in joined.split(";"):
        part = _strip_group_terms(part.strip(" ,;"))[0]
        if not part:
            continue
        for name in re.split(r"\s+(?:and|&)\s+", part, flags=re.IGNORECASE):
            # "PAT EXAMPLE et al" is one named defendant, not a name plus a
            # group; the group term goes, as it does in the AI engine
            name = clean_party_name(_strip_group_terms(name.strip(" ,;"))[0])
            if len(name) >= 2 and not _GROUP_TERM_RE.fullmatch(" " + name):
                names += split_listed_names(name)
    # a defendant named twice (in the caption and again in the service
    # block, when a template reads both) is one defendant: the first
    # spelling is kept, compared without punctuation, case, or entity words
    seen, once = set(), []
    for name in finish_party_names(names, defendants=True):
        key = _party_key(name)
        if key in seen:
            continue
        seen.add(key)
        once.append(name)
    return once


def _place_evidence(doc, evidence, defendant):
    """Give each value read from a page the box it was read from, so a
    reviewer sees where the engine looked. Located after the fact from the
    quoted text: the anchors pass text, not positions, up the ladder. The
    address box starts at its house number, and a defendant's name is placed
    in the run nearest the address, since names are printed in the caption
    too."""
    lines = getattr(doc, "lines", None)
    if not lines:
        return
    house = next(iter((defendant.get("street") or "").split()), None) if defendant else None
    addr = evidence.get("defendant_address")
    if addr is not None and addr.page:
        addr.box = locate_text(lines, addr.quote, addr.page, first_token=house, tight=True)
    near = addr.box[1] if addr is not None and addr.box else None
    for key, ev in evidence.items():
        if key == "defendant_address" or not ev.page or not ev.quote:
            continue
        box = None
        if key.startswith("defendants.") and near is not None:
            # the names the address was read with sit just above it
            band = [ln for ln in lines if ln.page == ev.page and near - 0.12 <= ln.y0 <= near + 0.01]
            box = locate_text(band, ev.quote, ev.page, tight=True) if band else None
        ev.box = box or locate_text(lines, ev.quote, ev.page, tight=True)


def extract_summons_fields(doc, expected_case_number=None, templates=None):
    """Run the full positional pass over a loaded Document.

    Returns (fields, evidence, flags) where `fields` is a dict holding
    `case_number`, `defendants` (list[Party]), `defendant_address`
    (Address or None), `attorney` (Attorney or None), `template` (the name
    of the form template the page matched, or None), plus the raw candidate
    list for the audit trail.

    `templates` is a folder of approved form templates or a list of them
    (`extract_text.templates`). When page 1 matches one, each field is read
    from the template's region first and tagged `template:<name>`; a region
    that yields nothing leaves that field to the rules below.
    """
    from .patterns import BUSINESS_MARKERS  # shared with the text rules

    lines, words = doc.lines, doc.words
    evidence: dict[str, Evidence] = {}
    flags: list[str] = []

    matched = None
    if templates:
        from ..templates import match_page

        matched = match_page(lines, templates)
        # a template's regions can sit on a page the default read skips (the
        # address on page 3 of a four-page bundle): read those pages now
        if matched and matched.pages_needed() - set(doc.pages_read):
            from .. import documents

            documents.load_pages(doc, matched.pages_needed())
            lines, words = doc.lines, doc.words
    first = (matched.defendant_anchor(),) if matched else ()

    candidates = try_defendant(lines, doc.pages_read, first=first)
    # belt-and-suspenders: a "defendant" whose name line LEADS with a
    # plaintiff-side role label is the wrong-address failure — reject rather
    # than emit. Only the head of the names field is tested; role words deep
    # in an OCR-scrambled prose ramble are not attribution.
    candidates = [
        (a, p, pg) for a, p, pg in candidates
        if not PLAINTIFF_SIDE_RE.search(p.get("defendant_names", "")[:60])
    ]
    # A strict-pattern candidate outranks a no-suffix one from ANY anchor,
    # not just its own: ladder position alone let a no-suffix reading of an
    # OCR-scrambled "TO:" block preempt the clean strict address a lower
    # anchor had found on the same page. Likewise a candidate WITH a city or
    # ZIP outranks one with neither — a garbled page-1 caption fragment
    # otherwise shadows the complete service block on page 3. Stable sort
    # keeps ladder order within each class.
    candidates.sort(key=lambda c: (bool(c[1].get("street_no_suffix")),
                                   not (c[1].get("city") or c[1].get("zip"))))
    defendant = dict(candidates[0][1]) if candidates else {}
    def_anchor = candidates[0][0] if candidates else ""
    def_page = candidates[0][2] if candidates else None

    attorney_raw = (matched.attorney(lines) if matched else None) or extract_attorney(lines, words) or {}

    # The classic wrong-address failure is the chosen "defendant" address
    # being the plaintiff attorney's. When that collision fires and another
    # candidate on the audit trail does NOT collide, the non-colliding one is
    # the better answer even if it came from the weaker (no-suffix) pattern:
    # a service block reading "201 Broadway" beats a strict match on the
    # attorney's office tower. The flag still fires when no alternative
    # exists, so nothing is ever silently guessed.
    def _street_norm(s):
        return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()

    def _collides(street, att):
        # literal equality missed '22525 SE 64" Place Ste.278' against the
        # firm's '22525 SE 64" Place' — same office, one suite tail. Prefix
        # match after normalization catches the suite/unit variants.
        a, b = _street_norm(street), _street_norm(att)
        return bool(a and b) and (a == b or a.startswith(b) or b.startswith(a))

    att_street = attorney_raw.get("attorney_street") or ""
    if defendant and att_street and _collides(defendant.get("street", ""), att_street):
        for a, p, pg in candidates[1:]:
            if not _collides(p.get("street", ""), att_street):
                defendant, def_anchor, def_page = dict(p), a, pg
                break
    doc_case, case_match = extract_case_number(
        lines, expected_case_number, prefer_text=matched.case_text(lines) if matched else None)

    # ---- flags, ported logic ----
    if not words:
        flags.append("no_text")
    if doc.source != "pdf_text_layer" and words and doc.ocr_mean_conf < 60:
        flags.append("low_ocr_conf")
    if not defendant:
        flags.append("no_defendant_address")
    elif not defendant.get("zip") and not defendant.get("city"):
        flags.append("defendant_address_incomplete")
    if defendant.get("house_repaired"):
        flags.append("house_number_repaired")  # informational: audit trail
    if defendant.get("street_no_suffix"):
        # informational: the street carried no type word and was accepted on
        # the strength of the city line. Newer rule than the validated
        # original, so its output stays reviewable as a class.
        flags.append("street_no_suffix")
    if defendant.get("block_conf") is not None and defendant.get("block_conf", 100) < 70 \
            and doc.source != "pdf_text_layer":
        flags.append("defendant_block_low_conf")  # handwriting / poor scan
    pro_se = any(re.search(r"\bPRO\s+SE\b", l.text, re.IGNORECASE) for l in lines)
    if pro_se:
        flags.append("pro_se_plaintiff")  # self-represented; no firm expected
    if not attorney_raw and not pro_se:
        flags.append("no_attorney_block")
    if defendant and attorney_raw and defendant.get("street") \
            and defendant["street"].lower() == attorney_raw.get("attorney_street", "").lower():
        flags.append("defendant_equals_attorney")  # the classic wrong-address failure
    if case_match is False:
        flags.append("case_number_mismatch")

    # ---- assemble schema objects + evidence ----
    plaintiffs: list[Party] = []
    plaintiff_names, plaintiff_anchor = matched.plaintiff(lines) if matched else ([], "")
    if not plaintiff_names:
        plaintiff_names, plaintiff_anchor = extract_plaintiff(lines)
    for k, name in enumerate(plaintiff_names):
        plaintiffs.append(Party(
            name=name, role="plaintiff",
            is_business=bool(BUSINESS_MARKERS.search(name)),
        ))
        evidence[f"plaintiffs.{k}.name"] = Evidence(
            quote=name, grounded=True, anchor=plaintiff_anchor, page=1,
        )

    defendant_address = None
    defendants: list[Party] = []
    if defendant:
        defendant_address = _to_address(defendant)
        evidence["defendant_address"] = Evidence(
            quote=defendant.get("address_raw", ""), grounded=True,
            anchor=def_anchor, page=def_page,
        )
        names = _split_defendant_names(defendant.get("defendant_names", ""))
        # A defendant carrying the plaintiff's name is flagged, never removed,
        # here: the caption plaintiff reader is unvalidated and was seen
        # reading a defendant's name as the plaintiff on older pre-printed
        # summonses (2026-09-30), so either side of the match can be the
        # wrong one. Removing on that evidence would delete real tenants.
        if drop_plaintiff_matches(names, [p.name for p in plaintiffs])[1]:
            flags.append("defendant_matches_plaintiff")
        for k, name in enumerate(names):
            defendants.append(Party(
                name=name, role="defendant",
                is_business=bool(BUSINESS_MARKERS.search(name)),
                address=defendant_address,
            ))
            evidence[f"defendants.{k}.name"] = Evidence(
                quote=name, grounded=True, anchor=def_anchor, page=def_page,
            )

    attorney = None
    if attorney_raw:
        attorney_address = None
        if attorney_raw.get("attorney_address_raw"):
            attorney_address = Address(
                raw=attorney_raw["attorney_address_raw"],
                street=attorney_raw.get("attorney_street") or None,
                unit=attorney_raw.get("attorney_unit") or None,
                city=attorney_raw.get("attorney_city") or None,
                state=attorney_raw.get("attorney_state") or None,
                zip=attorney_raw.get("attorney_zip") or None,
            )
        attorney = Attorney(
            names=attorney_raw.get("attorney_names") or None,
            firm=attorney_raw.get("attorney_firm") or None,
            address=attorney_address,
            phone=attorney_raw.get("attorney_phone") or None,
            bar_numbers=attorney_raw.get("attorney_wsba") or None,
        )
        evidence["attorney"] = Evidence(
            quote=attorney_raw.get("attorney_zone_text", ""), grounded=True,
            anchor=attorney_raw.get("attorney_anchor", "attorney_block"),
            page=attorney_raw.get("attorney_page"),
        )

    if doc_case:
        evidence["case_number"] = Evidence(
            quote=doc_case, grounded=True, anchor="wa_case_number", page=1,
        )

    _place_evidence(doc, evidence, defendant)

    fields = {
        "case_number": doc_case or None,
        "plaintiffs": plaintiffs,
        "defendants": defendants,
        "defendant_address": defendant_address,
        "attorney": attorney,
        "candidates": [
            {"anchor": a, **{k: v for k, v in p.items()}} for a, p, _ in candidates
        ],
        "pro_se": pro_se,
        "template": matched.template.name if matched else None,
    }
    return fields, evidence, flags
