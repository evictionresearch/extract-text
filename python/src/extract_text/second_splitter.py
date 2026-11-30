"""A second address splitter, for checking the first.

An engine's reading is scored on its street, and the street is whatever a
splitter made of the address line. The rules engine splits with its own
patterns (`deterministic.summons.parse_address`). So does the `v1` prompt's
lane, where the model returns one line and the same patterns split it. A
score therefore mixes two questions: was the right line read, and was it
split correctly. Splitting the same saved line a second way, with a
splitter that shares no code with the first, takes them apart.

The second splitter is `usaddress`, a small trained address parser that
runs on this computer with no network. Cheng Ren split addresses with it
in the project's 2021 summons reader, and Ott Toomet's pipeline of the same
years checked its own parser against a second one (libpostal) in the same
way. It is an optional install (`pip install "extract-text[splitter]"`),
used for checking only: no engine in the package calls it, so the rules
engine stays rules.

Nothing here reads a file or prints a value.
"""

from __future__ import annotations

from collections import Counter

from . import evaluate as ev

#: labels that make up the street line, from the house number on
STREET_LABELS = frozenset({
    "AddressNumberPrefix", "AddressNumber", "AddressNumberSuffix",
    "StreetNamePreModifier", "StreetNamePreDirectional", "StreetNamePreType",
    "StreetName", "StreetNamePostType", "StreetNamePostDirectional",
})
UNIT_LABELS = frozenset({"OccupancyType", "OccupancyIdentifier",
                         "SubaddressType", "SubaddressIdentifier"})

SPLITTERS = ("saved", "package", "usaddress")


def usaddress_parse():
    """`usaddress.parse`, or None when the optional install is absent."""
    try:
        import usaddress
    except ImportError:
        return None
    return usaddress.parse


def split_labeled(pairs: list[tuple[str, str]]) -> dict:
    """Labeled words as a street, unit, city, state, and ZIP. The street
    starts at the last house number that has a street name after it, so a
    name or a stray number ahead of the address is left out, and it ends at
    the first word that is neither street nor unit."""
    starts = [i for i, (_, label) in enumerate(pairs) if label == "AddressNumber"
              and any(lab == "StreetName" for _, lab in pairs[i + 1:])]
    street, unit = [], []
    if starts:
        for word, label in pairs[starts[-1]:]:
            if label in STREET_LABELS:
                street.append(word)
            elif label in UNIT_LABELS:
                unit.append(word)
            else:
                break

    def words(label):
        return " ".join(w for w, lab in pairs if lab == label).strip(" ,.;")

    def clean(ws):
        return " ".join(ws).strip(" ,;")

    return {"street": clean(street), "unit": clean(unit), "city": words("PlaceName"),
            "state": words("StateName"), "zip": words("ZipCode")[:5]}


def split_line(line: str, parse) -> dict:
    """One address line split by a labeling parser such as `usaddress.parse`."""
    line = " ".join((line or "").split())
    if not line:
        return {"street": "", "unit": "", "city": "", "state": "", "zip": ""}
    return split_labeled(list(parse(line)))


def resplit(reading: dict | None, splitter: str, parse=None) -> dict | None:
    """A saved reading with its street, unit, and ZIP made again from the
    line the engine returned (`raw`). `saved` returns the reading as it is;
    `package` splits the line with the package's own patterns, as the typed
    lines are split; `usaddress` uses the second splitter. A reading with no
    line has no street under either."""
    if splitter == "saved" or reading is None or reading.get("error"):
        return reading
    raw = reading.get("raw") or ""
    if splitter == "package":
        parts = ev.split_address(raw)
    elif splitter == "usaddress":
        parts = split_line(raw, parse)
    else:
        raise ValueError(f"no splitter called {splitter!r}; known: {SPLITTERS}")
    # the reading's own ZIP is kept when the line has none
    return {**reading, "street": parts["street"], "unit": parts["unit"],
            "zip": parts["zip"] or reading.get("zip") or ""}


def compare_splitters(truths: dict[str, dict], readings: dict[str, dict], cases: list[str],
                      first: str, second: str, parse=None) -> dict:
    """Counts for one lane's saved lines split two ways: how many returned
    a line at all, and for each splitter how many have a street and how
    many have the strict street right, then the paired table."""
    out = Counter(n=len(cases))
    for case in cases:
        reading = readings.get(case)
        out["line"] += bool((reading or {}).get("raw"))
        a = ev.compare_address(truths[case], resplit(reading, first, parse))
        b = ev.compare_address(truths[case], resplit(reading, second, parse))
        out["first_street"] += a["extracted"]
        out["second_street"] += b["extracted"]
        out["first_right"] += a["street"]
        out["second_right"] += b["street"]
        if a["street"] and b["street"]:
            out["both"] += 1
        elif a["street"]:
            out["first_only"] += 1
        elif b["street"]:
            out["second_only"] += 1
        else:
            out["neither"] += 1
    out = {k: out[k] for k in ("n", "line", "first_street", "second_street", "first_right",
                               "second_right", "both", "first_only", "second_only", "neither")}
    out["p"] = ev.mcnemar_exact(out["first_only"], out["second_only"])
    return out
