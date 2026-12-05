#!/usr/bin/env python3
"""Summarize which parameter changes made a statistically significant difference, per metric.

Reads the comparisons CSV from analyze_results.py --compare and judges each
difference by its confidence interval: significant when the CI excludes 0.

Usage (from the repository root; needs SciPy: pip install -r requirements.txt):

  python scripts/summarize_analysis.py COMPARISONS_CSV [-o SUMMARY_CSV]

The verdict table prints to the terminal; -o also saves it, at full precision, as CSV.

Reproducing results/summary_95.csv and results/summary_90.csv:
  Start from the comparisons files (see analyze_results.py for how they were made).

  python scripts/summarize_analysis.py results/comparisons_95.csv -o results/summary_95.csv
  python scripts/summarize_analysis.py results/comparisons_90.csv -o results/summary_90.csv
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from scipy import stats

from aggregate_results import warn, write_csv
from analyze_results import to_number

EPILOG = """\
input:
  The comparisons CSV written by
    analyze_results.py RESULTS --compare FACTOR --comparisons-output FILE
  Each row compares two levels of FACTOR (a -> b) between otherwise identical
  conditions, for one metric, with a confidence interval for diff = mean_b - mean_a.

verdict:
  significant                   the CI of the difference excludes 0; direction
                                  says whether b is higher or lower than a
  not significant               the CI contains 0
  no test                       no CI (a side had fewer than 2 runs, or no variance)
  significant before Holm only  the CI excludes 0, but the factor has more than 2
                                  levels in this set and the Holm-adjusted p is not
                                  below 1 - confidence, so with every pair counted
                                  the difference is not significant

  A CI that excludes 0 is the same decision as Welch's t-test at that level.
  The confidence level is read from the confidence column when present, or
  worked out from each row's CI, critical value and degrees of freedom.

The console table rounds numbers for reading; the -o CSV keeps full precision.
"""

OUTPUT_STATS = [
    "metric", "mean_a", "mean_b", "diff", "diff_pct", "ci_low", "ci_high", "confidence",
    "p_value", "p_holm", "verdict", "direction",
]


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def read_comparisons(path: Path) -> tuple[list[dict], list[str]]:
    """Return (rows, factor columns) of an analyze_results.py comparisons CSV."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows = list(reader)
    if "compared_factor" not in columns or "metric" not in columns:
        raise ValueError(
            "not a comparisons CSV; run analyze_results.py with --compare FACTOR --comparisons-output FILE"
        )
    factors = columns[columns.index("compared_factor") + 1:columns.index("metric")]
    return rows, factors


def number(row: dict, column: str) -> float | None:
    """A row value as a number; rows may hold CSV strings or numbers already."""
    value = row.get(column)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return to_number(value or "")


def confidence_of(row: dict) -> float | None:
    """The CI's confidence level, read from the row or worked out from its half-width, se_diff and df."""
    stored = number(row, "confidence")
    if stored is not None and 0 < stored < 1:
        return stored
    diff, high, se = number(row, "diff"), number(row, "ci_high"), number(row, "se_diff")
    if diff is None or high is None or not se:
        return None
    critical = (high - diff) / se
    if row.get("method") == "z":
        return round(float(2 * stats.norm.cdf(critical) - 1), 6)
    df = number(row, "df")
    return round(float(2 * stats.t.cdf(critical, df) - 1), 6) if df else None


# ---------------------------------------------------------------------------
# Verdicts
# ---------------------------------------------------------------------------
def labels(rows: list[dict], factors: list[str], varying: list[str] | None = None) -> list[str]:
    """Label each row's comparison with shared factors that vary across the comparisons."""
    if varying is None:
        varying = [
            column for column in factors
            if len({
                *{row[column] for row in rows if row.get(column, "") != ""},
                *(v for row in rows if row["compared_factor"] == column for v in (row["level_a"], row["level_b"])),
            }) > 1
        ]
    varying_set = set(varying)
    result = []
    for row in rows:
        factor = row["compared_factor"]
        label = f"{factor}: a={row['level_a']} -> b={row['level_b']}"
        shared = ", ".join(
            f"{column}={row[column]}"
            for column in factors
            if column != factor and column in varying_set and row.get(column, "") != ""
        )
        result.append(f"{label} ({shared})" if shared else label)
    return result


def level_counts(rows: list[dict], factors: list[str]) -> list[int]:
    """Number of levels of the compared factor in each row's twin set."""
    def twin_set(row: dict) -> tuple:
        return (row["compared_factor"], row["metric"], *(row.get(column, "") for column in factors))

    levels: dict[tuple, set[str]] = {}
    for row in rows:
        levels.setdefault(twin_set(row), set()).update((row["level_a"], row["level_b"]))
    return [len(levels[twin_set(row)]) for row in rows]


