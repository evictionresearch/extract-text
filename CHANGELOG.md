# Changelog

Every user-facing change to extract-text is recorded here, newest first. A change goes under "Unreleased" when it is made, and moves under a version number when that version is released. The evidence behind each change (measurements, before-and-after counts, decisions) is in `MAINTENANCE.md`. Versions below 1.0 make no promise of a stable interface, so pin the version you build on (see "Installing a specific version" below).

## Unreleased

- The review page asks why an address is wrong. When the address in a form differs from the engine's reading, a list under it ("What went wrong with the address?") offers seven reasons, from "It read the attorney's or the landlord's address" to "Something else", with a box for a few words about the pattern. Both are optional and are saved with the answer as `address_reason` (a short code) and `address_note`, and as two new columns at the end of `corrections.csv`. The graders' page has them too; a blind page does not. Answers saved before this load, score, merge, and import as before.
- `address_misses()` in R, or `extract-text misses --out DIR` at a terminal, counts where the engine's addresses went wrong: right as printed, the same after standardizing, or wrong (none found, an address where the grader says there is none, or a different one); which parts differ; the reasons graders picked, alone and by the rule that found the address; and the commonest masked shapes of the engine's address beside the grader's. Counts for the documents drawn at random are given apart. It prints no name, address, case number, file name, or note; `--notes FILE` writes the graders' notes to a file of their own.
- The case table says which addresses a list of real ones confirms. After `check_addresses()` (or `extract-text check-addresses`), `case_table()` carries `address_check` and `address_suggested` on every row, blank where no check was made and on a row whose street, city, or ZIP a person changed. `extract-text case-table` prints the counts.
- The review page can show just the documents you choose: `review_documents(res, correct = TRUE, only = ...)` in R, `extract-text review --only N,N,...` at a terminal, and `--unlisted` for the documents whose address the list did not confirm. Each form starts from the engine's reading. Chosen documents never count toward the accuracy estimate.
- `extracttext_install()` run a second time now brings in an update. pip kept the engine it had whenever the version number was unchanged, so a second install from GitHub changed nothing (tested 2026-11-30). The terminal instructions give the matching `pip` line.
- The getting-started script prints the share right in percent, checks the addresses against a list, opens the review page on the ones the list did not confirm, and counts the final table by `source` and `address_check`. It carries the practice lines itself. The package's made-up documents come with a made-up address list (`python/tests/fixtures/synthetic_address_points.csv`).
- The manual's accuracy section has the strict measure on 500 King County summonses, with the address-list rows.
- The rules engine reads five more printed forms of a street (rules round 2, `MAINTENANCE.md`): a street named A when a direction, a unit, or a comma follows its type word ("1234 A STREET SE #B-12"); a one-letter street in curly quotes ("101 “B” St. S.E.", written without the quotes in the street column); three more OCR readings of a superscript ordinal (an opening curly quote, "®", and "¢" after a quote); an en or em dash between the house number and the street ("1234 — 56th Avenue"); and a direction glued to the house number when a period or a numbered street follows ("1234S. 200th Street"). A lettered house number ("1234B") is read as before.
- The rules engine treats "AT:" at the head of a line, with a house number after it, as an address label like "ADDRESS:". A labeled line that holds a whole address ends the service block, so a scrambled paragraph below it no longer spoils the block, while "WSBA", "TELEPHONE NO.", and attorney words on a short line below still mark it as an attorney's. Where no TO: label starts the block, the names are taken from a TO-like label on the line or two above, or left empty.
- The rules engine finds the premises sentence in more words: "premises (“Premises”) located at:", "premises commonly known as", "premises at", "premises ... located at" within one sentence, and "located in ... County, commonly known as". A house number must follow the phrase, and the words between hold no plaintiff, attorney, office, or counsel word.
- `head_to_head.py loss --flags PATH` writes one row per drawn case (draw position, right or not, loss category, anchor, how the typed line split), with no case number or value, and `head_to_head.py paired --old --new` compares two such files of the same draw document by document, so a swap that totals hide is counted. In `no_candidate_check.py`, a form word directly ahead of a street type word is masked.
- The rules engine reads "NO." ahead of a street name as North ("1234 NO. 123RD ST"). Before, the parser took it for the first word of the name and returned no address at all. A bare "NO" is still a word. A street that ends in "NO." after its type word now keeps the period in the street column, so the standardized columns read it as N.
- The rules engine skips a number printed ahead of the house number ("123 4817 12TH AVE NE" is house 4817). The rule that already did this for a stray pleading-line number now covers other numbers, on narrower terms: the second number must have three digits or more, and the street it starts must not open with a type word.
- A check for maintainers, `python/scripts/no_candidate_check.py`. Where the rules lose a street that is in the page text and build no candidate from it, it names the stage of the candidate builder that turned the line away (the page, the address parser, the TO: block, the address stack, the premises sentence, the caption), says where the line sits, and prints masked shapes of the line and its neighbours. It reads the development part only and prints counts and masked shapes only.
- The standardized address columns treat four more spellings as the same address: "SO." or "SO" for South and "NO." for North where a direction goes, an ordinal spelled as a word when it is the whole street name ("FIFTH AVE" becomes "5TH AVE"), quotation marks and apostrophes (dropped), and a period run into the next word ("S.123RD" becomes "S 123RD"). Scoring compares standardized streets, so the strict figures change for every engine at once. The earlier form is kept: set `extract_text.standardize.FORM = 1`, or give `--standardizer 1` ahead of a `head_to_head.py` command, to print a table as it was.
- Two checks for maintainers, both on readings the head-to-head has already saved, both printing counts only. `python/scripts/splitter_check.py` splits each saved address line again, with the package's own patterns and with a second splitter (`usaddress`, an optional install: `pip install "extract-text[splitter]"`), to show how much of a score is the split and how much is the reading. `python/scripts/case_fallback_check.py` counts what reading the other documents in a case folder would recover where the summons gave no address. No engine uses the second splitter.
- The review page has a blind mode for gold sets (`extract-text review --blind`, and `write_review(blind=True)` in Python). The form starts empty, and the page shows no engine reading, box, flag, agreement note, file name, or case number, nor a button that fills the form from an engine. Documents come in random order. `--fields address` asks for the defendant's address alone. Every saved answer now records whether it was blind (`blind`), which fields were asked (`asked`), and the version of the grading guide it followed (`guide_version`); `GRADING.md` carries that version on its first lines.
- The head-to-head script gained a blind check (`grade` builds a blind page for a batch of chosen test documents, and `score --blind` compares the answers with the typed line and each engine, in counts), a lane for Cheng Ren's prompt (`ai-v1`), `loss --shapes`, which prints the masked shapes of the streets the rules lose, on the development part only, and `score --lanes`, which scores chosen lanes only.
- The Get started page shows every step three ways, in tabs: R, the terminal, and Python. `docs/start_here.md` gained the eight steps in Python, and the IT checklist, the boxes guide, and the rules guide give the terminal command beside each R line. Reading a document and scanning a folder are Python functions; grading, the score, the templates, and the final table use the `extract-text` command from Python too.
- The README opens with the site's illustration and shows a half-minute video of the package at work on the 15 made-up practice documents: a scan from the terminal, one document on the review page, and the table that comes out. It also says, with a three-line example of each, that the package runs from a terminal, from R, or from Python.
- The About page, the rules guide, and the code's own notes no longer describe form templates as a version of the layout method in Cheng Ren's dissertation. The dissertation trained a model on about 20 labeled pages that covered many law firms' formats. A template stores where one printed form puts each field and lets the written rules read it. `MAINTENANCE.md` has the comparison, with page numbers.
- The package no longer has a cloud backend. `extract_ai(backend = "anthropic")`, the `anthropic` install extra, and the `anthropic` argument of `extracttext_install()` are gone, so no code in the package sends a document, its text, or a reading to a cloud service. Both engines run on your own computer, as before. `backend` still takes `"local"`, so earlier calls run unchanged, and any other value stops with a message that says so.
- A head-to-head script for maintainers and for anyone with typed answers of their own: `python/scripts/head_to_head.py` scores each engine against addresses a person typed, on the same documents, and prints counts only. It reports the 2024 paper's measure beside a strict one, an interval with every share, a paired test between engines, how often the street is right when two signals agree or an address list confirms it, and which stage lost each street the rules missed. The measures are in `extract_text.evaluate`.

