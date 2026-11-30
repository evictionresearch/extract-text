"""Count what reading the rest of the case file would recover.

The rules engine reads one summons per case. The pipeline behind the 2024
paper did one thing more: when the summons gave no address, it read every
other document in the case folder (Ott Toomet's extractors, 2018 to 2022).
This script measures that step before anyone builds it. For each drawn
case where the saved `rules` reading has no street, it reads the other
documents in the case folder with the rules engine as it is, takes the
first address found, and scores it against the typed address.

    python scripts/case_fallback_check.py --truth TRUTH.csv --out OUT --part dev --n 0 \\
                                          [--max-docs 6] [--save REPORT.txt]

Other documents are tried in a fixed order: another summons, the
complaint, then the rest by file name, `--max-docs` at most. Each is read
through the same text layer and OCR path as a scan, on this computer, so
a run takes about as long as scanning that many documents.

OUT is the head-to-head's folder in governed storage. What this prints is
counts, shares, and the package's own document-type words; no name,
address, case number, or file name.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import head_to_head as h2h  # noqa: E402

from extract_text import evaluate as ev  # noqa: E402
from extract_text import standardize  # noqa: E402
from extract_text.casefile import document_type  # noqa: E402

DOCUMENT_SUFFIXES = (".pdf", ".tif", ".tiff")
TYPE_ORDER = ("summons", "complaint")


def other_documents(chosen: Path, max_docs: int) -> list[tuple[Path, str]]:
    """The case folder's other documents with their types: summonses first,
    then complaints, then the rest, each group in name order."""
    if not chosen.parent.is_dir():
        return []
    docs = [(p, document_type(p.name)) for p in sorted(chosen.parent.iterdir())
            if p.is_file() and p.suffix.lower() in DOCUMENT_SUFFIXES and p != chosen]
    docs.sort(key=lambda d: (TYPE_ORDER.index(d[1]) if d[1] in TYPE_ORDER else len(TYPE_ORDER), d[0].name))
    return docs[:max_docs] if max_docs else docs


def check(manifest: dict[str, dict], truths: dict[str, dict], readings: dict[str, dict],
          cases: list[str], read, max_docs: int) -> dict:
    """Counts over `cases`: how many the rules left without a street, how
    many of those have other documents, and what the first address found
    in them is worth."""
    out = Counter(n=len(cases))
    on_file, found_in, right_in = Counter(), Counter(), Counter()
    for case in cases:
        reading = readings.get(case) or {}
        if reading.get("street"):
            continue
        out["no_street"] += 1
        docs = other_documents(Path(manifest[case]["doc_path"]), max_docs)
        if not docs:
            continue
        out["with_other_documents"] += 1
        on_file.update({t for _, t in docs})
        for path, doc_type in docs:
            out["documents_read"] += 1
            try:
                got = read(path)
            except Exception:  # one document must not stop the count
                out["documents_failed"] += 1
                continue
            if got.get("street"):
                out["address_found"] += 1
                found_in[doc_type] += 1
                if ev.compare_address(truths[case], got)["street"]:
                    out["street_right"] += 1
                    right_in[doc_type] += 1
                break
    return {**{k: out[k] for k in ("n", "no_street", "with_other_documents", "documents_read",
                                   "documents_failed", "address_found", "street_right")},
            "on_file": dict(on_file), "found_in": dict(found_in), "right_in": dict(right_in)}


def report(c: dict) -> list[str]:
    lines = [f"  cases drawn and read by the rules              {c['n']}",
             f"  the saved rules reading has no street          {h2h._pct(c['no_street'], c['n'])}",
             f"  of those, the folder holds another document    "
             f"{h2h._pct(c['with_other_documents'], c['no_street'])}",
             f"  other documents read                           {c['documents_read']}"
             + (f" ({c['documents_failed']} failed to read)" if c["documents_failed"] else ""),
             f"  an address found in another document           "
             f"{h2h._pct(c['address_found'], c['no_street'])} of the {c['no_street']}",
             f"  and its strict street is the typed one         "
             f"{h2h._pct(c['street_right'], c['no_street'])} of the {c['no_street']}; "
             f"{h2h._pct(c['street_right'], c['address_found'])} of the addresses found",
             f"  the rules' strict street on all {c['n']} would rise by at most "
             f"{100 * c['street_right'] / c['n']:.1f} points" if c["n"] else ""]

    def by_type(counts):
        return ", ".join(f"{t} {n}" for t, n in sorted(counts.items(), key=lambda kv: -kv[1])) or "none"

    lines += ["", f"  cases with each kind of other document on file: {by_type(c['on_file'])}",
              f"  the address came from: {by_type(c['found_in'])}",
              f"  and was right from: {by_type(c['right_in'])}"]
    return lines


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--truth", required=True, help="the CSV of typed addresses")
    p.add_argument("--out", required=True, help="the head-to-head's folder in governed storage")
    p.add_argument("--part", choices=("test", "dev"), default="dev")
    p.add_argument("--n", type=int, default=0, help="how many cases of the part to draw (0 for all)")
    p.add_argument("--seed", type=int, default=h2h.DEFAULT_SEED)
    p.add_argument("--max-docs", type=int, default=6,
                   help="other documents tried per case, at most (0 for all)")
    p.add_argument("--standardizer", type=int, choices=standardize.FORMS, default=None)
    p.add_argument("--save", default=None, help="also write the report here")
    args = p.parse_args(argv)
    if args.standardizer:
        standardize.FORM = args.standardizer

    out = Path(args.out).expanduser()
    manifest = {r["case_number"]: r for r in h2h.read_manifest(out)}
    status = json.loads((out / "split.json").read_text())["status"]
    truth_rows = h2h.load_truth(args.truth, status)
    readings = h2h.load_readings(out, "rules")
    if not readings:
        raise SystemExit("no rules readings yet; run head_to_head.py run --lanes rules first")
    drawn = h2h.drawn_cases(list(manifest.values()), args.part, args.n, args.seed)
    cases = [c for c in drawn if c in truth_rows and c in readings]
    truths = {c: ev.truth_key(truth_rows[c]["plainAddress"]) for c in cases}

    read = h2h.make_lane("rules", h2h.DEFAULT_MODEL, out / "_cache")
    counts = check(manifest, truths, readings, cases, read, args.max_docs)
    lines = [f"Case-file fallback check on the {args.part} part (seed {args.seed}): where the rules "
             f"read no street from the summons, the first address the rules find in the case's "
             f"other documents, {args.max_docs or 'all'} at most. Standardizer form {standardize.FORM}.",
             "Shares carry a 95 percent interval in brackets."] + report(counts)
    text = "\n".join(lines)
    print(text)
    if args.save:
        Path(args.save).expanduser().write_text(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