def verdict(row: dict, confidence: float | None, levels: int) -> tuple[str, str | None]:
    """Return (verdict, direction) for one comparison row."""
    low, high = number(row, "ci_low"), number(row, "ci_high")
    if low is None or high is None:
        return "no test", None
    if low <= 0 <= high:
        return "not significant", None
    direction = "higher" if low > 0 else "lower"
    p_holm = number(row, "p_holm")
    if levels > 2 and confidence is not None and p_holm is not None and p_holm >= 1 - confidence:
        return "significant before Holm only", direction
    return "significant", direction


def summarize_rows(
    rows: list[dict], factors: list[str], varying: list[str] | None = None
) -> tuple[list[dict], set[float]]:
    """Return (summary rows with verdicts, confidence levels seen) for comparison rows."""
    summary = []
    confidences: set[float] = set()
    for row, label, levels in zip(rows, labels(rows, factors, varying=varying), level_counts(rows, factors)):
        confidence = confidence_of(row)
        if confidence is not None:
            confidences.add(confidence)
        result, direction = verdict(row, confidence, levels)
        summary.append({
            "comparison": label,
            **{column: row.get(column, "") for column in ["compared_factor", "level_a", "level_b", *factors]},
            "metric": row["metric"],
            **{column: number(row, column) for column in OUTPUT_STATS[1:10] if column != "confidence"},
            "confidence": confidence,
            "verdict": result,
            "direction": direction,
        })
    return summary, confidences


def summary_columns(factors: list[str]) -> list[str]:
    return ["comparison", "compared_factor", "level_a", "level_b", *factors, *OUTPUT_STATS]


# ---------------------------------------------------------------------------
# Console table
# ---------------------------------------------------------------------------
def fmt(value: float | None) -> str:
    if value is None:
        return ""
    return f"{value:.1f}" if abs(value) >= 100 else f"{value:.3g}"


def print_table(rows: list[dict], confidences: set[float]) -> None:
    level = "/".join(f"{c * 100:g}%" for c in sorted(confidences))
    show_holm = any(
        row["p_holm"] is not None and row["p_value"] is not None and row["p_holm"] != row["p_value"]
        for row in rows
    )
    header = [
        "metric", "mean A", "mean B", "diff", "change", "CI low", "CI high", "p",
        *(["p_holm"] if show_holm else []), "verdict",
    ]
    table = [
        [
            row["metric"], fmt(row["mean_a"]), fmt(row["mean_b"]), fmt(row["diff"]),
            "" if row["diff_pct"] is None else f"{row['diff_pct']:+.1f}%",
            fmt(row["ci_low"]), fmt(row["ci_high"]),
            "" if row["p_value"] is None else f"{row['p_value']:.3g}",
            *([] if not show_holm else ["" if row["p_holm"] is None else f"{row['p_holm']:.3g}"]),
            row["verdict"] + (f", {row['direction']}" if row["direction"] else ""),
        ]
        for row in rows
    ]
    widths = [max(len(cells[i]) for cells in [header, *table]) for i in range(len(header))]

    def line(cells: list[str]) -> str:
        first, *numbers, last = cells
        middle = "  ".join(cell.rjust(width) for cell, width in zip(numbers, widths[1:-1]))
        return f"{first.ljust(widths[0])}  {middle}  {last}"

    current = None
    for row, cells in zip(rows, table):
        if row["comparison"] != current:
            current = row["comparison"]
            print(f"\n{current}" + (f"    ({level} CI of difference b - a)" if level else ""))
            print(line(header))
        print(line(cells))
    tested = [row for row in rows if row["verdict"] != "no test"]
    significant = sum(row["verdict"] == "significant" for row in rows)
    untested = len(rows) - len(tested)
    print(
        f"\n{significant} of {len(tested)} tested differences significant"
        + (f"; {untested} not tested" if untested else "")
    )


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("comparisons_csv", type=Path, help="comparisons CSV written by analyze_results.py")
    parser.add_argument("-o", "--output", type=Path, help="also write the summary as CSV to this file")
    args = parser.parse_args()

    try:
        rows, factors = read_comparisons(args.comparisons_csv)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as error:
        print(f"Error: cannot read {args.comparisons_csv}: {error}", file=sys.stderr)
        return 1
    if not rows:
        print(f"Error: {args.comparisons_csv} has no comparisons.", file=sys.stderr)
        return 1

    summary, confidences = summarize_rows(rows, factors)
    if len(confidences) > 1:
        warn(f"rows use different confidence levels: {', '.join(map(str, sorted(confidences)))}")

    print_table(summary, confidences)
    if args.output:
        write_csv(summary, summary_columns(factors), args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
