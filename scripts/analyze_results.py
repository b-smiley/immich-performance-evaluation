#!/usr/bin/env python3
"""Confidence intervals per condition, and Welch t-tests between twin conditions, from aggregate_results.py output.

Usage (from the repository root; needs SciPy: pip install -r requirements.txt):

  python scripts/analyze_results.py RESULTS_CSV [-o CI_CSV] [--confidence 0.95]
      [--metric M ... | --all-metrics] [--exclude-flagged]
      [--compare FACTOR ... --comparisons-output COMPARISONS_CSV]

RESULTS_CSV is the per-run CSV from aggregate_results.py (without --group). The
confidence-interval table goes to CI_CSV, or to the terminal without -o. Each
--compare FACTOR adds Welch t-tests between conditions that differ only in FACTOR,
written to COMPARISONS_CSV. Pass that file to summarize_analysis.py for verdicts.

Reproducing results/comparisons_95.csv and results/comparisons_90.csv:
  Start from results/results.csv (see download_batch.py for how it was made). The
  confidence-interval tables were not kept, so they print to the terminal here.

  python scripts/analyze_results.py results/results.csv --confidence 0.95 --compare optimized --compare cpu_cores --comparisons-output results/comparisons_95.csv
  python scripts/analyze_results.py results/results.csv --confidence 0.9 --compare optimized --compare cpu_cores --comparisons-output results/comparisons_90.csv

  The next step is in summarize_analysis.py.
"""

from __future__ import annotations

import argparse
import csv
import itertools
import math
import statistics
import sys
import warnings
from pathlib import Path

from scipy import stats

from aggregate_results import LATENCY_COLUMNS, warn, write_csv

# ---------------------------------------------------------------------------
# Input columns
# ---------------------------------------------------------------------------
# Numeric columns that describe the host or flag a run rather than measure it.
NON_METRICS = {
    "queue_status", "cpu_model", "server_cloud", "server_region", "pinned_cores", "expected_cores",
    "cpu_model_flag", "metadata_busy",
}
# Analyzed by default; --all-metrics analyzes every numeric column instead.
KEY_METRICS = [
    # Client p95 response time, from k6.
    "upload_p95_ms",
    # Background jobs completed per second while draining the backlog.
    "catch_up_worker_jobs_per_s",
    # Mean CPU % per container, during load and while draining (100 = one core).
    "immich_cpu_mean_pct", "catch_up_immich_cpu_mean_pct",
    "database_cpu_mean_pct", "catch_up_database_cpu_mean_pct",
    "redis_cpu_mean_pct", "catch_up_redis_cpu_mean_pct",
]
# At or below this many values, use the t-distribution; above it, the normal distribution.
T_MAX_N = 30

CI_STATS = ["n", "mean", "std", "se", "method", "df", "critical_value", "ci_low", "ci_high", "run_ids"]
COMPARISON_STATS = [
    "level_a", "level_b", "n_a", "n_b", "mean_a", "mean_b", "diff", "diff_pct", "se_diff",
    "method", "df", "statistic", "p_value", "p_holm", "ci_low", "ci_high",
]

