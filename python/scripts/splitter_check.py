"""Score the saved readings again with the address line split another way.

A lane's strict street depends on two things: the line the engine read,
and how that line was split into a street. This script holds the line
fixed and changes the splitter, on readings the head-to-head has already
saved. No document is read again and no model runs.

    python scripts/splitter_check.py --truth TRUTH.csv --out OUT --part dev --n 0 \\
                                     [--lanes ai-v1,ai,rules] [--save REPORT.txt]

For each lane it prints three columns, in counts:

- `saved`: the street as the lane saved it (what `head_to_head.py score`
  reports)
- `package`: the saved line split by the package's own patterns, the way
  the typed lines are split
- `usaddress`: the saved line split by the second splitter, which shares
  no code with the package's patterns (`extract_text.second_splitter`;
  install it with `pip install "extract-text[splitter]"`, and the column
  is left out when it is absent)

and a paired table of `saved` against each of the others. With `--common`
the lanes are held to the cases every one of them has read, and a second
table sets each pair of lanes side by side with both split the same way.

Read it this way. If `ai-v1` still leads `ai` when both lines are split
the same way, the lead is the prompt's; if the lead goes, it was the
splitter's. If `rules` under `usaddress` gains many streets, the rules
engine's parser is losing addresses its own block already holds.

OUT is the head-to-head's folder in governed storage. What this prints is
counts and shares only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import head_to_head as h2h  # noqa: E402

from extract_text import evaluate as ev  # noqa: E402
from extract_text import second_splitter as ss  # noqa: E402
from extract_text import standardize  # noqa: E402


def report(truths: dict, lanes: dict[str, dict], cases_by_lane: dict[str, list[str]], parse) -> list[str]:
    lines = []
    others = ["package"] + (["usaddress"] if parse else [])
    for lane, readings in lanes.items():
        cases = cases_by_lane[lane]
        n = len(cases)
        lines += ["", f"{lane}: {n} documents"]
        for i, other in enumerate(others):
            c = ss.compare_splitters(truths, readings, cases, "saved", other, parse)
            if i == 0:
                lines += [f"  returned a line              {h2h._pct(c['line'], n)}",
                          f"  saved:     a street {c['first_street']:>5}   strict street right "
                          f"{h2h._pct(c['first_right'], n)}"]
            lines += [f"  {other + ':':<10} a street {c['second_street']:>5}   strict street right "
                      f"{h2h._pct(c['second_right'], n)}",
                      f"             right under both {c['both']}, saved only {c['first_only']}, "
                      f"{other} only {c['second_only']}, neither {c['neither']}; "
                      f"paired p = {c['p']:.4f}"]
    return lines


def between_lanes(truths: dict, lanes: dict[str, dict], cases: list[str], parse) -> list[str]:
    """Each pair of lanes on the same cases, both split the same way."""
    lines = ["", f"Between lanes, both split the same way, on the {len(cases)} cases that all of them have read "
                 "(second minus first, strict street):"]
    names = list(lanes)
    for splitter in ["saved", "package"] + (["usaddress"] if parse else []):
        again = {lane: {c: ss.resplit(lanes[lane].get(c), splitter, parse) for c in cases} for lane in names}
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                c = ev.paired(truths, again[a], again[b], cases)
                lines.append(f"  {splitter + ':':<10} {a + ' / ' + b:<16} both {c['both']}, {a} only "
                             f"{c['first_only']}, {b} only {c['second_only']}, neither {c['neither']}; "
                             f"{100 * c['difference']:.1f} points, p = {c['p']:.4f}")
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--truth", required=True, help="the CSV of typed addresses")
    p.add_argument("--out", required=True, help="the head-to-head's folder in governed storage")
    p.add_argument("--part", choices=("test", "dev"), default="dev")
    p.add_argument("--n", type=int, default=0, help="how many cases of the part to draw (0 for all)")
    p.add_argument("--seed", type=int, default=h2h.DEFAULT_SEED)
    p.add_argument("--lanes", default="ai-v1,ai,rules")
    p.add_argument("--common", action="store_true",
                   help="hold every lane to the cases all of them have read, and compare the lanes")
    p.add_argument("--standardizer", type=int, choices=standardize.FORMS, default=None)
    p.add_argument("--save", default=None, help="also write the report here")
    args = p.parse_args(argv)
    if args.standardizer:
        standardize.FORM = args.standardizer

    out = Path(args.out).expanduser()
    manifest = h2h.read_manifest(out)
    status = json.loads((out / "split.json").read_text())["status"]
    truth_rows = h2h.load_truth(args.truth, status)
    drawn = h2h.drawn_cases(manifest, args.part, args.n, args.seed)
    lanes, cases_by_lane = {}, {}
    for lane in [x.strip() for x in args.lanes.split(",") if x.strip()]:
        got = h2h.load_readings(out, lane)
        if not got:
            continue
        lanes[lane] = got
        cases_by_lane[lane] = [c for c in drawn if c in truth_rows and c in got]
    if not lanes:
        raise SystemExit("no readings for these lanes yet; run head_to_head.py run first")
    if args.common:
        shared = [c for c in drawn if all(c in cases for cases in map(set, cases_by_lane.values()))]
        cases_by_lane = {lane: shared for lane in lanes}
    every = sorted({c for cases in cases_by_lane.values() for c in cases})
    truths = {c: ev.truth_key(truth_rows[c]["plainAddress"]) for c in every}

    parse = ss.usaddress_parse()
    lines = [f"Splitter check on the {args.part} part: saved readings of {', '.join(lanes)}, "
             f"each lane on the drawn cases it has read. Seed {args.seed}. "
             f"Standardizer form {standardize.FORM}.",
             "Shares carry a 95 percent interval in brackets. No document was read again."]
    if not parse:
        lines.append("usaddress is not installed, so its column is left out.")
    lines += report(truths, lanes, cases_by_lane, parse)
    if args.common and len(lanes) > 1:
        lines += between_lanes(truths, lanes, next(iter(cases_by_lane.values())), parse)
    text = "\n".join(lines)
    print(text)
    if args.save:
        Path(args.save).expanduser().write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
