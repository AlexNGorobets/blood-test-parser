# Blood Test Tracker

Parses a folder of blood-test PDF reports, pulls out a chosen set
of lab values over time, and plots each one as a chart with the normal
reference range overlaid. Tested only with [Synevo](www.synevo.ua) *.pdf files (in Ukrainian language). See [blood test names](test_names.txt) as an example of desired list of tracked blood test indicator.

## How it works (short version)

- `in/` — put your source PDF reports here.
- `test_names.txt` — one test name per line; these are the tests that get
  plotted. Names only need to match the *start* of the test's label in the
  PDF (e.g. `Кальцій загальний` matches `Кальцій загальний (сироватка)`).
- `blood_report.py` — the script. It:
  1. Reads every PDF in `in/`, figures out which person the report belongs
     to, and keeps only the files for whichever person appears most often
     (others are dropped with a warning — useful if the folder has a mix of
     family members' reports).
  2. Finds each test from `test_names.txt` in each kept PDF, reads its value,
     unit, and reference interval (picking the right sex/age bracket using
     the `SEX` and `AGE` constants near the top of the script).
  3. Saves one PNG per test into `out/`, with the dates on the X axis, the
     measured values on the Y axis, and the normal range as dashed lines.
- `out/` — generated charts land here (safe to delete and regenerate).

If a test is only found in 0 or 1 files, or a test name matches more than one
row in the same PDF, the script will print a warning/error and tell you what
to fix (usually: add more test names to narrow the match, or edit the `SEX`/
`AGE` constants).

## Installation (Ubuntu)

1. **System packages** — `pdftotext` (from `poppler-utils`) is used to
   extract text from the PDFs, and `python3-venv` is needed to create an
   isolated environment:

   ```bash
   sudo apt update
   sudo apt install -y python3-venv poppler-utils
   ```

2. **Clone/copy this project**, then create and activate a virtual
   environment inside it:

   ```bash
   cd blood
   python3 -m venv venv
   source venv/bin/activate
   ```

3. **Install the Python dependencies**:

   ```bash
   pip install -r requirements.txt
   ```

## Usage

1. Activate the virtual environment (skip if already active in your shell):

   ```bash
   source venv/bin/activate
   ```

2. Drop your blood-test PDF reports into `in/`.

3. Edit `test_names.txt` to list the tests you want plotted (one per line,
   blank lines are ignored).

4. Open `blood_report.py` and check the constants near the top match your
   case:

   ```python
   SEX = "Чоловіки"   # "Чоловіки" or "Жінки" — which reference bracket to use
   AGE = 86           # age in years — which age bracket to use
   ```

5. Run the script:

   ```bash
   python3 blood_report.py
   ```

6. Read the console output — it will warn you about dropped files/tests and
   any reference range it had to approximate. Then check `out/` for one PNG
   per surviving test.

Re-run step 5 any time after adding new PDFs or changing `test_names.txt`;
`out/` is overwritten/added to on each run.