EPILOG = f"""\
input:
  The per-run CSV from aggregate_results.py (not --group). Factor columns are
  those between run_id and {LATENCY_COLUMNS[0]}; a condition is one combination
  of factor values. Metrics are the later numeric columns, except
  {", ".join(sorted(NON_METRICS))}.
  Empty cells are missing values and are left out of that metric only.

default metrics (use --all-metrics for every metric, or --metric to pick):
  upload_p95_ms                   client p95 upload response time, from k6
  catch_up_worker_jobs_per_s      background jobs completed per second while
                                    the backlog drains (all job types)
  immich_cpu_mean_pct             mean CPU % of immich-server, database and
  database_cpu_mean_pct             redis during load; 100 = one core, so it
  redis_cpu_mean_pct                can exceed 100 with more cores
  catch_up_immich_cpu_mean_pct    the same CPU means while the backlog drains
  catch_up_database_cpu_mean_pct
  catch_up_redis_cpu_mean_pct

confidence-interval columns (one row per condition and metric):
  <factors>        the condition
  metric           the metric column
  n                runs with a value for this metric
  mean, std        sample mean and sample standard deviation (n - 1)
  se               std / sqrt(n)
  method           t (df = n - 1) if n <= {T_MAX_N}, else z; empty if n is 1
  critical_value   two-sided t or z value for --confidence, from scipy.stats
  ci_low, ci_high  mean -/+ critical_value * se
  run_ids          the runs counted, separated by ;

comparison columns (--compare FACTOR; one row per pair of levels and metric):
  Twins are conditions that match on every factor except FACTOR. Each pair of
  FACTOR levels among the twins gets Welch's unequal-variance t-test
  (scipy.stats.ttest_ind with equal_var=False).
  compared_factor  FACTOR; its own column is left empty
  <factors>        the other factor values shared by the twins
  level_a, level_b the FACTOR levels, a < b (numeric order when possible)
  n_a .. mean_b    n and mean on each side
  diff, diff_pct   mean_b - mean_a, and diff / mean_a x 100
  se_diff          sqrt(std_a^2 / n_a + std_b^2 / n_b)
  method, df       t with Welch-Satterthwaite df, or z if both n > {T_MAX_N}
  statistic        diff / se_diff
  p_value          two-sided p-value
  p_holm           Holm-Bonferroni adjusted p over all level pairs in the same
                   twin set and metric; equals p_value when there are 2 levels
  ci_low, ci_high  confidence interval for diff
  Test cells are empty when a side has fewer than 2 values or se_diff is 0.
"""


# ---------------------------------------------------------------------------
# Distributions (scipy.stats) and the Holm correction
# ---------------------------------------------------------------------------
def critical_value(confidence: float, df: float | None) -> float:
    """Two-sided critical value: Student's t with df, or the standard normal z when df is None."""
    upper = 1 - (1 - confidence) / 2
    return float(stats.norm.ppf(upper) if df is None else stats.t.ppf(upper, df))


