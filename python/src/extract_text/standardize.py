"""A standardized form of the defendant's address, beside the one as printed.

Court documents spell the same address many ways ("Avenue", "Ave.", "AV";
"Apt # 5", "Apartment 5"; "1234-Example Ave" with the house number run into
the street). Matching an address to another list (a county's address
points, a consumer file, a geocoder) misses whenever the spellings differ,
so this writes each address in one form, following USPS Publication 28:

- upper case, no periods or commas
- the house number on its own (`1234-EXAMPLE AVE` becomes `1234 EXAMPLE AVE`)
- a directional before or after the street name abbreviated (NORTHEAST to
  NE, Pub. 28 section 233), unless it is the whole name or sits between the
  name and the suffix, where Pub. 28 spells it out
- the street suffix, the last word of the name, in its standard
  abbreviation (AVENUE, AV, AVE all to AVE; Appendix C1)
- unit designators abbreviated (APARTMENT to APT; Appendix C2), with the
  pound sign dropped after a designator and kept when it stands alone

Only the form changes. Nothing is looked up, so a misread address stays
misread, just consistently spelled. The as-printed columns are untouched.

Form 2 adds four spellings that form 1 left apart, each found by scoring
the engines against typed addresses (the masked shapes of 2026-11-25):

- "SO." or "SO" where a directional goes is S, and "NO." there is N. A bare
  "NO" is left alone, since it is also a word, and "NO." ahead of a unit
  number is "number"
- an ordinal spelled as a word is its number when it is the whole street
  name (FIFTH AVE to 5TH AVE; FIRST HILL PL stays). Pub. 28 keeps whichever
  the postal file holds; the number is used here so the two forms match
- quotation marks and apostrophes are dropped ('"A" ST' to A ST)
- a period run into the next word is a space (S.123RD to S 123RD, N.ALDER
  to N ALDER), where form 1 deleted it and glued the words; initials stay
  together (N.E. is NE)

The first two follow the direction and street-name rules Ott Toomet wrote
for the 2020 to 2022 pipeline (`normalizeDirection`, `normalizeStreetName`).
`FORM` picks the form for every call that does not name one; set it to 1
to reproduce a table made before the change.
"""

from __future__ import annotations

import re

from .usps_tables import SUFFIXES, UNITS

DIRECTIONALS = {
    "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
    "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW",
    "N": "N", "S": "S", "E": "E", "W": "W", "NE": "NE", "NW": "NW", "SE": "SE", "SW": "SW",
}

#: the form used when a call does not pass `form`: 1 is the standardizer
#: through 0.4.2, 2 adds the four spellings in the module note
FORM = 2
FORMS = (1, 2)

# form 2: abbreviations of a direction that are also words or prefixes, so
# they count only where a directional goes. "NO." keeps its period through
# tokenizing to stay apart from the word.
_LOOSE_DIRECTIONALS = {"SO": "S", "NO.": "N"}

_QUOTES_RE = re.compile("[\"'`\u2018\u2019\u201c\u201d]")

_UNIT_ORDINALS = {"FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5, "SIXTH": 6,
                  "SEVENTH": 7, "EIGHTH": 8, "NINTH": 9}
_TEEN_ORDINALS = {"TENTH": 10, "ELEVENTH": 11, "TWELFTH": 12, "THIRTEENTH": 13,
                  "FOURTEENTH": 14, "FIFTEENTH": 15, "SIXTEENTH": 16, "SEVENTEENTH": 17,
                  "EIGHTEENTH": 18, "NINETEENTH": 19}
_TENS = {"TWENTY": 20, "THIRTY": 30, "FORTY": 40, "FIFTY": 50, "SIXTY": 60, "SEVENTY": 70,
         "EIGHTY": 80, "NINETY": 90}
_TENS_ORDINALS = {"TWENTIETH": 20, "THIRTIETH": 30, "FORTIETH": 40, "FIFTIETH": 50,
                  "SIXTIETH": 60, "SEVENTIETH": 70, "EIGHTIETH": 80, "NINETIETH": 90}


