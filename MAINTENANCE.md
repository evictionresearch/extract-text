# Maintenance

This package is meant to improve on a schedule, not by accident. This file
is the schedule, the procedures behind it, and the running log of model
decisions. If you maintain a fork, adopt the same cadence.

## The cadence

| When | What | How it happens |
|---|---|---|
| Every push and pull request | Full test suite, Python and R | GitHub Actions (`tests.yml`) |
| Monthly, 1st of the month | A "model and dependency review" issue opens automatically with the checklist below | GitHub Actions (`model-watch.yml`) |
| Quarterly, or when a notable local model releases | Full model review (procedure below), decision logged here | Maintainer, prompted by the monthly issue |
| Before any release or external share | PII sweep over tree and history, full checks, version bump in all four places | Maintainer, checklist below |
| Open validation milestones | AI-lane head-to-head against the labeled Washington sets (deterministic re-score: **done 2026-08-20**, see below) | Maintainer, tracked in issues |

## Monthly review checklist

The automated issue carries this list. Close it with notes, even when the
answer is "no change."

1. Is Ollama's model library showing a newer vision-capable model in the
   7 to 14 billion parameter class with an open license? Candidates must run
   on a 16 GB machine.
2. Has the pinned default (`qwen3.5:9b`) received an update tag worth
   re-benchmarking?
3. Do poppler, tesseract, or ollama have releases that change behavior we
   pin (OCR engine, TSV output, API shape)?
4. `pip list --outdated` inside the dev environment: anything security
   relevant in pydantic or Pillow?
5. Are any flags firing at unusual rates in recent runs you know about?
   Rising `no_defendant_address` on a corpus that used to extract cleanly
   usually means a court changed its form layout; that is a new anchor
   waiting to be written.

## Model review procedure

The default local model is a pinned, documented choice, not a moving target.
To evaluate a candidate:

1. **Eligibility.** Vision capable, open weights, license an agency can
   accept (Apache 2.0 or similarly permissive), runs in 16 GB of memory
   through Ollama.
2. **Smoke.** `extract-text extract python/tests/fixtures/synthetic_summons_page1.png
   --engine ai --model CANDIDATE`. It must return the synthetic fields
   correctly and quickly.
3. **Bench.** Run the AI lane over a few hundred documents of real corpus
   you are authorized to hold, on governed storage, with
   `extract-text scan ... --engine both --model CANDIDATE`. Compare
   `address_similarity` distributions and `only_ai_found_address` rates
   against the current default on the same documents.
4. **Score against truth** where labeled data exists, using
   `extract_text.similarity` exactly as the validation work does.
5. **Decide and record.** A switch requires the candidate to beat the
   incumbent on truth-set similarity or coverage without losing speed
   beyond reason. Change `DEFAULT_VISION_MODEL` in
   `python/src/extract_text/ai/vision.py`, update the manual (sections 6
   and 15) and the README, add a row to the decision log below, and bump
   the minor version.

## Model decision log

| Date | Default | Decision and evidence |
|---|---|---|
| 2026-08-18 | `qwen3.5:9b` | Initial pin. Vision-capable, 9.7B parameters, Apache 2.0, runs in 16 GB through Ollama. Benchmarked by Cheng Ren on 300 Pierce County summons page-1 images: structured fields for all 300 in 1:22:40 (about 17 s/page); recovered a handwritten service address OCR could not read. Tag verified against ollama.com/library/qwen3.5/tags on 2026-08-18: `9b` exists at 6.6 GB, and `latest` currently points at the same model (digest `6488c96fa5fa`), so a machine holding either tag is running identical weights. Formal head-to-head against the labeled truth sets is an open milestone. |

## Port fidelity, measured on real documents (2026-08-18)

The deterministic engine is a port of a scanner validated in July 2026 against
5,100+ hand-labeled addresses. The question for this package is therefore not
"is it accurate" but "does it reproduce the tool that was already shown to be
accurate." That was measured by running both engines over the same real
Washington filings and comparing field by field.

**Setup.** 400 documents, sampled with a fixed seed across 15 county-years
(Pierce 2004 to 2017, King 2013, Whatcom), 366 requiring OCR and 34 with a
text layer. Record-level output stayed in the governed data tree; only
aggregates left it.

**Result.** Neither engine raised an error on any of the 400. These fields
were byte-identical across all 400 documents:

- `defendant_address_raw` (mean similarity 1.0000, 100% identical)
- `defendant_zip`, `defendant_anchor`
- `attorney_firm`, `attorney_zip`, `attorney_phone`, `attorney_names`
- `flags`, including the counts of all seven flag types that fired

Address yield was identical at 268/400 (67.0%), and 235/400 (58.8%) came
through with no flag at all. Yield splits 85.3% on text-layer PDFs against
65.3% on OCR, which is the expected penalty for scanned pages.

**Where they differ, and which is right.** Differences concentrate in the
component fields that the deliberate `STREET_RE` deviation touches. A blind
adjudication was run: page images were read independently and the true value
recorded before any engine output was inspected.

- `defendant_street`, 85 differences. Every one traced to direction handling.
  In the 3 that fell in the blind sample, the port was correct and the
  original wrong all 3 times, truncating `SE` to `S` and `SOUTH #208` to `S`.
  This matters more than it looks: 39th Ave S and 39th Ave SE are different
  streets, so the original was not merely incomplete, it was pointing at the
  wrong place.
- `attorney_street` (84) and `attorney_city` (50) move together. 35 cases show
  the original absorbing the first letter of the city into a phantom trailing
  direction, which is what produces a city of "Eattle". The port declines the
  match and recovers the correct city.
- `defendant_names` (36) and `doc_case_number` (3) are pure gains where the
  original returned nothing.

**Regression watch.** Across all fields the port lost 13 values and gained 36.
Every loss sits on a document already carrying a flag (`no_defendant_address`,
`defendant_equals_attorney`, or `case_number_mismatch`), so the port returns
blank exactly where the record was already headed for review. Under
flagged-never-guessed, a blank there is the better answer.

Of the 5 documents where the port produced a *shorter* street than the
original, reading the pages settled it as 2 wins for the port (the original
supplied a wrong direction), 2 wins for the original (it recovered a direction
from the "SO." abbreviation), and 1 tie where OCR interleaved a party name
into the address line and both engines failed.

## Known gaps in the address vocabulary

Found by the run above. These affect **both** engines, so they are inherited
limitations rather than port regressions, and they are the highest-value
improvements available. Measured against the 268 extracted defendant
addresses in that sample:

| Form | Share | Status |
|---|---|---|
| `NE` `NW` `SE` `SW` | 19.4% | handled (this is what the port fixed) |
| `NORTH` `SOUTH` `EAST` `WEST` | 28.4% | handled |
| `N.E.` `S.W.` with periods | 6.0% | **fixed 2026-08-19** |
| `SO.` / `NO.` abbreviation | 3.7% | **fixed 2026-08-19** |
| `SOUTHWEST` `SOUTHEAST` and kin | 0.7% | **fixed 2026-08-19** |

Cause: `DIRECTION` listed single letters before pairs, so `N` won before `NE`
was tried. The `(?!\w)` guard rescued the bare two-letter forms by forcing
backtracking, but a period satisfies the guard, and the spelled-out compounds
and `SO.` were absent from the vocabulary entirely.