# SciPy has no Holm correction (only Benjamini-Hochberg), so it is done here.
def holm(p_values: list[float | None]) -> list[float | None]:
    """Holm-Bonferroni adjusted p-values, in input order; None stays None."""
    present = sorted((p, index) for index, p in enumerate(p_values) if p is not None)
    adjusted: list[float | None] = [None] * len(p_values)
    running = 0.0
    for rank, (p, index) in enumerate(present):
        running = max(running, min(1.0, (len(present) - rank) * p))
        adjusted[index] = running
    return adjusted


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------
def to_number(cell: str) -> float | None:
    """Return a finite number, or None for an empty or non-numeric cell."""
    try:
        value = float(cell)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def read_runs(path: Path) -> tuple[list[dict], list[str], list[str]]:
    """Return (rows, factor columns, metric columns) of a per-run aggregate CSV."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        rows = list(reader)
    if "n_runs" in columns:
        raise ValueError("this is a grouped CSV; run aggregate_results.py without --group")
    if "run_id" not in columns or LATENCY_COLUMNS[0] not in columns:
        raise ValueError(f"expected aggregate_results.py output with run_id and {LATENCY_COLUMNS[0]} columns")
    first_metric = columns.index(LATENCY_COLUMNS[0])
    factors = [column for column in columns[:first_metric] if column != "run_id"]
    metrics = [
        column for column in columns[first_metric:]
        if column not in NON_METRICS
        and all(to_number(row[column]) is not None for row in rows if row[column].strip())
        and any(row[column].strip() for row in rows)
    ]
    return rows, factors, metrics


# ---------------------------------------------------------------------------
# Confidence intervals and comparisons
# ---------------------------------------------------------------------------
def summarize(values: list[float], confidence: float) -> dict:
    """n, mean, std, se and the confidence interval of one sample."""
    n = len(values)
    summary: dict[str, object] = {"n": n, "mean": statistics.fmean(values)}
    if n < 2:
        return summary
    std = statistics.stdev(values)
    se = std / math.sqrt(n)
    df = n - 1 if n <= T_MAX_N else None
    critical = critical_value(confidence, df)
    summary.update(
        std=std, se=se, method="t" if df is not None else "z", df=df, critical_value=critical,
        ci_low=summary["mean"] - critical * se, ci_high=summary["mean"] + critical * se,
    )
    return summary


def welch(a: list[float], b: list[float], confidence: float) -> dict | None:
    """Welch's t-test of mean(b) - mean(a), or None if it cannot be computed."""
    n_a, n_b = len(a), len(b)
    if n_a < 2 or n_b < 2:
        return None
    share_a, share_b = statistics.variance(a) / n_a, statistics.variance(b) / n_b
    se = math.sqrt(share_a + share_b)
    if se == 0:
        return None
    if n_a > T_MAX_N and n_b > T_MAX_N:
        # Large samples: normal (z) approximation.
        diff = statistics.fmean(b) - statistics.fmean(a)
        statistic = diff / se
        critical = critical_value(confidence, None)
        df, p_value = None, 2 * stats.norm.sf(abs(statistic))
        ci_low, ci_high = diff - critical * se, diff + critical * se
    else:
        # b first, so the statistic and interval are for mean(b) - mean(a).
        # SciPy warns about precision loss when every value on one side is equal (e.g. a peak
        # backlog of 1 in all runs). That is a valid sample: se was computed exactly above and is
        # not 0, so the test is sound and the warning is noise.
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", "Precision loss occurred in moment calculation", RuntimeWarning)
            result = stats.ttest_ind(b, a, equal_var=False)
        interval = result.confidence_interval(confidence)
        statistic, p_value, df = result.statistic, result.pvalue, result.df
        ci_low, ci_high = interval.low, interval.high
    return {
        "se_diff": se, "method": "t" if df is not None else "z", "df": None if df is None else float(df),
        "statistic": float(statistic), "p_value": float(p_value), "ci_low": float(ci_low), "ci_high": float(ci_high),
    }


def level_order(levels: list[str]) -> list[str]:
    if all(to_number(level) is not None for level in levels):
        return sorted(levels, key=float)
    return sorted(levels)


def values_of(runs: list[dict], metric: str) -> list[float]:
    return [value for run in runs if (value := to_number(run[metric])) is not None]


def group_conditions(runs: list[dict], factors: list[str]) -> dict[tuple, list[dict]]:
    """Group runs by their factor values, in first-seen order."""
    conditions: dict[tuple, list[dict]] = {}
    for run in runs:
        conditions.setdefault(tuple(run[factor] for factor in factors), []).append(run)
    return conditions


def confidence_rows(conditions: dict, factors: list[str], metrics: list[str], confidence: float) -> list[dict]:
    rows = []
    for key, runs in conditions.items():
        for metric in metrics:
            counted = [run for run in runs if to_number(run[metric]) is not None]
            if not counted:
                continue
            summary = summarize(values_of(counted, metric), confidence)
            summary["run_ids"] = ";".join(run["run_id"] for run in counted)
            rows.append({**dict(zip(factors, key)), "metric": metric, **summary})
    return rows