## 0.4.2 (2026-11-17)

- The install no longer needs git. The engine is downloaded as GitHub's zip of the repository, so step 1 asks for three programs (poppler, tesseract, and Python), where it asked for four.
- The getting-started script is stripped to its code and one-line notes, 160 lines where it was over 400. The Get started page and `docs/start_here.md` carry the explanation, and what only the script said (checking what is already installed, documents that arrive in a Google Drive folder, fixing every flagged document) moved to the page.
- Steps 1 and 2 of Get started are written for a reader with little computing background: how to install R and RStudio, how to run a line of code, what the install prints, and how to tell when it has finished. `extracttext_install()` ends with "Done. Restart R, then run extracttext_doctor()."
- `docs/it_checklist.md` is a page for an IT department: the three programs and where each comes from, what the rest of the install does and where it goes, the web addresses it needs, and what can stop it on a managed computer.
- `extracttext_doctor()` and `extract-text doctor` say which folder each helper program was found in.
- The review page shows the page of a document that is itself an image (PNG or JPEG). Before, it showed no image for those, which left a grader nothing to check against.
- A helper program that writes bytes that are not text to its error stream no longer stops a read.
- The install pages say which systems the installers need: on a Mac, macOS 15 (Sequoia) or later on an Apple chip, because Homebrew has ready-made poppler, tesseract, and Python for those only; on a PC, Windows 11, with what Windows 10 (version 1809 or later) can and cannot do. A tester on macOS 14 could not install poppler and tesseract.
- On the review page, a box you draw is added to the boxes already there. Before, the first box drawn for a field hid the engine's own boxes of that field, and each had to be drawn again. A box in the wrong place is deleted with its cross, as before.
- While a field is picked for drawing, the pointer is a crosshair on the enlarged page too, and the tooltip says what a drag will do. Before, the enlarged page kept the zoom-out pointer and "Click to shrink".
- The review page lists several plaintiffs one per line in the form, where it showed them on one line with semicolons.
- The top of the review page has the grading rules in brief and a link to `GRADING.md`, and the foot of a served page says what to do after the last Save: score the engine, where the answers are, and what may be sent to the Eviction Research Network.
- The grading video on the Get started page was recorded again to show a drawn box being added and the cross that deletes one.
- `GRADING.md` says what to do with "d/b/a": left out of the plaintiff with the trade name after it, and for a defendant the business on a line of its own without the letters. It also has a "When you are done" section.
- One walkthrough, one numbering. The getting-started script and `docs/start_here.md` now use the same eight steps as the website's Get started page, so step 5 (grade and score) means the same thing in all three. The script's old steps 5, 7, 10, and 11 are folded into the steps they belong to, and its "scan again" block follows step 8. `docs/quickstart.html`, an older page that nothing linked to, is removed.
- The README, the home page, How it works, and the manual say up front that the rules engine is the released tool and the local AI engine is experimental, its test against hand-labeled documents not finished. Examples that ran both engines now run the rules engine.
- The README is cut to what the package is, its status, the eight steps, and a table of where to read what. Install detail, accuracy figures, and the card game's description live in the Get started page, the manual, and `game/README.md`.
- Step 4 says which documents to put in the folder (the rules are built for the summons, and every file gets a row), what documents from outside Washington return (street, unit, and ZIP, with the city and state blank and no flag, seen on made-up Oregon and Texas summonses), and how to practice steps 4 to 8 on the package's made-up documents first.
- `docs/changing_rules.md` has a chapter, "Documents from another state": the four-line change that makes the engine read another state's city and state, tried on the same made-up summonses, with its cautions.
- Step 5 shows how to read a score with a worked example, and what to do when a field is weak.
- The terminal install uses a virtual environment. A plain `pip install` fails with "externally-managed-environment" on Python from Homebrew, Debian, and Ubuntu. The manual's troubleshooting section has the message.
- The R package points R at the engine's own Python environment when it loads, so a `.venv` folder in the working directory no longer makes the engine look uninstalled, and the `reticulate::use_virtualenv()` line is gone from the steps. `RETICULATE_PYTHON`, or `options(extracttext.bind_python = FALSE)` before `library(extracttext)`, turns this off.
- `GRADING.md` now says what belongs in each field for anyone grading. The logistics of a Network grading round (the zip, the Drive folder, sending answers back) moved to `docs/grading_round.md`.
- After a scan, the terminal's closing message gives the review command with `--serve`, which is what lets the page save.
- The Get started page checks for Python before installing the engine, and the manual's install section names every helper program.
- The website has an "Improve it" page: how to tell the Eviction Research Network what the engine gets wrong, with no programming and with what needs a data agreement first, and how to change the rules on your own copy.
- The README has a short "How it works" section ahead of "Get started": the rules engine, the AI engine, and why the two are run together.
- The README's first paragraph cites the *Cityscape* paper, the first to use this method on eviction case records. Address Check, the card game, is described as an earlier tool that is not in current use, and as borrowing two ideas from braindr, not following its whole design; the README no longer calls it the only source of ground truth.
- The README opens with a short description, a pointer to the website's Get started page and the script, and the eight steps in brief. The Get started page names the script at the top.