**Applied 2026-08-19** (issue #2), together with two unit fixes the first
human rating round showed to matter more: `UNIT` now tolerates a `#` between
the keyword and the identifier ("Apt. # 201"), and `STREET_RE` accepts a
comma before the unit ("Commercial St., Suite 460"), which the old
whitespace-only separator could never reach.

How the decision was made, since the change touches a validated engine and
the truth-set re-score (issue #1) is still blocked:

1. 18 constructed cases, every historical regression guard included: 18 pass.
2. Re-extracted 250 real cards and classified every diff: 50 changed, of
   which 46 gained a unit, 3 were the already-shipped rail fix, 1 gained a
   direction. Zero addresses lost, zero house numbers changed.
3. Scored old vs new against the 24 human-typed corrections from the first
   rating round: **13 better (11 now exact), 10 unchanged, 1 nominally worse**
   — and that one is a wrong-block failure (the "Swanson Pllc" phantom city)
   where old and new are the same wrong address; only its length changed.

Human confirmation of the changed cards is queued for rating round 2. The
next release carrying this change should bump the minor version.

### The line-number rail, measured and partly fixed

An earlier note here called this low priority, on the grounds that a stray
rail digit leaves "a stray token inside an otherwise correct address". **That
was wrong.** Human rating of real output found the rail digit taking the place
of the house number: `13 39 EXAMPLE VALLEY DRIVE` for a house at 39, and
`18 1234 SAMPLE AVE SW` for one at 1234. A wrong house number is a wrong
address, and a plausible one, so a geocoder will place it without complaint.
Two of 24 corrections in the first rating round were this.

Measured on the offending pages, the rails sat at x1 = 0.149 and 0.156, past
the 0.145 band, missing the cutoff by as little as 0.004. They are unmistakable
as columns: on one page fifteen rail digits shared x1 between 0.155 and 0.156.

**What was tried and reverted.** Detecting the column per page and dropping
every member at the word level. It found the rails correctly and produced
cleaner clustered lines, but on 1 filing in 250 it changed which block the
extractor chose, turning a correct defendant address into the plaintiff
attorney's address. The rail digits were evidently propping up a block
boundary the extractor relies on. `layout.rail_columns` keeps the detector,
unused, because it is a sound measurement and may become safe if the block
extractor changes.

**What shipped.** `summons._skip_rail_house_number` rejects a house number in
rail range (1 to 28) when another number follows it that starts a perfectly
good address of its own. It cannot move a block boundary because it runs after
block selection. Over 250 real cards it changed 3 addresses, all correctly,
and lost none. A genuine low house number is safe: "13 39th EXAMPLE AVE S" stays at
13, because "39th" has no space after its digits and cannot begin a match.

## First human-rated results (2026-08-18, one rater, n=71)

A single rater worked through 79 cards of the Washington deck. Small, and one
person, so treat it as a direction finder rather than a rate. It is still the
first time this engine's output has been judged by a human against the page.

**Extraction was judged correct on 66.2% of 71 settled cards.** Well below the
July 2026 similarity scores, which is expected: this test asks whether the
whole address is right, including unit and direction, where the Levenshtein
metric gives credit for being close.

What the 24 typed corrections changed:

| Correction | Count |
|---|---|
| Added a unit or apartment the engine dropped | 11 |
| Fixed a wrong or missing direction | 6 |
| Removed junk the engine added | 3 |
| Other | 3 |
| Added other dropped words | 1 |

**Dropped units are the largest single failure, ahead of directions.** That
reorders the priority in the vocabulary fix: the `UNIT` pattern deserves at
least as much attention as `DIRECTION`. Several corrections show units the
engine never had a chance at, such as a suite following a comma
("Commercial St., Suite 460"), which `(\s+UNIT)?` cannot reach because it
requires whitespace directly after the street.

The round also exposed a parse bug: "and all others residing at" was read as a
party plus a city, producing `1800 OTHERS TEXAS ST, Residing, WA`. "Residing"
is not a city and should never appear in that field.

Two process lessons, both fixed:

- **Probes were monotonous.** All eight the rater saw altered the house number,
  because `corrupt()` tried that first and only fell back to ZIP. A rater
  learns to check the leading digits and the probe stops measuring general
  attention. It now picks at random among house number, ZIP and unit.
- **The guideline was ambiguous on abbreviations.** A card was marked wrong for
  showing `WA` where the page read `WASHINGTON`. The instructions now say
  abbreviations count as matching.

The probes did work as intended otherwise. Both misses took 8 and 9 seconds
against 13 to 31 seconds for every correct answer, so they caught genuine
lapses in attention rather than being unfair.

**Accuracy is not one number.** The same round, broken down:

| Slice | n | Correct |
|---|---|---|
| Whatcom | 44 | 72.7% |
| Pierce | 26 | 53.8% |
| tiff_ocr | 44 | 72.7% |
| pdf_ocr | 20 | 55.0% |
| `to_block` anchor | 58 | 70.7% |

A 19-point gap between two counties in the same state, on one rater's cards.
Small enough to be noise and large enough to check, which is why
`score_ratings.py` now reports accuracy by state, county, year, anchor and
text source as a matter of course. Counties use different forms, vendors and
scanners, so a rule that holds in one can fail in the next, and a single
headline number hides exactly the pattern worth acting on. Older Pierce years
looked worst of all (2005: 25% on 8 cards), which fits: those are the
typewriter-era and fill-in-form filings.

## Handwritten filings: how many there are, and why they are hard to use

Swept 5,817 Washington documents (Pierce, Whatcom, King) on 2026-08-18 looking
for filings whose service address was written by hand. Two things came out of
it, one about the corpus and one about the method.

**Confidence cannot find handwriting.** Tesseract does not return
low-confidence words for pen, it returns nothing at all, so a page with a
wholly handwritten address block still reports about 93 mean confidence from
its printed template. On a hand-labeled example the handwritten page was
indistinguishable from printed ones on every confidence statistic tried,
including confidence measured inside the service block.

What does work is comparing ink against OCR coverage: dark pixels inside the
service band that no word box accounts for. Measured only in the text column,
since pleading rules and the line-number rail otherwise put unexplained ink on
every page. Validated against images, a genuinely handwritten form scored
0.837 and 0.505 where ordinary printed filings scored 0.001 to 0.12.

**They are rare.** Of 4,819 measurable scans:

| Unexplained ink | Documents | Share |
|---|---|---|
| >= 0.25 | 98 | 2.0% |
| >= 0.35 | 51 | 1.1% |
| >= 0.45 | 12 | 0.25% |
| >= 0.55 | 6 | 0.12% |

Precision in the top band is roughly half. Spot-checking found true
handwriting at 0.837 and 0.505, but a printed form using dot leaders
(`.....Candice Vaughn`) scored 0.646 and a printed address inside a ruled box
scored 0.43, both false positives. **The honest rate is about 0.1% to 0.3%**,
so an archive of roughly 52,000 documents holds on the order of 50 to 150
handwritten filings, not thousands. Candidates at or above 0.35 are listed in
the sweep output for review.

**They cannot yet enter a rated deck safely.** A handwritten filing yields no
extracted address, so it cannot be a match/no-match card; it has to be a
transcription card that asks a person to type what they see. But the crop for
one is cut from a printed "TO:" label with no OCR output beneath it, so
word-box redaction has nothing to act on and the defendant's name sits in the
picture. Blanking the first row of ink works on printed-but-unparseable
filings and fails on handwriting, where descenders and the form's ruled lines
join the rows into one band that spans the whole crop. `render_card` refuses
rather than emitting a black rectangle, which means the genuinely handwritten
cards are dropped by the safety guard.

So handwriting needs either per-card human review before use, or a real
handwriting recogniser. It is the clearest case for the AI lane: Cheng Ren's
qwen benchmark recovered a handwritten service address that OCR could not
read, and this sweep is the measurement of how much of the corpus that
capability would unlock.

## The 2026-08-20 improvement pass

Every fix below traces to a failure class found by measurement (the 400-doc
A/B, the human rating round, or reading failed pages). Applied together and
measured together.

1. **No-suffix streets** ("1949 S. Sprague"-shaped), the largest cause of
   `no_defendant_address`. New `parse_address_nosuffix`: one backtracking
   pattern for house + optional direction + at most two name tokens +
   optional unit + a confirming city line. Every use flagged
   `street_no_suffix`. Converted 21 of 159 former failures (13%).
2. **Phantom cities.** "Residing" and firm names before "WA" are vetoed
   (`CITY_VETO`); the city search continues past a vetoed match instead of
   stopping, recovering the real city later in the block.
3. **Dot leaders** collapse to spaces before parsing; **superscript
   ordinals** ("150ᵀᴴ" arriving as "150™") join the street token class;
   **compound suffixes** ("115th St Ct SW", "88th Street Court SW") get an
   optional second type word; **quoted unit identifiers** ('unit "O"') parse.

Two selection rules had to come with it, both learned the hard way:

- **Strict beats no-suffix across the whole ladder.** Anchor priority alone
  let a no-suffix reading of an OCR-scrambled "TO:" block preempt the clean
  strict address a lower anchor had found on the same page. The candidate
  list now sorts strict-first, stable within each class.
- **An attorney collision demotes the winner.** When the chosen street equals
  the attorney's, the first non-colliding candidate on the audit trail takes
  over. On two rated cards this recovered the true defendant address
  ("Bakerview", "Broadway" — both suffix-less, both previously replaced by
  the attorney's office) from filings where the failure had been invisible.

**Measurement.** 85 tests pass, including 10 new. Across 250 real cards:
zero addresses lost, zero house numbers changed. Against the 24 human
corrections: 15 better, 5 same, 4 nominally worse — and every "worse" was
adjudicated on the page image: two are wins (the attorney-collision cards,
where the human had corrected a crop of the attorney block), one is a phantom
city honestly emptied, one is the same wrong block both ways.

**A lesson for the game.** A typed correction validates the region the crop
shows, not the document. Two round-1 corrections faithfully transcribed the
attorney's address because that is what the card showed. Treat corrections on
cards whose extraction later changes blocks as stale, and re-rate them.

## The formal re-score: this engine vs the July truth sets (2026-08-20)

The ground-truth file (`nlp1_paper_data.csv`, 5,171 labeled rows) and the
July validation kit were located on the external archive volume and copied
into the governed data tree, unblocking the milestone. The packaged engine —
port plus every deviation shipped since (direction/unit vocabulary, rail
guard, no-suffix parser, city veto, attorney demotion) — was run over the
**exact documents** the July validation used (the kit's manifests pin them),
and scored with the kit's own `validate.py`, so the metric is byte-for-byte
the paper's.

| Set | n | Yield | Mean ratio | >=0.7 (extr.) | >=0.7 (all) | ZIP agree |
|---|---|---|---|---|---|---|
| King HJP, July | 100 | 90.0% | 0.886 | 90.0% | 81.0% | 94.3% |
| King HJP, **now** | 100 | **92.0%** | **0.888** | **90.2%** | **83.0%** | **94.4%** |
| King thesis, July | 200 | 83.5% | 0.867 | 94.0% | 78.5% | 90.7% |
| King thesis, **now** | 200 | **84.0%** | **0.869** | 94.0% | **79.0%** | **92.1%** |
| King manual / Pierce | 27 | — | — | — | — | unchanged |

**Equal or better on every column of every set; no regression anywhere.**
The July numbers may now be claimed by this engine, not merely inherited
from the ported original.

Why these gains look small next to the strict-metric jump (66% → est. 80-85%
whole-address-correct): this scorer is the paper's forgiving Levenshtein
ratio, where a dropped unit costs a few characters. The improvement pass
mostly fixed exactly the things this metric barely sees. Both numbers are
true; they answer different questions.

## Failure mining at full scale (2026-08-20)

With the archive volume mounted, the validation stopped being a sample: all
5,168 labeled truth cases (of 5,171) have documents on the volume, and the
engine now runs and scores against every one of them in ~36 minutes. That
changed how improvement works. Instead of reading a handful of failures, the
engine's misses were classified programmatically against ground truth, the
dominant classes were read as page images, and each mechanism was fixed and
re-measured on the full set.

**What the mining found.** 903 failures; 683 were "no yield on an OCR'd
PDF" — and 90% of those had readable text and a findable attorney block.
Not scan quality: rules gaps. The mechanisms, each traced on a real page:

- a page-tall OCR smear of the pleading rule seeding a runaway line cluster
  that swallowed the whole service block (fixed structurally in
  `cluster_lines`: junk may join a line, only text-sized words define its
  band);
- superscript ordinals arriving as quote characters ('100" Avenue');
- the "TO THE DEFENDANT(S):" label missing from the anchor vocabulary, and
  junk leads one character wider than its tolerance ("19||");
- hyphenated house-ordinals ("229-17TH STREET"), trailing-period house
  numbers ("2360. NE Park Drive"), "CRT" and OCR's "PI" for "Pl.",
  standalone pipe tokens from split ordinals;
- names glued into `address_raw` when the label line carries both (the
  street match now marks the name/address boundary);
- an incomplete page-1 fragment ending the page scan and shadowing the
  complete service block on page 3 (complete-beats-incomplete, across the
  whole ladder);
- process-server declarations and "must be delivered to:" counsel blocks
  read as defendant stacks (vetoed — and the veto itself was measured,
  found over-broad, and narrowed: its first form cost 34 correct answers
  to prose false-fires).

**Results on the full truth set** (paper metric, kit scorer):

| King thesis, n=4,254 | Yield | Mean ratio | >=0.7 (extr.) | >=0.7 (all) | ZIP |
|---|---|---|---|---|---|
| July 2026 original (200-sample) | 83.5% | 0.867 | 94.0% | 78.5% | 90.7% |
| This engine, before mining | 85.2% | 0.875 | 95.6% | 81.5% | 93.4% |
| This engine, after mining | **92.4%** | **0.907** | **98.3%** | **90.8%** | **96.3%** |

HJP (King 2017, n=877): yield 90.0 -> **95.6%**, mean 0.886 -> **0.926**,
>=0.7-on-extracted 90.0 -> **99.5%**, >=0.7-on-all 81.0 -> **95.1%**.
Per-case scores live in `extract_text_training/_rescore_2026-08-20/full/` on
governed storage.

**The two small sets on the full run, including the one regression.** The
mining pass was scored at three points (`val_scores_before_fixes.csv`,
`val_scores_mid.csv`, `val_scores.csv` in the same directory), which makes
the precision trade legible. The final refuse-rather-than-emit round moved
the four groups as follows, mid to final:

| Group | n | Yield | Mean ratio | >=0.7 (all) |
|---|---|---|---|---|
| King thesis | 4,254 | 94.0 -> 92.4% | 0.873 -> **0.907** | 89.1 -> **90.8%** |
| King HJP | 877 | 96.6 -> 95.6% | 0.892 -> **0.926** | 90.4 -> **95.1%** |
| swipes (Pierce 11, Snohomish 8, King 7, Whatcom 1) | 27 | 100 -> **88.9%** | 0.884 -> 0.913 | 92.6 -> **81.5%** |
| manual (Pierce 6, King 3, Whatcom 1) | 10 | 70.0% flat | 0.941 -> 0.967 | 70.0% flat |

Mean ratio rose on all four, so the surviving answers are better. The
swipes set is the one place the trade did not pay: three correct
extractions became `no_defendant_address` refusals and a fourth fell 0.90
to 0.57 with `defendant_address_incomplete`, against one newly correct.
All four carry flags, so nothing went silently wrong, but a four-document
swing on 27 cases is worth re-checking on the next full run before
treating it as noise. Note this is the full-run swipes group of 27 across
four counties, not the 27 in the manifest re-run table above, which is
King manual 10 plus Pierce 17.

**Round 3 of the game** was rebuilt from this run by `build_truth_round.py`:
356 cards — the 317 remaining engine-vs-truth disagreements (median ratio
0.89: mostly unit/direction shading, no wholesale errors left in the deck),
plus 19 truth-exact cards shown unaltered as yes-probes and 20 one-digit
corruptions as no-probes. Rater time now goes only where the engine and a
hand label disagree, and the swipe adjudicates which one is right.

**The precision trade, made explicitly.** The counsel-block vetoes refuse 87
answers the previous pass emitted: 53 were wrong (attorney offices standing
in for defendants — the classic failure, silent until now), 34 were right.
Refusals are flagged and reviewable; silent wrong addresses are not. Two
documents remain honest losses where the only address on the page sits in
the bottom-right mailing-certificate corner that deliberately belongs to
counsel rules.

## Vision readings as game cards (2026-08-20)

36 documents the improved engine still fails on were read from page images by
a vision model (Claude, in-session). The readings did NOT enter any truth set.
Each became a game card (`V####`, `source=claude-vision`) built by
`build_vision_cards.py`: the reading is the typed guess, the reader's own
name extraction feeds the redaction, and the standard withhold rule applies.
People confirm or reject them by swiping, and `score_ratings.py` reports
accuracy per reader (rules vs claude-vision), so the two are judged on the
same footing.

Of the 36: **28 yielded readings** (21 built into cards; 7 had no locatable
crop anchor and are held for the transcription flow) and **8 were skips** —
and the skips are the finding. Four pro se fill-in forms carried the
**plaintiff's own address or the courthouse's address in the TO field**; a
reader that transcribes the TO block without checking whose name heads it
proposes the wrong household with full confidence. Any AI-lane prompt should
carry this check, and three of the four were handwritten, exactly the
documents the AI lane exists for.

The vision set also included readable handwriting (three filings), compound
suffixes, superscript ordinals, and a "1415 & 1417" dual house number —
coverage the deterministic engine cannot reach today.

**Round 2 deck** (`round2/serve`): 180 cards = 129 whose extraction changed
under the improvement pass + 21 conversions + 21 vision cards + 9 probes.
Round 1 stays frozen for raters mid-deck; the corrections lesson (a
correction validates the shown crop, not the document) applies when
comparing rounds.

## Two prompt-level defects, found and fixed on the corpus (2026-08-22)

The 24-document corpus (`scripts/make_corpus.py`, 4 layouts x 7 image
treatments, gitignored and regenerated on demand) was built because the
degradation set had a ceiling: four of five models scored a flat 1.000 on it,
so it could not rank anything. The corpus does discriminate, and the first two
things it found were both defects in how the task was specified rather than in
how well models read.

**1. The defendant group term became a phantom party.** Every defendant miss
for four of six models was one clause, the caption's trailing "and ALL OTHER
OCCUPANTS": 24 of 24 for glm-ocr, 16 of 16 for minicpm, 12 of 12 for
qwen3.5:9b, 2 of 2 for qwen3.8:27b-mlx. The prompt already lists that term and
asks for it to be dropped. Worse than the score, `_NAME_SPLIT_RE` splits on
"and", so the clause became a second defendant party literally named ALL OTHER
OCCUPANTS, on 12 of 24 pages with the pinned model. Fixed deterministically in
`strip_group_terms()` rather than by asking the model again. Re-benched: all
six models reproduced the predicted scores exactly, no non-defendant field
moved, and defendant similarity reached 1.000 for five of six.

**2. `law_firm` never said whether it wanted the firm or the person.** With the
defendant noise gone, law_firm was the leading defect, and 23 of its 28 misses
across six models were the signing attorney and bar number returned in place of
the firm entity ("Alex B. Counsel, WSBA #99999" for "SAMPLE & SPECIMEN
ATTORNEYS AT LAW"). No post-filter can fix that, since a firm name cannot be
derived from a person's name, so item 4 of the prompt now says to return the
firm itself and names the two things in the same signature block that are not
the firm. This is a deliberate deviation from Cheng Ren's benchmarked prompt,
the second after the appended case_number field.

Measured on the corpus, exact fields out of 144, before and after the prompt
change:

| model | before | after | law_firm misses |
|---|---|---|---|
| qwen3.5:9b (the pin) | 136 | **144** | 5 to 0 |
| minicpm-v4.5:8b | 139 | 141 | 3 to 1 |
| qwen3.8:27b-mlx | 138 | 140 | 1 to 0 |
| gemma4:26b | 132 | 138 | 10 to 4 |
| glm-ocr:latest | 130 | 132 | 2 to 4 |
| gemma4:12b | 104 | 106 | 7 to 5 |

Every model improved on total exact fields and five of six improved on
law_firm.

**The caveat, which is not small.** `glm-ocr` (0.9B) is the exception. Its
law_firm misses went up, its mean fell from 0.980 to 0.960, and its worst page
fell from 0.887 to 0.520. On that page, a noisy layout-3 render, every field
shifted by one and `law_firm` came back as "XYZ Attorney at Law", which is the
example string from the prompt itself. A model small enough to regurgitate the
prompt's examples is a model that a longer field description can destabilise.
Its apparent gains elsewhere are also not what they look like: the prompt
change stopped it tripping `vision_json_fallback`, so its address fields
stopped arriving with escaped newlines. Its before and after are therefore not
a clean law_firm comparison.

**What this does and does not license.** These are synthetic, machine-rendered
pages with a closed vocabulary. A perfect 144/144 for the pinned model means
the task specification is no longer the bottleneck on pages like these. It is
not evidence about real scans, real handwriting, or real firm names, and it
does not move `DEFAULT_VISION_MODEL`. Step 3 of the model review procedure, on
governed storage, remains the only thing that can.

## The 2026-09-30 improvement pass: the first new-user test

Tim ran the package as a new user on 30 real King County summonses in two
layouts (the pre-printed 2000s form and the e-filed 2010s form), corrected
every document on the review page, and sent back the scorer's report
(counts and masked shapes only; see docs/manual.md section 11). Scored
against the engine as it was that morning, the deterministic engine had
the plaintiff right on 0 of 30, the defendants on 5 of 30, the street on 16
of 30, and the unit on 14 of 30; city, state, and ZIP were 87 to 100
percent. Every one of these numbers is on a flagged-first review set, so
they describe the hard cases, not a corpus rate.

Reading the shapes rather than the counts, most of that was a few defects.

- **A comma in the unit.** The street pattern's unit group carries its
  separator, so a comma-led unit (", #12") reached the unit column comma and
  all, and the same comma sat inside the street. Eight of fourteen street
  errors and eight of sixteen unit errors were this one character.
- **Building lines as defendants.** The e-filed form prints the complex's
  name between the tenant and the street in the service block; the block
  reader took any digit-free line before the address as a party. Nine
  documents gained a phantom defendant this way. A line after the first
  name line that carries a building word (APARTMENTS, MANOR, VILLAGE, and
  kin, but not COURT, PLACE, PARK, or HOUSE, which are surnames) is now
  kept out of the parties.
- **The plaintiff reader.** Three separate faults. The flat-text caption
  pattern was allowed to override the positional reader, and on a scanned
  two-column caption it returns whatever sits before "v.", which was rail
  debris ("1]") or the defendant's name with OCR noise in front. The
  positional reader did not recognise the pre-printed form's
  "Plaintiff(s)," label. And a tall case-number stamp beside the caption
  made line clustering glue the plaintiff's two rows into one interleaved
  string. The reader now rebuilds the caption's left cell from its own
  words, cuts each row at the column divider (the first wide gap) instead
  of a fixed x, drops stamp-sized words, recognises the parenthesised
  label, joins a DBA line to the name above it, and falls back to the
  notice sentence ("...started against you ... by X, Plaintiff"). The
  positional result now wins the merge.
- **The case number.** King County stamps the courthouse code onto the
  check digit ("-3SEA"), and the pattern ended in a word boundary that
  cannot fall there. The positional pattern then found nothing, and the
  generic "Case No." pattern fell through to the notice sentence "if no
  case number has been assigned", returning a word fragment. 25 of the 26
  flagged documents were flagged for this. The check digit is now followed
  by a not-a-digit lookahead, and the generic pattern requires a digit.
- **Group terms and debris in names.** The deterministic engine kept
  "et al." (the AI engine already stripped it), and names carried a trailing
  "&", a leading rail fragment, or a parenthetical role. Cleaning now lives
  in `parties.py` and runs for both engines. Names listed with commas
  ("A B, C D, and E F") split when every piece has two or more words.
- **Superscript ordinals.** OCR reads 150TH as 150" or 150°; the pattern
  already accepted those characters, and the street column now says 150TH.
- **Building-plus-apartment units** ("BLDG C Apt # 5") and APARTMENT as a
  unit word were missing from the unit vocabulary.

Two synthetic fixtures now reproduce the two King County layouts
(`synthetic_kc_efiled.pdf`, `synthetic_kc_printed.pdf`, each also as an
image-only PDF for the OCR path), with the stamp, the rail rule, the
"Plaintiff(s)," label, the DBA line, the OCR debris, the building line, and
the notice sentence in them. Every change above has a test on those
fixtures or on invented strings.

What this pass did not touch, because the shapes did not settle it: a
trailing direction dropped from two streets, a city reading with a leading
extra word on a no-suffix street, and the attorney firm on the pre-printed
form (which is a lone attorney, not a firm). The scorer now prints the
masked address block beside each address error, so the next round of
corrections will show what those blocks held.

The measured effect on the 30 documents is in the project's issue tracker
(#17) once Tim re-scans and re-scores; nothing here was verified on real
records inside a session, by design.

## Case files: the first slice of case context (2026-10-02)

The package read the summons and nothing after it. Cheng Ren's 2024
dissertation (https://escholarship.org/uc/item/7f36p8n6) read the whole
Pierce County case file, 56,070 cases from 772,629 PDFs: the summons, the
judgment summary on the motion for default (principal, attorney fee, filing
fee, total), and the sheriff's return on the writ, with the case outcome
taken from which documents were on file (pp. 31 to 36). That work ran on
Microsoft Azure Document Intelligence, a cloud service, with models trained
on about 20 labeled pages each for the summons, chosen to cover many law
firms' formats, and about 10 for the sheriff's return (pp. 35 to 36;
corrected 2026-11-18 from "10 to 20 labeled pages per form").

`extract_text/casefile.py` and `extract-text cases` are the local,
rules-only start on the same ground: document type from the file name, the
case rolled up to answered, default, dismissed, judgment, and sheriff's
return, and the return's outcome read into the dissertation's five
categories. The manual's section 9 has the columns and the rules, including
the two choices that are this package's own.

What is not measured. Every test is synthetic. The file-name rules were
written from the dissertation's description of Pierce County's names and
have not been run on a real folder; the five return wordings are the ones the
dissertation quotes (pp. 35 to 36), and other counties and years may word
them differently. The first run is Tim's, `--names-only` first, and what
comes back into a session is the printed report. The dissertation's stage
counts (Figure 9, p. 46) are the benchmark for Pierce County.

Still to build, tracked in the goal issue: the judgment summary amounts,
filing and return dates, a title reader for collections whose files are not
named for their documents, the AI engine's reading of the same documents,
hand labels for outcomes, and R parity.

## Grading tools and the first graded report (2026-10-07)

Tim graded on the graders' page before the first round with student
graders, and the round's tools changed in response. The organizer's guide
is the manual's "Running a grading round" (section 11).

- **The batch did not hold.** Choosing 10 showed every document, because
  the card style (`display:flex`) overrode the `hidden` attribute the batch
  logic set. Hidden cards now have their own rule.
- **The plaintiff's attorney** (names, firm, address on one line) is on the
  form, the corrections record, and the scorer, but only on documents drawn
  by `review --attorneys N`, since a few dozen answers measure it and asking
  on every document slows grading. Older answers have no attorney block and
  are not scored on it. The AI engine is not scored on attorney names: its
  prompt asks for the firm and not the person who signed. No rescan was
  needed, because scans already carry the attorney columns.
- **`--order random`** serves the graders' documents in random order, so a
  partly graded folder still gives a fair accuracy estimate; worst first
  remains the default for finding failures.
- **Blind double grading.** `--overlap N` puts one randomly drawn shared set
  first for every grader. `extract-text agree` reports field-level agreement
  on it and lists disagreements masked, `--merge` keeps every grader's
  answer (the earlier advice to concatenate files kept only the last one per
  document), and `review --rows` opens the disagreements for settling with
  all answers shown.
- **`review --graders --rows N,N,...`** (added 2026-10-09) is a graders'
  page of just those documents: it records each grader's name and, unlike
  the settling page, shows no other answer. It lets graders re-grade a set
  one person already graded, blind, without that person's answers in the
  shared folder.

**What the first report measured.** 19 documents, all from the top of the
worst-first order (each with a scan flag or an engine disagreement), graded
by one person, 16 of them started
from the AI engine's reading (which flatters that engine). These are the
hardest cases in a 300-document King County sample, not a corpus rate. The
deterministic engine had plaintiff right on 1 of 19, defendants 0, street 1,
unit 10, city 2, state 5, ZIP 5. The AI engine had plaintiff right or nearly
on 19, defendants and street 13 each, unit and city 16 each, state and ZIP
17 each. On the 10 documents with an attorney answer, the deterministic
engine had the names on 5, the firm right or nearly on 5, and the address
on 1; the AI engine had the firm on 7 and the address right or nearly on
10. The page's ordering put every one of these failures in front of a
person first, though the report cannot say whether each carried a scan
flag rather than only an engine disagreement.

Eight of the 19 had no defendant address at all, which empties every
address field at once and accounts for most of the blanks; the scan's
shapes cannot show why, so the next tool is one that says whether the
address is in the document's text at all. Four mechanisms behind the other
failures were confirmed on invented strings: the label filter keeps
"Plaintiff" followed by fill-in underscores as a name; a standalone "ET al"
line is kept as a defendant; an address line led by rail debris passes as a
person's name; and an OCR "$" for "S" inside a name is not repaired. The
deterministic attorney firm takes the role line ("Attorneys for Plaintiff")
or the phone line, which is #25 measured for the first time. Rule fixes are
on hold by Tim's decision of 2026-10-07.

One scorer limitation is known and open: the deterministic engine's
attorney address is compared as its raw block, which can include the firm's
name, so it can count as different from a correct typed address. Comparing
the engine's parsed address parts would remove that.

## History rewritten before publication (2026-10-20)

A pre-publication audit found five example values in the rule file's
comments and docstrings, and in the tests and documentation that quote
them, that the PII sweep never triaged because it skips the rule files by
design. Tim judged them to be real: a case number, a house number and
street from a rating card, and three addresses used to document the
premises anchor and the OCR repair. All were replaced with the synthetic
values on the sweep's whitelist, and because they dated from the first
commits, the replacement was made across the whole history with
`git filter-repo` in a fresh clone, which also left behind the orphaned
commits from the 2026-10-01 force-push. The rewritten history was pushed
to a new repository under the same name; the old one was renamed
`extract-text-vintage` and kept private. Checks on the result: a
history-wide search for every replaced token finds nothing, the fixture
binaries are byte-identical, the sweep is clean, and the 170 tests pass.

Two lessons for the sweep. First, the rule-file skip is a blind spot:
anything quoted in a comment there must be invented, and a reviewer
should read those comments on every release. Second, the whitelist's
own comments must say where a value came from; "from the docs" was not
an answer.

The issues moved to the new repository the same evening and were
renumbered, because the old tracker had three pull requests (#7, #13,
#15) in its sequence and the new one starts clean: old #1 to #6 kept
their numbers, old #8 to #12 became #7 to #11, old #14 became #12, and
old #16 to #36 became #13 to #33 (subtract three). Issue numbers in this
file and in the hq notes dated before 2026-10-20 are the old ones unless
marked.

## The first round settled, and the form for round 2 (2026-10-20)

Two graders returned 300 answers (213 documents, 87 of them graded twice,
including a random 30 held out as the test set). They gave the same
defendants on 70% of the 135 shared pairs, about the AI engine's own
defendants score, so the 49 documents they disagreed on were settled
before any engine work, on the settling page (`review --rows`).

- **The settling page** shows the graders' answers side by side, one row
  per field, with the rows where they differ highlighted and a tally across
  the page. The form starts empty; **Keep this one** fills it from one
  answer, to save as is or edit. A saved settlement is marked `settled`,
  `agree` leaves it out of the graders' figures and stops listing the
  document, and the page shows the attorney box only where a grader
  answered it. It had asked on every card, and 23 settlements saved that
  unread box empty, which reads as "no attorney"; they were repaired by
  appending a copy without the attorney fields (marked `repaired`).
- **Answers were cut at 300 characters**, which shortened one long list of
  plaintiffs. The plaintiff now keeps 3000.
- **Labeling rules** learned while settling are in `GRADING.md`: no Doe
  placeholders, no surname the page does not show, an alias on its
  person's line as "a/k/a", the plaintiff's name without the description
  after it, nothing looked up off the page, the first address when it is
  unclear which is the defendant's. The scorer now also treats "its
  successors and/or assigns" as a description.
- **The form for round 2.** Plaintiffs, like defendants, go one per line;
  the box grows to fit and the answer is saved as one `; `-separated list.
  The attorneys and the firm share one box, one per line, because graders
  could not always tell a lawyer from the firm. Such answers have no
  `attorney_firm`; an engine's names and firm together are scored against
  the lines (`attorneys`), and its firm alone is right when it is one of
  them (`attorney_firm`), which keeps the AI engine, reading only the firm,
  comparable.

On the settled labels the AI engine has defendants right on 20 of the
random 30 (66.7%, against 50.0% on the unsettled labels), so part of its
apparent weakness was disagreement in the labels.

## Fine-tuning the AI engine on the graders' labels (2026-10-20)

The model learns the shape of what it is trained on, and the original
prompt asked for a shape the graders do not record (at most two defendants
on one line, the address as one string). So the fine-tune starts with a
second prompt in the graders' format, and the original stays the default.

- **The graders'-format prompt** (`ai/vision.py`, `lists_prompt`,
  `prompt_format="lists"`) asks for plaintiffs and defendants as lists, the
  defendant's address in parts, and the attorney box as lines plus an
  address, each with the `GRADING.md` rule. The prompt has no case number,
  because no label has one and the model would learn to leave it out. A
  training example whose label never answered the attorney box gets the
  prompt without the attorney items, so it never teaches "no attorney".
- **A Doe entry with a surname** ("JANE DOE" and the tenant's surname,
  "JOHN DOE II") is a placeholder too (`parties.is_placeholder`). The
  group-term rule strips trailing terms only, so ten such entries were
  still in the training labels.
- **The exporter** (`finetune.py`) cleans each label with the package's
  rules and returns counts of what changed: 22 placeholders dropped, 11
  plaintiff descriptions and 49 trailing commas off, 66 round-1 firms
  joined into the attorney lines. The random 30 are the test set and are
  never exported; the flagged 183 split 165 to training and 18 to
  validation (seed in `split.json`).
- **Toolchain**, verified 2026-10-20: `mlx-vlm` 0.7.9 in its own
  environment (it also needs `torch` and `torchvision`, for the Qwen3.5
  processor), base weights `mlx-community/Qwen3.5-9B-bf16`, LoRA rank 16,
  completion-only loss (`--train-on-completions`), `--max-seq-length 4096`
  (a page is about 2,100 image tokens; the default of 2048 would cut the
  answer off). The chat template renders the training prefix and the
  inference prompt identically, thinking off.
- **Scoring** (`scripts/finetune_eval.py`) runs on the held-out 30 with the
  scorer's own `compare`, in this process through mlx-vlm, so a trained
  adapter is scored without any server. Reproduced the settled baseline
  first: the original engine has defendants right on 20 of 30.
- **Serving** is through an OpenAI-style local server (`OpenAIVisionBackend`,
  LM Studio or `mlx_vlm.server`), since Ollama does not load LoRA adapters;
  the backend refuses any host but this machine. Trained weights are
  identifiable derived data and stay in the governed tree.

The overnight run (495 steps, three passes over the 165 rows) finished in
about four hours at 32.1 GB peak memory, validation loss 0.052 at step 100
and 0.031 at the end. Right of the random 30 (attorney fields of 8):

| Field | Original engine | Lists prompt, untuned | Lists prompt, tuned |
|---|---|---|---|
| Defendants | 20 | 27 | 27 |
| Plaintiff | 19 | 23 | 25 |
| Street | 28 | 29 | 30 |
| Unit | 26 | 26 | 27 |
| City | 28 | 30 | 29 |
| State | 28 | 18 | 30 |
| Zip | 28 | 30 | 30 |
| Attorney firm | 6 | 4 | 6 |
| Attorney address | 7 | 5 | 7 |

The untuned column is the same runtime as the tuned one without the
adapter; through Ollama the untuned prompt had defendants right on 26. The
defendants gain is the prompt's; training mostly taught format (the state
as "WA", the firm line). Thirty documents is a small test.

## The graders'-format prompt becomes the default (2026-10-21)

Tim's decision, on the table above. `LocalVisionBackend`, `extract`,
`scan`, and the CLI now default to `prompt_format="lists"`; `--prompt v1`
(or `prompt_format="v1"`) runs the original, so a run made before this date
can be reproduced. A row's `backend` records the prompt
(`local-vision-lists:qwen3.5:9b`; the original's stays `local-vision:...`).
Four changes came with it, all in `ai/vision.py`:

- **The case number is asked again** (`LISTS_ENGINE_PROMPT`), as the
  original prompt asked it, so a scan keeps its case number column and its
  cross-check against the rules engine. The prompt the fine-tune was
  trained with (`LISTS_PROMPT`) is unchanged, byte for byte, and is the one
  a tuned model is run with (`OpenAIVisionBackend`, and the `mlx` lane of
  `finetune_eval.py`).
- **A written-out state becomes its postal code** ("Washington" to "WA"),
  which the untuned model's 12 state misses of 30 were.
- **The firm pick** prefers a line that reads as an office (Law, Legal,
  Offices, PLLC, P.S., a business marker) over a solo attorney's "Attorney
  at Law" line, strips the role line and bar numbers that `GRADING.md`
  keeps out of the box, and keeps every line it does not pick with the
  people. Before, a second office-looking line was dropped. Why the
  untuned model missed 4 firms of 8 is not yet known; the scoring script
  now sorts each miss (firm read as a person, a person read as the firm,
  no firm line, another firm line).
- **The AI reading carries the attorneys' names** (`ai_reading`), so the
  review page can fill the attorney box from the AI engine and the scorer
  scores its names. Readings from the original prompt have none and are
  scored as before.

Measured the same day on the random 30 through Ollama
(`finetune_eval.py --engine ollama --label lists_default_2026-10-21`),
against the lists prompt as scored the night before: state 30 of 30 (was
18), defendants 26, plaintiff 23, street and unit 28, city and zip 30, all
unchanged. The attorney firm stayed at 4 of 8: one answer had no attorney
block, one had no firm line, one took a person for the firm, one another
firm line. The tuned model has it right on 6, so the firm is a training
fix more than a parsing one. The run took 834 s against 444 s the night
before; why is not known.

The case number came back on all 30 and agrees with the rules engine's on
25 of the 27 where that engine read one; the two others are cut short or
misread on the rules side. The model reads the county code the page
prints after the number ("... SEA") and the rules engine drops it, so an
exact comparison agreed on none, for the original prompt too. That made
`engines_disagree_case_number` fire on nearly every both-engines scan.
The cross-check now compares the number without the code (`case_key` in
`pipeline.py`).

## Other reasons extraction fails

Reading the failures rather than counting them changed what looks worth
fixing. In a hand-inspected sample of documents where no address was found,
handwriting was one case in eight. The rest were printed and readable:

- **Streets with no type word.** "5037 So. Orchard", "1419-A South
  Ainsworth", "112 West Meeker". `STREET_RE` requires a suffix, and Tacoma
  in particular names many streets without one. This looks like the single
  largest cause.
- **Dot leaders.** `.....Candice Vaughn`, `....4815 115th St Ct SW....`
  Filler dots run into the tokens and defeat the pattern.
- **Superscript ordinals.** "150<sup>TH</sup> ST. SW" survives OCR as
  something the number pattern does not match.
- **Genuinely absent.** Some summonses simply do not print the defendant's
  address on page one, and returning nothing is correct.

## Round-2 tooling: a draw that excludes round 1, and paired scoring (2026-10-21)

Built on a worktree branch (`round2-tools`) off `ff5aa62`, on synthetic
fixtures only, while the graders'-format default waited for its commit.

- `scan --exclude DIR` (repeatable) leaves out every document of an
  earlier scan, by resolved path and by content hash, so a second round
  never repeats a first-round document even where the same filing sits
  under two names (the Whatcom `eml_` twins). With `--sample` the draw
  walks a seeded shuffle and hashes only what it draws; it therefore
  differs from the draw the same seed gives without `--exclude`.
- `finetune_eval.py --compare A B` scores two saved reading sets document
  by document against the latest corrections: both right, first only,
  second only, both wrong, the rows that flipped, and, per field, how often
  the two agreed and how often the first was right when they agreed. That
  last column is the number that decides whether machine agreement can
  stand in for a grader on later rounds; it is measured on graded rows
  only (`--rows all`, which must never feed training) and recorded here
  before any machine label is used. `--engine rules` saves the
  deterministic engine's columns in the same shape, so the rules engine
  joins the comparison. The logic lives in `finetune.compare_runs`.
- Round 2's shape: two scans of King County with round 1 excluded, a
  random set served with `--order random --overlap 50` as the permanent
  King test set, and a hard set served worst first as the fix set. The
  graders' message drops the report step; the corrections file is all that
  comes back.

## The graders' page needs no terminal (2026-10-26)

Tim asked that graders not have to type commands to start grading. The
graders' page, opened as a plain file, now keeps each Save in the browser
(`localStorage`, keyed by the scan folder's name) and offers **Download my
answers**, which writes `answers_NAME_FOLDER.jsonl` holding every answer so
far, as the page would have sent it to the server. `extract-text import`
turns that file into `corrections_NAME_FOLDER.jsonl` in the scan folder
through the same `build_correction` the server uses, so the record matches
a served save field for field except `saved_at`, which keeps the time the
grader pressed Save. Each answer carries the folder's name and the import
refuses another folder's answers. Tim builds the page; the zip holds only
the `review` folder, so the scan tables, with every document's full text,
no longer leave his machine. The served route is unchanged.

Checked on synthetic fixtures in headless Brave from a `file://` URL: a
save without a name is refused, a save survives a reload, the download
writes the file, and `import` then `agree` read it. Not checked: Safari
and Firefox, whose storage rules for pages opened from files differ from
Chromium's; `GRADING.md` asks for Chrome, the engine tested, and tells
graders not to use a private window.

## Round 2's random answers, and the plaintiff and attorney rules (2026-11-03)

April and Araina graded 130 of round 2's random 200 (50 shared). Before any rule work the committed engine (`9adf8cc`) was scored on all 130, counts only: the 2026-10-29 defendant rules held on documents they had never seen (defendants 79 to 84 right, street 95 to 96, nothing broken). The 130 were then split by a seeded draw (seed 20261103) into 65 for rule work and 65 held out. Masked shapes were read for the development half only; the held-out half was looked at in counts only.

`python/scripts/rules_eval.py` is the before-and-after measurement #8 and #35 asked for. It re-reads every corrected document with the engine as it is, against the scan's saved reading or an earlier run (`--save-rows`, `--against`), and prints per field what a change fixed and broke. `--rows` keeps a held-out set out of the work. Loaded pages are cached in the scan folder, so a second run takes seconds.

The changes, each from a shape on the development rows:

- **Plaintiff.** The caption reader took each row above "Plaintiff," as its own plaintiff. Rows are now joined when the second is a company tail ("LLC,", "PARTNERS L.L.C.,") or the first ends on "OF", "THE", "AND", or "&". A row that is a whole company of its own ("SPECIMEN, LLC") stays a second plaintiff. OCR specks between the name and the label are skipped rather than ending the search or becoming a plaintiff. The court's "IN AND FOR" row is header. A description after a comma ("a public body corporate and politic") is cut. "&" inside one company's name no longer splits it. A "DBA" ends the name, which is GRADING.md's rule (the name only) and what the graders did; the test that expected the trade name kept now expects the owner alone.
- **Attorney.** "ATTORNEY AT LAW" was taken as the firm on 11 of 34 development blocks. It is now a title: the line above it is the solo attorney's name, used as both attorney and office. The scorer counts a name that appears as attorney and firm once, since graders type each line once; on the committed engine this changes no count.
- **Street.** "NO." after the street type is North (not before "#" or a digit, where it means number), a lone "§" after the type is "S", and a glued "PL.SW" is split, which also frees the unit after it.

Results, against the committed engine, right answers:

- Held out (65): plaintiff 20 to 36, attorneys 4 to 12 of 33, firm 17 to 25 of 33; every other field unchanged; nothing broken.
- Development (65): plaintiff 22 to 39, attorneys 2 to 8, firm 17 to 25, street 45 to 47, unit 51 to 53; nothing broken.
- Round 1 (213): plaintiff 33 to 54 (28 fixed, 7 broken), attorneys 25 to 34 (1 broken), firm 29 to 24 (5 broken), every address field unchanged. Each break was read in masked form and is a labeling difference: round 1's answers keep the DBA trade name or the description in the plaintiff, and give "ATTORNEY AT LAW" as the firm, where GRADING.md and round 2 do not.

Open. The graders agree on the plaintiff in only 74 percent of shared documents and on the attorney box in 69 percent, so those answers are weaker ground than the address fields, and 22 shared documents are unsettled. Many attorney answers hold the firm alone where the engine also lists the attorneys from the signature on later pages, which graders do not see. One form family prints the owner as OCR debris before "DBA"; the engine now leaves its plaintiff blank instead of reading the trade name. A numbered street that lost its "th" in OCR is left alone, since the engine cannot tell it from a page that prints it that way.

## "Unknown occupants", the case table, and the first release (2026-11-09)

A King County summons in the 2026-11-09 walk-through listed "UNKNOWN OCCUPANTS" among the defendants, and the engine kept it as a person. It is now one of the group terms in `parties.py`, dropped as "all other occupants" already was; a synthetic test covers it, and a surname "UNKNOWN" alone is kept. Measured with `rules_eval.py` on round 2's 130 graded random documents against the saved `9adf8cc` readings: defendants unchanged (41 of 65 development, 43 of 65 held out; none of the 130 carried the phrase as a defendant), and nothing broken on any field. Every other count matched the 2026-11-03 entry exactly, so nothing else in this day's work moved the rules engine.

The same day added the end of a run to the package: `scan_documents()` in R passes through `sample`, `seed`, and `exclude`, and `case_table()` (R) with `extract_text.casetable` (Python) builds the final table, one row per document with graded answers in place of the engine's readings, matched to each document by full path and applied only while the file's sha256 is unchanged. The getting-started script now runs a sample, two rounds of grading, a full run, and that table, and `docs/changing_rules.md` covers changing a rule on a local copy. The schema had not been regenerated since the evidence boxes of 2026-10-29 and was.

Version 0.3.0 is the first tagged release, with `CHANGELOG.md` started for it. The version string had read 0.2.0 since scaffolding, across copies with different code, so the first release bumps the minor version.

## Form templates: the engine learns a form from a person's boxes (2026-11-09)

Issue #33's fourth step. (Corrected 2026-11-18: this entry first called templates "Cheng Ren's per-form layout learning made deterministic." They are not his method; see "Form templates are not the dissertation's layout method" below.) A form template is one JSON file per printed form: a fingerprint (the form's own printed words with their page positions, those present on at least 80% of the learned pages at the same place, outside every field region and never a case-number, ZIP, or phone shape) and a region per field (the union of the boxes drawn for that field on the review page and of the engine's own boxes on documents a grader left unchanged, with a box whose centre sits more than 0.12 of the page from the others' left out). Pages are grouped into forms by the share of the smaller page's words found on the other at the same position (0.5 or more), after measuring a whole-page shift as the median offset of exact-text matches. A new page matches when at least 60% of a template's fingerprint words are found at their shifted positions; the best template wins and must have at least 12 fingerprint words. On a match, the address region is a new anchor tried before the ladder (`template:<name>` in `defendant_anchor`), the plaintiff region is read before the caption, the attorney region before the bottom-right search, and the case region before the whole page; a region that yields nothing leaves that field to the rules as before. Nothing learned is used until a person approves the file. Code in `python/src/extract_text/templates.py`; CLI `extract-text templates learn|review|approve|list` and `--templates` on `scan`, `extract`, and `rules_eval.py`; R `learn_templates()`, `review_templates()`, `approve_template()`, `list_templates()`, and `scan_documents(templates=)`. The `Extraction` schema gained `template`, and `extracted.csv` a `template` column.

Measured on synthetic pages only, so far (`python/tests/test_templates.py`). A form family the ladder cannot read ("Served upon:" with the service block right of centre, no address in the caption): five graded pages with drawn boxes give one template; a held-out sixth page then reads street, city, ZIP, defendants, plaintiff, attorney, and case number right, where the engine alone read no address; the same page shifted 2.3% right and 1.5% down (a photocopy's margin), and a 200 dpi scan of it read by OCR, both match and read right; a page of another form falls through to the ladder unchanged; the same form with an empty service block matches, reads nothing from the region, and is flagged `no_defendant_address` rather than guessed. A second family the ladder does read ("TO:" block), graded with no boxes drawn: the engine's confirmed boxes alone teach a template whose reading on a held-out page equals the ladder's. The first version of the region reader clipped a unit printed past the right edge of the learned region ("APT 3B" on a street longer than any learned one); the reader now follows a captured line along the printed line until a column-sized gap (0.025 of the page width), and the test covers it. `rules_eval.py --templates` on the first family: street 0 of 6 right before, 6 of 6 after, nothing broken.

The same evening, after Tim's first grading with boxes (Safari; the drag reached the page), three asks: multi-page documents, since an address or the attorney block can sit on a later page; boxes that can be deleted and reshaped; and several boxes per field, each on its page. The review page now renders any page on first request when served (`/page/N/P`, kept in the review folder; `--pages N` for the file-mode graders' page), the engine's evidence boxes carry their page, and every box, the engine's own included, has a cross and four corner handles (Tim's fourth ask, the same afternoon: the engine's boxes did not start out draggable; the first touch of one turns that field's boxes over to the reviewer); the correction's `boxes` became `{field: [{page, box}, ...] | null}` with the bare page-1 form still read. Templates hold a list of regions per field, each with a page; `Match.pages_needed()` makes the engine read pages its default pass skips; the ladder tags a later page's region `template:<name>@p3` as it tags its own anchors. Checked on synthetic four-page bundles with the address on page 3 and the attorney footer boxed on pages 1 and 2 (test_templates.py), on the server route (test_pipeline.py), and in headless Brave against the served page: turn to page 3, draw by pointer events, move, reshape, a second box on page 1, delete by the cross, save, reload, boxes restored with their pages.

A review of the page in headless Brave followed (the evening of 2026-11-09), on seven synthetic documents: a one-page summons, a four-page bundle the engine cannot read, a 200 dpi scan read by OCR, a page with no address, the printed and e-filed King layouts, and a four-page bundle whose address the engine's fallback finds on page 3. Checked: hover titles name the field and whose box it is; a plain click on an engine box changes nothing and enlarges the page; a real move takes the engine's box over at its tight coordinates (the padded outline is display only); a drag too small to be a box is ignored and disarms the field; live boxes do not catch the pointer while a field is armed, so a box can be drawn over one; "Not in this document" nulls the field and hides the engine's boxes; the engine's later-page boxes stay hidden until that page is shown, and the note's button jumps there; a box drawn on page 3 is saved with page 3 and shown only there; saving and reloading restores every box and marks the engine's as replaced; the graders' page opened as a file keeps boxes in the browser across a reload, shows only the pages rendered at build, disables the next arrow at the last rendered page, clamps a jump past it, and hides the note's button when its page was not rendered. Three defects found and fixed by the review: a stray click on an engine box used to turn it into the reviewer's box with identical coordinates; the file-mode page could turn to an unrendered page; and a turned page below the fold did not load because the image was lazy. Outlines are 1 pixel (1.5 dashed for the reviewer's), handles 6 pixels, the delete cross 12 pixels above the top-right corner, labels dropped in favour of hover titles, all at Tim's request after his first session with them.

Tim's first real page then showed a saved answer, boxes and all, that belonged to a different document from the one pictured. Saved answers are keyed by row number, and a folder scanned again with a different draw puts another document at the same row; the answer, its boxes, and its score then all land on the wrong document. Every answer records its document's path and sha256, so `load_corrections()` and `load_answers()` now keep only the answers whose path is the row's document (`belongs`), `stale_corrections()` counts the rest, the scan prints the count, the review page shows it in a banner, and `scan_documents()` warns. Nothing is deleted: the answers stay in `corrections.jsonl`, and they apply again if the folder is scanned back to the same draw. The test scans two fixtures, saves an answer, scans one other document into the folder, and checks that the answer is neither loaded nor shown and that it returns when the first draw is scanned again. The scorer, the case table, `rules_eval.py`, and the template learner already checked the sha256; the page and the plain loader did not.

Not yet measured on real documents. The acceptance in the design brief (`~/offline/evictionresearch/extract-text/notes/2026-11-09_form_templates_design_brief.md`): templates learned from round 1's saved boxes, or from boxes Tim draws on one form family, measured with `rules_eval.py --templates` on round 2's development half and then its held-out half, counts only. Thresholds (0.6 match, 0.5 same-form, 0.8 fixed-word share, 5 pages) are starting points to be tuned on that measurement, not validated values. Open design choices, decided for now and revisable: regions on any page (page 1 only until the same evening's additions); one template per form as grouped by the words of page 1, with `rows` and `name` for a hand-sorted form; fingerprint by words with positions rather than by phrases alone.

## Release 0.4.0: templates, pages, and the first real grading with boxes (2026-11-09)

Tim graded eight random King County documents with boxes on the new page (a fresh folder, `_walkthrough_2026-11-09/sample` in the governed tree, no stale answers). Scored, counts only: plaintiff 6 of 8, defendants 7, street 8, unit 6, city, state, and ZIP 8. The masked shapes gave one rule: a caption that read ", INC a Washington corporation" kept the description as part of the plaintiff's name, because `_DESCRIPTION_RE` required a lowercase word right after the article and the state's name is capitalized. The description now goes with the state's name in it and with no comma before the article (`_DESCRIPTION_AFTER_ENTITY_RE`), with a synthetic test. Measured with `rules_eval.py --against` a run of the 0.3.0 engine from a worktree of the tag: round 2's 130 random documents, plaintiff 75 to 76 right, every other field unchanged, nothing broken; the 8-document sample unchanged (its one plaintiff error has a different shape, a leading three-letter token the grader left out, not settled from the mask). The remaining errors in the sample are one document of its own form with no plaintiff read and a phantom defendant, one unit the OCR gave as a digit where the page prints a letter, and one unit word the rules do not know; none can be fixed blind, and the 50-document grading Tim is doing is the right place to find their shapes. Note on measuring: `python -I` ignores `PYTHONPATH`, so a baseline run from another checkout must drop `-I`; the first comparison here silently used the current engine and reported no change.

The template learner on the eight: six printed forms by the grouping, one with three documents (rows 2, 4, 7 at 0.71 to 0.85 pairwise similarity), two more at 0.26 to 0.38 to that group, and three documents at 0.05 to everything, two of them three-page bundles whose first page is a cover sheet. Too few of any one form for a template; the 0.5 same-form threshold may be tight for scans of one form from different firms, to be judged when the 50 are graded. The `templates` folder beside that sample holds the one unapproved three-document template as a record.

Released as 0.4.0 the same evening at Tim's request, after the form-templates branch was merged to main: pytest 298 green, ruff clean, `R CMD check` OK (tests skipped under check; the R suite passes under testthat), PII sweep clean apart from the gitignored pytest cache, schema regenerated for the `template` field, fixtures untouched (the fixture script gained a multi-page builder whose one-page output is byte-identical), version bumped in the four places, `CHANGELOG.md` moved under 0.4.0, tagged `v0.4.0`.

## Observed engine differences

Notes for whoever runs the AI-lane head-to-head. These are observations from
spot runs, not measured rates; quantifying them is part of that milestone.

- **The AI lane's `law_firm` field absorbs neighbouring signature-block
  lines.** On the synthetic fixture it returned the attorney name, bar
  number, and "Attorneys for Plaintiff" role line along with the firm name,
  where the deterministic engine returned the firm name alone. The value is
  grounded (that text is on the page), so the check that catches invented
  answers does not catch an over-broad one. Expect the firm field to need
  either a tighter prompt or downstream trimming before it is analysis-ready.
- **Address fields agree closely.** Same fixture, similarity 0.818 raw
  against the deterministic answer, comfortably over the same-street
  threshold; the difference is trimming, not content.

## 0.4.1: the instructions in one order, and two R fixes (2026-11-17)

Tim asked whether a new user can go from their own files to a table by following the instructions, and for the answer to be yes before the package goes to King County. A check of the docs against the code on 2026-11-16 found that the getting-started script learned form templates last, from the second graded sample only, after the full scan; that step 6 never told the grader to fix or draw boxes; that no single page gave the procedure without R; and that `review_templates()` and `approve_template()` in R stopped with a Python path error after doing their work (both released in 0.4.0, neither covered by an R test).

What changed: templates are step 8 of the script, learned from the first graded sample, and the full scan (step 9) uses the approved ones; `docs/start_here.md` gives the procedure in eight stages with the terminal command for each; the site's Get started page, `docs/changing_rules.md`, `docs/grading_with_boxes.md`, and the README follow the same order; the two R functions return their path as text, with a test for approval.

Checked on made-up documents only. The script's calls from step 4 on and the terminal route were each run end to end on eight pages of the test suite's 'Served upon:' form, a helper standing in for the person at the review page. By the rules alone the engine read defendants and street on 0 of 6 graded pages; with the template learned from those 6 and approved, all 8 pages matched it and scored 8 of 8. That shows the mechanism on one made-up form and says nothing about real accuracy. The review page in a browser was not exercised in this check. No real-document measurement of templates exists yet.

`test_a_shifted_scan_of_the_form_is_recognized` failed on the Ubuntu runner from 0.4.0 at its OCR-scanned half and passed on macOS. Diagnosed 2026-11-17 by drawing the test's made-up scan on a Mac in each font: the runner drew it in DejaVu Sans, whose wider letters move the words, so the template learned from the Helvetica PDFs found 63% of its words on the unshifted page and 55% on the shifted one, under the 60% a match needs; in Arial or Liberation Sans it found 100% and 99 to 100%. The fixture now prefers Liberation Sans over DejaVu and CI installs it. The engine was not changed: a form set again in a font with other letter widths is not the same printed form, and the matcher is right to say so. The terminal gained `extract-text case-table` for the final table, so the terminal route finishes without Python code. The PII sweep's three hits in `site/` were shapes in prose and a drawing, now whitelisted with comments, and the diagram's case number is the documented synthetic one.

## A new-user walkthrough, and what it changed (2026-11-17)

Tim asked for the public pages to be read as a newcomer from another state would read them, ahead of two students testing the instructions. Both routes were installed from GitHub into a clean folder on a Mac and run on made-up documents, at `7b7ce16`. The R route ran end to end. Four things stopped a newcomer and five confused one.

What stopped a newcomer. The terminal `pip install` failed with "externally-managed-environment" on Homebrew's Python, and no page mentioned a virtual environment. Two made-up summonses, the package's example with an Oregon and a Texas address, came back with street, unit, and ZIP and with city and state blank, unflagged, and no walkthrough page said the rules expect WA. No page said which document types to scan. And there was no practice folder, so steps 4 to 8 could be tried only on real records.

What confused. Five walkthroughs used three numberings (the site's 8 steps, the script's 13, eight stages in `start_here.md` cut differently). The AI engine read as ready, with `engine = "both"` in the README's install examples. `GRADING.md` spoke to the Network's graders while four pages sent new users to it. The score had no worked reading. And How it works still said 0.4.0.

What changed is listed under Unreleased in `CHANGELOG.md`. Three points of evidence. The practice folder is the repository's own tracked fixtures, 15 made-up documents, fetched as the GitHub zip (9.3 MB); the 24-document bench corpus is not committed and was not used. The load-time binding in `r/R/zzz.R` was tested in four situations with the package installed in a scratch library: a `.venv` in the working directory (the engine is found, where before it was not), the option turned off, `RETICULATE_PYTHON` set (both leave the other Python in place), and no environment yet (the doctor's install message). A `use_virtualenv()` call made before the package loads is superseded with reticulate's warning, and one made after it wins. The four-line state change in `docs/changing_rules.md` was made in a scratch copy for Texas and for Oregon and read the city and state on its made-up page; it was not measured on any real document, and the guide says so.

Not tested: grading in a browser, Windows, a Mac without Homebrew, and the install of the four programs. A state setting in the engine, so that no user edits a pattern, is the lasting fix and is not built.

## The review page after Tim's own grading (2026-11-17)

Tim graded on the review page and named six things. A box drawn for a field hid the engine's own boxes of that field, so a grader who added the caption box for the defendants had to pick the field again and redraw the service block (seen when the first grading video was recorded on 2026-11-10, and left). The enlarged page kept the zoom-out pointer and "Click to shrink" while a field was picked for drawing. `GRADING.md` did not say what to do with "d/b/a". Several plaintiffs came into the form on one line with semicolons. The rules were a repository away from the page. And nothing said what to do after the last Save.

What changed, all in `write_review()`'s page (`pipeline.py`). The first box drawn for a field starts from the engine's boxes of it, which become the reviewer's, so drawing adds and the cross deletes. The drawing pointer is a crosshair at either size, with a tooltip that says what a drag will do. The plaintiff box is filled one name per line, at build time and when a saved answer or the AI reading fills it; it is still saved as one "; " list. The page opens with the rules in brief and a link to `GRADING.md`, and a served page closes with what to do next. A reviewer's box keeps its cross in view and shows its corner handles only under the pointer, since the engine's one-line boxes now stay on the page as the reviewer's and the handles sat on their first and last letters.

Checked in headless Brave on made-up documents: enlarged with Defendants picked the pointer is `crosshair` and the tooltip names the field; after one drag the answer holds two defendant boxes where the engine had one, both visible, the page still enlarged; one press of a cross leaves one. A new test reads the page's script with `node --check`, because the script lives inside a Python string and one wrong escape (made and caught during this change) stops every button on the page; the test skips where node is absent. The grading video was recorded again with the script in the offline folder, 55.5 seconds, and the save in the recording carried three defendant boxes, the engine's two and the drawn one.

The "d/b/a" wording in `GRADING.md` and in the page's brief rules follows what the engine and round 2's graders already do for the plaintiff (the owner's name only). For a defendant's business it says the business name alone on its own line, without the letters; that part is new wording, for Tim to confirm.

## Which systems the installs need (2026-11-17)

A tester on macOS 14 could not install poppler and tesseract. Checked the same day against each installer's own pages:

- Homebrew (docs.brew.sh/Installation, docs.brew.sh/Support-Tiers): macOS 15 through 27 on Apple chips is supported; macOS 11 through 14 is "unsupported but may work"; Intel Macs are in its lowest tier and it no longer builds ready-made packages for them. The package listings (formulae.brew.sh) show ready-made poppler 26.11.0, tesseract 5.5.4, and python@3.15 for macOS 15, 26, and 27 on Apple chips and for Linux, and for nothing else.
- WinGet (learn.microsoft.com, Windows Package Manager): Windows 10 version 1809 (build 17763) or later, and Windows 11.
- R 4.6.2 (CRAN): Windows 10 or later; on a Mac, macOS 14 or later on Apple chips, macOS 11 or later on Intel.
- Git for Windows (gitforwindows.org): Windows 10 or later, 64-bit.
- Python 3.12 (docs.python.org): Windows 8.1 or later.
- RStudio (docs.posit.co/ide/user): Windows 11, macOS 15 or later, and Linux.

So the floor is macOS 15 on an Apple chip, set by Homebrew and RStudio, and Windows 10 version 1809 for the programs and R, with Windows 11 for the current RStudio. The Homebrew floor moves up one macOS version each autumn; check these pages again at each release. Not tested here: any install on macOS 14, on an Intel Mac, or on Windows. Issue #37 (poppler and tesseract from conda-forge) would take Homebrew out of the path.

## Issue #37 built, tested, and withdrawn the same day (2026-11-17)

The entry below records an install that brought Python, poppler, and tesseract with the package, from conda-forge. It was built, passed its tests, and was on `main` for about an hour (`22ba96d` to `8c0afd1`). Tim then withdrew it before any release: conda has given him trouble before, and a failure inside it would be hard for a new user, or for us, to work out. Users install poppler, tesseract, and Python themselves, as before. The code is in the history at those commits if the question comes back, and issue #37 stays open with this record.

What stayed from that work, because it has nothing to do with conda: the engine comes as GitHub's zip, so git is not needed; a helper program's stray bytes no longer stop a read; the checkup says where it found each program; the review page shows the page of a PNG or JPEG document; steps 1 and 2 of the walkthroughs in plainer words; and a page for an IT department, rewritten for the programs a user installs. What went: the conda route in `extracttext_install()`, `extracttext_preflight()`, the engine's lookup in its own environment, and the `install` job in the tests workflow.

Checked after the withdrawal, on this Mac: the Python and R suites, and the R install into a fresh virtualenv in a scratch folder. Not tested: the install on Windows by any route, on any version.

## The withdrawn build: poppler, tesseract, and Python with the package (2026-11-17)

Issue #37, built after a tester on macOS 14 could not install poppler and tesseract through Homebrew, and because the install has to work for an analyst at an agency who cannot install programs without IT.

How it works. `extracttext_install()` uses the Miniforge that reticulate keeps for itself (`reticulate::miniconda_path()`), downloading it when absent; reticulate 1.47.0 fetches Miniforge from conda-forge's GitHub releases and on Windows runs it for the current user only, with no PATH or registry change. The install creates the conda environment `r-extracttext` with `python=3.12`, `poppler`, and `tesseract` from conda-forge with `--override-channels`, then installs the engine with pip from GitHub's zip. At load the package binds to the conda environment's Python when it exists and to the virtualenv otherwise. The engine finds each helper program with `documents.tool_path()`: the environment's `bin` (or `Library/bin` on Windows) first, then PATH. It sets `TESSDATA_PREFIX` for its own tesseract when the variable is unset.

Measured on this Mac (macOS 26, Apple chip), in a scratch folder with Homebrew off the search path: the install took 65 seconds on a fast connection and 1.6 GB, of which 1.2 GB is conda's download cache and 251 MB the environment. A fresh R session, with a `.venv` folder in the working directory, read the made-up scanned summons with the environment's own poppler 26.11.0 and tesseract 5.5.4. Six made-up scans matched the Homebrew result in every cell; the two ship the same tesseract version and an identical `eng.traineddata` (same checksum). conda-forge's tesseract carries 125 languages, which is most of its 180 MB. 306 Python tests; the R suite passes with 69 expectations on the conda environment and on the earlier virtualenv. The `conda.anaconda.org` address can be replaced by the `prefix.dev` mirror with `CONDA_CHANNEL_ALIAS`; a dry run resolved all 51 packages from it.

Two ways the install stops were found by trying them. A folder left by an install that was stopped partway made the next run fail with "File or directory already exists"; the install now starts over (`install_miniconda(force = TRUE)`). And reticulate refuses an install folder with a space in its path, which a Windows account named with two words has; the install now stops with a message naming `RETICULATE_MINICONDA_PATH`. Both were run in a scratch folder. The first was found by accident: a test command set its folders wrongly and began an install in the maintainer's own user folder, which left an empty folder there (removed) and replaced the R package in his R library with 0.4.2.

Where each download comes from is the installer's `channel`, `conda`, `pip_index`, and `source` arguments (the first three also environment variables). Run on this Mac: the defaults (69 seconds); the `prefix.dev` mirror with a conda already on the computer and a named package index (27 seconds, no Miniforge download, poppler's record in the environment naming `prefix.dev`); and an environment in a folder the package does not know, named by `RETICULATE_PYTHON`. Each read the made-up scan with the environment's own programs. An organization's internal conda repository or package index was not tried; there was none to try.

Not measured: any real document (the OCR program and its English data are the same files as before on a Mac; on Windows the earlier route used the UB Mannheim build, so Windows users' OCR may differ from before, and a graded folder should be re-scored there). Not tested by hand: Windows, and any computer with locked-down security settings.

The `install` job in the tests workflow runs the install on machines with R and nothing else. On 2026-11-17 (pull request #38) it passed on all six: Windows Server 2025 and 2022, macOS 15 on an Apple chip and on Intel, macOS 26, and Ubuntu. Each built the environment and, from a fresh R session, read the made-up scanned summons with the package's own poppler 26.11.0 and tesseract 5.5.4. On Windows the install step took two minutes and went to `C:/Users/<name>/AppData/Local/r-miniconda`, with the programs in the environment's `Library\bin`. The first run failed on Windows for a reason in the job, not the package (`R CMD INSTALL` in PowerShell, where `R` is shorthand for another command), and GitHub no longer offers a macOS 14 machine, so the version the tester had is untested; conda-forge's packages declare macOS 11 or later. Windows 10 and 11 themselves are untested (the machines run Windows Server).

## Form templates are not the dissertation's layout method (2026-11-18)

Earlier entries here, the website's About page, a comment in `templates.py`, and the rules guide described form templates as a rule-based or deterministic version of the layout method in Cheng Ren's dissertation, and gave its figure as 10 to 20 labeled pages per form. Both statements were wrong. The dissertation's method pages were read again for this correction.

**What the dissertation did** (pp. 34 to 36). It trained a supervised neural network in Microsoft Azure Document Intelligence that "learned both the location and content of interest" (p. 34). It built two summons models, one for filings after 2010 and one for older filings that were not e-filed. Each was trained on about 20 pages, chosen so that each showed a different law firm's format. The labeler highlighted the content on the page image and the tool carried it into a table as text. The model was tested on 10 random first pages; each failure was added to the training set and the model retrained until all 10 passed. The judgment summary and the sheriff's return each had a model of their own, the second from about 10 pages. On 200 random summons pages typed by hand, the addresses scored a median Levenshtein ratio of 1.00 and a mean of 0.95 (pp. 42, 44).

**What a form template does.** No model is trained. Graded pages that share a printed form are grouped, five at least, and the boxes a person drew are joined into a region for each field. On a new document the engine recognizes the form by its printed words, takes the OCR words inside each region, and the written rules read them. A form it does not recognize gets the rules alone.

**Where they differ.**

- The dissertation's model learned what a field holds as well as where it sits. A template knows only where.
- One of its models covered about 20 formats. A template covers one form.
- Its model was measured on 200 random pages. Templates have been measured on made-up pages only.
- It ran on a cloud service. A template runs on the user's own computer, with no model, which is why an agency that does not allow AI can use it.

**What does come from the dissertation.** The idea of learning a form from labeled pages; the rules that read a whole case file ("Case files", above); and the AI engine's first prompt, which is Cheng Ren's with two recorded changes ("Pinned things, and why"), and its first benchmark, which is his.

The floor of five pages for a template is this package's own choice. The dissertation's page counts do not carry over, because its pages each showed a different format.

Changed with this entry: `site/about.qmd`, the module comment and one constant's comment in `python/src/extract_text/templates.py`, the `min_pages` help in the R package, `docs/changing_rules.md`, and the two earlier entries here, each marked where it was corrected.

## A head-to-head on typed addresses, and its reading rule written first (2026-11-19)

A re-evaluation of the package on this date found that every answer graded so far began from an engine's reading: the review form opens with the rules engine's values, shows both engines beside it, and has a button that fills it from the AI engine, which graders pressed on nearly every document of round 2. Such answers find failures well. They cannot compare the two engines, because an engine scored on answers made from its own output is scored too kindly. The project does hold answers that neither engine shaped: the hand-labeled King County addresses of 2013 behind the 2024 paper. The AI engine has never been scored on them (#7), and the harness that scored the rules on them in August was never saved (#8).

`python/scripts/head_to_head.py` is that harness, with `extract_text/evaluate.py` holding the measures. `describe` says what the truth file holds, in counts and masked shapes. `split` writes the manifest once, every case with a summons on disk marked test or dev by a seeded draw. `run` reads a seeded draw with each lane (`rules`; `ai`, the local model reading the page image; `ai-text`, the same model reading the page text through the text backend) and can be stopped and started. `score` prints, for each lane, the paper's measure and a strict one (the same house number and the same standardized street name and direction, the unit apart), each share with its 95 percent interval; the paired counts and exact paired test for each two lanes; and the accept signals, which are a lane's street confirmed by an address list and two lanes reading the same street, each with its coverage and how often the street is right when it holds. `loss` sorts each street the rules missed by the stage that lost it: not in the page text, in the text with no candidate built, a candidate not chosen, or the chosen block parsed wrong (#51).

**The reading rule, written before any run.** The set is the 2013 hand-labeled addresses only, split into a test part of 1,000 cases and a development part before any engine is run on them; the run draws 500 of the test part. The model is `qwen3.5:9b` through Ollama. Where a model is allowed, the model leads on the address if its strict street share beats the rules' by 5 points or more on the 500, with the paired test below 0.05. Otherwise the rules stay primary and the model is the check. The script prints the difference, the test, and whether the rule is met.

**Limits known before the run.** The rules were fitted to all of these addresses on 2026-08-20, so the set flatters the rules, and what it says of them is an upper bound. It is one county and one year. The strict measure splits each typed line with the package's own address patterns, falling back to the first comma; the report counts the lines by how they were split and gives the strict street share for each kind, so a weak split shows.

Checked on made-up documents only: ten tests in `test_evaluate.py`, one of which runs all five commands on three fixtures and fails if any printed line holds a street, a case number, a ZIP code, or a file name. Not yet run on a real document.

**A second reader's review, the same night, before any run.** The `ai` lane was run against `qwen3.5:9b` in Ollama on the seven made-up summons (PDF, scan, TIFF): it read every street, at 5 to 27 seconds a document. The `ai-text` lane, the text backend that `extract(text, backend = "local")` uses, returned no street and no quotation on any of 14 reads at temperature 0, and the backend sets no temperature, so the model's own default of 1 applies. Its checked quotation is therefore empty, and the lane is left out of this run; the reading rule applies to `ai`. The backend's failure belongs with the AI engine's schema and page check (#58). Three changes to the measures came out of the review, all before any run. An engine that puts part of the street in the unit field (the AI engine sometimes moves a direction there) is judged on the whole line it read, so the split between its two fields is not scored as a wrong street. A typed "#5" and a printed "APT 5" count as the same unit. And `loss` no longer assumes the chosen address is the engine's first candidate, since a candidate that matches the attorney's address is passed over. One known gap is left: a typed line with a half house number ("1234 1/2") loses its house number in the package's own address pattern, which the rules engine shares.

**What `describe` showed on the truth file (Tim's run, 2026-11-19, counts only).** 4,254 hand-labeled rows, all King County and all 2013 by case number. 4,195 typed lines split by the package's pattern, 21 by the pattern without a street type, 38 at the first comma, none whole; made-up lines in the most common shapes (lower case, a space before the comma, the state written out, cities such as one ending in "Way") split correctly. 2,264 lines carry a ZIP code and only 230 a unit, so the typists mostly left the unit off. The unit is therefore judged only where the typed line has one, and a unit an engine reads where the line has none is counted, not scored wrong. `describe` now also prints the shapes of the lines that did not split by the pattern.

## A blind check of the typed lines, and shapes for rule work (2026-11-20)

The head-to-head of 2026-11-20 scored each engine against the 2013 typed addresses. On 29 of the 387 test documents where the two engines read the same street, the typed line disagrees with both, so the typed lines have a ceiling, and a strict share against them understates both engines by an amount nobody has measured. A person grading those documents blind measures it. Every answer graded before this date began from an engine's reading (the 2026-11-19 re-evaluation), so none of them can.

**The blind mode of the review page (#50).** `write_review(blind=True)` and `extract-text review --blind` build a page whose form starts empty and which carries nothing an engine read: no reading table, no boxes, no flags or agreement note, no file name or case number, no fill button, and no engine verdict after a save. The order is random, never worst first, because an order by the engines' flags would itself tell the grader something. The server sends a blind answer back to the page without the engines' readings, and its verdict is `answered` or `unreadable`. `fields="address"` asks for the address alone, with a note and "Can't tell from the page". Every answer now records `blind`, `asked`, and `guide_version`; `GRADING_VERSION` in `pipeline.py` and the version line of `GRADING.md` change together, and a test checks they match. The guide on `main` is 0.9; issue #55 makes 1.0 the guide frozen for the gold set, once the trade-name rule is in it. A folder holding `blind.json` is always built blind, so rebuilding its page cannot unblind it.

**The blind check in the harness.** `grade --batch split` builds a page in `OUT/grade_split/` for the documents of the scored part where exactly one of `rules` and `ai` has the strict street (95 on the test 500); `grade --batch rest` does the same for the documents where neither has it (47) and a seeded draw of 30 where both do, as a check of the grader against the typists. The batch folder holds the documents' paths and page counts and nothing any engine read, so the page has nothing to leak. Which group each document is in stays in `key.json`, which the page never reads. The order is a seeded shuffle. A batch is fixed once made: a rebuild finds the same documents and keeps the answers, and `--force` sets earlier answers aside under a dated name rather than deleting them. `score --blind split,rest` prints, per group, how often the blind answer agrees on the strict street with the typed line, the rules, and the model, and how often the typed line differs while an engine, or both, agree with the person.

**Shapes for rule work.** `loss --shapes` prints, for each street the rules lose, the shape of the typed street beside the shape of what the rules read, grouped by loss category: by words (`word_shape`, each run of letters or digits as one mark, so streets of the same build share a shape) and letter by letter (`score.mask`). Per category it says how many the `ai` lane has right where it read the document. It refuses the test part, so no shape from the test part can inform a rule.

**The rules' readings on dev are kept.** `run --lanes rules --part dev --n 0` writes them to `readings/rules.jsonl` beside the test part's (the parts share no case), reading each document's text from the page-text cache that `loss` filled; a second run reads nothing again. Checked on the made-up documents. `score --lanes` holds a score to chosen lanes, since `score` otherwise scores only the documents every lane with readings has read, and `ai-v1` will have read none of dev.

Checked on made-up documents only: 328 Python tests (blind pages on a scan with and without the AI engine, the saved record, the harness's blind check, `ai-v1`, and `loss --shapes` end to end, each failing if a value is printed or put on the page), ruff, the PII sweep, and the blind page served and driven in headless Brave (an empty address form, no box or reading, "Saved." after a save, the answer back in the form on reload). Not yet run on a real document. Not done: a blind option in the R package's `review_documents()`.

## Cheng Ren's prompt as a lane, and its reading rule written first (2026-11-20)

The head-to-head's `ai` lane reads the page image with the default prompt, the graders' format, which keeps only loose position words. Cheng Ren's prompt (`prompt_format="v1"`, "Pinned things, and why") says where on the page each field sits, and it has not been the default since 2026-10-21. The lane `ai-v1` reads with his prompt through the same backend, model (`qwen3.5:9b`), page (1), and resolution (150 dpi), so the only difference between `ai` and `ai-v1` is the prompt. `score` prints the paired test for every pair of lanes it has readings for, and the verdict of the rule below.

**The reading rule, written before any run and approved by Tim as written on 2026-11-20.** On the same 500 documents of the test part (seed 20261119), if `ai-v1` beats `ai` by 3 points or more on strict street, with the paired test below 0.05, his position wording goes into the default prompt for the address. Otherwise the default stays. Either way, the result is recorded as the first measurement of his layout approach on real documents. A win does not swap the whole prompt: this set measures the address only, so names are checked on the graded 2017 documents before any change to the default.

**What this lane is not.** It is his prompt, not his trained page classifier (LayoutLMv2, fine-tuned on 302 labeled pages) or the Azure Document Intelligence model of the dissertation. Neither is in the package; both wait on his answer to which he means.

## Three tools taken from the earlier pipeline (2026-11-27)

The package's line of descent was traced on 2026-11-27 through the three repositories that came before it: the University of Washington Evictions Study pipeline (2018 to 2020), the NLP repository (2020 to 2022), and the repository of the 2024 paper. Ott Toomet wrote most of the first two (the OCR step, a rule-based address extractor, a spaCy address finder and parser, and a Naive Bayes step that picked the premises address from the words around each candidate), with Lucero Mejia on the first spaCy training set; Cheng Ren's first summons reader, of 2021, is in the second. Three things from that work bear on what the head-to-head has measured since 2026-11-19, and each is built here as a measure or a change to the comparison. None changes what the rules engine reads.

**The standardizer's second form.** On the development part the rules lose the street on 739 of 3,254 documents, 426 of them after choosing the right block. Counted from masked shapes (2026-11-25), up to 154 of the 426 fit a spelling the comparison scored as a different street on made-up lines: an ordinal spelled as a word (up to 70), "SO." or "NO." for a direction (up to 67, and 4 more without the period), a quoted letter street (up to 10), and a period with no space after it (up to 4). The counts are shape fits, so upper bounds. The earlier pipeline's address rules already read "so" as south and stripped quotation marks from street names. `standardize.py` now has a form 2 that treats all four alike, and form 1 is kept: `standardize.FORM = 1`, or `--standardizer 1` ahead of a `head_to_head.py` command, prints a table as it was. The change moves every lane's strict figures and the typed lines' keys together, so old and new tables are printed from the same saved readings and both are kept. It also changes the `*_std` columns a scan writes. What form 2 does not do: it does not turn a bare number into an ordinal ("12 ST"; up to 2 documents by shape), and it repairs no misreading.

**A second splitter.** The `v1` prompt's lane has the model return one line and the rules engine's own patterns split it, while the default prompt has the model return the parts (found 2026-11-26). So `ai-v1` against `ai` compares the prompt and the splitter together. `scripts/splitter_check.py` holds each saved line fixed and splits it again, with the package's patterns and with `usaddress`, a small trained address parser that runs locally and shares no code with those patterns (Cheng Ren split addresses with it in 2021; the earlier pipeline checked its parser against libpostal the same way). It prints counts and a paired table for each lane, and reads no document. `usaddress` is an optional install used by that script only. No engine calls it, so the rules engine stays rules.

**The case-file fallback, counted before it is built.** Both of the earlier extractors read every other document in the case folder when the summons gave no address. The package reads one summons a case. On the development part the rules return no address at all on 244 documents. `scripts/case_fallback_check.py` reads the other documents of those cases with the rules engine as it is, takes the first address found, and scores it against the typed address, in counts by document type. Whether the fallback is worth building is read from that count.

Looked at and left out, with the counts that decided it: the earlier pipeline's remaining OCR repairs (a letter S read where a numbered street name has a 5, up to 9 of the 426 by shape; a bracket for a 1, none), because the engine already repairs misread ordinals and house numbers and the rest is too small to justify an engine change before the gold set is graded; the Naive Bayes chooser, because 22 of the 739 losses are a wrong choice of block; and the spaCy and ELMo models, whose job the local model now does.

None of the three has been run on court documents. The tests use made-up lines and folders only.

## Rules round 1: the no-candidate check and two parser faults (2026-11-30)

**Why no candidate was built.** On the development part the rules lose the street on 630 of 3,254 documents after the scorer fix, and 267 of those sit in the group `head_to_head.py loss` calls "in the text, no candidate": the typed street is in the page text and the candidate builder made nothing from it. The local model has the street on 178 of the 267, so the text is mostly readable there. `scripts/no_candidate_check.py` finds the line that holds the typed street in each of those documents and walks it through the builder's stages in the engine's order: whether the anchor ladder scanned the page at all (it stops after a page that gives a complete address), whether the address parser can read the street from the line, and then where the TO: block, the address stack, the premises sentence, and the caption cell each turn it away. It prints one gate per document with how many of them the saved `ai` reading has right, each anchor's own gate, where the line sits on the page, and masked shapes of the line and the two lines on either side. Words are shown as printed only when they are in a fixed list of court-form words written into the script, never taken from a document. The page, premises, and caption gates call the engine's own functions; the TO: block and stack gates come from copies of those two anchors that record where they stop, held to the engine's result by tests on made-up pages, and a document the copy builds but the engine does not is counted apart. Which line holds the street is found by text, so a street printed twice may be judged on a copy the reviewer would not pick. The script has not been run on court documents.

**Two parser faults fixed.** The masked shapes of the "chosen block, parsed wrong" group, and a probe on made-up lines (2026-11-25), pointed to four faults. Two were reproduced and fixed in `parse_address`. "NO." for North ahead of the street name made the parser return no address, because the word was read as the first word of the name and the stopword test then dropped the match; it is now a leading direction when a name and a type word follow it. The same spelling after the type word lost its period in the street column, and the standardizer reads a bare "NO" as a word, so it is now kept. And a number printed ahead of the house number was taken as the house number (about 10 documents by shape, three or five digits ahead of a four- or five-digit house); the rule that skipped a stray pleading-line number now covers any number when the second has three digits or more and the street it starts does not open with a type word, so "1234 5 MILE DR" and "1234 128 ST CT SW" keep their readings. The other two were not changed. A final direction dropped (up to 26 by shape) fits several printed forms on made-up lines, among them "SO" with no period, which the street pattern refuses on purpose, and "NO." ahead of a unit number, which it reads as "number" on purpose; which form the documents carry is not known from the shapes, so any change would be a guess. Extra words taken into the street (11 by shape) did not reproduce as a fault: the street column holds the unit by design and the comparison separates it, so on made-up lines of those shapes the strict street comes out right. The one mechanism found, a street with no type word ahead of a city whose name ends in one ("FEDERAL WAY"), is noted and left. Typed lines are split by the same parser, so these changes move a typed line's key wherever it is printed the same way. None of this has been measured on court documents.

## Rules round 2 (2026-11-30)

**Where it starts.** Run with the round 1 engine on the development part, the no-candidate check found 260 documents in which the page text holds the street and the rules built no candidate. The address parser turned the line away on 180 of them, and the largest single gate (96 documents, the saved `ai` reading right on 74) was a line with a house number and a type word that the street pattern refused. Seven rules were written from the masked shapes of that report. Each failure was first reproduced on a made-up line, and each rule's tests fail on the round 1 engine and pass on this one. The shape counts below are upper bounds, since a mask cannot show which of several printed forms a line holds.

**R1, a street named A.** "1234 A STREET SE #B-12" returned nothing, because "a" is a stopword and the stopword test drops the whole match. About 10 of the 15 documents in the stopword gate have this shape, every one with a direction after the type word. The name may now be the capital letter A alone, directly ahead of a type word, when the type word is followed by a direction, a unit, or a comma (`_a_street`, called from `_first_street_match`). Lower case "a", "A" ahead of any other word, and a type word followed by a verb ("ON MAY 5 A COURT WILL HEAR") stay refused. The risk is prose in capitals with a number, the letter A, a type word, and then a comma or a single direction letter; no such line was found in the made-up forms, but the guard cannot rule it out. A street named A printed with nothing after its type word is still missed.

**R2, a quoted one-letter street.** "101 “B” St. S.E. #C-12" was refused because the opening curly quote was not in the street pattern's name characters (about 11 lines by shape). It is now (`STREET_RE`), and the quotes around a one-letter name right after the house number leave the street column (`_QUOTED_LETTER_RE`), which is how standardizer form 2 writes it. Straight quotes were read before, with the quotes kept; under form 2 they already scored the same. A quoted unit ('unit "O"') keeps its quotes. The risk is small: a quoted word ahead of a type word is now part of a name.

**R3, more ordinal misreads.** Three more readings of a superscript ordinal are name characters and repaired to the ordinal: an opening curly quote ("56“ Avenue"), a registered sign ("145® Street"), and a cent sign after a quote ('5"¢ Street'), in `STREET_RE` and `_ORDINAL_MISREAD_RE` (a few lines by shape). Doubled quotes and a percent sign before a closing quote were already read; the doubled-quote line in the report failed on the dash ahead of it (R4). A number glued to its misread mark with nothing ahead ('12345" St.') is left refused, since it may be house 1234 on 5th or house 123 on 45th.

**R4, a dash between the house number and the street.** "1234 — 56th Avenue South" and "123 —5th Avenue North" were refused because the pattern took only a hyphen there (about 5 lines by shape). An en or em dash now counts, with or without spaces, and leaves the street column. It does not count ahead of a bare number, so "PAGE 2 — 1234 EXAMPLE AVE" is still read as house 1234.

**R5, a direction glued to the house number.** "AT: 1234S. 200th Street" returned nothing; it now reads house 1234, South 200th (`_GLUED_HOUSE_DIRECTION_RE` in `parse_address`, competing by position as the house-number repair does). The letters must be a direction in capitals and a period or a numbered street must follow, which fits the three lines of this shape in the report if their masked letter is a direction. A lettered house number ("1234B Example St", "1234A Sample St") is left as before, which is refused by the street pattern: the standardizer keeps a letter on the house number (`1234A`), and the masks cannot tell a lettered house from a glued direction with no period, so either reading would be a guess. A glued letter inside a unit ("APT 12E.") is not split.

**R6, the "AT:" label.** Many service blocks print "TO: names" over "AT: 1234 Example Ave S, Apt. 5, Sampleton, Washington, 98100". Three failures followed, on about 21 "AT:" lines by shape outside the parser gates. When OCR spoiled the TO: label ("TO;", "A: —") or printed it 90 characters or longer, no block started, and the address stack refused the line because no city line follows it. When the notice paragraph below was scrambled, the block took it in, and its attorney words skipped the whole block (5 of the 10 documents in that gate have an "AT:" line; 2 more have an "ADDRESS:" line). And junk ahead of the label hid it. "AT:" or "At:" at the head of the line, behind up to two short junk tokens, is now a label like "ADDRESS:" (`ADDRESS_LABEL_RE`), and it starts a block only when a house number follows it (`starts_address_block`), so "DATE AT: 9:30 A.M." starts nothing. A labeled line that holds a whole address (a street with a ZIP, or with a city and state) ends the block (`whole_address`). The lines the walk would have taken after it still veto the block on "WSBA" or "TELEPHONE NO." anywhere, and on the other attorney words on a line under 60 characters, the width of a signature block (`block_vetoed`); an "ADDRESS:" line in a signature block with "Attorneys for Plaintiff" under it is still skipped. For an "AT:" label reached without a TO: label, the names come from the line or two above it, after a TO-like label (spoiled or refused) on one of those lines (`names_above`); with no such label, or with a plaintiff word, notice prose, or three digits in a row on the way up, the names are left empty. As a side effect the label is no longer taken for a defendant's name ("PAT EXAMPLE; AT" before). The risks are a short junk word plus "AT:" ahead of a house number on a line that is not a service block, and a scrambled notice paragraph that prints "WSBA" after a labeled address; both are possible and neither was seen in the made-up forms. "OCCUPANTS AT 1234 ...", with no colon, is a different shape and is left.

**R7, the premises sentence in other words.** `PREMISES_RE` took only "premises located at" and "premises situated at". `PREMISES_MORE_RE`, tried where that finds nothing it can read, adds a defined term in parentheses and a colon ("premises (“Premises”) located at: 1234"), "premises commonly known as 1234" (three masked words of 8, 5, and 2 letters; the words are inferred from their lengths, not seen), "premises at 1234", "premises (the “Premises”) in Sample County, Washington, located at 1234", and "located in Sample County, Washington, commonly known as 1234". About 20 lines fit these forms by shape, across four gates. Three guards keep a plaintiff's or attorney's address out: a house number must follow the phrase within three characters, so "the premises at the time of service" is no anchor; the words between "premises" (or "located in") and the phrase stay within one sentence, run 120 characters at most, and hold no plaintiff, attorney, office, or counsel word; and the street read must start at the phrase (its house number one of the first two numbers after it), so the wide retry cannot reach a later address. The risk is a premises sentence that names an address other than the service address; the premises anchor sits ahead of the address stack and the caption in the ladder, so where they disagree it now wins. A street with no type word in a premises sentence is still not read, and "property located at" and "described as" are not anchors.

**Measurement tools.** Round 1's comparison gave totals only, which can hide a swap. `head_to_head.py loss --flags PATH` now also writes one row per drawn case (its place in the seeded draw, whether the rules have the strict street, the loss category, the anchor, and how the typed line split), with no case number or value in it, and `head_to_head.py paired --old --new` counts both right, gained, lost, and both wrong, with the category moves and the anchors of the documents that changed. It refuses two files that are not the same draw. The script takes the engine and the scorer from the package on `PYTHONPATH`, so the old engine's flags come from this same script run with the other working copy's `src` on the path. The scorer splits typed lines with the engine's own parser, so a parser change can move a typed line's key as well as a reading, and `paired` counts the documents whose typed line split another way; a key that moved without a change of split is not caught. In `no_candidate_check.py`, a form word directly ahead of a street type word is now masked, because a form word can be a street's own name and the round 1 report showed one in the clear. Its copy of the TO: block anchor follows R6, its premises gate follows R7, and it names a new gate for a line that sits after a labeled whole address.

**Left alone.** A stopword-led match can swallow the real street after it, because the search does not overlap ("PAGE 1 OF 2. 1234 NE ..."; one document). A leading direction followed by a comma ("12345 S.E, 123RD STREET"; two documents), a direction letter followed by "$" (three), and "§" for S in a leading direction (one) were seen and not changed, since the printed form behind each mask is not known. No rule of round 2 has yet been measured on court documents.

## Release checklist

1. `pytest` green in `python/` (including the live model test on a machine
   that has Ollama).
2. `R CMD check` clean in `r/`, and `roxygen2::roxygenise("r")` run if any
   R documentation changed.
3. `python3 python/scripts/pii_sweep.py` reports clean. This sweeps the
   worktree, untracked files, and every blob in git history for
   case-number and address shapes; only the documented synthetic values
   may appear.
4. Schema regenerated if models changed:
   `python python/scripts/build_schema.py`.
5. Version bumped in **four** places, kept identical:
   `python/pyproject.toml`, `python/src/extract_text/__init__.py`
   (`__version__`), `r/DESCRIPTION`, `CITATION.cff`.
   The docs and the website repeat the version, so change them in the same
   commit: the status line of `README.md`, section 2 of `docs/manual.md`,
   the badge in `site/index.qmd`, Status in `site/how-it-works.qmd` (with
   the release date), and the citation in `site/about.qmd`. Then render
   the site (`cd site && quarto render`).
6. Fixtures regenerated only if their script changed
   (`python3 python/scripts/make_synthetic_fixtures.py`), and the manual's
   example outputs re-checked against them.
7. `CHANGELOG.md`: move everything under "Unreleased" into a new section
   for the version, dated, and leave "Unreleased" empty. Between releases,
   each user-facing change adds its line under "Unreleased" in the same
   commit as the change.
8. Tag as `vX.Y.Z` on the release commit, push the tag, and publish the
   GitHub release with that version's changelog section as its notes.

## Regenerating things

| Artifact | Command |
|---|---|
| `schema/court_record.schema.json` | `python python/scripts/build_schema.py` |
| Synthetic fixtures | `python3 python/scripts/make_synthetic_fixtures.py` |
| R `NAMESPACE` and `man/` | `Rscript -e 'roxygen2::roxygenise("r")'` |

## Pinned things, and why

- **OCR settings** (tesseract LSTM engine, 300 dpi, TSV) are pinned in
  `documents.py` because they are part of what was validated.
- **AI decoding settings** (temperature 0, seed 42, thinking off) are
  pinned defaults in `vision.py` for reproducibility bookkeeping.
- **The vision prompt** deviates from Cheng Ren's benchmarked original in
  two documented ways: the appended `case_number` field, and the `law_firm`
  item saying it wants the firm and not the signing attorney (2026-08-22,
  measured above). Trailing defendant group terms are stripped in code
  rather than asked for, for the same reason.
- **The port note**: `STREET_RE` in `summons.py` deviates from the validated
  Washington scanner in four documented ways: the `(?!\w)` guard on the
  trailing direction (fixes "ST STE 200" and "AVE SEATTLE" misreads), the
  longest-first direction vocabulary with dotted pairs and `SO.`, the unit
  pattern tolerating `#` and a comma separator (all three above, applied
  2026-08-19), and `_skip_rail_house_number` rejecting a pleading line number
  glued to the house number. Each was measured on real documents before
  shipping; the evidence is in this file. The formal re-score landed
  2026-08-20 (sections above), so the full-truth-set numbers are this
  engine's own rather than the ported original's. On the pinned July
  documents it was equal or better on every column of every set; on the
  full sets the later mining pass improved every column of both large King
  sets and regressed the 27-case hand-swiped set, which is recorded with
  the rest of the full-set numbers above.
- **No cloud backend** (Tim, 2026-11-19). The package's fixed rule is that
  everything runs on the user's own computer. Through 0.4.2 it also carried
  an optional backend for a cloud API (`ai/anthropic_backend.py`, the
  `anthropic` extra, `backend="anthropic"`), text only, off unless a user
  installed it and asked for it by name. A re-evaluation of the package on
  2026-11-19 found it at odds with that rule, and it was removed. `extract_ai`
  keeps its `backend` argument and accepts `"local"` only. A backend that
  sends a document, its text, or a reading off the computer does not come
  back without a recorded decision here.