def comparison_rows(
    conditions: dict, factors: list[str], metrics: list[str], factor: str, confidence: float
) -> tuple[list[dict], int]:
    """Return the comparison rows for one factor, and how many had no test."""
    position = factors.index(factor)
    twin_sets: dict[tuple, dict[str, list[dict]]] = {}
    for key, runs in conditions.items():
        shared = key[:position] + key[position + 1:]
        twin_sets.setdefault(shared, {})[key[position]] = runs

    rows, untested = [], 0
    for shared, by_level in twin_sets.items():
        if len(by_level) < 2:
            continue
        shared_factors = dict(zip(factors[:position] + factors[position + 1:], shared))
        pairs = list(itertools.combinations(level_order(list(by_level)), 2))
        for metric in metrics:
            metric_rows = []
            for level_a, level_b in pairs:
                a, b = values_of(by_level[level_a], metric), values_of(by_level[level_b], metric)
                if not a and not b:
                    continue
                row: dict[str, object] = {
                    "compared_factor": factor, **shared_factors, "metric": metric,
                    "level_a": level_a, "level_b": level_b, "n_a": len(a), "n_b": len(b),
                }
                if a and b:
                    mean_a, mean_b = statistics.fmean(a), statistics.fmean(b)
                    row.update(
                        mean_a=mean_a, mean_b=mean_b, diff=mean_b - mean_a,
                        diff_pct=100 * (mean_b - mean_a) / mean_a if mean_a else None,
                    )
                test = welch(a, b, confidence)
                if test is None:
                    untested += 1
                else:
                    row.update(test)
                metric_rows.append(row)
            for row, adjusted in zip(metric_rows, holm([row.get("p_value") for row in metric_rows])):
                row["p_holm"] = adjusted
            rows += metric_rows
    return rows, untested


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("results_csv", type=Path, help="per-run CSV written by aggregate_results.py")
    parser.add_argument("-o", "--output", type=Path, help="confidence-interval CSV to write (default: stdout)")
    parser.add_argument("--confidence", type=float, default=0.95, help="confidence level (default: 0.95)")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--metric", action="append", help="metric column to analyze; repeatable (default: the key metrics below)"
    )
    selection.add_argument("--all-metrics", action="store_true", help="analyze every numeric metric column")
    parser.add_argument("--exclude-flagged", action="store_true", help="leave out runs with cpu_model_flag 1")
    parser.add_argument("--compare", action="append", metavar="FACTOR", help="compare twins differing in FACTOR; repeatable")
    parser.add_argument("--comparisons-output", type=Path, help="comparison CSV to write (required with --compare)")
    args = parser.parse_args()
    if not 0 < args.confidence < 1:
        parser.error("--confidence must be between 0 and 1, e.g. 0.95")
    if args.compare and not args.comparisons_output:
        parser.error("--compare requires --comparisons-output")

    try:
        runs, factors, metrics = read_runs(args.results_csv)
    except (OSError, UnicodeDecodeError, csv.Error, ValueError) as error:
        print(f"Error: cannot read {args.results_csv}: {error}", file=sys.stderr)
        return 1
    if args.metric:
        unknown = [metric for metric in args.metric if metric not in metrics]
        if unknown:
            parser.error(f"unknown or non-numeric metric(s): {', '.join(unknown)}")
        metrics = list(dict.fromkeys(args.metric))
    elif not args.all_metrics:
        missing = [metric for metric in KEY_METRICS if metric not in metrics]
        if missing:
            warn(f"key metric(s) missing or empty in {args.results_csv}: {', '.join(missing)}")
        metrics = [metric for metric in KEY_METRICS if metric in metrics]
        if not metrics:
            print(f"Error: {args.results_csv} has none of the key metrics; use --all-metrics.", file=sys.stderr)
            return 1
    for factor in args.compare or []:
        if factor not in factors:
            parser.error(f"unknown factor {factor!r}; factors are {', '.join(factors)}")
    if args.exclude_flagged:
        runs = [run for run in runs if run.get("cpu_model_flag", "").strip() != "1"]
    if not runs:
        print("Error: no runs to analyze.", file=sys.stderr)
        return 1

    conditions = group_conditions(runs, factors)
    write_csv(
        confidence_rows(conditions, factors, metrics, args.confidence),
        [*factors, "metric", *CI_STATS],
        args.output,
    )
    if args.compare:
        rows, untested = [], 0
        for factor in dict.fromkeys(args.compare):
            factor_rows, factor_untested = comparison_rows(conditions, factors, metrics, factor, args.confidence)
            if not factor_rows:
                warn(f"no twin conditions differ only in {factor}")
            rows += factor_rows
            untested += factor_untested
        if untested:
            warn(f"{untested} comparison(s) had fewer than 2 values on a side or no variance; their test cells are empty")
        write_csv(rows, ["compared_factor", *factors, "metric", *COMPARISON_STATS], args.comparisons_output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