def _ordinal(n: int) -> str:
    if n % 100 in (11, 12, 13):
        return f"{n}TH"
    return f"{n}" + {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")


def spelled_ordinal(words: list[str]) -> str:
    """"FIFTH" or "TWENTY", "FIRST" (or "TWENTY-FIRST") as 5TH or 21ST; ""
    when the words are not one spelled ordinal below one hundred."""
    if len(words) == 1 and "-" in words[0]:
        words = words[0].split("-")
    if len(words) == 1:
        w = words[0]
        n = _UNIT_ORDINALS.get(w) or _TEEN_ORDINALS.get(w) or _TENS_ORDINALS.get(w)
        return _ordinal(n) if n else ""
    if len(words) == 2 and words[0] in _TENS and words[1] in _UNIT_ORDINALS:
        return _ordinal(_TENS[words[0]] + _UNIT_ORDINALS[words[1]])
    return ""


def _split_periods(token: str) -> list[str]:
    """One printed word with its periods resolved: initials joined (N.E. to
    NE), a number kept whole (12.5), anything else split where form 1 glued
    it (S.123RD to S and 123RD)."""
    if token == "NO.":
        return [token]
    parts = [p for p in token.split(".") if p]
    if len(parts) < 2:
        return parts
    if all(len(p) == 1 and p.isalpha() for p in parts) or all(p.isdigit() for p in parts):
        return ["".join(parts)]
    return parts


# a house number, optionally with a letter (1234A), and a street run into it
# with a hyphen (1234-EXAMPLE, 1234-287TH); a range (1234-1236) is not split
_HOUSE = re.compile(r"^(\d+[A-Z]?)(?:-([A-Z].*|\d+(?:ST|ND|RD|TH)))?$")
_FRACTION = re.compile(r"^\d+/\d+$")


def _form(form: int | None) -> int:
    form = FORM if form is None else form
    if form not in FORMS:
        raise ValueError(f"no standardizer form {form!r}; known: {FORMS}")
    return form


def _tokens(s: str | None, form: int | None = None) -> list[str]:
    s = (s or "").upper()
    if _form(form) == 1:
        s = s.replace(".", "").replace(",", " ")
        s = re.sub(r"#\s*", "# ", s)          # "#102" and "# 102" alike
        return [t for t in s.split() if not re.fullmatch(r"-+", t)]   # a bare dash run
    s = _QUOTES_RE.sub("", s).replace(",", " ")
    s = re.sub(r"#\s*", "# ", s)
    out = []
    for t in s.split():
        out.extend(_split_periods(t))
    return [t for t in out if not re.fullmatch(r"-+", t)]


def _unit_start(tokens: list[str]) -> int:
    for i, t in enumerate(tokens):
        if i > 0 and (t == "#" or t in UNITS):
            return i
    return len(tokens)


def standardize_unit(unit: str | None, form: int | None = None) -> str:
    out = []
    for t in _tokens(unit, form):
        t = "NO" if t == "NO." else t
        if t == "#" and out and out[-1] in UNITS.values():
            continue                       # "APT # 102" is "APT 102"
        out.append(UNITS.get(t, t))
    return " ".join(out)


def standardize_address(street: str | None, unit: str | None = None, city: str | None = None,
                        state: str | None = None, zip_code: str | None = None,
                        form: int | None = None) -> dict:
    """House number, standardized street (no unit), standardized unit, and
    the whole address on one line. Every value is "" when there is no
    street. `form` picks the standardizer's form (see the module note);
    left out, the module's `FORM` decides."""
    form = _form(form)
    blank = {"house_number": "", "street_std": "", "unit_std": "", "address_std": ""}
    toks = _tokens(street, form)
    if not toks:
        return blank

    # the unit: the engine's own unit column when it ends the street line,
    # otherwise the first unit designator or pound sign after the number
    unit_toks = _tokens(unit, form)
    if unit_toks and toks[-len(unit_toks):] == unit_toks and len(toks) > len(unit_toks):
        body, unit_part = toks[:-len(unit_toks)], unit_toks
    else:
        cut = _unit_start(toks)
        body, unit_part = toks[:cut], toks[cut:] or unit_toks

    house = ""
    m = _HOUSE.match(body[0])
    if m:
        house = m.group(1)
        body = ([m.group(2)] if m.group(2) else []) + body[1:]
        if body and _FRACTION.match(body[0]):       # 1234 1/2 MAIN ST
            house, body = f"{house} {body[0]}", body[1:]

    directionals = DIRECTIONALS if form == 1 else {**DIRECTIONALS, **_LOOSE_DIRECTIONALS}
    # a directional that would leave only a suffix behind is the name
    # itself ("NORTH ST"), so it stays spelled out
    pre = False
    if body and body[0] in directionals and (len(body) > 2 or (len(body) == 2 and body[1] not in SUFFIXES)):
        body[0], pre = directionals[body[0]], True
    post = ""
    if len(body) > 2 and body[-1] in directionals and body[-2] in SUFFIXES:
        post, body = directionals[body[-1]], body[:-1]
    if len(body) > 1 and body[-1] in SUFFIXES:
        body[-1] = SUFFIXES[body[-1]]
        if form >= 2:
            # an ordinal spelled as a word, when it is the whole name
            number = spelled_ordinal(body[int(pre):-1])
            if number:
                body = body[:int(pre)] + [number, body[-1]]
    body = ["NO" if t == "NO." else t for t in body]
    street_std = " ".join(p for p in (house, " ".join(body), post) if p)
    unit_std = standardize_unit(" ".join(unit_part), form)

    place = " ".join(p for p in ((state or "").upper().strip(), (zip_code or "").strip()) if p)
    tail = ", ".join(p for p in ((city or "").upper().strip(), place) if p)
    line = " ".join(p for p in (street_std, unit_std) if p)
    return {"house_number": house, "street_std": street_std, "unit_std": unit_std,
            "address_std": f"{line}, {tail}" if tail else line}


#: the parts of an address that `address_parts` names, in the order they
#: are printed
ADDRESS_PARTS = ("house_number", "direction", "street_name", "street_type", "unit", "city", "zip")


def _street_words(words: list[str], directions, suffixes) -> dict:
    """Street words after the house number as direction, name, and type,
    by the positions `standardize_address` gives them: a direction after
    the type, the type last, a direction ahead of a name of its own."""
    words = list(words)
    pre = post = kind = ""
    if len(words) > 2 and words[-1] in directions and words[-2] in suffixes:
        post, words = words[-1], words[:-1]
    if len(words) > 1 and words[-1] in suffixes:
        kind, words = words[-1], words[:-1]
    if len(words) > 1 and words[0] in directions:
        pre, words = words[0], words[1:]
    return {"direction": " / ".join((pre, post)) if pre or post else "",
            "street_name": " ".join(words), "street_type": kind}


def address_parts(street: str | None, unit: str | None = None, city: str | None = None,
                  zip_code: str | None = None, form: int | None = None) -> dict:
    """An address in the parts of `ADDRESS_PARTS`, twice: `printed`, as
    written (upper case, without periods, commas, or extra spaces), and
    `standard`, from `standardize_address`. Two addresses whose printed
    parts differ and whose standard parts agree differ in form only ("ST"
    and "STREET"). The split follows the standardizer's own positions, so
    it adds no rule of its own about what an address is."""
    std = standardize_address(street, unit, form=form)
    house = std["house_number"]
    words = std["street_std"].split()[len(house.split()):]
    standard = {"house_number": house,
                **_street_words(words, set(DIRECTIONALS.values()), set(SUFFIXES.values())),
                "unit": std["unit_std"],
                "city": " ".join(re.sub(r"[^\w\s]", " ", (city or "").upper()).split()),
                "zip": re.sub(r"\D", "", zip_code or "")[:5]}

    toks = _tokens(street, 1)
    cut = _unit_start(toks)
    body, unit_toks = toks[:cut], toks[cut:] or _tokens(unit, 1)
    printed_house = ""
    if body and (m := _HOUSE.match(body[0])):
        printed_house = m.group(1)
        body = ([m.group(2)] if m.group(2) else []) + body[1:]
        if body and _FRACTION.match(body[0]):
            printed_house, body = f"{printed_house} {body[0]}", body[1:]
    loose = {*DIRECTIONALS, *_LOOSE_DIRECTIONALS, "NO"}
    printed = {"house_number": printed_house,
               **_street_words(body, loose, set(SUFFIXES)),
               "unit": " ".join(unit_toks),
               "city": " ".join((city or "").upper().replace(".", "").replace(",", " ").split()),
               "zip": (zip_code or "").strip()}
    return {"printed": printed, "standard": standard}
