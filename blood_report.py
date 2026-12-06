#!/usr/bin/env python3
"""Parse Sinevo blood-test PDF reports and plot each tracked test over time."""

import re
import subprocess
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
IN_DIR = Path(__file__).parent / "in"
OUT_DIR = Path(__file__).parent / "out"
TEST_NAMES_FILE = Path(__file__).parent / "test_names.txt"

SEX = "Чоловіки"  # reference-interval sex bucket to use ("Чоловіки" / "Жінки")
AGE = 86  # age (years) used to pick the right age bracket in reference intervals

NUM_RE = re.compile(r"^-?\d+(?:[.,]\d+)?$")


def normalize_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def to_float(s: str):
    s = s.strip().replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Transliteration for ASCII filenames
# ---------------------------------------------------------------------------
_translit_map = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e",
    "є": "ie", "ж": "zh", "з": "z", "и": "y", "і": "i", "ї": "i", "й": "i",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch",
    "ш": "sh", "щ": "shch", "ь": "", "ю": "iu", "я": "ia", "'": "",
}


def transliterate_filename(name: str) -> str:
    out = []
    for ch in name:
        lower = ch.lower()
        if lower in _translit_map:
            repl = _translit_map[lower]
            out.append(repl.capitalize() if ch.isupper() and repl else repl)
        elif ch.isalnum() or ch in "-_":
            out.append(ch)
        else:
            out.append("_")
    s = re.sub(r"_+", "_", "".join(out)).strip("_")
    return s


# ---------------------------------------------------------------------------
# PDF text extraction
# ---------------------------------------------------------------------------
def extract_layout_text(pdf_path: Path) -> str:
    result = subprocess.run(
        ["pdftotext", "-layout", str(pdf_path), "-"],
        capture_output=True, check=True,
    )
    return result.stdout.decode("utf-8")


def parse_header_info(text: str):
    """Returns (client_name, order_date) parsed from the document."""
    m_client = re.search(r"Клієнт:\s+(\S.*?)\s{2,}", text)
    m_date = re.search(r"Дата замовлення:\s+(\d{2}\.\d{2}\.\d{4})", text)
    client = normalize_ws(m_client.group(1)) if m_client else None
    order_date = datetime.strptime(m_date.group(1), "%d.%m.%Y") if m_date else None
    return client, order_date


# ---------------------------------------------------------------------------
# Table row parsing
# ---------------------------------------------------------------------------
class Row:
    def __init__(self, label_start, value, unit_start):
        self.label_parts = [label_start]
        self.value = value
        self.unit_parts = [unit_start] if unit_start.strip() else []
        self.ref_lines = []

    def label(self):
        return normalize_ws(" ".join(self.label_parts))

    def unit(self):
        return normalize_ws(" ".join(self.unit_parts))


# A data row starts with: label, a gap of 2+ spaces, a bare numeric value,
# another gap of 2+ spaces, then unit+reference text. Column x-positions are
# NOT reliable here: the header titles ("Показник", "Результат", ...) are
# center-aligned over wide columns while the row data is left/right-aligned,
# so slicing by the header's character offsets misaligns the data. Instead
# each line is tokenized independently using the whitespace runs that
# separate real table cells in this pdftotext -layout output.
ROW_START_RE = re.compile(
    r"^(?P<indent>\s*)(?P<label>\S.*?)\s{2,}(?P<value>-?\d+(?:[.,]\d+)?)\s{2,}(?P<rest>\S.*)$"
)
UNIT_REST_RE = re.compile(r"^(?P<unit>\S+)(?:\s{2,}(?P<ref>.*))?$")
CONT_RE = re.compile(r"^(?P<frag>\S.*?)(?:\s{2,}(?P<ref>.*))?$")
CONT_LABEL_INDENT_MAX = 30  # continuation lines with less indent carry a wrapped label


