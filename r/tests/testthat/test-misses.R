# address_misses(): the R surface over extract_text.misses. The report
# itself is tested in python/tests/test_review_reasons.py; this checks the
# plumbing from R, on a scan of one synthetic fixture and made-up answers.

fixtures_dir <- testthat::test_path("..", "..", "..", "python", "tests", "fixtures")
have_fixture_files <- dir.exists(fixtures_dir)
have_system_tools <- all(nzchar(Sys.which(c("pdftotext", "pdfinfo", "pdftoppm"))))

test_that("address_misses refuses an ungraded folder and reports counts only", {
  skip_if_not(extracttext_available(), "Python engine not installed")
  skip_if_not(have_fixture_files && have_system_tools, "fixtures or system tools missing")

  out <- file.path(tempdir(), paste0("misses_", as.integer(Sys.time())))
  res <- scan_documents(file.path(fixtures_dir, "synthetic_summons_efiled.pdf"),
                        out_dir = out, progress = FALSE)
  expect_error(address_misses(res), "No corrections")

  # one made-up answer that moves the unit, with a reason and a note
  scan <- reticulate::import("extract_text.pipeline")$read_scan(out)
  truth <- list(plaintiff = "EXAMPLE PROPERTY LLC", defendants = list("JANE Q. TENANT"),
                street = "1234 EXAMPLE AVE S", unit = "APT 6", city = "Seattle",
                state = "WA", zip = "98100")
  answer <- reticulate::import("extract_text.corrections")$build_correction(
    1L, list(truth = truth, address_reason = "odd_form", address_note = "PLINTHWARBLE"),
    scan[[1]], scan[[2]], out
  )
  writeLines(reticulate::import("json")$dumps(answer), file.path(out, "corrections.jsonl"))

  notes <- file.path(out, "address_notes.txt")
  saved <- file.path(out, "misses.txt")
  report <- address_misses(res, save = saved, notes = notes)
  expect_s3_class(report, "extracttext_report")
  expect_true(any(grepl("odd_form", report)))
  expect_true(any(grepl("^  wrong +1", report)))
  expect_false(any(grepl("EXAMPLE|TENANT|PLINTHWARBLE|1234|98100|Seattle|synthetic", report)))
  expect_equal(readLines(saved), unclass(report))
  expect_equal(readLines(notes), "1\todd_form\tPLINTHWARBLE")
  expect_output(print(report), "graded")
})