## 0.4.1 (2026-11-17)

- `docs/start_here.md`: the whole procedure on one page in plain words, eight stages from a folder of documents to a table, followed with the R script or at a terminal.
- The getting-started script learns form templates right after the first sample is graded and scored (step 8), before the whole folder is scanned (step 9), so one full scan uses them and the second graded sample measures them. Before, templates came after the full run, learned from the second sample only, and needed a second full scan.
- `extract-text case-table` builds the final table at a terminal (the same table as `case_table()` in R), so every stage can be run without R or Python code. It prints counts only.
- `review_templates()` and `approve_template()` in R no longer stop with "'PosixPath' object is not subscriptable" after doing their work.
- Step 6 of the getting-started script tells the grader to fix and draw boxes while grading, which the templates step depends on, and the script and README say the three things grading does. Step 1 no longer starts with `remove.packages()`, which stopped with an error on a computer that had never had the package.
- The website's Get started page follows the same order in eight steps: it has the grader fix and draw boxes, adds the forms step before the full scan, and points R at the engine before the checkup.
- `docs/grading_with_boxes.md`: a short guide to grading with boxes and where the grades land, written for any grader.
- Step 4 of the getting-started script says how to bring documents down from a Google Drive folder, and its sample folder and seed are generic again (the 0.4.0 copy carried a test path and seed from Tim's walk-through).

## 0.4.0 (2026-11-09)

- The plaintiff's caption description is dropped when the state's name is capitalized (", a Washington limited liability company") and when no comma precedes it ("INC a Washington corporation"); before, the name kept the description.
- The review page turns pages. A document's other pages are rendered on first request when the page is served, and `--pages N` renders more when building the graders' page. The engine's boxes appear on the page each value came from, and a reviewer can move any box, reshape it at the corners, or delete it, the engine's own included, draw a box on any page, and add another for the same field. Boxes are saved with their page (`{"page": N, "box": [...]}`), and answers saved before this read as page-1 boxes.
- A saved answer applies only to the document it was given for. A folder scanned again with a different draw puts other documents at the same row numbers; the earlier answers stay in `corrections.jsonl` but are no longer shown, scored, or learned from, and the scan, the review page, and `scan_documents()` say how many.
- Form templates. The engine can learn where a printed form puts each field, on any page, from the boxes drawn and confirmed while grading, with no change to the code. The rules still do the reading inside each region. `learn_templates()`, `review_templates()`, `approve_template()`, and `list_templates()` in R, `extract-text templates` at a terminal, and a `templates` argument to `scan_documents()`, `extract-text scan`, and `rules_eval.py`. A template is one readable JSON file per form holding the form's printed words with positions and regions per field, no names or addresses. Nothing learned is used until a person approves it. Matched documents show the form in a new `template` column and `template:<name>` in `defendant_anchor`. The guide is "Teaching the engine a form, without code" in `docs/changing_rules.md`.

## 0.3.0 (2026-11-09)

The first tagged release. It collects everything built since the package began on 2026-08-18.

### Deterministic engine

- Reads e-filed PDFs, scanned PDFs (through tesseract OCR), and TIFF images, and returns one row per document: case number, plaintiffs, defendants, the defendants' service address, the plaintiff's attorney, and other case details. Every value records the rule and the region of the page it came from, and a document that fails a check is flagged rather than guessed.
- Finds the defendants' address by four rules tried in order: the TO: service block, "premises located at", a street line over a city line, and the case caption.
- Rule passes measured against hand-labeled Washington filings on 2026-08-20, 2026-09-30, 2026-10-29 (debris in defendant names, split ordinals such as "12 th"), and 2026-11-03 (plaintiff names that wrap across lines, "ATTORNEY AT LAW" read as a title rather than a firm, street repairs), and 2026-11-09 ("unknown occupants" dropped from defendant names, as "all other occupants" already was).
- Standardized address columns in USPS Publication 28 form: `defendant_house_number`, `defendant_street_std`, `defendant_unit_std`, `defendant_address_std`.
- An address check against a list of real addresses: `check_addresses()` in R, `extract-text check-addresses` at a terminal, with a preset for King County's public address points.
- The field contract, `schema/court_record.schema.json`, includes each value's box on the page.
- A first slice of case context from a whole case file: `extract-text cases` reads document types from file names, case stages, and the sheriff's return.

### AI engine

- A vision language model (qwen3.5:9b by default) running on your own computer through Ollama; nothing is sent to any cloud service.
- The graders'-format prompt is the default since 2026-10-21; the original stays available as `--prompt v1`.
- Run both engines and the package compares their addresses on every document and flags each disagreement.

### Checking the engines

- A review page shows each document's first page beside what the engine read, with boxes drawn where each value was found; a reviewer can correct any field and redraw a wrong box, and every save is written to `corrections.jsonl` on the reviewer's own computer.
- Grading rounds: `extract-text review --graders` builds a page for several graders, `extract-text agree` measures how often they agree, and `extract-text score` measures how often each engine is right. Graders can work without a terminal, opening the page as a file and downloading their answers for `extract-text import`.
- `python/scripts/rules_eval.py` measures a rule change: what it fixed and what it broke, field by field, on graded documents.
- Address Check (`game/`), a card game for phones that produces human-verified address labels.

### R package

- Install from GitHub with `remotes::install_github()` and `extracttext_install()`; `extracttext_doctor()` checks the setup and names anything missing.
- `scan_documents()` shows a progress bar, and takes `sample`, `seed`, and `exclude` to scan a random draw of a folder that leaves out documents already scanned.
- `review_documents()` and `score_documents()` check and score a scan from R, and `case_table()` builds the final table: one row per document, with graded answers in place of the engine's readings wherever a person gave one.

### Documentation

- The README lists what to install first (poppler and tesseract, on Mac and Windows) and why every run needs a graded random sample.
- `getting_started_example_script.R` takes an R user from a test document through a sample, two rounds of grading, a full run, and the final table.
- `docs/manual.md` is the complete guide; `docs/changing_rules.md` shows how to change a rule on your own copy, measure it, and keep it through updates; `GRADING.md` is the graders' guide.

### Privacy

- The repository holds no real court records: every example and test document is synthetic, and `python/scripts/pii_sweep.py` checks the working tree and the full git history. The history was rewritten before the repository went public on 2026-10-20.

### Known limits

- Accuracy has been measured only on Washington filings, and King County's only through 2017.
- The head-to-head test of the AI engine against the labeled sets is not finished.

## Installing a specific version

In R, give the version tag to both install steps, so the R package and the engine match:

```r
remotes::install_github("evictionresearch/extract-text@v0.4.0", subdir = "r")
extracttext::extracttext_install(ref = "v0.4.0")
```

In Python:

```bash
pip install "extract-text @ git+https://github.com/evictionresearch/extract-text@v0.4.0#subdirectory=python"
```