def parse_rows(text: str, pdf_name: str):
    """Yields Row objects found in the document's data table(s)."""
    pages = text.split("\f")
    for page in pages:
        lines = page.split("\n")

        # Cut off the page footer (page number / print date / disclaimer / signature).
        footer_idx = len(lines)
        for i, line in enumerate(lines):
            if line.strip().startswith("Стор."):
                footer_idx = i
                break
        lines = lines[:footer_idx]

        if not any("Показник" in l and "Результат" in l for l in lines):
            continue  # page without a results table (e.g. cover/notes page)

        current = None
        for line in lines:
            if line.strip() == "":
                if current is not None:
                    yield current
                    current = None
                continue

            m = ROW_START_RE.match(line)
            if m:
                if current is not None:
                    yield current
                um = UNIT_REST_RE.match(m.group("rest"))
                unit = um.group("unit") if um else m.group("rest")
                ref = (um.group("ref") or "") if um else ""
                current = Row(m.group("label"), m.group("value"), unit)
                if ref.strip():
                    current.ref_lines.append(ref.strip())
                continue

            if current is None:
                continue  # non-row text (section/package headers, method blurbs)

            indent = len(line) - len(line.lstrip())
            content = line.strip()
            if not content:
                continue
            if indent < CONT_LABEL_INDENT_MAX:
                cm = CONT_RE.match(content)
                current.label_parts.append(cm.group("frag"))
                if cm.group("ref"):
                    current.ref_lines.append(cm.group("ref").strip())
            else:
                current.ref_lines.append(content)

        if current is not None:
            yield current


# ---------------------------------------------------------------------------
# Reference-interval bound parsing
# ---------------------------------------------------------------------------
STOP_PREFIXES = (
    "Метод:", "Реагенти:", "Аналізатор:", "При ", "*", "Згідно",
    "Показник є", "Діапазон норми", "Виконано на аналізаторі",
    "Цільові рівні",
)

AGE_RANGE_RE = re.compile(r"(\d+)\s*[-–—]\s*(\d+)\s*рок")
AGE_LT_RE = re.compile(r"[<≤]\s*(\d+)\s*рок")
AGE_GT_RE = re.compile(r"[>≥]\s*(\d+)\s*рок")

SEX_LINE_RE = re.compile(r"^(Чоловіки|Жінки)\s*(?:\(([^)]*)\))?\s*:\s*(.*)$")
AGE_BRACKET_RE = re.compile(
    r"^(\d+\s*[-–—]\s*\d+\s*рок\w*|[<≤>≥]\s*\d+\s*рок\w*)\s*:\s*(.*)$"
)
BOUND_RE = re.compile(
    r"^(\d+(?:[.,]\d+)?)\s*[-–—]\s*(\d+(?:[.,]\d+)?)$|^([<≤>≥])\s*(\d+(?:[.,]\d+)?)$"
)


def age_in_range(age, range_text: str) -> bool:
    m = AGE_RANGE_RE.search(range_text)
    if m:
        return int(m.group(1)) <= age <= int(m.group(2))
    m = AGE_LT_RE.search(range_text)
    if m:
        return age < int(m.group(1))
    m = AGE_GT_RE.search(range_text)
    if m:
        return age > int(m.group(1))
    return False


def parse_bound(text: str):
    """'A - B' -> (A, B); '<X'/'≤X' -> (None, X); '>X'/'≥X' -> (X, None)."""
    m = BOUND_RE.match(text.strip())
    if not m:
        return None
    if m.group(1) is not None:
        return to_float(m.group(1)), to_float(m.group(2))
    op, val = m.group(3), to_float(m.group(4))
    if op in ("<", "≤"):
        return None, val
    return val, None


def relevant_ref_lines(ref_lines):
    out = []
    for line in ref_lines:
        if any(line.startswith(p) for p in STOP_PREFIXES):
            break
        out.append(line)
    return out


