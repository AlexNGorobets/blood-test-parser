# CLAUDE.md

Guidance for agents working on this repo. See `README.md` for the human
install/usage guide; this file is about how the code works and why.

## What this is

A single-file script (`blood_report.py`) that reads a folder of Synevo lab
PDF reports (Ukrainian), tracks a chosen set of test names over time across
all of them, and plots each as a PNG with its reference range. No framework,
no package structure — keep it that way unless the scope genuinely grows.

## Pipeline (in `main()`)

1. Run `pdftotext -layout` (a subprocess call, not a Python PDF library) on
   every PDF in `in/`.
2. Parse `Клієнт:` / `Дата замовлення:` from the raw text per file.
3. Group files by client name; keep only the files for whichever name has
   the most files (the majority person), drop + warn on the rest. This is
   how the script handles a folder containing a mix of family members'
   reports.
4. For each kept file, tokenize the table into `Row` objects (see below),
   then for each name in `test_names.txt`, find rows whose label
   `startswith` that name (after whitespace normalization).
5. Pull the numeric value and parse the reference interval's bound(s) for
   `SEX`/`AGE` (constants near the top of the script).
6. Drop any test name seen in ≤1 kept file (not enough points for a
   timeline).
7. Plot: one PNG per surviving test into `out/`.

## The parsing gotcha (read before touching `parse_rows`)

The PDFs render as a 4-column table (`Показник` / `Результат` / `Од.` /
`Референтний інтервал`). The obvious approach — find each header word's
character offset in `pdftotext -layout` output and slice every row by those
offsets — **does not work**. The header titles are center-aligned over wide
columns while the actual row data is left/right-aligned at different offsets,
so slicing by the header's x-position misaligns and truncates the data
(confirmed empirically; see conversation history if resurrecting this).

Instead, `parse_rows` tokenizes each line independently using the runs of
2+ spaces that separate real cells in the monospaced layout output
(`ROW_START_RE`, `UNIT_REST_RE`, `CONT_RE`). A row starts when a line matches
`label` + gap + bare number + gap + rest; continuation lines are split by
indentation: indent < `CONT_LABEL_INDENT_MAX` (30 chars) means the line still
carries a wrapped label fragment (e.g. `Простат-специфічний антиген` /
`загальний (ПСА)` — the real test name is split across two lines in the
source PDF), indent beyond that is pure reference-interval continuation
text. If you need to re-derive column boundaries for some new report layout,
don't trust the header row's character positions — derive them from sample
data rows instead.

Multi-line **units** (e.g. `10^9` on the value line, `клітин/л` wrapped onto
the next line) are not reassembled — only the first line's unit token is
kept. This has been fine because every currently-tracked test's unit fits on
one line; if you add a test whose unit wraps, you'll need to extend this.

## Reference-interval bound parsing (`extract_bounds`)

The lab's reference-interval column isn't one consistent shape. Four cases
are handled, checked in this order:

1. Sex line carries its own bound, optionally with an inline age range in
   parens, e.g. `Чоловіки (20-60 років): 30.0 - 400.0` (Феритин).
2. Bare sex line (`Чоловіки:`) followed by nested `AGE: BOUND` lines (ПСА's
   age-bucketed thresholds).
3. No sex line at all — bare `Дорослі:` marker followed by nested
   `AGE: BOUND` lines, no sex split (Кальцій загальний).
4. A single plain bound line with no sex/age structure at all.

`relevant_ref_lines` first truncates the reference block at the first line
that looks like methodology/notes text (`Метод:`, `Реагенти:`, `При `, `*`,
etc. — see `STOP_PREFIXES`) so that trailing device/reagent descriptions
don't get mistaken for bound data.

If `AGE` doesn't fall inside any available bracket for the current `SEX`
(e.g. a lab only publishes a "20-60 years" male bucket, and the patient is
86), the code falls back to the last/only bracket and **prints a warning**
rather than silently guessing or failing. This is a deliberate, user-approved
behavior — don't change it to a hard error or a silent skip without asking.

`parse_bound` returns `(low, high)` with `None` on the open side for
one-sided bounds (`<X`, `≤X`, `>X`, `≥X`) — e.g. PSA's `<4.4` for the ≥70
age bracket renders as a single dashed line, not two.

## Hard-stop behavior (do not soften)

If a test name from `test_names.txt` matches more than one row's label in a
single PDF, the script prints an error naming the offending file and the
matched labels, then `sys.exit(1)` — by explicit user request. This is meant
to force fixing an ambiguous test name (e.g. make sure
`Простат-специфічний антиген загальний` doesn't also match
`...антиген вільний`) rather than silently picking one match or both.

## Known, expected (non-bug) oddity

Creatinine's reference range changes partway through the tracked period in
the real data (the lab appears to have switched reagents/method — different
files legitimately print `62.0-106.0` vs `59.0-104.0` for the same sex). The
chart will show two pairs of dashed lines for that test. This is correct
behavior reflecting what's actually in the source PDFs, not a parsing bug —
don't "fix" it by picking one range.

## Plotting notes

- Reference-bound dashed lines get their value folded into the Y-axis ticks
  themselves (gray, smaller font) rather than drawn as separate text, with
  any auto-tick that would land within 3% of the axis range of a bound
  dropped in favor of the bound's tick. This was a deliberate fix for label
  overlap — see the comment at that call site before changing it.
- Output filenames are ASCII-transliterated (`transliterate_filename`) by
  explicit user preference over keeping Cyrillic filenames.

## Conventions / constraints

- No test suite. Validate changes by running the script against `in/` and
  visually checking the resulting `out/*.png` (dates correct, dashed bounds
  correct, no overlapping text) — don't claim a change works without doing
  this.
- No Python PDF library is used on purpose; `pdftotext -layout` (from
  `poppler-utils`) does the heavy lifting. If adding a dependency, prefer
  stdlib + the existing `subprocess` approach over pulling in a PDF parsing
  library, unless there's a concrete reason the shell-out approach breaks.
- `in/*.pdf` contains real personal medical data and is git-ignored; don't
  add code that assumes these files are present in a fresh clone, and never
  suggest committing them.
- Keep `SEX` / `AGE` as script-level constants (not CLI args) unless asked —
  this was an explicit, deliberate simplification request, not an oversight.