def extract_bounds(ref_lines, sex: str, age: int, test_label: str, pdf_name: str):
    """Returns (low, high, fallback_warning_or_None)."""
    lines = relevant_ref_lines(ref_lines)

    sex_entries = []  # (sex, age_range_text, rest_of_line, line_index)
    for i, line in enumerate(lines):
        m = SEX_LINE_RE.match(line)
        if m:
            sex_entries.append((m.group(1), m.group(2) or "", m.group(3), i))

    sex_matches = [e for e in sex_entries if e[0] == sex]

    if sex_matches:
        # Case: sex line carries its own bound (possibly with inline age range).
        with_bound = [e for e in sex_matches if e[2].strip()]
        if with_bound:
            exact = [e for e in with_bound if age_in_range(age, e[1])] if any(e[1] for e in with_bound) else []
            chosen = exact[0] if exact else with_bound[0]
            bound = parse_bound(chosen[2])
            if bound is None:
                return None
            warn = None
            if not exact and any(e[1] for e in with_bound):
                warn = (f"no age bracket for age {age} in '{test_label}' ({pdf_name}); "
                        f"falling back to '{sex} ({chosen[1]})'")
            return (*bound, warn)

        # Case: bare sex line ("Чоловіки:") followed by nested age brackets.
        start = sex_matches[0][3] + 1
        end = len(lines)
        for e in sex_entries:
            if e[3] > sex_matches[0][3]:
                end = e[3]
                break
        brackets = []
        for line in lines[start:end]:
            m = AGE_BRACKET_RE.match(line)
            if m:
                brackets.append((m.group(1), m.group(2)))
        if brackets:
            exact = [b for b in brackets if age_in_range(age, b[0])]
            chosen = exact[0] if exact else brackets[-1]
            bound = parse_bound(chosen[1])
            if bound is None:
                return None
            warn = None
            if not exact:
                warn = (f"no age bracket for age {age} in '{test_label}' ({pdf_name}); "
                        f"falling back to '{chosen[0]}'")
            return (*bound, warn)
        return None

    # Case: age-only brackets, typically nested under a bare "Дорослі:" line.
    adult_idx = None
    for i, line in enumerate(lines):
        if line.strip().rstrip(":") == "Дорослі":
            adult_idx = i
            break
    search_lines = lines[adult_idx + 1:] if adult_idx is not None else lines
    brackets = []
    for line in search_lines:
        m = AGE_BRACKET_RE.match(line)
        if m:
            brackets.append((m.group(1), m.group(2)))
        elif brackets:
            break
    if brackets:
        exact = [b for b in brackets if age_in_range(age, b[0])]
        chosen = exact[0] if exact else brackets[-1]
        bound = parse_bound(chosen[1])
        if bound is None:
            return None
        warn = None
        if not exact:
            warn = (f"no age bracket for age {age} in '{test_label}' ({pdf_name}); "
                    f"falling back to '{chosen[0]}'")
        return (*bound, warn)

    # Case: single plain bound line, no sex/age split.
    if lines:
        bound = parse_bound(lines[0])
        if bound is not None:
            return (*bound, None)

    return None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pdf_paths = sorted(IN_DIR.glob("*.pdf"))
    if not pdf_paths:
        print(f"No PDF files found in {IN_DIR}", file=sys.stderr)
        sys.exit(1)

    docs = []
    for path in pdf_paths:
        text = extract_layout_text(path)
        client, order_date = parse_header_info(text)
        docs.append({"path": path, "text": text, "client": client, "order_date": order_date})

    # Step 1: determine the target person (most files) and drop the rest.
    counts = {}
    for d in docs:
        if d["client"]:
            counts[d["client"]] = counts.get(d["client"], 0) + 1
    if not counts:
        print("Could not determine client name from any PDF.", file=sys.stderr)
        sys.exit(1)
    target_name = max(counts, key=counts.get)
    print(f"Target person: {target_name} ({counts[target_name]} file(s))")

    kept_docs = []
    for d in docs:
        if d["client"] != target_name:
            print(f"WARNING: dropping '{d['path'].name}': belongs to "
                  f"'{d['client']}', not '{target_name}'")
            continue
        if d["order_date"] is None:
            print(f"WARNING: dropping '{d['path'].name}': could not parse order date")
            continue
        kept_docs.append(d)

    # Step 2/3/4: parse rows, match target test names, extract value + bounds.
    test_names_raw = TEST_NAMES_FILE.read_text(encoding="utf-8").split("\n")
    test_names = [normalize_ws(t) for t in test_names_raw if normalize_ws(t)]

    # test_name -> list of (date, value, unit, low, high)
    series = {name: [] for name in test_names}
    units_seen = {name: set() for name in test_names}

    for d in kept_docs:
        rows = list(parse_rows(d["text"], d["path"].name))
        for name in test_names:
            matches = [r for r in rows if r.label().startswith(name)]
            if len(matches) > 1:
                print(f"ERROR: test name '{name}' matched {len(matches)} rows in "
                      f"'{d['path'].name}' (labels: "
                      f"{[r.label() for r in matches]}). Please refine test_names.txt.",
                      file=sys.stderr)
                sys.exit(1)
            if not matches:
                continue
            row = matches[0]
            value = to_float(row.value)
            if value is None:
                continue
            bounds = extract_bounds(row.ref_lines, SEX, AGE, name, d["path"].name)
            low = high = None
            if bounds is not None:
                low, high, warn = bounds
                if warn:
                    print(f"WARNING: {warn}")
            units_seen[name].add(row.unit())
            series[name].append((d["order_date"], value, row.unit(), low, high))

    # Step 4 cont'd: drop tests present in <=1 file.
    final_series = {}
    for name, points in series.items():
        if len(points) <= 1:
            print(f"WARNING: test '{name}' found in {len(points)} file(s); dropping.")
            continue
        final_series[name] = sorted(points, key=lambda p: p[0])

    # Step 5: plot.
    OUT_DIR.mkdir(exist_ok=True)
    plt.rcParams["font.family"] = "DejaVu Sans"

    for name, points in final_series.items():
        dates = [p[0] for p in points]
        values = [p[1] for p in points]
        units = units_seen[name]
        unit_label = next(iter(units)) if len(units) == 1 else "/".join(sorted(u for u in units if u))
        if len(units) > 1:
            print(f"WARNING: test '{name}' has inconsistent units across files: {units}")

        lows = {p[3] for p in points if p[3] is not None}
        highs = {p[4] for p in points if p[4] is not None}

        fig, ax = plt.subplots(figsize=(max(6, len(dates) * 0.9), 6))
        ax.plot(dates, values, marker="o", linestyle="-", color="#1f77b4", zorder=3)
        for x, y in zip(dates, values):
            ax.annotate(f"{y:g}", (x, y), textcoords="offset points",
                        xytext=(0, 8), ha="center", fontsize=9)

        bound_vals = sorted(lows | highs)
        for low in lows:
            ax.axhline(low, linestyle="--", color="gray", linewidth=1, zorder=1)
        for high in highs:
            ax.axhline(high, linestyle="--", color="gray", linewidth=1, zorder=1)

        ax.set_title(name)
        ax.set_ylabel(unit_label)
        ax.set_xticks(dates)
        ax.set_xticklabels([d.strftime("%d.%m.%Y") for d in dates],
                           rotation=90, ha="center", fontsize=8)
        ax.margins(x=0.05)
        fig.subplots_adjust(left=0.18, bottom=0.25)

        # Fold the reference bounds into the Y-axis ticks themselves (rather
        # than separate overlapping text) so a bound that lands on/near an
        # auto tick doesn't collide with it, and they read as axis labels.
        if bound_vals:
            y0, y1 = ax.get_ylim()
            close_thresh = 0.03 * (y1 - y0)
            auto_ticks = [t for t in ax.get_yticks() if y0 <= t <= y1]
            # Drop any auto tick that would sit close enough to a bound to
            # overlap its label (the bound tick takes priority).
            auto_ticks = [t for t in auto_ticks
                          if not any(abs(t - b) < close_thresh for b in bound_vals)]
            merged = sorted(set(round(t, 6) for t in auto_ticks) | set(bound_vals))
            ax.set_yticks(merged)
            ax.yaxis.set_major_formatter(lambda v, pos: f"{v:g}")
            for tick_val, label in zip(merged, ax.get_yticklabels()):
                if any(abs(tick_val - b) < 1e-9 for b in bound_vals):
                    label.set_color("gray")
                    label.set_fontsize(8)

        fname = transliterate_filename(name) + ".png"
        fig.savefig(OUT_DIR / fname, dpi=150)
        plt.close(fig)
        print(f"Saved {OUT_DIR / fname} ({len(points)} points)")


if __name__ == "__main__":
    main()
